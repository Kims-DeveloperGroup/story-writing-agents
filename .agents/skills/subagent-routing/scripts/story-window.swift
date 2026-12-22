// Single observed-window actions for a Story host that lacks an app bundle.
import AppKit
import CoreGraphics
import Foundation

func stop(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

func output(_ path: String, _ arguments: [String]) throws -> String {
    let process = Process()
    let pipe = Pipe()
    process.executableURL = URL(fileURLWithPath: path)
    process.arguments = arguments
    process.standardOutput = pipe
    try process.run()
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    process.waitUntilExit()
    guard process.terminationStatus == 0 else { stop("\(path) failed") }
    return String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
}

let args = Array(CommandLine.arguments.dropFirst())
guard args.count >= 3, let parent = Int32(args[0]), parent > 1,
      let host = Int32(args[1]), host > 1 else {
    stop("Usage: story-window STORY_PID HOST_PID capture NEW.png | click X_FRACTION Y_FRACTION | key KEYCODE [shift|command|option|control ...]")
}
let hostParent = try output("/bin/ps", ["-p", String(host), "-o", "ppid="])
let hostExe = try output("/bin/ps", ["-p", String(host), "-o", "comm="])
guard hostParent == String(parent), URL(fileURLWithPath: hostExe).lastPathComponent == "osascript" else {
    stop("Candidate process no longer owns this osascript host")
}
guard CGPreflightScreenCaptureAccess(),
      let visible = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else {
    stop("Visible window inventory unavailable")
}
let owned = visible.filter {
    ($0[kCGWindowOwnerPID as String] as? Int32) == host &&
    ($0[kCGWindowLayer as String] as? Int) == 0 &&
    ($0[kCGWindowName as String] as? String) == "Story"
}
func bounds(_ info: [String: Any]) -> CGRect? {
    guard let values = info[kCGWindowBounds as String] as? NSDictionary else { return nil }
    return CGRect(dictionaryRepresentation: values)
}
guard owned.count == 1, let window = owned.first, let rect = bounds(window),
      let id = window[kCGWindowNumber as String] as? UInt32 else { stop("Expected one visible owned Story window") }

if args[2] == "capture", args.count == 4 {
    guard !FileManager.default.fileExists(atPath: args[3]) else { stop("Choose a new screenshot path") }
    _ = try output("/usr/sbin/screencapture", ["-x", "-o", "-l", String(id), "-t", "png", args[3]])
    print("Captured Story window \(id) owned by \(host)")
    exit(0)
}

guard CGPreflightPostEventAccess(),
      NSWorkspace.shared.frontmostApplication?.processIdentifier == host else {
    stop("Input unavailable or Story host is no longer frontmost")
}
if args[2] == "click", args.count == 5, let x = Double(args[3]), let y = Double(args[4]),
   (0..<1).contains(x), (0..<1).contains(y) {
    let point = CGPoint(x: rect.minX + rect.width * x, y: rect.minY + rect.height * y)
    guard visible.first(where: { bounds($0)?.contains(point) == true })?[kCGWindowNumber as String] as? UInt32 == id else {
        stop("Another window covers the requested point")
    }
    // Deliver through the normal window server hit-testing path. Process-targeted
    // mouse events did not reach the WKWebView controls in the local pilot.
    let source = CGEventSource(stateID: .hidSystemState)
    for type in [CGEventType.mouseMoved, .leftMouseDown, .leftMouseUp] {
        guard let event = CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: point, mouseButton: .left) else { stop("Mouse event unavailable") }
        if type != .mouseMoved {
            event.setIntegerValueField(.mouseEventClickState, value: 1)
        }
        event.post(tap: .cghidEventTap)
        Thread.sleep(forTimeInterval: 0.05)
    }
} else if args[2] == "key", args.count >= 4, let key = UInt16(args[3]), key < 128 {
    let modifiers: [String: CGEventFlags] = ["shift": .maskShift, "command": .maskCommand, "option": .maskAlternate, "control": .maskControl]
    var flags = CGEventFlags()
    for name in args.dropFirst(4) {
        guard let flag = modifiers[name] else { stop("Unknown modifier") }
        flags.insert(flag)
    }
    let source = CGEventSource(stateID: .hidSystemState)
    for down in [true, false] {
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier == host else {
            stop("Story host lost focus before key delivery")
        }
        guard let event = CGEvent(keyboardEventSource: source, virtualKey: key, keyDown: down) else { stop("Key event unavailable") }
        event.flags = flags
        event.post(tap: .cghidEventTap)
        Thread.sleep(forTimeInterval: 0.05)
    }
} else {
    stop("Invalid action. Click coordinates are fractions of the captured window.")
}
