import AppKit
import WebKit

struct Scenario {
    let theme: String
    let width: Int
    let height: Int
    var overflowing = false

    var name: String { "\(theme) \(width)×\(height)" }
}

final class RailCheck: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
    private let entry: URL
    private let scenarios = [
        Scenario(theme: "light", width: 1360, height: 904),
        Scenario(theme: "dark", width: 1360, height: 904),
        Scenario(theme: "light", width: 1000, height: 440, overflowing: true),
        Scenario(theme: "light", width: 650, height: 740),
    ]
    private let longChapter = "manuscript/part-01/chapter-" + String(repeating: "long", count: 25) + ".md"
    private var current = 0
    private var failed = false
    private var web: WKWebView?

    init(entry: URL) { self.entry = entry }

    func next() {
        guard current < scenarios.count else { exit(failed ? 1 : 0) }
        let scenario = scenarios[current]
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "story")
        let view = WKWebView(
            frame: NSRect(x: 0, y: 0, width: scenario.width, height: scenario.height),
            configuration: config
        )
        web = view
        view.navigationDelegate = self
        view.loadFileURL(entry, allowingReadAccessTo: entry.deletingLastPathComponent())
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let request = message.body as? [String: Any], let id = request["id"] as? Int else { return }
        let scenario = scenarios[current]
        var manuscripts = ["manuscript/part-01/chapter-01.md", "manuscript/part-01/chapter-02.md"]
        if scenario.overflowing {
            manuscripts.append(longChapter)
            manuscripts += (10..<50).map { "manuscript/part-02/chapter-\($0).md" }
        }
        var response: [String: Any] = ["id": id, "ok": true]
        switch request["action"] as? String {
        case "state":
            response["state"] = [
                "workspace": ["name": "The Harbour Ledger", "path": "/fixture", "kind": "writing"],
                "session": "harbour-draft", "theme": scenario.theme, "manuscripts": manuscripts,
            ]
        case "editor-open":
            guard let document = request["data"] as? [String: String],
                  let path = document["path"], let mode = document["mode"] else { exit(2) }
            response["result"] = [
                "status": "completed",
                "document": ["path": path, "mode": mode, "text": "Visual check fixture", "sha256": "123456789"],
            ]
        default:
            print("\(scenario.name): unexpected bridge request \(request["action"] ?? "(missing)")")
            exit(2)
        }
        let data = try! JSONSerialization.data(withJSONObject: response)
        web?.evaluateJavaScript("window.storyReceive(" + String(decoding: data, as: UTF8.self) + ")")
    }

    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        let scenario = scenarios[current]
        view.callAsyncJavaScript(
            checks,
            arguments: [
                "theme": scenario.theme, "width": scenario.width, "height": scenario.height,
                "overflowing": scenario.overflowing, "longChapter": longChapter,
            ],
            in: nil,
            in: .page
        ) { result in
            switch result {
            case .success(let value):
                guard let mismatches = value as? [String] else { exit(2) }
                if mismatches.isEmpty { print("\(scenario.name): pass") }
                for mismatch in mismatches { print("\(scenario.name) \(mismatch)") }
                self.failed = self.failed || !mismatches.isEmpty
            case .failure(let error):
                print("\(scenario.name): \(error)")
                self.failed = true
            }
            view.configuration.userContentController.removeScriptMessageHandler(forName: "story")
            self.current += 1
            self.next()
        }
    }

    func webView(_ view: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        print("Could not load \(entry.path): \(error)")
        exit(2)
    }
}

let checks = """
const chapter = "manuscript/part-01/chapter-01.md";
const select = selector => document.querySelector(selector);
const style = (selector, property) => getComputedStyle(select(selector))[property];
const bounds = selector => select(selector).getBoundingClientRect();
const mismatches = [];
const expect = (label, actual, expected) => {
  if (actual !== expected) mismatches.push(label + ": expected " + expected + ", got " + actual);
};
async function waitFor(selector) {
  for (let attempt = 0; attempt < 100; attempt++) {
    const element = select(selector);
    if (element) return element;
    await new Promise(resolve => setTimeout(resolve, 25));
  }
  throw new Error("Timed out waiting for " + selector);
}
await waitFor('#core-choices [aria-current="page"]');
select("#editor-documents").click();
const item = await waitFor('#editor-dropdown [title="' + chapter + '"]');
if (width === 650) {
  expect("rail display", style(".document-rail", "display"), "none");
  expect("Documents menu open", select("#editor-documents").getAttribute("aria-expanded"), "true");
  expect("Chapter visible in menu", bounds('#editor-dropdown [title="' + chapter + '"]').height > 0, true);
  return mismatches;
}
item.click();
const active = '#manuscript-choices [aria-current="page"]';
await waitFor(active);
await document.fonts.ready;
expect("viewport width", innerWidth, width);
expect("viewport height", innerHeight, height);
const rail = ".document-rail";
const first = "#core-choices .rail-row";
if (overflowing) {
  const list = select(".document-nav");
  list.scrollTop = list.scrollHeight;
  expect("list scrolls vertically", list.scrollTop > 0, true);
  expect("list fits horizontally", list.scrollWidth, list.clientWidth);
  const long = '[title="' + longChapter + '"].rail-row';
  expect("long row wraps", bounds(long).height > bounds(first).height, true);
  expect("long row fits rail", bounds(long).width, bounds(first).width);
  return mismatches;
}
const dark = theme === "dark";
expect("rail width", bounds(rail).width, 236);
expect("rail border width", style(rail, "borderRightWidth"), "1px");
expect("rail border color", style(rail, "borderRightColor"), dark ? "rgb(76, 95, 115)" : "rgb(207, 217, 232)");
expect("rail background", style(rail, "backgroundColor"), dark ? "rgb(21, 29, 39)" : "rgb(238, 243, 250)");
for (const row of [first, active]) {
  expect(row + " x", bounds(row).x, 17);
  expect(row + " width", bounds(row).width, 202);
  expect(row + " height", bounds(row).height, 40);
  expect(row + " horizontal padding", style(row, "paddingInlineStart") + "/" + style(row, "paddingInlineEnd"), "12px/12px");
  expect(row + " radius", style(row, "borderRadius"), "8px");
  expect(row + " typography", style(row, "fontSize") + "/" + style(row, "lineHeight") + "/" + style(row, "fontWeight"), "14px/22px/400");
  expect(row + " Inter font", style(row, "fontFamily").startsWith("Inter"), true);
  expect(row + " row pitch", select(row).nextElementSibling.getBoundingClientRect().y - bounds(row).y, 42);
}
expect("unselected text", style(first, "color"), dark ? "rgb(230, 238, 248)" : "rgb(20, 33, 54)");
expect("unselected background", style(first, "backgroundColor"), "rgba(0, 0, 0, 0)");
expect("selected text", style(active, "color"), dark ? "rgb(105, 219, 238)" : "rgb(24, 82, 204)");
expect("selected background", style(active, "backgroundColor"), dark ? "rgb(24, 53, 68)" : "rgb(229, 238, 255)");
const positions = {
  ".document-nav > h2:first-of-type": 136,
  ".document-nav > h2:nth-of-type(2)": 225,
  "#core-choices": 248,
  ".manuscript-heading": 426,
  ".manuscript-heading h2": 450,
  ".part-heading": 491,
  [active]: 518,
};
for (const [selector, expected] of Object.entries(positions)) {
  expect(selector + " y", bounds(selector).y, expected);
}
expect("section divider width", bounds(".manuscript-heading").width, 194);
expect("section divider height", style(".manuscript-heading", "borderTopWidth"), "1px");
expect("section divider color", style(".manuscript-heading", "borderTopColor"), style(rail, "borderRightColor"));
expect("part typography", style(".part-heading", "fontSize") + "/" + style(".part-heading", "lineHeight") + "/" + style(".part-heading", "fontWeight"), "14px/20px/600");
return mismatches;
"""

guard CommandLine.arguments.count == 2 else {
    print("Usage: swift tools/check_webkit_document_rail.swift path/to/desktop_assets/index.html")
    exit(2)
}
let app = NSApplication.shared
let check = RailCheck(entry: URL(fileURLWithPath: CommandLine.arguments[1]))
DispatchQueue.main.asyncAfter(deadline: .now() + 30) {
    print("Timed out waiting for the WebKit visual check")
    exit(2)
}
check.next()
app.run()
