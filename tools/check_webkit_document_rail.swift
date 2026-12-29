import AppKit
import WebKit

struct Scenario {
    let id: String
    let scenario: String
    let theme: String
    let width: Int
    let height: Int
    let expected: [String: Any]

    init?(_ record: [String: Any]) {
        guard let id = record["id"] as? String, let scenario = record["scenario"] as? String,
              let theme = record["theme"] as? String, let width = record["width"] as? Int,
              let height = record["height"] as? Int, (1...4096).contains(width), (1...4096).contains(height),
              let expected = record["expected"] as? [String: Any], !expected.isEmpty else { return nil }
        self.id = id
        self.scenario = scenario
        self.theme = theme
        self.width = width
        self.height = height
        self.expected = expected
    }
}

final class RailCheck: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
    private let entry: URL
    private let scenarios: [Scenario]
    private let output: URL?
    private let longChapter = "manuscript/part-01/chapter-" + String(repeating: "long", count: 25) + ".md"
    private var current = 0
    private var failed = false
    private var web: WKWebView?
    private var cases: [[String: Any]] = []

    init(entry: URL, scenarios: [Scenario], output: URL?) {
        self.entry = entry
        self.scenarios = scenarios
        self.output = output
    }

    func finish(_ code: Int32) -> Never {
        if let output {
            #if arch(arm64)
            let architecture = "arm64"
            #else
            let architecture = "x86_64"
            #endif
            let report: [String: Any] = [
                "schemaVersion": 1,
                "host": [
                    "system": "macOS",
                    "version": ProcessInfo.processInfo.operatingSystemVersionString,
                    "architecture": architecture,
                ],
                "cases": cases,
            ]
            do {
                let data = try JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys])
                try data.write(to: output, options: .atomic)
            } catch {
                print("Could not write measurements: \(error)")
                exit(2)
            }
        }
        exit(code)
    }

    func next() {
        guard current < scenarios.count else { finish(failed ? 1 : 0) }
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
        if scenario.scenario == "overflow" {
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
        case "advice-provider":
            guard let data = request["data"] as? [String: String],
                  let agent = data["agent"], !agent.isEmpty else { exit(2) }
            response["result"] = ["provider": "codex"]
        default:
            print("\(scenario.id): unexpected bridge request \(request["action"] ?? "(missing)")")
            finish(2)
        }
        let data = try! JSONSerialization.data(withJSONObject: response)
        web?.evaluateJavaScript("window.storyReceive(" + String(decoding: data, as: UTF8.self) + ")")
    }

    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        let scenario = scenarios[current]
        view.callAsyncJavaScript(
            checks,
            arguments: ["scenario": scenario.scenario, "longChapter": longChapter],
            in: nil,
            in: .page
        ) { result in
            switch result {
            case .success(let value):
                guard let actual = value as? [String: Any] else { self.finish(2) }
                self.cases.append(["id": scenario.id, "actual": actual])
                if NSDictionary(dictionary: scenario.expected).isEqual(to: actual) {
                    print("\(scenario.id): pass")
                } else {
                    for key in Set(scenario.expected.keys).union(actual.keys).sorted() {
                        let expected = scenario.expected[key] as? NSObject
                        let observed = actual[key] as? NSObject
                        if expected != observed {
                            print("\(scenario.id) \(key): expected \(expected?.description ?? "(missing)"), got \(observed?.description ?? "(missing)")")
                        }
                    }
                    self.failed = true
                }
            case .failure(let error):
                print("\(scenario.id): \(error)")
                self.cases.append(["id": scenario.id, "actual": [:] as [String: Any], "error": error.localizedDescription])
                self.failed = true
            }
            view.configuration.userContentController.removeScriptMessageHandler(forName: "story")
            self.current += 1
            self.next()
        }
    }

    func webView(_ view: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        print("Could not load \(entry.path): \(error)")
        finish(2)
    }
}

let checks = """
const chapter = "manuscript/part-01/chapter-01.md";
const select = selector => document.querySelector(selector);
const style = (selector, property) => getComputedStyle(select(selector))[property];
const bounds = selector => select(selector).getBoundingClientRect();
const observations = {"viewport.width": innerWidth, "viewport.height": innerHeight};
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
const popup = "#editor-dropdown";
const popupInViewport = () => {
  const box = bounds(popup);
  return box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= innerHeight;
};
if (scenario === "compact") {
  observations["rail.display"] = style(".document-rail", "display");
  observations["menu.expanded"] = select("#editor-documents").getAttribute("aria-expanded") === "true";
  observations["menu.chapterVisible"] = item.getBoundingClientRect().height > 0;
  observations["popup.inViewport"] = popupInViewport();
  return observations;
}
item.click();
const active = '#manuscript-choices [aria-current="page"]';
await waitFor(active);
await document.fonts.ready;
const rail = ".document-rail";
const first = "#core-choices .rail-row";
if (scenario === "overflow") {
  const list = select(".document-nav");
  list.scrollTop = list.scrollHeight;
  observations["rail.verticalScroll"] = list.scrollTop > 0;
  observations["rail.noHorizontalOverflow"] = list.scrollWidth === list.clientWidth;
  const long = '[title="' + longChapter + '"].rail-row';
  const longBox = bounds(long);
  const group = bounds("#manuscript-choices");
  const visibleLeft = list.getBoundingClientRect().left + list.clientLeft;
  observations["row.longWraps"] = longBox.height > bounds(first).height;
  observations["row.longFits"] = longBox.left >= Math.max(group.left, visibleLeft) &&
    longBox.right <= Math.min(group.right, visibleLeft + list.clientWidth);
  return observations;
}
const file = "#editor-file";
observations["menu.order"] = [...document.querySelectorAll(".editor-menubar > button")].map(button => button.id).join(",");
for (const action of ["file", "documents", "tools", "save"]) {
  observations["menu." + action + "Height"] = bounds("#editor-" + action).height;
}
observations["menu.saveOnRight"] = bounds("#editor-save").left >= bounds("#editor-tools").right;
if (scenario === "menu") {
  select(file).click();
  await waitFor('#editor-dropdown:not([hidden]) [role="menuitem"]');
  observations["menu.expanded"] = select(file).getAttribute("aria-expanded") === "true";
  observations["menu.activeBackground"] = style(file, "backgroundColor");
  observations["menu.activeText"] = style(file, "color");
  observations["popup.anchorX"] = bounds(popup).left === bounds(file).left;
  observations["popup.toolbarBottomOffset"] = bounds(popup).top - bounds(".editor-toolbar").bottom;
  observations["popup.width"] = bounds(popup).width;
  observations["popup.borderWidth"] = style(popup, "borderTopWidth");
  observations["popup.borderColor"] = style(popup, "borderTopColor");
  observations["popup.background"] = style(popup, "backgroundColor");
  observations["popup.text"] = style(popup, "color");
  observations["popup.inViewport"] = popupInViewport();
  return observations;
}
if (scenario !== "rail") throw new Error("Unknown visual scenario: " + scenario);
observations["rail.width"] = bounds(rail).width;
observations["rail.rightBorder"] = style(rail, "borderRightWidth");
observations["rail.borderColor"] = style(rail, "borderRightColor");
observations["rail.background"] = style(rail, "backgroundColor");
const typography = selector => ["fontSize", "lineHeight", "fontWeight"].map(property => style(selector, property)).join("/");
for (const [name, row] of Object.entries({core: first, active})) {
  const prefix = "row." + name + ".";
  const box = bounds(row);
  observations[prefix + "x"] = box.x;
  observations[prefix + "width"] = box.width;
  observations[prefix + "height"] = box.height;
  observations[prefix + "padding"] = [style(row, "paddingInlineStart"), style(row, "paddingInlineEnd")].join("/");
  observations[prefix + "radius"] = style(row, "borderRadius");
  observations[prefix + "type"] = typography(row);
  observations[prefix + "inter"] = style(row, "fontFamily").startsWith("Inter");
  observations[prefix + "pitch"] = select(row).nextElementSibling.getBoundingClientRect().y - box.y;
  observations[prefix + "color"] = style(row, "color");
  observations[prefix + "background"] = style(row, "backgroundColor");
}
const positions = {
  sessionY: ".document-nav > h2:first-of-type",
  coreLabelY: ".document-nav > h2:nth-of-type(2)",
  firstCoreY: "#core-choices",
  dividerY: ".manuscript-heading",
  manuscriptLabelY: ".manuscript-heading h2",
  partY: ".part-heading",
  firstChapterY: active,
};
for (const [key, selector] of Object.entries(positions)) {
  observations["section." + key] = bounds(selector).y;
}
observations["section.dividerWidth"] = bounds(".manuscript-heading").width;
observations["section.dividerHeight"] = style(".manuscript-heading", "borderTopWidth");
observations["section.dividerMatchesRail"] = style(".manuscript-heading", "borderTopColor") === style(rail, "borderRightColor");
observations["section.partType"] = typography(".part-heading");
return observations;
"""

func readScenarios(_ url: URL) throws -> [Scenario] {
    let data = try Data(contentsOf: url)
    guard let plan = try JSONSerialization.jsonObject(with: data) as? [String: Any],
          plan["schemaVersion"] as? Int == 1,
          let records = plan["cases"] as? [[String: Any]], !records.isEmpty else {
        throw CocoaError(.fileReadCorruptFile)
    }
    let scenarios = records.compactMap(Scenario.init)
    guard scenarios.count == records.count, Set(scenarios.map(\.id)).count == records.count else {
        throw CocoaError(.fileReadCorruptFile)
    }
    return scenarios
}
let args = CommandLine.arguments
guard (2...4).contains(args.count) else {
    print("Usage: swift tools/check_webkit_document_rail.swift path/to/desktop_assets/index.html [plan.json [measurements.json]]")
    exit(2)
}
let contract = URL(fileURLWithPath: args.count >= 3 ? args[2] : "docs/design/visual-contracts.json")
let scenarios: [Scenario]
do {
    scenarios = try readScenarios(contract)
} catch {
    print("Invalid visual plan at \(contract.path): \(error)")
    exit(2)
}

let app = NSApplication.shared
let output = args.count == 4 ? URL(fileURLWithPath: args[3]) : nil
let check = RailCheck(entry: URL(fileURLWithPath: args[1]), scenarios: scenarios, output: output)
DispatchQueue.main.asyncAfter(deadline: .now() + 45) {
    print("Timed out waiting for the WebKit visual check")
    check.finish(2)
}
check.next()
app.run()
