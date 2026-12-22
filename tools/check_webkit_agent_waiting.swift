import AppKit
import WebKit

// Run production WKWebView assets behind a deterministic, held-response bridge.
final class Check: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
    let entry: URL
    let output: URL
    var phase = "pending"
    var requests: [[String:Any]] = []
    var acceptedAfter: [String:Int] = [:]
    let theme: String
    let width: Int
    let height: Int
    let scenario: String
    let app = NSApplication.shared
    var web: WKWebView!
    var window: NSWindow!
    var pending: String?
    var preview = false
    var tick = 0
    var keys: [String: Int] = [:]
    let legacyOutline = "# Global outline\n\n## Premise\nA lighthouse keeper finds a ledger with missing entries.\n\n## Characters\nMara, the keeper, wants to protect her brother.\n\n## Plot\nA storm approaches the harbour. Mara must decide who to trust."
    var sectionFixture: Bool { scenario.hasPrefix("outline-sections") }
    var sectionCount: Int {
        if scenario == "outline-sections-empty" { return 0 }
        if scenario == "outline-sections-short" { return 2 }
        return 40
    }
    var groupedFixture: Bool { scenario == "outline-sections-grouped" }
    var legacyNamesFixture: Bool { scenario == "outline-sections-short" }
    var groupStage = 0
    let groupRoot = "characters/r:character:"
    var firstRecord: String { groupRoot + "가 › 나" }
    var secondRecord: String { groupRoot + "다~1~0라" }
    var thirdRecord: String { groupRoot + "Blue ~1~0" }
    var groupedLongKey: String { secondRecord + "/f:additional_traits" }
    let groupFields = [("name", "이름"), ("role", "역할"), ("goal", "목표"), ("motivation", "동기"),
                       ("relationship", "핵심 관계"), ("identity", "신분 및 정체"), ("change", "변화"), ("additional_traits", "보조 특징")]
    struct FixtureRow {
        let key: String
        let parent: String?
        let label: String
        let marker: String?
    }
    var groupedRows: [FixtureRow] {
        var rows = [FixtureRow(key:"overall",parent:nil,label:"전체 개요",marker:"# 전체 개요")]
        if groupStage != 2 {
            rows.append(FixtureRow(key:"work",parent:nil,label:"작품 기본 정보",marker:"## 작품 기본 정보"))
            if groupStage != 1 {
                rows += [
                    FixtureRow(key:"work/g:title",parent:"work",label:"작품 기본 정보 › 작품명",marker:nil),
                    FixtureRow(key:"work/f:title_status",parent:"work/g:title",label:"작품 기본 정보 › 작품명 › 상태",marker:"- 상태: 가제"),
                    FixtureRow(key:"work/f:title",parent:"work/g:title",label:"작품 기본 정보 › 작품명 › 작품명",marker:"- 작품명: 항구"),
                ]
            }
        }
        rows += [
            FixtureRow(key:"characters",parent:nil,label:"주요 인물",marker:"## 주요 인물"),
            FixtureRow(key:groupRoot,parent:"characters",label:"주요 인물 › 인물",marker:nil),
        ]
        for (key,title,value) in [(firstRecord,"가 › 나","A"),(secondRecord,"다/~라","B"),(thirdRecord,"Blue /~","C")] {
            if (groupStage == 1 && key == firstRecord) || (groupStage < 2 && key == thirdRecord) { continue }
            let label = "주요 인물 › " + title
            rows.append(FixtureRow(key:key,parent:groupRoot,label:label,marker:"### " + title))
            for (field,name) in groupFields {
                // An unwritten field still participates in the recursive count,
                // although it has no source range.
                let marker = value == "A" && field == "identity" ? nil : "- " + name + ": " + value + " fixture"
                rows.append(FixtureRow(key:key+"/f:"+field,parent:key,label:label+" › "+name,marker:marker))
            }
        }
        if groupStage >= 2 {
            rows += [
                FixtureRow(key:"intent",parent:nil,label:"주제 및 창작 의도",marker:"## 주제 및 창작 의도"),
                FixtureRow(key:"intent/f:theme",parent:"intent",label:"주제 및 창작 의도 › 주제",marker:"- 주제: fixture"),
            ]
        }
        rows += [
            FixtureRow(key:"ending",parent:nil,label:"결말",marker:"## 결말"),
            FixtureRow(key:"unknown/f:item",parent:"unavailable-parent",label:"소속 불명",marker:nil),
        ]
        return rows
    }
    var groupedOutline: String {
        // Keep the source stable across the held bridge snapshots so selection
        // offsets can be compared even when an evaluated target disappears.
        var lines = ["# 전체 개요", "## 작품 기본 정보", "- 상태: 가제", "- 작품명: 항구", "## 주요 인물"]
        for (title,value) in [("가 › 나","A"),("다/~라","B"),("Blue /~","C")] {
            lines.append("### " + title)
            for (field,name) in groupFields where !(value == "A" && field == "identity") {
                lines.append("- " + name + ": " + value + " fixture")
            }
        }
        lines += ["## 주제 및 창작 의도", "- 주제: fixture", "## 결말", "항구를 떠난다."]
        return lines.joined(separator:"\n") + "\n"
    }
    func groupedSectionStates() -> [[String:Any]] {
        groupedRows.map { row in
            let long = row.key == groupedLongKey
            let postponed = row.key == firstRecord + "/f:role"
            let held = row.key == firstRecord + "/f:change"
            let omitted = row.key == firstRecord + "/f:additional_traits"
            let missing = row.key == firstRecord + "/f:identity"
            let needsEvaluation = row.key == firstRecord + "/f:goal"
            let writing = row.key == firstRecord + "/f:motivation"
            let complete = row.key == firstRecord + "/f:name" || omitted || row.key.hasPrefix(secondRecord+"/f:") && !long
            let status = long || writing ? "in_progress" : postponed ? "required_deferred" :
                         needsEvaluation ? "evaluation_needed" : complete ? "complete" : "required_met"
            let need = long || postponed ? "conditional" : needsEvaluation || row.key == firstRecord+"/f:name" ? "required" : "optional"
            return [
                "section":row.key, "parent":row.parent as Any? ?? NSNull(), "label":row.label,
                "status":status, "content_status":missing ? "missing" : "present", "need":need,
                "counts":["required_remaining":long ? 1 : 0,"improvement_remaining":long ? 2 : 0,
                          "deferred_remaining":long || postponed ? 1 : 0],
                "rule":long ? String(repeating:"Describe why the keeper chooses loyalty. ",count:18) : "Rule for " + row.label,
                "actual_required_unmet":long, "local_incomplete":long, "deferred":held || postponed || long,
                "optional_action":long ? "omit_optional" as Any : omitted ? "reopen" as Any : NSNull(),
                "related_todo_ids":long ? ["fixture-todo"] : [],
            ]
        }
    }
    var revision = 1
    var stateRevision = 1
    var draftBuffer: String?
    var recovering = false
    var outline: String {
        if groupedFixture { return groupedOutline }
        if legacyNamesFixture { return legacyOutline }
        guard sectionFixture, sectionCount > 0 else { return legacyOutline }
        return "# Global outline\n\n" + (1...sectionCount).map(sectionText).joined()
    }
    func sectionText(_ number: Int) -> String {
        "## Character record \(number)\nThe harbour keeper makes a concrete choice.\n\n"
    }
    func sectionKey(_ number: Int) -> String {
        if legacyNamesFixture { return number == 1 ? "intent" : "characters" }
        return "characters/r:record-\(number)/f:motivation"
    }
    func sectionStates() -> [[String:Any]] {
        if groupedFixture { return groupedSectionStates() }
        guard sectionFixture, sectionCount > 0 else { return [] }
        return (1...sectionCount).map { number in
            let long = number == sectionCount && sectionCount > 2
            return [
                "section": sectionKey(number),
                "label": legacyNamesFixture ? (number == 1 ? "Intent" : "Characters") :
                    long ? "Character forty · Motivation and the unusually long unresolved decision about the safety of the whole harbour community" : "Character \(number) · Motivation",
                "status": long ? "in_progress" : "required_met",
                "content_status": "present", "required": legacyNamesFixture ? number == 1 : false,
                "need": legacyNamesFixture ? NSNull() as Any : long ? "conditional" : "optional",
                "counts": ["required_remaining": long ? 1 : 0, "improvement_remaining": long ? 2 : 0, "deferred_remaining": long ? 1 : 0],
                "rule": long ? String(repeating:"Describe why the keeper chooses between safety and loyalty. ",count:12) : "Describe the motivation.",
                "actual_required_unmet": long, "local_incomplete": long, "deferred": long,
                "optional_action": long ? "omit_optional" as Any : NSNull(),
                "related_todo_ids": long ? ["fixture-todo"] : [],
            ]
        }
    }
    func sections() -> [[String:Any]] {
        if groupedFixture {
            let source = groupedOutline
            return groupedRows.compactMap { row in
                guard let marker = row.marker, let range = source.range(of:marker) else { return nil }
                return ["key":row.key,"start":source[..<range.lowerBound].unicodeScalars.count,
                        "end":source[..<range.upperBound].unicodeScalars.count]
            }
        }
        if legacyNamesFixture {
            return [(1,"## Premise"),(2,"## Characters")].compactMap { number,marker in
                guard let range = legacyOutline.range(of:marker) else { return nil }
                return ["key":sectionKey(number),"start":legacyOutline[..<range.lowerBound].unicodeScalars.count,
                        "end":legacyOutline[..<range.upperBound].unicodeScalars.count]
            }
        }
        guard sectionFixture, sectionCount > 0 else { return [] }
        var start = "# Global outline\n\n".count
        return (1...sectionCount).map { number in
            let end = start + sectionText(number).count
            defer { start = end }
            return ["key": sectionKey(number), "start": start, "end": end]
        }
    }
    func assessment() -> [[String:Any]] {
        guard sectionFixture, sectionCount > 2 else { return [] }
        return [["section":groupedFixture ? groupedLongKey : sectionKey(sectionCount),
                 "reason":String(repeating:"The reader needs a concrete reason for the final decision. ",count:16),
                 "evidence":String(repeating:"The keeper chooses loyalty even as the harbour faces the storm. ",count:8)]]
    }
    func todos() -> [[String:Any]] {
        guard sectionFixture, sectionCount > 2 else { return [] }
        return [["id":"fixture-todo", "scope":groupedFixture ? groupedLongKey : sectionKey(sectionCount), "task":"Clarify the final choice", "status":"open",
                 "importance":"required", "reason":"The motivation needs specific evidence.", "evidence":[],
                 "related_sections":[groupedFixture ? "characters" : sectionKey(1)], "actions":["start","complete","defer","exclude"]]]
    }
    var proposal: Any {
        guard sectionFixture, sectionCount > 2, !recovering else { return NSNull() }
        return ["id":"fixture-proposal", "section":groupedFixture ? firstRecord : sectionKey(1), "basis_revision":revision,
                "basis_sha256":String(repeating:"1",count:64), "message":"Clarify the motivation.",
                "original":"The harbour keeper makes a concrete choice.", "replacement":"The keeper chooses loyalty."]
    }
    var heldHistoryReply: [String: Any]?
    var dialogueAccepted = false
    var checkingDialogueOrder: Bool { scenario.hasPrefix("outline-dialogue-order") }
    init(entry: URL, output: URL, scenario: String, theme: String, width: Int, height: Int) {
        self.entry = entry; self.output = output; self.scenario = scenario; self.theme = theme; self.width = width; self.height = height
    }
    func start() {
        if scenario == "advice-scroll" {
            for number in 1...6 {
                let requestID = "earlier-\(number)"
                requests.append([
                    "request_id":requestID, "document_path":"core_documents/global_outline.md",
                    "agent_id":"execution_specialist","conversation_id":NSNull(),
                    "question":"Earlier question \(number): Where should the stakes become clear?",
                    "review":false,"review_target":NSNull(),"state":"completed","accepted":true,
                    "reasoning_observed":false,"elapsed_seconds":2,"error":NSNull(),
                    "outcome":["status":"completed","advice":["agent_id":"execution_specialist","purpose":"specialist_answer",
                              "response_text":"Connect the scene to Mara’s choice and the consequences she fears.",
                              "read_sources":[],"cited_sources":[],"previous_revision":NSNull()]]
                ])
            }
        }
        app.setActivationPolicy(.accessory)
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "story")
        config.userContentController.add(self, name: "fixture")
        web = WKWebView(frame: NSRect(x: 0,y: 0,width: width,height: height), configuration: config)
        window = NSWindow(contentRect: web.frame, styleMask: [.titled], backing: .buffered, defer: false)
        window.contentView = web
        web.autoresizingMask = [.width, .height]
        window.orderFront(nil)
        if sectionFixture {
            app.activate(ignoringOtherApps:true)
            window.makeKeyAndOrderFront(nil)
            window.makeFirstResponder(web)
        }
        web.navigationDelegate = self
        web.loadFileURL(entry, allowingReadAccessTo: entry.deletingLastPathComponent())
        DispatchQueue.main.asyncAfter(deadline: .now() + 30) { print("fixture timeout"); exit(2) }
        app.run()
    }
    func state() -> [String: Any] {
        let startsCurrent = sectionFixture || checkingDialogueOrder || ["outline-current", "outline-proposal", "outline-reassess", "outline-guide"].contains(scenario)
        let requestID = checkingDialogueOrder ? "plot-fixture-request-\(keys["outline.guide", default: 0] + keys["outline.reevaluate", default: 0])" : "plot-fixture-request"
        let finished = phase != "pending" || (startsCurrent && pending == nil)
        let evaluating = !finished && (pending == "reevaluate" || pending == "guide")
        let active = finished ? nil : pending
        return [
            "history_group_id": "plot-fixture-group",
            "pending": active as Any? ?? NSNull(),
            "request_id": active == nil ? NSNull() as Any : requestID,
            "accepted": active != nil && (!checkingDialogueOrder || dialogueAccepted),
            "settled_request": finished && pending != nil ? ["request_id":requestID, "operation":pending!, "accepted":true, "progress":["elapsed_seconds":tick,"reasoning_observed":true], "error":phase == "failed" ? "Fixture evaluation timed out" : NSNull() as Any] as [String:Any] : NSNull() as Any,
            "progress": active == nil ? NSNull() as Any : ["elapsed_seconds": tick, "reasoning_observed": tick > 0,
                "activity":tick > 0 ? "Reasoning observed" as Any : NSNull(),
                "reasoning_summary":tick > 0 ? "Fixture public reasoning summary" : ""],
            "evaluating": evaluating,
            "error": phase == "failed" ? "Fixture evaluation timed out" : NSNull() as Any,
            "outline": [
                "state_revision": stateRevision, "draft_sha256": String(repeating: "1", count: 64),
                "status": finished && phase != "failed" ? "in_progress" : "evaluation_needed",
                "evaluation_state": scenario == "outline-sections-unopened" && !preview ? "insufficient" :
                    finished && phase != "failed" ? "current" : "missing",
                "evaluated_sha256": NSNull(), "evaluation": groupedFixture ? ["overall_observation":""] as Any : NSNull(), "evaluation_needs_refresh": true,
                "required_remaining": todos().count, "improvement_remaining": groupedFixture ? 2 : 0, "deferred_remaining": groupedFixture ? 1 : 0,
                "section_states": sectionStates(), "assessment": assessment(), "complete": false, "todos": todos(),
                "structured": sectionFixture && !legacyNamesFixture, "scope_labels": [:], "actual_required_unmet": !todos().isEmpty,
                "current_todo_id": NSNull(), "current_section": NSNull(), "recommended_todo_id": NSNull(),
                "working_context": sectionFixture ? ["ideas": [], "open_questions": [], "intent":"The harbour and loyalty."] : ["ideas": [], "open_questions": []],
                "recovery": recovering ? "conflict" : "ready", "restored_work": false, "needs_initial_evaluation": pending == nil && !startsCurrent,
                "document_sources": recovering ? ["draft","original","recovered","current"] : ["draft","original"],
                "history_group_id":"plot-fixture-group", "revision": revision, "preset": scenario == "outline-sections-unopened" && !preview ? NSNull() as Any : "novel",
                "blank": scenario == "outline-sections-unopened" && !preview,
                "deferred": [], "sections": sections(), "preview_open": preview, "can_preview": true,
                "writing": false, "evaluating": evaluating,
                "guidance": finished && phase != "failed" ? ["message":"The goal and stakes are clear.", "question":"What does Mara fear losing?"] as [String:Any] : NSNull() as Any, "answers": [], "default_answer_id": NSNull(),
                "preset_suggestion": NSNull(), "switch_suggestion": NSNull(), "proposed_edit": proposal,
                "has_conversion_original": false, "notice": NSNull()
            ] as [String:Any]
        ]
    }
    func refreshAdvice(index: Int) {
        guard let requestID = requests[index]["request_id"] as? String,
              let state = requests[index]["state"] as? String,
              ["sending","waiting"].contains(state) else { return }
        acceptedAfter[requestID, default: 0] += 1
        let ticks = acceptedAfter[requestID, default: 0]
        if phase == "complete" {
            requests[index]["state"] = "completed"
            requests[index]["accepted"] = true
            requests[index]["outcome"] = [
                "status":"completed", "request_id":requestID, "pending_id":NSNull(), "warnings":[],
                "advisory_text":NSNull(), "message":NSNull(), "document":NSNull(),
                "advice": ["agent_id":requests[index]["agent_id"] ?? "execution_specialist",
                           "purpose":"specialist_answer", "response_text":"Give Mara a concrete choice that risks losing her brother.",
                           "read_sources":[], "cited_sources":[], "previous_revision":NSNull()],
                "history_warnings":[], "history_warning":""
            ] as [String:Any]
        } else if phase == "failed" {
            requests[index]["state"] = "failed"
            requests[index]["error"] = "Fixture response timed out"
            requests[index]["outcome"] = ["status":"failed","message":"Fixture response timed out"]
        } else if ticks > 2 {
            requests[index]["state"] = "waiting"
            requests[index]["accepted"] = true
            requests[index]["elapsed_seconds"] = ticks
            requests[index]["reasoning_observed"] = true
        }
    }
    func fixtureCommand(_ data: [String:Any]) {
        guard let command = data["command"] as? String, let serial = data["serial"] as? Int else { return }
        let done = { self.web.evaluateJavaScript("window.fixtureDone = \(serial)") }
        switch command {
        case "resize":
            guard let width = data["width"] as? Int, let height = data["height"] as? Int else { exit(2) }
            window.setContentSize(NSSize(width:width,height:height))
            done()
        case "key":
            guard let code = data["code"] as? UInt16, let characters = data["characters"] as? String else {
                print("invalid native key input"); exit(2)
            }
            let flags: NSEvent.ModifierFlags = data["shift"] as? Bool == true ? [.shift] : []
            for type in [NSEvent.EventType.keyDown, .keyUp] {
                guard let event = NSEvent.keyEvent(with:type, location:.zero, modifierFlags:flags,
                    timestamp:ProcessInfo.processInfo.systemUptime, windowNumber:window.windowNumber,
                    context:nil, characters:characters, charactersIgnoringModifiers:characters,
                    isARepeat:false, keyCode:code) else { exit(2) }
                app.postEvent(event,atStart:false)
            }
            done()
        case "snapshot":
            guard let suffix = data["suffix"] as? String else { exit(2) }
            capture(to:output.deletingPathExtension().appendingPathExtension(suffix+".png"),completion:done)
        default: print("unknown probe command", command); exit(2)
        }
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.name == "fixture", let data = message.body as? [String:Any] {
            if let next = data["phase"] as? String { phase = next }
            else if sectionFixture { fixtureCommand(data) }
            if data["acceptDialogue"] as? Bool == true { dialogueAccepted = true }
            if data["releaseHistory"] as? Bool == true {
                guard let reply = heldHistoryReply else { print("No held history page"); exit(2) }
                heldHistoryReply = nil
                receive(reply)
            }
            return
        }
        guard let request = message.body as? [String:Any], let id = request["id"] as? Int, let action = request["action"] as? String else { return }
        keys[action, default: 0] += 1
        var reply: [String: Any] = ["id": id, "ok": true]
        let args = request["data"] as? [String:Any] ?? [:]
        switch action {
        case "state":
            reply["state"] = ["workspace": ["name": "The Harbour Ledger", "path": "/fixture", "kind": "writing"],
                              "session": "harbour-draft", "theme": theme, "manuscripts": ["manuscript/chapter-01.md"]]
        case "editor-open":
            reply["result"] = ["status": "completed", "document": ["path": args["path"] ?? "core_documents/global_outline.md", "mode": args["mode"] ?? "core_documents/global_outline.md", "text": outline, "sha256": String(repeating: "1", count: 64)]]
        case "editor-advice-list":
            for index in requests.indices { refreshAdvice(index:index) }
            reply["result"] = ["requests": requests]
        case "editor-advice-start":
            let original = args["arguments"] as? [String:Any] ?? [:]
            let requestID = "advice-\(requests.count + 1)"
            let operation = args["action"] as? String ?? ""
            let review = operation.contains("review")
            let snapshot: [String:Any] = [
                "request_id": requestID, "document_path": args["document_path"] ?? "core_documents/global_outline.md",
                "agent_id": original["agent_id"] ?? "execution_specialist", "conversation_id": original["conversation_id"] ?? NSNull(),
                "question": original["question"] ?? "Review saved draft", "review": review, "review_target": NSNull(),
                "state":"sending", "accepted":false, "reasoning_observed": false, "elapsed_seconds":0, "outcome":NSNull(), "error":NSNull()
            ]
            requests.append(snapshot)
            acceptedAfter[requestID] = 0
            reply["result"] = snapshot
        case "editor-advice-poll":
            guard let requestID = args["request_id"] as? String, let index = requests.firstIndex(where: { ($0["request_id"] as? String) == requestID }) else { print("unknown advice id", args); exit(2) }
            refreshAdvice(index:index)
            reply["result"] = requests[index]
        case "editor-references":
            reply["result"] = ["paths": [], "specialists": [["id":"execution_specialist","label":"Execution Specialist"]]]
        case "editor-outline":
            if let action = args["operation"] as? String { keys["outline."+action, default:0] += 1 }
            switch args["operation"] as? String {
            case "start":
                if scenario == "outline-sections-recovery" { recovering = true }
                reply["result"] = state()
            case "preview": preview = true; reply["result"] = state()
            case "document":
                let arguments = args["arguments"] as? [String:Any] ?? [:]
                let source = arguments["source"] as? String ?? "draft"
                reply["result"] = ["buffer": source == "draft" || source == "recovered" ? draftBuffer ?? outline : outline,
                                   "revision": revision, "state_revision": stateRevision, "source": source,
                                   "draft_sha256": String(repeating:"1",count:64)]
            case "edit" where sectionFixture:
                let arguments = args["arguments"] as? [String:Any] ?? [:]
                guard arguments["revision"] as? Int == revision, let buffer = arguments["buffer"] as? String else {
                    print("invalid fixture edit", arguments); exit(2)
                }
                draftBuffer = buffer
                if groupedFixture {
                    groupStage = (1...3).reversed().first(where:{ buffer.contains("Fixture update \($0)") }) ?? 0
                }
                revision += 1
                stateRevision += 1
                reply["result"] = state()
            case "preview-edit" where sectionFixture:
                reply["result"] = ["buffer":(draftBuffer ?? outline) + "\nSuggested alternative.", "revision":revision,
                                   "state_revision":stateRevision, "proposal_id":"fixture-proposal"]
            case "resolve-recovery" where sectionFixture:
                recovering = false
                preview = true
                reply["result"] = state()
            case "close" where sectionFixture:
                reply["result"] = ["closed":true]
            case "reevaluate", "guide", "propose":
                if checkingDialogueOrder { phase = "pending"; tick = 0; dialogueAccepted = false }
                pending = args["operation"] as? String
                reply["result"] = state()
            case "view":
                tick += 1
                reply["result"] = state()
            case "close":
                pending = nil; phase = "pending"; preview = false
                reply["result"] = ["closed":true]
            default: print("unhandled outline request", args); exit(2)
            }
        case "editor-outline-dialogue":
            if checkingDialogueOrder && !scenario.hasSuffix("-empty") && !scenario.hasSuffix("-history-error") {
                guard args["group_id"] as? String == "plot-fixture-group" else { print("wrong history group", args); exit(2) }
                let olderPage = args["before"] as? String == "older-page"
                let numbers = olderPage ? [4, 3, 2, 1] : [9, 8, 7, 6, 5]
                let turns: [[String:Any]] = numbers.map { number in
                    ["id":"history-\(number)", "text":number == 6 ? NSNull() as Any : "History question \(number)",
                     "response":number == 2 ? NSNull() as Any : "History answer \(number)",
                     "accepted":true, "state":number == 2 ? "failed" : "completed"]
                }
                reply["result"] = ["turns":turns, "next_cursor":olderPage ? NSNull() as Any : "older-page"]
                if olderPage && scenario.hasSuffix("-late") { heldHistoryReply = reply; return }
            } else if scenario.hasSuffix("-history-error") {
                reply["ok"] = false
                reply["error"] = "Fixture history unavailable"
            } else {
                reply["result"] = ["turns":[], "next_cursor":NSNull()]
            }
        case "editor-history-list":
            reply["result"] = ["entries":[], "next_cursor":NSNull()]
        case "editor-ask", "editor-review":
            print("unexpected legacy blocking request",action); exit(2)
        default: print("unhandled request", action); exit(2)
        }
        receive(reply)
    }
    func receive(_ reply: [String:Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: reply) else { print("bridge serialization error"); exit(2) }
        web.evaluateJavaScript("window.storyReceive(" + String(decoding: data, as: UTF8.self) + ")")
    }
    func capture(to url: URL, completion: @escaping () -> Void) {
        let options = WKSnapshotConfiguration()
        options.rect = web.bounds
        web.takeSnapshot(with: options) { img, error in
            guard let img, let tiff = img.tiffRepresentation, let bitmap = NSBitmapImageRep(data:tiff), let png = bitmap.representation(using:.png, properties:[:]) else {
                print("snapshot failed", error as Any); exit(2)
            }
            do { try png.write(to:url) } catch { print(error); exit(2) }
            print("saved", url.path)
            completion()
        }
    }
    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        let script = """
        async function waitFor(fn) {
            for(let i=0;i<240;i++) { let result=fn(); if(result) return result; await new Promise(r=>setTimeout(r,25)); }
            throw new Error("Timed out waiting for pending renderer: "+String(fn)+" body: "+document.body.innerText.slice(0,1000));
        }
        const q=s=>document.querySelector(s);
        const visible=e=>!!(e && !e.hidden && e.getBoundingClientRect().width && e.getBoundingClientRect().height && getComputedStyle(e).visibility!=='hidden');
        function assert(condition,message){if(!condition)throw new Error(message)}
        async function animation(root) {
            const track=root.querySelector('.waiting-track');
            assert(visible(track),'Missing visible waiting track');
            const before=getComputedStyle(track,'::after').transform;
            await new Promise(r=>setTimeout(r,180));
            const after=getComputedStyle(track,'::after').transform;
            const reduced=matchMedia('(prefers-reduced-motion: reduce)').matches;
            assert(reduced||before!==after,'Indeterminate animation did not advance');
            return {before,after,reduced};
        }
        async function sectionProbe(scenario) {
            const dialog=q('#outline-help'), pane=q('#outline-document-panel'), draft=q('#outline-draft');
            const toggle=q('#outline-section-toggle'), review=q('#outline-section-review');
            const list=q('#outline-section-states'), detail=q('#outline-assessment-detail');
            const rows=()=>Array.from(list.querySelectorAll('[data-outline-section]'));
            const opened=()=>toggle.getAttribute('aria-expanded')==='true';
            const selected=()=>rows().find(row=>row.getAttribute('aria-pressed')==='true');
            const action=name=>q('[data-outline-action="'+name+'"]');
            const tab=name=>q('[data-outline-view="'+name+'"]');
            const active=()=>document.activeElement;
            const measures={}, checks=[], keyboardEvents=[];
            for(const type of ['keydown','keyup']) document.addEventListener(type,event=>{
                keyboardEvents.push({type,key:event.key,target:event.target.id||event.target.dataset.outlineSection||event.target.dataset.outlineGroupToggle||event.target.tagName});
            },true);
            let serial=0;
            async function command(fields) {
                const id=++serial;
                window.webkit.messageHandlers.fixture.postMessage({...fields, serial:id});
                await waitFor(()=>window.fixtureDone===id);
            }
            async function key(code,characters,shift=false) {
                const prior=keyboardEvents.length;
                await command({command:'key',code,characters,shift});
                await waitFor(()=>keyboardEvents.slice(prior).some(event=>event.type==='keyup'));
                await nextFrame();
            }
            const click=async element=>{
                const rect=element.getBoundingClientRect(), container=element.closest('#outline-section-states')?.getBoundingClientRect()||pane.getBoundingClientRect();
                const x=(Math.max(rect.left,container.left)+Math.min(rect.right,container.right))/2;
                const y=(Math.max(rect.top,container.top)+Math.min(rect.bottom,container.bottom))/2;
                assert(element.contains(document.elementFromPoint(x,y)), 'Pointer does not reach '+element.id+' '+element.textContent.slice(0,40));
                element.focus();
                element.click();
                await nextFrame();
            };
            const capture=suffix=>command({command:'snapshot',suffix});
            const nextFrame=()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
            const expand=async value=>{
                if(opened()!==value) { await click(toggle); await waitFor(()=>opened()===value); }
                await nextFrame();
            };
            function intersection(a,b) { return Math.max(0,Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)); }
            function bounds(name, enforceRatio=true) {
                const area=q('#outline-working-area'), style=getComputedStyle(area), ar=area.getBoundingClientRect();
                const rr=review.getBoundingClientRect(), dr=draft.getBoundingClientRect(), pr=pane.getBoundingClientRect();
                const gap=visible(review)?parseFloat(style.rowGap)||0:0;
                const available=ar.height-(parseFloat(style.paddingTop)||0)-(parseFloat(style.paddingBottom)||0)
                    -(parseFloat(style.borderTopWidth)||0)-(parseFloat(style.borderBottomWidth)||0)-gap;
                const shown=intersection(dr,pr);
                const reviewHeight=visible(review)?rr.height:0;
                measures[name]={width:innerWidth,height:innerHeight,available,review:reviewHeight,draft:dr.height,shown,
                    listScroll:list.scrollHeight, listClient:list.clientHeight,detailScroll:detail.scrollHeight,detailClient:detail.clientHeight,
                    paneScroll:pane.scrollHeight,paneClient:pane.clientHeight,selected:selected()?.dataset.outlineSection||null};
                if(enforceRatio) {
                    assert(reviewHeight<=available/3+1,'Review exceeds one third: '+JSON.stringify(measures[name]));
                    assert(shown>=2*available/3-1,'Visible draft below two thirds: '+JSON.stringify(measures[name]));
                    assert(pane.scrollHeight<=pane.clientHeight+1,'Draft requires outer scroll: '+JSON.stringify(measures[name]));
                }
            }
            const englishStatus=/(?:Required|Conditionally required|Optional|Unwritten|Evaluation needed|In progress|Required work held|Requirements met|Improvements possible|Complete|Record incomplete|Intentionally omitted|Held|Related [0-9])/i;
            function containsStatus(text,fragments,label) {
                assert(!englishStatus.test(text),'English system status in '+label+': '+text);
                for(const fragment of fragments) assert(text.includes(fragment),'Missing '+fragment+' in '+label+': '+text);
            }
            function measureRow(control,ordinary=false) {
                const name=control.querySelector('.outline-section-name'), state=control.querySelector('.outline-section-state');
                assert(name&&state,'Name/status cells missing '+control.dataset.outlineSection);
                const rr=control.getBoundingClientRect(), nr=name.getBoundingClientRect(), sr=state.getBoundingClientRect();
                const nameLine=parseFloat(getComputedStyle(name).lineHeight), stateLine=parseFloat(getComputedStyle(state).lineHeight);
                assert(nr.right<=sr.left+1&&nr.left>=rr.left-1&&sr.right<=rr.right+1&&
                    nr.top>=rr.top-1&&sr.top>=rr.top-1&&nr.bottom<=rr.bottom+1&&sr.bottom<=rr.bottom+1,
                    'Name and state overlap or exceed row '+control.dataset.outlineSection);
                assert(control.scrollWidth<=control.clientWidth+1&&name.scrollWidth<=name.clientWidth+1&&state.scrollWidth<=state.clientWidth+1&&list.scrollWidth<=list.clientWidth+1,
                    'Horizontal overflow clips status '+control.dataset.outlineSection);
                assert(!control.querySelector('button,a,input,select,textarea,[tabindex]:not([tabindex="-1"])'),
                    'Status metadata creates extra focusable target');
                if(ordinary) {
                    assert(rr.height>=27&&rr.height<=31,'Ordinary row no longer near 28–30px '+control.dataset.outlineSection+': '+rr.height);
                    assert(nr.height<=nameLine+1&&sr.height<=stateLine+1&&intersection(nr,sr)>=Math.min(nr.height,sr.height)-3,
                        'Ordinary name/status are not on one line '+control.dataset.outlineSection);
                }
                const shortcut=getComputedStyle(control,'::after');
                if(control.dataset.storyShortcut) {
                    assert(shortcut.display!=='none'&&shortcut.content!=='none'&&shortcut.content!=='normal','Visible shortcut hidden');
                    const width=parseFloat(shortcut.width);
                    if(Number.isFinite(width)) assert(sr.right+width<=rr.right+1,'Status overlaps shortcut');
                }
                const canvas=document.createElement('canvas').getContext('2d');
                const textWidth=element=>{
                    const style=getComputedStyle(element);
                    canvas.font=style.fontWeight+' '+style.fontSize+' '+style.fontFamily;
                    return canvas.measureText(element.textContent).width;
                };
                const nameTextWidth=textWidth(name),stateTextWidth=textWidth(state);
                return {height:rr.height,nameHeight:nr.height,stateHeight:sr.height,nameLine,stateLine,
                    nameWidth:nr.width,stateWidth:sr.width,nameTextWidth,stateTextWidth,
                    combinedFits:nameTextWidth+stateTextWidth<=nr.width+sr.width+1,shortcut:control.dataset.storyShortcut||null};
            }
            function checkHeader(counts,fragments=[]) {
                const text=q('#outline-counts').textContent;
                containsStatus(text,[counts,...fragments],'header counts');
                containsStatus(q('#outline-writing-status').textContent,['작성 중'],'header writing state');
            }
            function checkRowStatus(control,compact,full) {
                containsStatus(control.querySelector('.outline-section-state').textContent,compact,'status '+control.dataset.outlineSection);
                containsStatus(control.getAttribute('aria-label')||'',full,'accessible '+control.dataset.outlineSection);
            }
            function checkDetailStatus(full) {
                const status=detail.querySelector('.outline-section-detail-status');
                assert(status,'Missing separate selected detailed status');
                containsStatus(status.textContent,full,'selected full status');
                assert(!status.querySelector('button,a,input,select,textarea,[tabindex]:not([tabindex="-1"])'),'Detail status creates extra focusable target');
            }
            async function openHelp() {
                q('#editor-tools').click();
                const menu=await waitFor(()=>Array.from(document.querySelectorAll('#editor-dropdown button')).find(b=>b.textContent.includes('Get outline help')));
                menu.click();
                await waitFor(()=>dialog.open && !action('close').disabled);
            }
            async function showDraft() {
                if(visible(tab('draft'))) tab('draft').click();
                else action('return-draft').click();
                await waitFor(()=>visible(draft)&&!draft.readOnly);
            }
            async function returnFromReader() {
                if(visible(action('return-draft'))) action('return-draft').click();
                else await showDraft();
                await waitFor(()=>visible(draft)&&!draft.readOnly);
            }
            async function resize(width,height) {
                await command({command:'resize',width,height});
                await waitFor(()=>innerWidth===width&&innerHeight===height);
                await nextFrame();
            }
            function assertCollapsed() {
                assert(visible(toggle)&&!opened()&&!visible(list)&&!visible(detail),'Status not collapsed');
                assert(toggle.getAttribute('aria-controls')==='outline-section-content','Toggle controls relationship missing');
                assert(!q('#outline-section-content').contains(active()),'Hidden status retains keyboard focus');
            }
            const initialSize=[innerWidth,innerHeight];
            async function groupedProbe() {
                const repeated='characters/r:character:', first=repeated+'가 › 나', second=repeated+'다~1~0라', third=repeated+'Blue ~1~0';
                const fieldNames=[['name','이름'],['role','역할'],['goal','목표'],['motivation','동기'],
                    ['relationship','핵심 관계'],['identity','신분 및 정체'],['change','변화'],['additional_traits','보조 특징']];
                const longKey=second+'/f:additional_traits', workChildren=['work/g:title','work/f:title_status','work/f:title'];
                const roots=['overall','work','characters','ending','unknown/f:item'];
                const recordRows=record=>[record,...fieldNames.map(([key])=>record+'/f:'+key)];
                const characterChildren=[repeated,...recordRows(first),...recordRows(second)];
                const row=id=>rows().find(e=>e.dataset.outlineSection===id);
                const disclosures=()=>Array.from(list.querySelectorAll('[data-outline-group-toggle]'));
                const group=id=>disclosures().find(e=>e.dataset.outlineGroupToggle===id);
                const expanded=id=>group(id)?.getAttribute('aria-expanded')==='true';
                const names=()=>rows().map(e=>e.dataset.outlineSection);
                const visibleOrder=(expected,label)=>assert(JSON.stringify(names())===JSON.stringify(expected),label+': '+JSON.stringify(names()));
                const expectCollapsedCount=(id,count)=>{
                    const control=group(id);
                    assert(control&&!expanded(id)&&control.textContent.endsWith(String(count)+'개'),
                        'Missing Korean collapsed descendant count '+id+' '+count+' '+control?.textContent);
                    const accessible=control.getAttribute('aria-label')||'';
                    assert(accessible===row(id).querySelector('span').textContent+' 펼치기 (하위 항목 '+count+'개)',
                        'Disclosure does not identify its group and hidden count in Korean '+id+' '+accessible);
                };
                const expectTotal=count=>assert(toggle.textContent.includes('('+count+')'),'Outer count changed: '+toggle.textContent);
                async function clickInList(control) {
                    assert(control,'Missing list control');
                    control.scrollIntoView({block:'nearest'});
                    await nextFrame();
                    await click(control);
                }
                function expectLocal(id,label,depth) {
                    const target=row(id);
                    assert(target?.querySelector('span')?.textContent===label,
                        'Ancestor label leaked or local title lost: '+id+' '+target?.textContent);
                    assert(Number(target.dataset.outlineDepth)===depth,'Wrong parent hierarchy/depth '+id+' '+target.dataset.outlineDepth);
                }
                async function toggleGroup(id,open) {
                    if(expanded(id)!==open) {
                        await clickInList(group(id));
                        await waitFor(()=>expanded(id)===open);
                    }
                    await nextFrame();
                }
                const captureDraft=()=>({value:draft.value,start:draft.selectionStart,end:draft.selectionEnd});
                const sameDraft=before=>draft.value===before.value&&draft.selectionStart===before.start&&draft.selectionEnd===before.end;
                await waitFor(()=>visible(draft)&&!draft.readOnly&&draft.value.length>0);
                assertCollapsed();
                const initial=draft.value;
                const total=roots.length+workChildren.length+characterChildren.length;
                expectTotal(total);
                await expand(true);
                visibleOrder(roots,'All top-level groups initially collapsed');
                expectCollapsedCount('work',3);
                expectCollapsedCount('characters',3+2*fieldNames.length);
                assert(disclosures().length===2&&['overall','ending','unknown/f:item'].every(id=>!group(id)),
                    'Standalone rows gained a fake disclosure');
                await capture('groups-collapsed');
                bounds('groups-collapsed');
                checkHeader('필수 1건 · 개선 2건 · 보류 1건',['필수 내용 미충족']);
                list.scrollTop=0;
                await nextFrame();
                measures.ordinaryRows=rows().map(control=>measureRow(control,true));
                const fullVisible=rows().filter(control=>intersection(control.getBoundingClientRect(),list.getBoundingClientRect())>=control.getBoundingClientRect().height-1);
                const desired=innerWidth===1360?5:3;
                assert(fullVisible.length>=desired,'Normal collapsed list shows only '+fullVisible.length+' full rows instead of '+desired);
                await waitFor(()=>fullVisible.some(control=>control.dataset.storyShortcut));
                assert(fullVisible.some(control=>getComputedStyle(control,'::after').content!=='none'),'No visible shortcut on ordinary rows');
                measures.ordinaryRows=rows().map(control=>measureRow(control,true));
                measures.ordinaryFullRows=fullVisible.length;
                // A root selection and its disclosure are separate actions.
                toggle.focus();
                await key(48,String.fromCharCode(9));
                await waitFor(()=>active()===row('overall'));
                await key(125,String.fromCharCode(0xF701));
                await waitFor(()=>active()===row('work'));
                await key(36,String.fromCharCode(13));
                await waitFor(()=>selected()===row('work')&&active()===draft);
                assert(!expanded('work'),'Native selecting root expanded it');
                await clickInList(row('work'));
                assert(!expanded('work')&&selected()===row('work'),'Pointer selecting root expanded it');
                await nextFrame();
                measures.splitRootRow=measureRow(row('work'));
                await capture('split-root');
                draft.focus();
                draft.setSelectionRange(2,7);
                const preserved=captureDraft();
                await toggleGroup('work',true);
                assert(sameDraft(preserved)&&selected()===row('work'),'Work disclosure changed draft or selected root');
                visibleOrder(['overall','work',...workChildren,'characters','ending','unknown/f:item'],'Work group alone');
                expectLocal('work','작품 기본 정보',0);
                expectLocal('work/g:title','작품명',1);
                expectLocal('work/f:title_status','상태',2);
                expectLocal('work/f:title','작품명',2);
                const labelLeft=id=>row(id).querySelector('span').getBoundingClientRect().left;
                const indent=[labelLeft('work/g:title')-labelLeft('work'),labelLeft('work/f:title_status')-labelLeft('work/g:title')];
                assert(indent.every(px=>Math.abs(px-12)<=1),'Actual depth indentation differs from 12px: '+JSON.stringify(indent));
                measures.indent=indent;
                // Traverse visible root selection/disclosure and expand the second
                // group using a native key event, independent of the first group.
                row('characters').focus();
                await key(125,String.fromCharCode(0xF701));
                await waitFor(()=>active()===group('characters'));
                await key(49,' ');
                await waitFor(()=>expanded('characters'));
                assert(expanded('work'),'Expanding characters collapsed work');
                assert(!/[0-9]/.test(group('work').textContent)&&!/[0-9]/.test(group('characters').textContent),'Expanded group displays stale hidden count');
                assert(group('work').getAttribute('aria-label')==='작품 기본 정보 접기'&&
                    group('characters').getAttribute('aria-label')==='주요 인물 접기','Expanded disclosure accessibility label is not Korean');
                visibleOrder(['overall','work',...workChildren,'characters',...characterChildren,'ending','unknown/f:item'],'Both groups expanded');
                expectTotal(total);
                assert(new Set(names()).size===names().length,'Duplicate visible status row');
                expectLocal(repeated,'인물',1);
                expectLocal(first,'가 › 나',2);
                expectLocal(second,'다/~라',2);
                expectLocal(first+'/f:goal','목표',3);
                expectLocal(second+'/f:goal','목표',3);
                const accessibleName=id=>row(id).getAttribute('aria-label')||row(id).getAttribute('title')||'';
                assert(accessibleName(first+'/f:goal').includes('가 › 나')&&accessibleName(second+'/f:goal').includes('다/~라'),
                    'Duplicate field accessible names lost record identity');
                assert(!group(repeated)&&!group(first)&&!group(second),'Nested controls added for all descendants');
                // All meaningful status variants carry the app-provided Korean
                // compact and full terms. Authored rule text is deliberately not
                // subject to this check.
                const variants=[
                    ['name',['필수','완료'],['필수','완료']],
                    ['role',['조건부','필수 보류'],['조건부 필수','필수 작업 보류 중']],
                    ['goal',['필수','평가 필요'],['필수','평가 필요']],
                    ['motivation',['선택','작성 중'],['선택','작성 중']],
                    ['relationship',['선택','개선 가능'],['선택','필수 충족 · 개선 가능']],
                    ['identity',['선택','미작성'],['선택','미작성']],
                    ['change',['선택','개선 가능','보류'],['선택','필수 충족 · 개선 가능','작성 보류']],
                    ['additional_traits',['선택','완료','의도적 생략'],['선택','완료','의도적 작성 생략']]
                ];
                for(const [field,compact,full] of variants) {
                    const control=row(first+'/f:'+field);
                    checkRowStatus(control,compact,full);
                    await clickInList(control);
                    checkDetailStatus(full);
                    if(field==='additional_traits') assert(detail.querySelector('[data-outline-optional-action=reopen]').textContent==='선택 항목 작성 다시 시작',
                        'Optional restart action is not Korean');
                }
                const combinedCompact=['조건부','작성 중','보류','필수 미충족','기록 미완','필수 1','개선 2','보류 1','관련 1'];
                const combinedFull=['조건부 필수','작성 중','작성 보류','필수 내용 미충족','선택 기록 세부 내용 미완료','필수 1건','개선 2건','보류 1건','관련 1건'];
                checkRowStatus(row(longKey),combinedCompact,combinedFull);
                // Select a regular repeat field in the two-column list/detail
                // state: compact ordinary rows remain one line even when split.
                await clickInList(row(second+'/f:name'));
                const splitRows=fieldNames.slice(0,-1).map(([field])=>measureRow(row(second+'/f:'+field),true));
                measures.splitOrdinaryRows=splitRows;
                checks.push('Korean independent need/status/flags/counts and ordinary 28–30px single-line row sizing');
                // Select a missing field: no source range means focus stays in the
                // list, and no draft caret movement or automatic expansion occurs.
                draft.focus();
                draft.setSelectionRange(2,7);
                const missingRange=captureDraft();
                await clickInList(row(first+'/f:identity'));
                assert(selected()===row(first+'/f:identity')&&sameDraft(missingRange)&&visible(detail),
                    'Missing field did not retain draft range and accessible detail');
                await clickInList(row(longKey));
                await waitFor(()=>active()===draft&&selected()===row(longKey));
                assert(draft.selectionStart===initial.indexOf('- 보조 특징: B fixture'),'Last repeated field moved to wrong draft position');
                assert(detail.textContent.includes('다/~라')&&detail.textContent.includes('Clarify the final choice')&&
                    detail.querySelector('[data-outline-optional-action=omit_optional]'),'Long detail identity or related actions unavailable');
                assert(list.scrollHeight>list.clientHeight&&detail.scrollHeight>detail.clientHeight,'Both long panes need local scrolling');
                checkDetailStatus(combinedFull);
                assert(detail.querySelector('[data-outline-optional-action=omit_optional]').textContent==='선택 항목 작성 생략',
                    'Optional omit action is not Korean');
                assert(!englishStatus.test(detail.querySelector('.outline-section-detail-status').textContent),'English status leaked into selected detail');
                const combined=measureRow(row(longKey));
                assert(combined.stateHeight>combined.stateLine+1&&combined.height>31,'Exceptional status did not wrap naturally');
                measures.combinedStatusRow=combined;
                bounds('groups-expanded');
                await capture('groups-expanded');
                // Exercise normal group collapse while a descendant owns focus.
                // Dispatching click without moving focus verifies the explicit
                // focus-recovery path (including Safari's pointer-focus behavior).
                row(longKey).focus();
                const longSelection=captureDraft();
                group('characters').click();
                await waitFor(()=>!expanded('characters'));
                assert(active()===group('characters')&&expanded('work'),'Hidden descendant focus was not returned to disclosure');
                assert(sameDraft(longSelection)&&!row(longKey)&&visible(detail)&&detail.textContent.includes('다/~라'),
                    'Closing a group discarded selected descendant detail or draft');
                expectCollapsedCount('characters',19);
                // All HTML keyboard events in this probe below are native AppKit
                // events; hidden descendants must be omitted by roving navigation.
                await key(125,String.fromCharCode(0xF701));
                await waitFor(()=>active()===row('ending'));
                await key(119,String.fromCharCode(0xF72B));
                await waitFor(()=>active()===row('unknown/f:item'));
                await key(115,String.fromCharCode(0xF729));
                await waitFor(()=>active()===row('overall'));
                await key(48,String.fromCharCode(9));
                await waitFor(()=>active()===detail||detail.contains(active()));
                detail.scrollTop=detail.scrollHeight;
                await nextFrame();
                assert(detail.scrollTop>0,'Hidden selection assessment no longer scrollable');
                const related=Array.from(detail.querySelectorAll('button')).find(e=>e.textContent.includes('Clarify the final choice'));
                assert(related&&intersection(related.getBoundingClientRect(),detail.getBoundingClientRect())>0,
                    'Hidden selection related TODO unreachable');
                // Move the real editor caret to a different descendant in the
                // closed group and verify it cannot automatically open the group.
                draft.focus();
                const other=initial.indexOf('- 목표: A fixture')+1;
                draft.setSelectionRange(other,other);
                await key(124,String.fromCharCode(0xF703));
                assert(!expanded('characters')&&detail.textContent.includes('가 › 나'),
                    'Caret-driven hidden selection expanded group/lost detail');
                await toggleGroup('characters',true);
                assert(selected()===row(first+'/f:goal'),'Reopening failed to reveal latest hidden selection');
                group('work').focus();
                await key(36,String.fromCharCode(13));
                await waitFor(()=>!expanded('work'));
                assert(expanded('characters'),'Independent native work collapse closed characters');
                await toggleGroup('work',true);
                // Both groups persist through outer toggle, pane/reader and repeat
                // viewport changes; shrinking a focused row brings it into view.
                await expand(false);
                assert(!visible(detail),'Outer collapse left selected detail visible');
                await expand(true);
                assert(expanded('work')&&expanded('characters'),'Outer toggle reset group states');
                if(visible(tab('context'))) tab('context').click(); else action('working-context').click();
                await waitFor(()=>visible(q('#outline-context')));
                assert(!visible(review),'Review leaked into context pane');
                if(visible(tab('draft'))) tab('draft').click(); else await key(99,String.fromCharCode(0xF706));
                await waitFor(()=>visible(draft)&&!draft.readOnly);
                assert(expanded('work')&&expanded('characters'),'Pane roundtrip reset group states');
                if(visible(action('original'))) action('original').click();
                else { action('more').click(); action('more-original').click(); }
                await waitFor(()=>visible(q('#outline-original')));
                assert(!visible(review)&&q('#outline-original').readOnly,'Review leaked into original reader');
                await returnFromReader();
                assert(expanded('work')&&expanded('characters'),'Original roundtrip reset groups');
                await resize(1360,860);
                row(longKey).focus();
                await nextFrame();
                await resize(650,740);
                const focusedBounds=row(longKey).getBoundingClientRect(), listBounds=list.getBoundingClientRect();
                assert(active()===row(longKey)&&intersection(focusedBounds,listBounds)>=Math.min(focusedBounds.height,list.clientHeight)-1,
                    'Focused descendant lost visible focus after compact resize');
                bounds('groups-resized');
                await resize(420,300);
                pane.scrollTop=pane.scrollHeight;
                await nextFrame();
                assert(intersection(draft.getBoundingClientRect(),pane.getBoundingClientRect())>0,'Tiny grouped editor unreachable');
                pane.scrollTop=0;
                await nextFrame();
                assert(intersection(toggle.getBoundingClientRect(),pane.getBoundingClientRect())>0,'Tiny grouped review unreachable');
                await resize(...initialSize);
                pane.scrollTop=0;
                bounds('groups-restored-size');
                checks.push('collapsed counts, explicit non-prefix hierarchy, repeated local labels, independent native navigation, hidden selection detail, pane/viewport lifecycle');
                // The held bridge projects changing topology on intentional edits.
                // Drop all work descendants and the first record, then remove work,
                // introduce another group, and restore work. Invalidation must not
                // leave hidden selection/focus behind or retain stale open state.
                await clickInList(row('work/f:title_status'));
                const workCaret=draft.selectionStart;
                function updateDraft(stage,caret) {
                    draft.focus();
                    draft.value+='Fixture update '+stage+String.fromCharCode(10);
                    draft.setSelectionRange(caret,caret);
                    draft.dispatchEvent(new InputEvent('input',{bubbles:true,inputType:'insertText',data:'Fixture update '+stage}));
                    assert(q('#outline-writing-status').textContent==='평가 필요'&&q('#outline-counts').textContent.includes('이전 검토'),
                        'Dirty draft header did not identify previous review in Korean');
                }
                updateDraft(1,workCaret);
                row('work/f:title_status').focus();
                await waitFor(()=>!group('work')&&!row(first)&&!row('work/f:title_status'));
                assert(expanded('characters')&&!visible(detail)&&!selected(),'Refresh retained disappeared selection/detail');
                assert(list.contains(active())&&active().getClientRects().length>0,'Disappeared focused descendant stranded keyboard focus');
                expectTotal(total-3-recordRows(first).length);
                await toggleGroup('characters',false);
                expectCollapsedCount('characters',10);
                await toggleGroup('characters',true);
                // Retain the last field, switch selection to draft, and confirm
                // refresh leaves the editor focus/offset and current group intact.
                await clickInList(row(longKey));
                const stableCaret=draft.selectionStart;
                updateDraft(2,stableCaret);
                await waitFor(()=>!row('work')&&!!group('intent')&&!!row(first)&&!!row(third));
                assert(active()===draft&&draft.selectionStart===stableCaret&&expanded('characters')&&!expanded('intent'),
                    'Refresh stole editor focus or opened new group');
                expectCollapsedCount('intent',1);
                expectLocal(third,'Blue /~',2);
                row('intent').scrollIntoView({block:'nearest'});
                await nextFrame();
                const splitLongRoot=measureRow(row('intent'));
                measures.splitLongRootRow=splitLongRoot;
                assert(!splitLongRoot.combinedFits||splitLongRoot.height<=31&&splitLongRoot.nameHeight<=splitLongRoot.nameLine+1&&splitLongRoot.stateHeight<=splitLongRoot.stateLine+1,
                    'Avoidable normal root wrap while combined title/status fit: '+JSON.stringify(splitLongRoot));
                await capture('split-long-root');
                expectTotal(total-4+2+recordRows(third).length);
                updateDraft(3,stableCaret);
                await waitFor(()=>!!group('work'));
                assert(!expanded('work')&&expanded('characters')&&!expanded('intent')&&active()===draft,
                    'Reappearing group unexpectedly expanded or editor focus lost');
                expectCollapsedCount('work',3);
                expectTotal(total+2+recordRows(third).length);
                checks.push('refreshed group count, removed child/selection/focus, newly appeared and reappeared groups, editor focus preserved');
                const stored=draft.value;
                // #1390: the active outline operation owns live summary text and
                // may not make the status groups keyboard-focusable or editable.
                if(visible(action('reevaluate'))) action('reevaluate').click();
                else { action('more').click(); action('more-reevaluate').click(); }
                const overlay=await waitFor(()=>visible(q('#outline-evaluation-overlay'))&&q('#outline-evaluation-overlay'));
                await waitFor(()=>visible(q('#outline-evaluation-summary'))&&q('#outline-evaluation-summary').textContent.includes('Fixture public reasoning summary'));
                assert(draft.readOnly&&draft.closest('[inert]')&&group('characters').closest('[inert]'),'Grouped controls not protected during progress');
                group('characters').click();
                assert(expanded('characters'),'Protected group changed state');
                await capture('groups-locked');
                window.webkit.messageHandlers.fixture.postMessage({phase:'complete'});
                await waitFor(()=>!visible(overlay)&&!draft.readOnly&&!q('#outline-evaluation-summary').textContent);
                assert(expanded('characters')&&draft.value===stored,'Evaluation settlement changed grouped state/draft');
                checks.push('public reasoning summary and grouped protection/settlement');
                action('close').click();
                await waitFor(()=>!q('#outline-help').open);
                await openHelp();
                await waitFor(()=>visible(draft)&&!draft.readOnly&&draft.value===stored);
                assertCollapsed();
                await expand(true);
                assert(disclosures().every(e=>e.getAttribute('aria-expanded')==='false'),'Re-entry retained expanded groups');
                expectCollapsedCount('work',3);
                expectCollapsedCount('characters',19+recordRows(third).length);
                expectCollapsedCount('intent',1);
                expectTotal(total+2+recordRows(third).length);
                checks.push('new entry resets group and outer expansion without losing kept draft');
                bounds('groups-reopened');
                return {scenario,measures,checks,keyboardEvents};
            }
            if(scenario==='outline-sections-grouped') return await groupedProbe();
            if(scenario==='outline-sections-recovery') {
                await waitFor(()=>visible(q('#outline-recovery')) && q('#outline-original').value.length>0);
                assert(!visible(review)&&!visible(draft)&&q('#outline-original').readOnly,'Review leaked into recovery');
                assert(q('#outline-writing-status').textContent==='복구 필요','Recovery status is not Korean');
                q('[data-outline-recovery-source=current]').click();
                await waitFor(()=>q('#outline-original').value.length>0);
                q('[data-outline-recovery-choice=resume]').click();
                await waitFor(()=>visible(draft)&&!draft.readOnly);
                assertCollapsed();
                checks.push('recovery source and resume restore draft with collapsed review');
                bounds('recovery-resumed');
                return {scenario,measures,checks};
            }
            if(scenario==='outline-sections-unopened') {
                await waitFor(()=>visible(q('#outline-draft-prompt'))&&!visible(draft)&&visible(action('preview')));
                assert(q('#outline-writing-status').textContent==='평가 미완료 · 평가 필요','Incomplete evaluation header is not Korean');
                assertCollapsed();
                action('preview').click();
                await waitFor(()=>visible(draft)&&!draft.readOnly);
                assertCollapsed();
                checks.push('unopened draft prompt remains reachable');
                bounds('opened');
                return {scenario,measures,checks};
            }
            await waitFor(()=>visible(draft)&&!draft.readOnly&&draft.value.length>0);
            assert(visible(q('#outline-writing-status'))&&visible(q('#outline-counts')),'Missing writing summary or counts');
            if(scenario==='outline-sections-empty') {
                assert(!visible(review)&&!visible(toggle)&&rows().length===0&&list.querySelectorAll('[data-outline-group-toggle]').length===0,'Empty review uses working space');
                bounds('empty');
                return {scenario,measures,checks:['empty section review removed']};
            }
            assertCollapsed();
            bounds('collapsed');
            await capture('collapsed');
            const buffer=draft.value;
            draft.focus();
            draft.setSelectionRange(2,8);
            await expand(true);
            assert(draft.value===buffer&&draft.selectionStart===2&&draft.selectionEnd===8,'Pointer toggle changed draft/selection');
            await waitFor(()=>active()===toggle);
            await key(49,' ');
            await waitFor(()=>!opened());
            assertCollapsed();
            assert(draft.value===buffer&&draft.selectionStart===2&&draft.selectionEnd===8,'Keyboard collapse changed draft/selection');
            await key(48,String.fromCharCode(9));
            await waitFor(()=>active()===draft);
            checks.push('collapsed content skipped by native Tab');
            toggle.focus();
            await key(36,String.fromCharCode(13));
            await waitFor(opened);
            bounds('expanded');
            assert(list.querySelectorAll('[data-outline-group-toggle]').length===0,'Flat status gained a fake group toggle');
            if(scenario==='outline-sections-short') {
                assert(rows().length===2&&list.scrollHeight<=list.clientHeight+1,'Short status list forced to scroll');
                checkHeader('필수 0건 · 개선 0건 · 보류 0건');
                assert(rows()[0].querySelector('span').textContent==='주제 및 기획 의도'&&
                    rows()[1].querySelector('span').textContent==='주요 인물','Legacy item names are not canonical Korean');
                assert(rows()[0].getAttribute('aria-label').includes('주제 및 기획 의도')&&
                    rows()[1].getAttribute('aria-label').includes('주요 인물'),'Legacy accessibility item names are not Korean');
                for(const [index,control] of rows().entries()) {
                    const need=index===0?'필수':'선택';
                    measureRow(control,true);
                    checkRowStatus(control,[need,'개선 가능'],[need,'필수 충족 · 개선 가능']);
                }
                const legacy=rows()[0];
                legacy.click();
                assert(visible(detail),'Legacy selection has no detailed status');
                checkDetailStatus(['필수','필수 충족 · 개선 가능']);
                await nextFrame();
                assert(measures.expanded.review<measures.expanded.available/3-1,'Short list fails to return unused space');
                await capture('expanded');
                return {scenario,measures,checks:[...checks,'short list natural sizing']};
            }
            assert(rows().length===40&&list.scrollHeight>list.clientHeight,'Expected a genuinely overflowing 40-row list');
            const first=rows()[0];
            list.scrollTop=0;
            await nextFrame();
            await click(first);
            await waitFor(()=>selected()?.dataset.outlineSection===first.dataset.outlineSection);
            assert(active()===draft && draft.selectionStart===buffer.indexOf('## Character record 1'),'Valid first row did not move caret');
            assert(visible(detail)&&detail.textContent.includes('Describe the motivation.'),'TODO-free field detail unavailable');
            toggle.focus();
            await key(48,String.fromCharCode(9));
            await waitFor(()=>active()===rows()[0]);
            await key(125,String.fromCharCode(0xF701));
            await waitFor(()=>active()===rows()[1]);
            await key(119,String.fromCharCode(0xF72B));
            await waitFor(()=>active()===rows().at(-1));
            const last=rows().at(-1);
            assert(intersection(last.getBoundingClientRect(),list.getBoundingClientRect())>0&&list.scrollTop>0,'End did not reach the last row in the list');
            await key(36,String.fromCharCode(13));
            await waitFor(()=>selected()?.dataset.outlineSection===last.dataset.outlineSection&&active()===draft);
            assert(draft.selectionStart===buffer.indexOf('## Character record 40'),'Valid last row did not move caret');
            assert(detail.textContent.includes('Clarify the final choice')&&detail.querySelector('[data-outline-optional-action=omit_optional]'),'Missing related TODO or optional action');
            assert(detail.scrollHeight>detail.clientHeight,'Long detail did not require local scrolling');
            const longCells=measureRow(selected());
            assert(longCells.nameHeight>longCells.nameLine+1&&longCells.stateHeight>longCells.stateLine+1,
                'Long title and combined count status did not wrap in their own cells');
            measures.longCells=longCells;
            bounds('long-detail');
            await capture('expanded');
            toggle.focus();
            await key(48,String.fromCharCode(9));
            await waitFor(()=>active()===rows().at(-1));
            await key(48,String.fromCharCode(9));
            await waitFor(()=>detail.contains(active())||active()===detail);
            assert(detail.scrollTop<=1,'Keyboard cannot start reading selected detail');
            const listTop=list.scrollTop;
            detail.scrollTop=detail.scrollHeight;
            await nextFrame();
            assert(detail.scrollTop>0&&Math.abs(list.scrollTop-listTop)<=1,'Detail scrolling moved the list');
            const related=Array.from(detail.querySelectorAll('button')).find(b=>b.textContent.includes('Clarify the final choice'));
            assert(intersection(related.getBoundingClientRect(),detail.getBoundingClientRect())>0,'Last detail TODO inaccessible by scroll');
            assert(!detail.querySelector('[data-outline-optional-action]').disabled,'Allowed action disabled');
            detail.focus();
            await key(48,String.fromCharCode(9));
            await waitFor(()=>active()===detail.querySelector('[data-outline-optional-action]'));
            await key(48,String.fromCharCode(9));
            await waitFor(()=>active()===related);
            assert(intersection(related.getBoundingClientRect(),detail.getBoundingClientRect())>0,'Keyboard-focused related TODO clipped');
            checks.push('hit-tested first row, native Tab/ArrowDown/End/Enter last field, independently scrollable detail and keyboard task access');
            // Keep the selection while viewing another pane and inspecting read-only versions.
            const lastKey=last.dataset.outlineSection;
            if(visible(tab('context'))) tab('context').click(); else action('working-context').click();
            await waitFor(()=>visible(q('#outline-context')));
            assert(!visible(review)&&!visible(draft),'Review leaked into working context');
            if(visible(tab('draft'))) tab('draft').click(); else await key(99,String.fromCharCode(0xF706));
            await waitFor(()=>visible(draft)&&!draft.readOnly);
            assert(opened()&&selected()?.dataset.outlineSection===lastKey,'Context excursion changed state');
            if(visible(action('original'))) action('original').click();
            else { action('more').click(); action('more-original').click(); }
            await waitFor(()=>visible(q('#outline-original'))&&q('#outline-original').value.length>0);
            assert(!visible(review)&&q('#outline-original').readOnly,'Review leaked into original');
            await returnFromReader();
            assert(opened()&&selected()?.dataset.outlineSection===lastKey&&draft.value===buffer,'Original excursion changed draft state');
            if(visible(tab('guide'))) tab('guide').click();
            await waitFor(()=>visible(action('preview-edit'))&&!action('preview-edit').disabled);
            action('preview-edit').click();
            await waitFor(()=>visible(q('#outline-original'))&&q('#outline-original').value.includes('Suggested alternative.'));
            assert(!visible(review)&&q('#outline-original').readOnly,'Review leaked into proposed comparison');
            q('[data-outline-compare=before]').click();
            assert(q('#outline-original').value===buffer,'Comparison before text changed');
            await returnFromReader();
            assert(opened()&&selected()?.dataset.outlineSection===lastKey&&draft.value===buffer,'Comparison excursion changed state');
            checks.push('context/original/comparison preserves draft and current review');
            // A selected row that owns keyboard focus must remain visible when its
            // label wraps and the list viewport shrinks. Merely retaining DOM focus
            // or the old scroll offset is insufficient.
            await resize(1360,860);
            toggle.focus();
            await key(48,String.fromCharCode(9));
            await waitFor(()=>active()===rows().at(-1));
            list.scrollTop=list.scrollHeight;
            await nextFrame();
            const focusedRowMeasure=()=>{
                const row=active(), rowBounds=row.getBoundingClientRect(), listBounds=list.getBoundingClientRect();
                return {key:row.dataset.outlineSection,scrollTop:list.scrollTop,scrollHeight:list.scrollHeight,
                    listHeight:list.clientHeight,rowHeight:rowBounds.height,visibleHeight:intersection(rowBounds,listBounds)};
            };
            measures['focused-wide']=focusedRowMeasure();
            assert(measures['focused-wide'].visibleHeight>0,'Focused row not visible in wide list');
            await resize(650,740);
            assert(opened()&&active()===selected()&&selected()?.dataset.outlineSection===lastKey,'Compact resize lost selected row focus');
            measures['focused-compact']=focusedRowMeasure();
            const compactFocus=measures['focused-compact'];
            assert(compactFocus.visibleHeight>=Math.min(compactFocus.rowHeight,compactFocus.listHeight)-1,
                'Focused row clipped after wide-to-compact resize: '+JSON.stringify(compactFocus));
            await capture('resize-focus');
            checks.push('selected row retains visible native keyboard focus after wide-to-compact resize');
            await resize(...initialSize);
            // Check viewport resize on the existing instance; the selection and focused draft survive.
            draft.focus();
            draft.setSelectionRange(draft.selectionStart,draft.selectionStart+4);
            const range=[draft.selectionStart,draft.selectionEnd];
            const alternate=initialSize[0]===1360?[650,740]:[1360,860];
            await resize(...alternate);
            assert(opened()&&selected()?.dataset.outlineSection===lastKey&&active()===draft&&draft.selectionStart===range[0]&&draft.selectionEnd===range[1],
                'Resize lost expanded state, selection or keyboard focus');
            bounds('resized');
            await resize(420,300);
            assert(visible(toggle)&&visible(draft)&&opened(),'Small viewport loses available controls');
            pane.scrollTop=pane.scrollHeight;
            await nextFrame();
            assert(intersection(draft.getBoundingClientRect(),pane.getBoundingClientRect())>0,'Tiny viewport cannot scroll to editor');
            pane.scrollTop=0;
            await nextFrame();
            assert(intersection(toggle.getBoundingClientRect(),pane.getBoundingClientRect())>0,'Tiny viewport cannot return to status toggle');
            measures.tiny={width:innerWidth,height:innerHeight,paneScroll:pane.scrollHeight,paneClient:pane.clientHeight};
            await capture('tiny');
            await resize(...initialSize);
            await nextFrame();
            pane.scrollTop=0;
            bounds('restored-size');
            // A local edit changes the bridge state asynchronously. Before synchronization,
            // choosing a row may change the selected target but may not move the draft caret.
            draft.focus();
            assert(draft.value===buffer,'Native navigation introduced unintended draft input: '+JSON.stringify(keyboardEvents));
            const end=draft.value.length;
            draft.value=buffer+'Added local text.';
            draft.setSelectionRange(end,end+5);
            draft.dispatchEvent(new InputEvent('input',{bubbles:true,inputType:'insertText',data:'Added local text.'}));
            rows()[0].click();
            assert(draft.selectionStart===end&&draft.selectionEnd===end+5,'Dirty draft selection moved to unrelated field');
            assert(draft.value===buffer+'Added local text.','Dirty draft overwritten');
            draft.focus();
            await waitFor(()=>q('#outline-draft-status').textContent.includes('kept automatically')&&!draft.readOnly);
            assert(opened()&&active()===draft&&draft.value===buffer+'Added local text.'&&draft.selectionStart===end,'State refresh lost edit, focus, or expansion');
            await expand(false);
            await expand(true);
            assert(draft.value===buffer+'Added local text.'&&draft.selectionStart===end&&draft.selectionEnd===end+5,'Toggle mutated synchronized draft');
            checks.push('dirty target guard and refreshed draft selection preserved');
            // Reassessment protects the existing expanded draft panel. Its explicit
            // evaluation action is the only provider request in this navigation scenario.
            if(visible(action('reevaluate'))) action('reevaluate').click();
            else { action('more').click(); action('more-reevaluate').click(); }
            const overlay=await waitFor(()=>visible(q('#outline-evaluation-overlay'))&&q('#outline-evaluation-overlay'));
            assert(draft.readOnly&&draft.closest('[inert]')&&toggle.closest('[inert]'),'Expanded review not protected during evaluation');
            toggle.focus();
            assert(active()!==toggle,'Protected section toggle remains focusable');
            toggle.click();
            assert(opened(),'Protected toggle changed state');
            assert(overlay.contains(document.elementFromPoint(pane.getBoundingClientRect().left+8,pane.getBoundingClientRect().top+8)),
                'Pointer reached evaluation-protected draft');
            await capture('locked');
            window.webkit.messageHandlers.fixture.postMessage({phase:'complete'});
            await waitFor(()=>!visible(overlay)&&!draft.readOnly);
            assert(opened()&&draft.value===buffer+'Added local text.'&&!toggle.closest('[inert]'),'Expanded review not restored after evaluation');
            checks.push('expanded review and draft protected by evaluation overlay, restored after settlement');
            // Re-entry is a new outline session; kept draft remains, visibility resets.
            action('close').click();
            await waitFor(()=>!dialog.open);
            await openHelp();
            await waitFor(()=>visible(draft)&&!draft.readOnly&&draft.value.length>0);
            assertCollapsed();
            assert(draft.value===buffer+'Added local text.','Re-entry did not restore kept draft');
            checks.push('closed/reopened: default collapsed and persisted edit');
            bounds('reopened');
            return {scenario,measures,checks,keyboardEvents};
        }
        await waitFor(()=>visible(q('#editor-tools'))&&q('#core-choices [aria-current="page"]'));
        await document.fonts.ready;
        if (scenario.startsWith("outline")) {
            q('#editor-tools').click();
            const menu = await waitFor(()=>[...document.querySelectorAll('#editor-dropdown button')].find(b=>b.textContent.includes('Get outline help')));
            menu.click();
            if (scenario.startsWith("outline-sections")) {
                await waitFor(()=>q('#outline-help').open&&!q('[data-outline-action=close]').disabled);
            }
            const draft = q('#outline-draft'), pane=q('#outline-document-panel'), reply=q('#outline-reply');
            if (!visible(pane)) {
                const tab=q('[data-outline-view=draft]'); tab?.click();
                await waitFor(()=>visible(pane));
            }
            if (scenario.startsWith("outline-sections")) {
                return await sectionProbe(scenario);
            }
            if (scenario.startsWith("outline-dialogue-order")) {
                await waitFor(()=>!draft.hidden && draft.value.length>0 && !reply.disabled);
                if (!visible(q('#outline-guide-scroll'))) {
                    q('[data-outline-view=guide]').click();
                    await waitFor(()=>visible(q('#outline-guide-scroll')));
                }
                const scroll=q('#outline-guide-scroll'), transcript=q('#outline-transcript');
                const messages=()=>Array.from(transcript.children, e=>{
                    const author=e.querySelector('strong'), copy=e.querySelector('.advice-copy');
                    return author ? author.textContent+': '+copy.textContent : 'Error: '+e.textContent;
                });
                const hasHistory=!scenario.endsWith("-empty") && !scenario.endsWith("-history-error");
                const late=scenario.endsWith("-late");
                const history=[];
                for(let n=hasHistory?9:0;n>=1;n--) {
                    if(n!==6) history.push('You: History question '+n);
                    if(n!==2) history.push('Plot: History answer '+n);
                }
                const shortText=text=>text.length>100 ? text.slice(0,100)+'…' : text;
                const assertMessages=(expected,label)=>assert(JSON.stringify(messages())===JSON.stringify(expected),label+': '+JSON.stringify(messages().map(shortText)));
                const startVisible=card=>{
                    const viewport=scroll.getBoundingClientRect(), rect=card.getBoundingClientRect();
                    const copy=(card.querySelector('.advice-copy')||card).getBoundingClientRect();
                    return visible(scroll) && rect.top>=viewport.top-1 && copy.top<viewport.bottom-1;
                };
                const assertStart=(card,label)=>assert(startVisible(card),label+': card top '+card.getBoundingClientRect().top+', viewport '+scroll.getBoundingClientRect().top+'…'+scroll.getBoundingClientRect().bottom+', offset '+scroll.scrollTop);
                const exactTop=(expected,label)=>assert(Math.abs(scroll.scrollTop-expected)<=1,label+': '+scroll.scrollTop+' instead of '+expected);
                await waitFor(()=>messages().length===(late?0:history.length));
                assertMessages(late?[]:history,'Restored paginated dialogue order');
                assert(scroll.scrollTop===0,'Initial history does not start at top');
                if (hasHistory && !late) assert(scroll.scrollHeight>scroll.clientHeight,'History cannot scroll');
                const longQuestion='New question: '+('Where should the central choice become clear? ').repeat(220);
                const failingQuestion='Failing question: '+('What risks should Mara consider? ').repeat(220);
                const submit=async (text,scrollable)=>{
                    scroll.scrollTop=scroll.scrollHeight;
                    if (scrollable) assert(scroll.scrollTop>0,'Cannot reach earlier dialogue');
                    reply.value=text;
                    reply.dispatchEvent(new Event('input',{bubbles:true}));
                    q('[data-outline-action=guide]').click();
                    await waitFor(()=>transcript.firstElementChild?.dataset.state==='sending' && messages()[0]==='You: '+text);
                    assertStart(transcript.firstElementChild,'New authored message start not visible');
                    assert(transcript.firstElementChild.clientHeight>scroll.clientHeight,'Long question fixture did not exceed viewport');
                    await waitFor(()=>reply.disabled && q('[data-outline-action=guide]').disabled);
                    scroll.scrollTop=160;
                    const readingTop=scroll.scrollTop;
                    assert(readingTop>0,'Pending state fixture cannot scroll');
                    window.webkit.messageHandlers.fixture.postMessage({acceptDialogue:true});
                    await waitFor(()=>transcript.firstElementChild?.dataset.state==='waiting');
                    exactTop(readingTop,'Acceptance-only refresh moved the reading position');
                };
                await submit(longQuestion,hasHistory && !late);
                if (late) {
                    assertMessages(['You: '+longQuestion],'Live question before history restoration');
                    const beforeHistory=scroll.scrollTop;
                    window.webkit.messageHandlers.fixture.postMessage({releaseHistory:true});
                    await waitFor(()=>messages().length===history.length+1);
                    exactTop(beforeHistory,'Late history restoration moved reading position');
                }
                assertMessages(['You: '+longQuestion,...history],'Live question order');
                scroll.scrollTop=scroll.scrollHeight;
                const beforeResponse=scroll.scrollTop;
                const hideGuide=scenario.endsWith('-hidden');
                if (hideGuide) {
                    q('[data-outline-view=draft]').click();
                    await waitFor(()=>!visible(scroll));
                }
                window.webkit.messageHandlers.fixture.postMessage({phase:'complete'});
                await waitFor(()=>!reply.disabled && messages()[1]?.startsWith('Plot: The goal'));
                if (hideGuide) {
                    assert(!visible(scroll),'Plot result unexpectedly navigated from the draft');
                    q('[data-outline-view=guide]').click();
                    await waitFor(()=>visible(scroll));
                }
                const response='Plot: The goal and stakes are clear.\\nWhat does Mara fear losing?';
                assertMessages(['You: '+longQuestion,response,...history],'Completed question and response order');
                assertStart(transcript.children[1],'New response start not visible');
                if (hasHistory) assert(scroll.scrollTop<beforeResponse,'Response did not return from older history');
                const responseTop=scroll.scrollTop;
                scroll.scrollTop=160;
                assert(!startVisible(transcript.children[1]),'Manual scrolling did not leave new response');
                const userTop=scroll.scrollTop;
                q('[data-outline-action=preview]').click();
                q('[data-outline-action=more]').click();
                q('[data-outline-action=more]').click();
                await new Promise(r=>setTimeout(r,350));
                exactTop(userTop,'Repeated completed snapshot or render moved reading position');
                const completed=['You: '+longQuestion,response,...history];
                await submit(failingQuestion,true);
                scroll.scrollTop=scroll.scrollHeight;
                window.webkit.messageHandlers.fixture.postMessage({phase:'failed'});
                await waitFor(()=>!reply.disabled && messages()[1]==='Error: Fixture evaluation timed out');
                const failed=['You: '+failingQuestion,'Error: Fixture evaluation timed out',...completed];
                assertStart(transcript.children[1],'New error start not visible');
                const errorTop=scroll.scrollTop;
                assert(draft.value.includes("A lighthouse keeper finds a ledger"),'History availability changed the working draft');
                assertMessages(failed,'Failed question and error order');
                assert(reply.value===failingQuestion,'Failed request did not restore submitted input');
                scroll.scrollTop=160;
                const beforeReassess=scroll.scrollTop;
                const reassess=q('[data-outline-action=reevaluate]');
                if (visible(reassess)) reassess.click();
                else { q('[data-outline-action=more]').click(); q('[data-outline-action=more-reevaluate]').click(); }
                await waitFor(()=>reply.disabled);
                exactTop(beforeReassess,'Response-only request without message moved reading position');
                window.webkit.messageHandlers.fixture.postMessage({acceptDialogue:true});
                window.webkit.messageHandlers.fixture.postMessage({phase:'complete'});
                await waitFor(()=>!reply.disabled && messages().length===failed.length+1);
                const reassessed=[response,...failed];
                assertMessages(reassessed,'New response-only result order');
                assertStart(transcript.firstElementChild,'New response-only result start not visible');
                const responseOnlyTop=scroll.scrollTop;
                scroll.scrollTop=160;
                const afterReassess=scroll.scrollTop;
                q('[data-outline-action=more]').click(); q('[data-outline-action=more]').click();
                exactTop(afterReassess,'Rerender moved from the user-selected reading position');
                scroll.scrollTop=scroll.scrollHeight;
                q('[data-outline-action=close]').click();
                await waitFor(()=>!q('#outline-help').open && visible(q('#editor-tools')));
                q('#editor-tools').click();
                const reopen=await waitFor(()=>[...document.querySelectorAll('#editor-dropdown button')].find(b=>b.textContent.includes('Get outline help')));
                reopen.click();
                await waitFor(()=>q('#outline-help').open && !reply.disabled && !draft.hidden && draft.value.length>0);
                if (!visible(scroll)) {
                    q('[data-outline-view=guide]').click();
                    await waitFor(()=>visible(scroll));
                }
                assertMessages(reassessed,'Reopened dialogue order');
                assert(scroll.scrollTop===0,'Fresh reentry does not start at top');
                return {scenario, restoredCards:history.length, finalCards:reassessed.length, responseTop, errorTop, responseOnlyTop, retainedScroll:userTop, reopenedScroll:scroll.scrollTop, order:messages().map(shortText)};
            }
            if (scenario === "outline-current") {
                await waitFor(()=>!draft.hidden && draft.value.length>0);
                await new Promise(r=>setTimeout(r,500));
                assert(!visible(q('#outline-evaluation-overlay')),"Current evaluation started gratuitous overlay");
                assert(!draft.readOnly && !reply.disabled,"Current outline or Plot input is locked");
                return {scenario, currentEvaluationReady:true};
            }
            if (scenario === "outline-proposal") {
                await waitFor(()=>!draft.hidden && draft.value.length>0);
                q('[data-outline-action=more]').click();
                q('[data-outline-action=request-edit]').click();
                reply.value="Strengthen Mara’s motives."; reply.dispatchEvent(new Event('input',{bubbles:true}));
                q('[data-outline-action=propose]').click();
                const status=await waitFor(()=>visible(q('#outline-composer-pending'))&&q('#outline-composer-pending'));
                await waitFor(()=>visible(q('#outline-composer-summary'))&&q('#outline-composer-summary').textContent.includes('Fixture public reasoning summary'));
                assert(!visible(q('#outline-evaluation-overlay'))&&!draft.readOnly,"Ordinary proposal is unnecessarily locking draft");
                assert(reply.disabled&&q('[data-outline-action=propose]').disabled,"Plot composer is not locked");
                return {scenario,text:status.textContent.trim(),animation:await animation(status)};
            }
            if (scenario === "outline-reassess" || scenario === "outline-guide") {
                await waitFor(()=>!draft.hidden && draft.value.length>0 && !reply.disabled);
                if (scenario === "outline-reassess") {
                    q('[data-outline-action=reevaluate]').click();
                } else {
                    reply.value="How can I clarify Mara’s overall goal?";
                    reply.dispatchEvent(new Event('input',{bubbles:true}));
                    q('[data-outline-action=guide]').click();
                    await waitFor(()=>q('#outline-guide-scroll').textContent.includes('clarify Mara'));
                }
            }
            const overlay=await waitFor(()=>visible(q('#outline-evaluation-overlay'))&&q('#outline-evaluation-overlay'));
            if (scenario === "outline-plot") {
                q('[data-outline-view=guide]').click();
                const composer=await waitFor(()=>visible(q('#outline-composer-pending'))&&q('#outline-composer-pending'));
                await waitFor(()=>visible(q('#outline-composer-summary'))&&q('#outline-composer-summary').textContent.includes('Fixture public reasoning summary'));
                assert(!visible(overlay),"Compact Plot tab still displays draft overlay");
                assert(reply.disabled&&q('[data-outline-action=guide]').disabled,"Plot composer is not locked");
                return {scenario,text:composer.textContent.trim(),animation:await animation(composer)};
            }
            if (scenario === "outline-suspend") {
                q('[data-outline-action=close]').click();
                const editorOverlay=await waitFor(()=>visible(q('#editor-outline-pending'))&&q('#editor-outline-pending'));
                await waitFor(()=>visible(q('#editor-outline-pending-summary'))&&q('#editor-outline-pending-summary').textContent.includes('Fixture public reasoning summary'));
                q('#editor-documents').click();
                const chapter=await waitFor(()=>q('#editor-dropdown [title="manuscript/chapter-01.md"]'));
                chapter.click();
                await waitFor(()=>q('#manuscript-choices [aria-current="page"]'));
                assert(!visible(editorOverlay),"Evaluation overlay appears on unrelated manuscript");
                q('#editor-documents').click();
                const global=await waitFor(()=>q('#editor-dropdown [title="core_documents/global_outline.md"]')||[...q('#editor-dropdown').querySelectorAll('button')].find(b=>b.textContent.includes('Global outline')));
                global.click();
                await waitFor(()=>visible(editorOverlay));
                editorOverlay.querySelector('button').click();
                await waitFor(()=>visible(overlay));
            }
            await waitFor(()=>visible(q('#outline-evaluation-summary'))&&q('#outline-evaluation-summary').textContent.includes('Fixture public reasoning summary'));
            assert(draft.readOnly || draft.disabled || draft.closest('[inert]'),"Evaluation draft writable");
            assert(draft.inert || draft.closest('[inert]'),"Evaluation target allows focus/selection");
            draft.focus();
            assert(document.activeElement!==draft,"Evaluation target remains keyboard-focusable");
            assert(reply.disabled || reply.readOnly || reply.closest('[inert]'),"Plot input not locked");
            assert(q('[data-outline-action=guide]').disabled,"Plot send not disabled");
            assert(!q('#operation-wait').open,"Evaluation blocked the entire window");
            const rect=overlay.getBoundingClientRect(), bounds=pane.getBoundingClientRect();
            assert(overlay.contains(document.elementFromPoint(bounds.x+8,bounds.y+8)),"Pointer reaches protected document");
            const edit=new InputEvent('beforeinput',{bubbles:true,cancelable:true,data:'unexpected edit',inputType:'insertText'});
            draft.dispatchEvent(edit);
            assert(edit.defaultPrevented,"Evaluation beforeinput not suppressed");
            assert(rect.left>=bounds.left-1&&rect.right<=bounds.right+1&&rect.top>=bounds.top-1&&rect.bottom<=bounds.bottom+1,"Evaluation overlay outside target pane");
            return {scenario, overlay:[rect.x,rect.y,rect.width,rect.height], pane:[bounds.x,bounds.y,bounds.width,bounds.height], draftReadOnly:draft.readOnly, replyDisabled:reply.disabled, sendDisabled:q('[data-outline-action=guide]').disabled, text:overlay.textContent.trim(),animation:await animation(overlay)};
        }
        if (scenario === 'advice-left' || scenario === 'advice-bottom') {
            q('#editor-advice-position').click();
            const name=scenario.endsWith('left')?'Left':'Bottom';
            const choice=await waitFor(()=>[...q('#editor-advice-position-menu').querySelectorAll('button')].find(b=>b.textContent.includes(name)));
            choice.click();
        }
        q('#editor-ask').click();
        const field=await waitFor(()=>q('#advice-panel-fields textarea')||q('#advice-panel textarea'));
        field.value='How can I strengthen Mara’s motivation?'; field.dispatchEvent(new Event('input',{bubbles:true}));
        q('#advice-panel-actions button.primary').click();
        if (scenario === 'advice-independent') {
            await waitFor(()=>visible(q('.advice-composer-pending')));
            q('#editor-documents').click();
            const chapter=await waitFor(()=>q('#editor-dropdown [title="manuscript/chapter-01.md"]'));
            chapter.click();
            await waitFor(()=>q('#manuscript-choices [aria-current="page"]'));
            q('#editor-ask').click();
            const second=await waitFor(()=>q('#advice-panel-fields textarea')||q('#advice-panel textarea'));
            second.value='What is the chapter pacing?'; second.dispatchEvent(new Event('input',{bubbles:true}));
            q('#advice-panel-actions button.primary').click();
            await waitFor(()=>q('.advice-transcript')?.textContent.includes('What is the chapter pacing?'));
            assert(!q('.advice-transcript').textContent.includes('strengthen Mara'),"Wrong document advice visible");
            q('#editor-documents').click();
            const global=await waitFor(()=>q('#editor-dropdown [title="core_documents/global_outline.md"]')||[...q('#editor-dropdown').querySelectorAll('button')].find(b=>b.textContent.includes('Global outline')));
            global.click();
            await waitFor(()=>q('#core-choices .rail-row[aria-current="page"]'));
            q('#editor-ask').click();
            await waitFor(()=>q('.advice-transcript')?.textContent.includes('strengthen Mara'));
            assert(!q('.advice-transcript').textContent.includes('What is the chapter pacing?'),"Unrelated request leaked into prior lane");
        }
        const pending=await waitFor(()=>visible(q('.advice-composer-pending'))&&q('.advice-composer-pending'));
        const transcript=await waitFor(()=>q('.advice-transcript')?.textContent.includes('How can I strengthen Mara')&&q('.advice-transcript'));
        await waitFor(()=>[...transcript.querySelectorAll('.advice-message.author')].at(-1)?.textContent.toLowerCase().includes('sent'));
        await new Promise(r=>setTimeout(r,700));
        assert(!q('#operation-wait').open,"Advice still uses blocking modal");
        assert(!Array.from(transcript.querySelectorAll('textarea,input,[contenteditable=true]')).some(e=>!e.disabled&&!e.readOnly),"Submitted text is editable");
        assert(!Array.from(q('#advice-panel-actions').querySelectorAll('button.primary')).some(b=>!b.disabled),"Duplicate send enabled");
        const rect=pending.getBoundingClientRect(), scroll=transcript.closest('.advice-panel-scroll')||transcript;
        const actions=q('#advice-panel-actions').getBoundingClientRect(), transcriptBox=scroll.getBoundingClientRect();
        assert(rect.top>=0&&rect.bottom<=innerHeight&&actions.bottom<=innerHeight&&transcriptBox.height>0,"Composer or transcript clipped by viewport");
        scroll.scrollTop=0; const first=pending.getBoundingClientRect().y; scroll.scrollTop=scroll.scrollHeight; const after=pending.getBoundingClientRect().y;
        if (scenario === 'advice-scroll') assert(scroll.scrollTop>0 && scroll.scrollHeight>scroll.clientHeight,"Transcript did not actually scroll");
        assert(Math.abs(first-after)<=1,"Pending indicator moves when transcript scrolls");
        return {scenario,pending:[rect.x,rect.y,rect.width,rect.height],text:pending.textContent.trim(),submitted:transcript.textContent.trim(),modal:q('#operation-wait').open,animation:await animation(pending)};
        """
        view.callAsyncJavaScript(script, arguments:["scenario":scenario], in:nil, in:.page) { result in
            switch result {
            case .success(let value):
                print("observations:", value)
                if self.scenario == "outline-suspend" && self.keys["outline.start",default:0] != 1 {
                    print("Reentry launched a second outline session",self.keys); exit(2)
                }
                if self.sectionFixture {
                    // Apart from explicit preview, one local edit, close/reopen and recovery,
                    // status navigation and visibility changes must not mutate the bridge.
                    let expectedEdit = self.groupedFixture ? 3 : self.scenario == "outline-sections-many" ? 1 : 0
                    if self.keys["outline.edit",default:0] != expectedEdit {
                        print("unexpected edit request count",self.keys); exit(2)
                    }
                    let expectedEvaluation = self.groupedFixture || self.scenario == "outline-sections-many" ? 1 : 0
                    if self.keys["outline.reevaluate",default:0] != expectedEvaluation ||
                        self.keys["outline.start",default:0] != (self.groupedFixture || self.scenario == "outline-sections-many" ? 2 : 1) {
                        print("unexpected provider or session request count",self.keys); exit(2)
                    }
                    for operation in ["apply","apply-edit","discard","defer","decide-todo","decide-optional","start-todo","guide","propose"] {
                        if self.keys["outline."+operation,default:0] != 0 { print("unexpected write",operation); exit(2) }
                    }
                    if self.keys["editor-save",default:0] != 0 { print("unexpected save"); exit(2) }
                    guard let observations = value as? [String:Any],
                          let json = try? JSONSerialization.data(withJSONObject:["observations":observations,"bridge_requests":self.keys],options:[.prettyPrinted,.sortedKeys]) else {
                        print("invalid observations",value); exit(2)
                    }
                    do { try json.write(to:self.output.deletingPathExtension().appendingPathExtension("json")) }
                    catch { print(error); exit(2) }
                    self.capture(to:self.output){exit(0)}
                    return
                }
                self.capture(to:self.output) {
                    if self.checkingDialogueOrder {
                        let historyPages = self.scenario.hasSuffix("-empty") || self.scenario.hasSuffix("-history-error") ? 1 : 2
                        if self.keys["editor-outline-dialogue", default: 0] != historyPages || self.keys["outline.guide", default: 0] != 2 || self.keys["outline.reevaluate", default: 0] != 1 || self.keys["outline.start", default: 0] != 2 {
                            print("Unexpected dialogue requests", self.keys); exit(2)
                        }
                        exit(0)
                    }
                    if self.scenario == "outline-current" {
                        if self.pending != nil { print("Unexpected provider request for current evaluation"); exit(2) }
                        exit(0)
                    }
                    let terminalPhase = self.scenario.hasSuffix("-failure") ? "failed" : "complete"
                    self.web.evaluateJavaScript("window.webkit.messageHandlers.fixture.postMessage({phase:\(String(reflecting:terminalPhase))})")
                    self.web.callAsyncJavaScript("""
                        const q=s=>document.querySelector(s);
                        const visible=e=>!!(e && !e.hidden && e.getBoundingClientRect().width && e.getBoundingClientRect().height);
                        for(let i=0;i<160;i++) {
                            const pending=q(['outline-proposal','outline-plot'].includes(scenario)?'#outline-composer-pending':scenario.startsWith('outline')?'#outline-evaluation-overlay':'.advice-composer-pending');
                            if(!visible(pending)) {
                                if(scenario.startsWith('outline') && q('#outline-draft').readOnly) throw new Error('Evaluation lock not released');
                                if(scenario.startsWith('outline') && ['#outline-evaluation-summary','#outline-composer-summary','#editor-outline-pending-summary'].some(id=>!q(id).hidden||q(id).textContent)) throw new Error('Settled summary not cleared');
                                if(scenario.endsWith('-failure') && !document.body.innerText.toLowerCase().includes('timed out')) throw new Error('Failure reason missing');
                                return 'settled';
                            }
                            await new Promise(r=>setTimeout(r,25));
                        }
                        throw new Error('Pending indicator did not settle');
                        """, arguments:["scenario":self.scenario], in:nil, in:.page) { result in
                        switch result {
                        case .success:
                            let settled=self.output.deletingPathExtension().appendingPathExtension("settled.png")
                            self.capture(to:settled){exit(0)}
                        case .failure(let error): print("settlement",error); exit(2)
                        }
                    }
                }
            case .failure(let error): print("JS",error,"bridge requests",self.keys); self.capture(to:self.output.deletingPathExtension().appendingPathExtension("failed.png")){exit(2)}
            }
        }
    }
}
guard CommandLine.arguments.count == 7, let w=Int(CommandLine.arguments[5]), let h=Int(CommandLine.arguments[6]) else { exit(2) }
let check = Check(entry: URL(fileURLWithPath:CommandLine.arguments[1]), output:URL(fileURLWithPath:CommandLine.arguments[2]), scenario:CommandLine.arguments[3], theme:CommandLine.arguments[4], width:w, height:h)
check.start()
