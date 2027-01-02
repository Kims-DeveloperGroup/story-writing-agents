import AppKit
import CryptoKit
import WebKit

private struct AuthorFixture {
    static let group = "characters/r:character:"
    static let lead = group + "가 › 나"
    static let other = group + "다~1~0라"
    static let initialGoal = "항구의 기록을 지킨다.\n폭풍이 오기 전 등대를 살핀다.\n\n친구에게 계획을 설명한다.\n새벽에 돌아온다."
    static let raw = "> 작품 메모 🧭\n\n| 항목 | 메모 |\n| --- | --- |\n| 항구 | 원문 유지 |\n\n"
    static let fallbackReason = "같은 이름의 필드가 중복되었습니다."
    static let refusedValue = "표현 불가\n## 새 구역"
    static let checkpointError = "임시 작업을 보존하지 못했습니다. 입력을 유지합니다."
    static let fields = [("name", "이름", "required"), ("goal", "목표", "required"),
                         ("motivation", "동기", "optional"), ("identity", "신분 및 정체", "optional")]

    struct Record {
        var title: String
        var values: [String: String]
        var key: String {
            AuthorFixture.group + title.replacingOccurrences(of: "~", with: "~0").replacingOccurrences(of: "/", with: "~1")
        }
    }

    var records = [Record(title: "가 › 나", values: ["name": "온", "goal": Self.initialGoal, "motivation": "기록을 지켜야 한다."]),
                   Record(title: "다/~라", values: ["name": "온", "motivation": "친구를 지키고 싶다."])]
    var theme = ""
    var rawOverride: String?
    var currentTodo: String?
    var completedTodo: String?
    var paused = false
    var showsWorkEvidence = false

    func document() -> (buffer: String, nodes: [[String: Any]]) {
        var buffer = "# 전체 개요\n\n- 기본 조합: 소설\n- 개요 형식: 구조화 1\n\n"
        var nodes: [[String: Any]] = []
        func add(_ key: String, _ parent: String, _ label: String, _ kind: String,
                 need: String? = nil, value: String? = nil, title: String? = nil,
                 recordKind: String? = nil, source: String? = nil, content: Bool? = nil) {
            let start = buffer.unicodeScalars.count
            if let source { buffer += source }
            nodes.append([
                "key": key, "parent": parent, "label": label, "kind": kind,
                "need": need as Any? ?? NSNull(), "local_need": need as Any? ?? NSNull(),
                "required": need == "required", "present": source != nil || content == true,
                "has_content": content ?? !(value ?? "").isEmpty,
                "start": source == nil ? NSNull() as Any : start,
                "end": source == nil ? NSNull() as Any : buffer.unicodeScalars.count,
                "value": value as Any? ?? NSNull(), "title": title as Any? ?? NSNull(),
                "record_kind": recordKind as Any? ?? NSNull(),
            ])
        }
        func field(_ key: String, _ parent: String, _ label: String, _ need: String, _ value: String?) {
            let source = value.map { "- \(label): " + $0.replacingOccurrences(of: "\n", with: "\n  ") + "\n" }
            add(key, parent, label, "field", need: need, value: value ?? "", source: source)
        }
        add("work", "overall", "작품 기본 정보", "section", need: "required", source: "## 작품 기본 정보\n\n", content: true)
        add("work/g:title", "work", "작품명", "fixed_group", content: true)
        field("work/f:title", "work/g:title", "작품명", "optional", "항구의 기록")
        let raw = Self.raw
        buffer += "\n"
        add("raw:\(buffer.unicodeScalars.count):\(buffer.unicodeScalars.count + raw.unicodeScalars.count)",
            "work", "미분류 원문", "unclassified", value: raw, source: raw)
        add("intent", "overall", "주제 및 창작 의도", "section", need: "required",
            source: theme.isEmpty ? nil : "## 주제 및 창작 의도\n\n", content: !theme.isEmpty)
        field("intent/f:theme", "intent", "핵심 주제", "required", theme.isEmpty ? nil : theme)
        if !theme.isEmpty { buffer += "\n" }
        add("characters", "overall", "주요 인물", "section", need: "required", source: "## 주요 인물\n\n", content: true)
        add(Self.group, "characters", "인물", "group", recordKind: "character", content: !records.isEmpty)
        for record in records {
            let recordNode = nodes.count
            add(record.key, Self.group, record.title, "record", title: record.title,
                recordKind: "character", source: "### \(record.title)\n\n", content: true)
            for (name, label, need) in Self.fields {
                field(record.key + "/f:" + name, record.key, label, need, record.values[name])
            }
            buffer += "\n"
            nodes[recordNode]["end"] = buffer.unicodeScalars.count
        }
        add("ending", "overall", "결말", "section", need: "required", source: "## 결말\n\n", content: true)
        field("ending/f:destination", "ending", "도달점", "required", "항구를 떠난다.")
        return (rawOverride ?? buffer, rawOverride == nil ? nodes : [])
    }

    var todos: [[String: Any]] {
        let goal = records[0].key + "/f:goal"
        let related = [goal, Self.other + "/f:motivation", "ending/f:destination"]
        return [("fixture-active", goal, "첫 인물의 목표 정리", related),
                ("fixture-idle", "ending/f:destination", "결말 보완", ["ending/f:destination"])].map { id, scope, task, targets in
            var evidence: Any = [Any]()
            if showsWorkEvidence {
                if id == "fixture-active" {
                    evidence = [["section": goal, "quote": "항구의 기록을 지킨다."],
                                ["section": goal, "quote": "폭풍이 오기 전 등대를 살핀다."]]
                } else {
                    evidence = "항구를 떠난다."
                }
            }
            return ["id": id, "scope": scope, "task": task, "related_sections": targets,
                    "status": id == completedTodo ? "completed" : "open", "importance": "required", "reason": "작업 근거를 확인합니다.",
                    "evidence": evidence, "actions": id == completedTodo ? ["reopen"] : ["start", "complete", "defer", "exclude"]]
        }
    }

    mutating func edit(_ change: [String: Any]) -> String? {
        guard rawOverride == nil, let kind = change["kind"] as? String, let key = change["key"] as? String else {
            return Self.fallbackReason
        }
        let index = records.firstIndex { $0.key == key }
        let title = change["title"] as? String ?? ""
        switch kind {
        case "set-field":
            guard let value = change["value"] as? String, value != Self.refusedValue else { return "이 값을 표현할 수 없습니다." }
            if key == "intent/f:theme" { theme = value; return nil }
            guard let record = records.firstIndex(where: { key.hasPrefix($0.key + "/f:") }),
                  let field = Self.fields.first(where: { key == records[record].key + "/f:" + $0.0 }) else { return "현재 필드를 찾을 수 없습니다." }
            records[record].values[field.0] = value.isEmpty ? nil : value
        case "add-record":
            guard key == Self.group, !title.isEmpty, !records.contains(where: { $0.title == title }) else { return "같은 구분 제목이 이미 있습니다." }
            records.append(Record(title: title, values: [:]))
        case "move-record":
            guard let index, let direction = change["direction"] as? String, ["up", "down"].contains(direction) else { return "현재 기록을 찾을 수 없습니다." }
            let destination = index + (direction == "up" ? -1 : 1)
            guard records.indices.contains(destination) else { return "이 방향으로 이동할 수 없습니다." }
            records.swapAt(index, destination)
        case "rename-record", "delete-record":
            guard let index, change["confirmed"] as? Bool == true else { return "같은 기록의 변경을 확인하세요." }
            if kind == "delete-record" { records.remove(at: index) }
            else {
                guard !title.isEmpty, !records.contains(where: { $0.title == title }) else { return "같은 구분 제목이 이미 있습니다." }
                records[index].title = title
            }
        default: return "지원하지 않는 직접 편집입니다."
        }
        return nil
    }
}

private struct ReviewContinuityFixture {
    let work = "todo:fixture-review-work"
    let id = "fixture-focused-review"
    let scopes = ["intent", "characters", "plot"]
    let labels = ["주제 및 기획 의도", "주요 인물", "줄거리 전개"]
    let values = ["A keeper protects the harbour record.", "Mara risks losing the ledger.", "The storm blocks the only exit."]
    var applications: [[String: Any]] = []
    var pending: String?
    var settled: [String: Any]?
    var queuedEvaluation = false
    var focusedRuns = 0
    var wholeRuns = 0
    var protectedWork: String?
    var heldCompletion = false
    var revision = 1
    var stateRevision = 1
    var hasProposal = true
    var reviewStatus: String?
    var reviewAttempt: String?

    private var next: Int { applications.count }
    private var null: NSNull { NSNull() }
    private var requestID = ""
    private var digest: String { String(repeating: String(revision), count: 64) }
    private var results: [[String: Any]] {
        guard let reviewStatus, let last = applications.last else { return [] }
        let changes = applications.flatMap { $0["changes"] as? [String] ?? [] }
        let complete = reviewStatus == "complete"
        let findings: [[String: Any]] = complete ? changes.enumerated().map { index, scope in
            ["scope": scope, "assessment": "effect", "reason": "Fixture focused finding: \(labels[index])",
             "after_quote": values[index], "before_quote": null, "connections": [], "pending_connections": []]
        } : []
        return [["id": id, "proposal_id": last["proposal_id"]!, "work_key": work, "draft_revision": revision,
                 "draft_sha256": digest, "status": reviewStatus, "record_id": complete ? "fixture-focused-record" as Any : null,
                 "attempt_id": reviewAttempt as Any? ?? null, "findings": findings, "applications": applications,
                 "changes": changes, "reverted_scopes": [], "reverted_assessment": null, "unresolved": [],
                 "completed_todo_id": null,
                 "reason": reviewStatus == "interrupted" ? "작가의 요청으로 대기 중인 검토를 중단했습니다." as Any : null]]
    }

    func draft(_ original: String) -> String {
        ([original] + values.prefix(next)).joined(separator: "\n\n")
    }

    func project(_ snapshot: inout [String: Any]) {
        guard var outline = snapshot["outline"] as? [String: Any] else { return }
        let running = pending == "review-applied-edit"
        let waiting = reviewStatus == "queued" && hasProposal
        var active: Any = null
        if let last = applications.last, reviewStatus == "queued" {
            active = ["id": id, "proposal_id": last["proposal_id"]!, "work_key": work, "revision": revision,
                      "attempt_id": running ? reviewAttempt as Any? ?? null : null,
                      "state": running ? "running" : waiting ? "waiting-for-proposal" : "queued",
                      "awaited_scope": waiting && !running ? scopes[next] as Any : null,
                      "can_start": pending == nil] as [String: Any]
        }
        snapshot["pending"] = pending as Any? ?? null
        snapshot["request_id"] = pending == nil ? null : requestID as Any
        snapshot["accepted"] = pending != nil
        snapshot["settled_request"] = settled as Any? ?? null
        snapshot["progress"] = pending == nil ? null : ["elapsed_seconds": 1, "reasoning_observed": true, "activity": "Fixture request running"] as [String: Any]
        snapshot["work_key"] = heldCompletion ? "scope:overall" : work
        snapshot["held_completion_work_key"] = heldCompletion ? work as Any : null
        snapshot["queued_review"] = queuedEvaluation ? "reevaluate" as Any : null
        snapshot["applied_review"] = ["active": active, "results": results]
        snapshot["writer_submission"] = null
        outline["revision"] = revision
        outline["state_revision"] = stateRevision
        outline["draft_sha256"] = digest
        outline["current_todo_id"] = heldCompletion ? null : "fixture-review-work" as Any
        outline["current_section"] = heldCompletion ? null : "intent" as Any
        outline["recommended_todo_id"] = heldCompletion ? "fixture-next-work" as Any : null
        outline["todos"] = [
            ["id": "fixture-review-work", "task": "Clarify Mara’s decision", "scope": "intent",
             "status": heldCompletion ? "completed" : "open", "importance": "required", "related_sections": ["characters"], "actions": ["complete"]],
            ["id": "fixture-next-work", "task": "Next work has not started", "scope": "plot",
             "status": "open", "importance": "required", "related_sections": [], "actions": ["start"]]
        ]
        outline["scope_labels"] = Dictionary(uniqueKeysWithValues: zip(scopes, labels))
        outline["item_review"] = ["current": ["intent", "characters"], "changed": ["intent", "characters"], "results": []] as [String: Any]
        outline["needs_initial_evaluation"] = false
        outline["evaluation_state"] = "current"
        outline["guidance"] = null
        outline["history_refs"] = history().map { ["record_id": $0["id"]!, "work_key": work, "plot_accepted": true] }
        outline["proposed_edit"] = hasProposal ? ["id": "fixture-proposal-\(next + 1)", "section": scopes[next],
            "basis_revision": revision, "basis_sha256": digest, "kind": "append", "message": "다음 문안",
            "replacement": values[next], "original": ""] as [String: Any] : null
        snapshot["outline"] = outline
    }

    func history() -> [[String: Any]] {
        (1...9).reversed().map { number in
            ["id": "fixture-conversation-\(number)", "phase": "outline_guide", "work_key": work,
             "text": "Earlier writer question \(number).", "response": String(repeating: "The harbour holds a secret. ", count: 25),
             "state": "completed", "accepted": true, "plot_accepted": true]
        }
    }

    mutating func request(_ operation: String, args: [String: Any]) -> Bool {
        if operation == "view" {
            protectedWork = args["protected_work_key"] as? String
            return true
        }
        guard args["revision"] as? Int == revision, args["state_revision"] as? Int == stateRevision else { return false }
        let prior = pending
        switch operation {
        case "apply-edit":
            guard pending == nil, hasProposal, args["review_items"] as? Bool == true,
                  args["proposal_id"] as? String == "fixture-proposal-\(next + 1)" else { return false }
            revision += 1
            applications.append(["proposal_id": args["proposal_id"]!, "draft_revision": revision,
                                 "draft_sha256": digest, "changes": [scopes[next]]])
            hasProposal = false
            reviewStatus = "queued"
            pending = next == values.count ? "review-applied-edit" : "continue-applied-edit"
        case "start-applied-review":
            guard pending == nil, reviewStatus == "queued", args["review_id"] as? String == id else { return false }
            pending = "review-applied-edit"
        case "reevaluate":
            if pending == nil { pending = operation; wholeRuns += 1 }
            else { queuedEvaluation = true }
        case "cancel-queued-review":
            guard queuedEvaluation else { return false }
            queuedEvaluation = false
        case "cancel-applied-review":
            guard reviewStatus == "queued", pending != "review-applied-edit", args["review_id"] as? String == id else { return false }
            reviewStatus = "interrupted"
        default: return false
        }
        stateRevision += 1
        if prior == nil && pending != nil { requestID = "fixture-review-call-\(stateRevision)" }
        if pending == "review-applied-edit" && reviewAttempt == nil {
            reviewAttempt = requestID
            focusedRuns += 1
        }
        return true
    }

    mutating func advance() -> Bool {
        guard let pending else { return false }
        settled = ["request_id": requestID, "operation": pending, "accepted": true, "responses": [], "error": null]
        switch pending {
        case "continue-applied-edit": hasProposal = true
        case "review-applied-edit":
            reviewStatus = "complete"
            heldCompletion = protectedWork == work
        default: break
        }
        self.pending = nil
        stateRevision += 1
        return true
    }
}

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
    var visitedAuthorTodos: Set<String> = []
    var firstAuthorTurns: [String] = []
    var authorPlotRequests: [[String: Any]] = []
    var authorReviewChanged: [String] = []
    var staleAuthorReviewScopes: Set<String> = []
    var authorScopeEditRevisions: [String: Int] = [:]
    var authorReviewSourceRevisions: [String: Int] = [:]
    var authorReviewResults: [[String: Any]] = []
    var pendingAuthorReview: (result: [String: Any], scopes: [String], complete: String?, sourceRevision: Int)?
    var authorProposalStatus = "pending"
    private var reviewContinuity: ReviewContinuityFixture?
    var workSelectionFixture: Bool { scenario == "outline-work-selection" }
    var inlineRetryFixture: Bool { ["outline-inline-retry-pointer", "outline-inline-retry-keyboard"].contains(scenario) }
    var shortcutFixture: Bool { scenario.hasPrefix("shortcut-") }
    var archiveFixture: Bool { scenario == "archive-hierarchy" }
    var archiveReadArguments: [String: Any]?
    var archivePreviewArguments: [String: Any]?
    var shortcutSaveArguments: [String: Any]?
    var shortcutOpenArguments: [String: Any]?
    var shortcutAdviceArguments: [String: Any]?
    let inlineRetryID = String(repeating: "2", count: 32)
    let inlineRetryFailedRecord = String(repeating: "3", count: 32)
    let inlineRetryCompletedRecord = String(repeating: "4", count: 32)
    let inlineRetryError = "Fixture Plot response timed out."
    let inlineRetryResponse = "Retry completed for the original question."
    var inlineRetryArguments: [String: Any]?
    var authorProposalID: String { "fixture-author-proposal" }
    var authorPastProposalID: String { "fixture-author-earlier" }
    var authorProposalScope: String { AuthorFixture.lead + "/f:goal" }
    func authorScopeContains(_ parent: String, _ key: String) -> Bool {
        key == parent || key.hasPrefix(parent + "/") || (parent.hasSuffix(":") && key.hasPrefix(parent))
    }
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
    private var author: AuthorFixture?
    private var authorStartBuffer: String?
    private var authorCheckpointBuffer: String?
    private var authorCheckpointFailed = false
    private var failNextAuthorCheckpoint = false
    private var authorRequests: [[String: Any]] = []
    private var staleNextAuthorEdit = false
    private var holdNextAuthorView = false
    private var heldAuthorView: [String: Any]?
    private var authorMilestone = "navigation"
    var outline: String {
        if let authorStartBuffer { return authorStartBuffer }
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
    var didHoldDialogueHistory = false
    var dialogueAccepted = false
    var checkingDialogueOrder: Bool { scenario.hasPrefix("outline-dialogue-order") }
    var checkingMessageReading: Bool { scenario == "outline-message-reading" }
    var checkingDialogue: Bool { checkingDialogueOrder || checkingMessageReading }
    var readingState: [String: Any]?
    var readingHistory = false
    var readingQuestion = ""
    var readingResponses: [[String: Any]] {
        (1...3).map { index in
            let title = ["Scene question", "Character discussion", "Next work guide"][index - 1]
            let paragraphs = (1...12).map {
                "Paragraph \($0): Compare Mara’s choice with the consequences and the stakes for the harbour."
            }
            return ["record_id": "reading-\(index)", "response_id": "live-reading-\(index)",
                    "phase": "outline_guide",
                    "response": ([title] + paragraphs).joined(separator: "\n\n"),
                    "response_metadata": ["model": "Fixture", "effort": "Low", "elapsed": "1s",
                                          "input_tokens": "100", "output_tokens": "50"]]
        }
    }
    init(entry: URL, output: URL, scenario: String, theme: String, width: Int, height: Int) {
        self.entry = entry; self.output = output; self.scenario = scenario; self.theme = theme; self.width = width; self.height = height
        if scenario.hasPrefix("outline-review-continuity") { reviewContinuity = ReviewContinuityFixture() }
        if ["outline-structured-editor", "outline-structured-small", "outline-work-selection"].contains(scenario) {
            let fixture = AuthorFixture(showsWorkEvidence: scenario == "outline-work-selection")
            author = fixture
            authorStartBuffer = fixture.document().buffer
            authorCheckpointBuffer = authorStartBuffer
        }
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
        if scenario != "outline-work-selection" { window.orderFront(nil) }
        if sectionFixture || inlineRetryFixture || shortcutFixture || archiveFixture || checkingMessageReading || reviewContinuity != nil ||
            (author != nil && scenario != "outline-work-selection") {
            app.activate(ignoringOtherApps:true)
            window.makeKeyAndOrderFront(nil)
            window.makeFirstResponder(web)
        }
        web.navigationDelegate = self
        web.loadFileURL(entry, allowingReadAccessTo: entry.deletingLastPathComponent())
        DispatchQueue.main.asyncAfter(deadline: .now() + (scenario.hasSuffix("-live-input") ? 180 : 30)) {
            if self.author != nil { print("author stage", self.authorMilestone, "bridge requests", self.keys) }
            print("fixture timeout"); exit(2)
        }
        app.run()
    }
    func state() -> [String: Any] {
        let startsCurrent = sectionFixture || author != nil || checkingDialogue || inlineRetryFixture ||
            ["outline-current", "outline-proposal", "outline-reassess", "outline-guide"].contains(scenario)
        let requestCount = ["guide", "reevaluate", "start-todo", "discuss", "reject-edit", "review-items", "apply-edit"]
            .reduce(0) { $0 + keys["outline." + $1, default: 0] }
        let requestID = checkingDialogue || author != nil ? "plot-fixture-request-\(requestCount)" : "plot-fixture-request"
        let finished = phase != "pending" || (startsCurrent && pending == nil)
        let evaluating = !finished && (pending == "reevaluate" ||
            (pending == "guide" && scenario != "outline-work-selection" && !inlineRetryFixture))
        let active = finished ? nil : pending
        var snapshot: [String: Any] = [
            "history_group_id": "plot-fixture-group",
            "pending": active as Any? ?? NSNull(),
            "request_id": active == nil ? NSNull() as Any : requestID,
            "accepted": active != nil && (!checkingDialogue || dialogueAccepted),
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
        if checkingMessageReading, var outlineState = snapshot["outline"] as? [String: Any] {
            outlineState["guidance"] = NSNull()
            let oldRecords = (1...9).map { "history-\($0)" }
            let newRecords = readingHistory ? (1...3).map { "reading-\($0)" } : []
            outlineState["history_refs"] = (oldRecords + newRecords).map {
                ["record_id": $0, "work_key": "scope:overall", "plot_accepted": true] as [String: Any]
            }
            snapshot["outline"] = outlineState
            if phase == "complete", var settled = snapshot["settled_request"] as? [String: Any] {
                settled["responses"] = readingResponses
                snapshot["settled_request"] = settled
            }
        }
        if let author, var state = snapshot["outline"] as? [String: Any] {
            let document = author.document()
            let known = document.nodes.filter { $0["kind"] as? String != "unclassified" }
            let byKey = Dictionary(uniqueKeysWithValues: known.map { ($0["key"] as! String, $0) })
            func scopeLabel(_ node: [String: Any]) -> String {
                let label = node["label"] as! String
                guard workSelectionFixture, let parent = node["parent"] as? String, let ancestor = byKey[parent]
                else { return label }
                return scopeLabel(ancestor) + " › " + label
            }
            state["draft_sha256"] = SHA256.hash(data: Data(document.buffer.utf8)).map { String(format: "%02x", $0) }.joined()
            state["structured"] = true
            state["sections"] = known.compactMap { node -> [String: Any]? in
                guard let key = node["key"] as? String, let start = node["start"] as? Int, let end = node["end"] as? Int else { return nil }
                return ["key": key, "start": start, "end": end]
            }
            state["section_states"] = known.map { node -> [String: Any] in
                let key = node["key"] as! String
                let freshness = staleAuthorReviewScopes.contains(key) ? "stale" : "current"
                return ["section": key, "parent": node["parent"]!, "label": scopeLabel(node),
                        "status": "required_met", "review_state": freshness, "need": node["need"]!,
                        "required": node["required"]!, "content_status": node["has_content"] as? Bool == true ? "present" : "missing",
                        "counts": ["required_remaining": 0, "improvement_remaining": 0, "deferred_remaining": 0],
                        "related_todo_ids": author.todos.compactMap { todo in
                            (todo["related_sections"] as? [String])?.contains(key) == true ? todo["id"] as? String : nil
                        }]
            }
            state["todos"] = author.todos
            state["current_todo_id"] = (author.currentTodo as Any?) ?? NSNull()
            state["current_section"] = author.todos.first { $0["id"] as? String == author.currentTodo }?["scope"] ?? NSNull()
            state["recommended_todo_id"] = workSelectionFixture && author.completedTodo == "fixture-active" ? "fixture-idle" : "fixture-active"
            state["required_remaining"] = author.todos.filter { $0["status"] as? String == "open" }.count
            state["work_paused"] = author.paused
            state["feedback_pending"] = false
            state["feedback"] = NSNull()
            state["pending_feedback"] = []
            state["proposal_history"] = []
            state["history_refs"] = []
            if workSelectionFixture {
                state["recommendation_reason"] = "다음 작업으로 이 항목을 추천합니다."
                state["auto_guide_retry_todo_id"] = NSNull()
                func edit(_ id: String, _ original: String, _ replacement: String) -> [String: Any] {
                    ["id": id, "section": authorProposalScope, "basis_revision": revision,
                     "basis_sha256": state["draft_sha256"]!, "message": "인물의 목표를 검토합니다.",
                     "original": original, "replacement": replacement]
                }
                let current = edit(authorProposalID, "기록을 지킨다.", "등대에서 장부를 지킨다.")
                let previous = edit(authorPastProposalID, "첫 목표 문안.", "이전 목표 문안.")
                func record(_ edit: [String: Any], _ status: String) -> [String: Any] {
                    ["edit": edit, "status": status, "historical": false, "work_key": "todo:fixture-active",
                     "reason": NSNull(), "history_record_id": NSNull()]
                }
                if visitedAuthorTodos.contains("fixture-active") {
                    state["proposal_history"] = [record(previous, "superseded"), record(current, authorProposalStatus)]
                    if author.currentTodo == "fixture-active" && authorProposalStatus == "pending" {
                        state["proposed_edit"] = current
                    }
                }
                let related = author.todos.first { $0["id"] as? String == author.currentTodo }?["related_sections"] as? [String] ?? []
                state["item_review"] = ["changed": authorReviewChanged,
                                        "current": related.contains(where: authorReviewChanged.contains) ? related : [],
                                        "current_todo_id": (author.currentTodo as Any?) ?? NSNull(),
                                        "results": authorReviewResults.map { record -> [String: Any] in
                    var result = record
                    let sourceRevision = authorReviewSourceRevisions[record["id"] as! String]!
                    result["items"] = (record["items"] as! [[String: Any]]).map { finding -> [String: Any] in
                        var item = finding
                        let scope = item["scope"] as! String
                        item["source_current"] = item["coverage"] as? String == "complete" ?
                            !authorScopeEditRevisions.contains { authorScopeContains(scope, $0.key) && $0.value > sourceRevision } as Any :
                            NSNull()
                        return item
                    }
                    return result
                }]
            }
            snapshot["outline"] = state
            let notice: [String: Any] = ["area": "checkpoint", "code": "unavailable",
                                         "message": AuthorFixture.checkpointError, "retryable": true]
            snapshot["persistence_notices"] = authorCheckpointFailed ? [notice] : []
            snapshot["recovery_warning"] = authorCheckpointFailed ? AuthorFixture.checkpointError : ""
        }
        if inlineRetryFixture, var state = snapshot["outline"] as? [String: Any] {
            let available = inlineRetryArguments == nil
            let attempt: [String: Any] = [
                "id": inlineRetryID, "record_id": inlineRetryFailedRecord, "request_id": NSNull(),
                "after_record_id": NSNull(), "origin_id": NSNull(), "operation": "guide",
                "proposal_id": NSNull(), "todo_id": NSNull(), "text": NSNull(),
                "error": inlineRetryError, "state": "failed"
            ]
            state["guidance"] = NSNull()
            state["retry_requests"] = available ? [attempt] : []
            state["retry_failures"] = []
            var refs: [[String: Any]] = [
                ["record_id": inlineRetryFailedRecord, "work_key": "scope:overall", "plot_accepted": false]
            ]
            if phase == "complete" {
                refs.append(["record_id": inlineRetryCompletedRecord, "work_key": "scope:overall", "plot_accepted": true])
            }
            state["history_refs"] = refs
            snapshot["outline"] = state
        }
        reviewContinuity?.project(&snapshot)
        return snapshot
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
    func authorObservation() -> [String: Any] {
        ["buffer": author?.document().buffer ?? "", "original": authorStartBuffer ?? "",
         "checkpoint": authorCheckpointBuffer ?? "", "checkpoint_failed": authorCheckpointFailed,
         "revision": revision, "state_revision": stateRevision, "requests": authorRequests, "counts": keys,
         "current_todo_id": (author?.currentTodo as Any?) ?? NSNull(), "held_view": heldAuthorView != nil,
         "first_turns": firstAuthorTurns, "plot_requests": authorPlotRequests,
         "stale_review_scopes": staleAuthorReviewScopes.sorted()]
    }
    func fixtureCommand(_ data: [String:Any]) {
        guard let command = data["command"] as? String, let serial = data["serial"] as? Int else { return }
        let done = {
            self.web.evaluateJavaScript(self.author == nil ? "window.fixtureDone = \(serial)" : "window.authorFixtureAck(\(serial))")
        }
        switch command {
        case "review-continuity-advance" where reviewContinuity != nil:
            guard reviewContinuity?.advance() == true else { print("no controlled review request to settle"); exit(2) }
            done()
        case "review-continuity-observe" where reviewContinuity != nil:
            guard let fixture = reviewContinuity else { exit(2) }
            let report: [String: Any] = ["focusedRuns": fixture.focusedRuns, "wholeRuns": fixture.wholeRuns,
                                         "protectedWork": fixture.protectedWork as Any? ?? NSNull()]
            guard let json = try? JSONSerialization.data(withJSONObject: report) else { exit(2) }
            web.evaluateJavaScript("window.fixtureReview = " + String(decoding: json, as: UTF8.self)) { _, _ in done() }
        case "resize":
            guard let width = data["width"] as? Int, let height = data["height"] as? Int else { exit(2) }
            window.setContentSize(NSSize(width:width,height:height))
            done()
        case "key":
            guard let code = data["code"] as? UInt16, let characters = data["characters"] as? String else {
                print("invalid native key input"); exit(2)
            }
            var flags: NSEvent.ModifierFlags = data["shift"] as? Bool == true ? [.shift] : []
            if data["control"] as? Bool == true { flags.insert(.control) }
            let ignoring = data["ignoring"] as? String ?? characters
            for type in [NSEvent.EventType.keyDown, .keyUp] {
                guard let event = NSEvent.keyEvent(with:type, location:.zero, modifierFlags:flags,
                    timestamp:ProcessInfo.processInfo.systemUptime, windowNumber:window.windowNumber,
                    context:nil, characters:characters, charactersIgnoringModifiers:ignoring,
                    isARepeat:false, keyCode:code) else { exit(2) }
                app.postEvent(event,atStart:false)
            }
            done()
        case "inline-retry-pointer" where inlineRetryFixture || sectionFixture || checkingMessageReading:
            guard window.isKeyWindow, let x = data["x"] as? Double, let y = data["y"] as? Double,
                  x.isFinite, y.isFinite, x > 0, y > 0, x < web.bounds.width, y < web.bounds.height else {
                print("invalid fixture pointer"); exit(2)
            }
            let point = web.convert(NSPoint(x: x, y: web.isFlipped ? y : web.bounds.height - y), to: nil)
            for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
                guard let event = NSEvent.mouseEvent(with: type, location: point, modifierFlags: [],
                    timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                    context: nil, eventNumber: 0, clickCount: 1, pressure: type == .leftMouseDown ? 1 : 0) else { exit(2) }
                window.sendEvent(event)
            }
            done()
        case "snapshot":
            guard let suffix = data["suffix"] as? String else { exit(2) }
            capture(to:output.deletingPathExtension().appendingPathExtension(suffix+".png"),completion:done)
        case "archive-observe" where archiveFixture:
            guard let encoded = try? JSONSerialization.data(withJSONObject: ["counts":keys, "read":archiveReadArguments as Any? ?? NSNull(), "preview":archivePreviewArguments as Any? ?? NSNull()]) else { exit(2) }
            web.evaluateJavaScript("window.archiveFixtureAck(\(serial), " + String(decoding: encoded, as: UTF8.self) + ")") { _, error in
                guard error == nil else { print(error as Any); exit(2) }
            }
        case "shortcut-observe" where shortcutFixture:
            guard let encoded = try? JSONSerialization.data(withJSONObject: ["counts":keys, "open":shortcutOpenArguments as Any? ?? NSNull(), "save":shortcutSaveArguments as Any? ?? NSNull(), "advice":shortcutAdviceArguments as Any? ?? NSNull()]) else { exit(2) }
            web.evaluateJavaScript("window.shortcutFixtureAck(\(serial), " + String(decoding: encoded, as: UTF8.self) + ")") { _, error in
                guard error == nil else { print(error as Any); exit(2) }
            }
        case "author-observe" where author != nil:
            guard let encoded = try? JSONSerialization.data(withJSONObject: authorObservation()) else { exit(2) }
            web.evaluateJavaScript("window.authorFixtureAck(\(serial), " + String(decoding: encoded, as: UTF8.self) + ")") { _, error in
                guard error == nil else { print(error as Any); exit(2) }
            }
        case "author-stage" where author != nil:
            authorMilestone = data["stage"] as? String ?? "unknown"
            done()
        case "author-hold-view" where author != nil:
            holdNextAuthorView = true
            done()
        case "author-release-view" where author != nil:
            guard var reply = heldAuthorView else { print("No held author view"); exit(2) }
            heldAuthorView = nil
            stateRevision += 1
            reply["result"] = state()
            receive(reply)
            done()
        case "author-stale-next" where author != nil:
            staleNextAuthorEdit = true
            done()
        case "author-fail-checkpoint" where author != nil:
            failNextAuthorCheckpoint = true
            done()
        case "author-settle" where author != nil:
            if pending == "start-todo", let todo = author?.currentTodo { visitedAuthorTodos.insert(todo) }
            if let review = pendingAuthorReview {
                authorReviewResults.append(review.result)
                authorReviewSourceRevisions[review.result["id"] as! String] = review.sourceRevision
                authorReviewChanged.removeAll { review.scopes.contains($0) }
                staleAuthorReviewScopes = staleAuthorReviewScopes.filter { affected in
                    !review.scopes.contains { authorScopeContains($0, affected) }
                }
                if let completed = review.complete {
                    author?.completedTodo = completed
                    author?.currentTodo = nil
                }
                pendingAuthorReview = nil
            }
            phase = "complete"
            stateRevision += 1
            done()
        case "author-fail-turn" where workSelectionFixture:
            phase = "failed"
            stateRevision += 1
            done()
        default: print("unknown probe command", command); exit(2)
        }
    }
    func authorEdit(_ operation: String, arguments: [String: Any]) -> String? {
        guard var fixture = author else { return "편집할 개요가 없습니다." }
        let before = fixture.document().buffer
        let reason: String?
        if operation == "edit-structured" {
            if staleNextAuthorEdit {
                stateRevision += 1
                staleNextAuthorEdit = false
            }
            if Set(arguments.keys) == ["revision", "state_revision", "change"],
               arguments["revision"] as? Int == revision, arguments["state_revision"] as? Int == stateRevision,
               let change = arguments["change"] as? [String: Any] {
                reason = fixture.edit(change)
            } else { reason = "개요 상태가 변경되었습니다. 현재 초안을 다시 확인하세요." }
        } else if Set(arguments.keys) == ["revision", "buffer"], arguments["revision"] as? Int == revision,
                  let buffer = arguments["buffer"] as? String {
            fixture.rawOverride = nil
            if fixture.document().buffer != buffer { fixture.rawOverride = buffer }
            reason = nil
        } else { reason = "현재 원문을 다시 확인하세요." }
        authorRequests.append(["operation": operation, "arguments": arguments, "accepted": reason == nil])
        if reason == nil {
            author = fixture
            if fixture.document().buffer != before {
                revision += 1
                stateRevision += 1
                authorCheckpointFailed = failNextAuthorCheckpoint
                failNextAuthorCheckpoint = false
                if !authorCheckpointFailed { authorCheckpointBuffer = fixture.document().buffer }
                if workSelectionFixture, let change = arguments["change"] as? [String: Any],
                   let scope = change["key"] as? String {
                    staleAuthorReviewScopes.insert(scope)
                    authorScopeEditRevisions[scope] = revision
                    if !authorReviewChanged.contains(where: { authorScopeContains($0, scope) }) {
                        authorReviewChanged.append(scope)
                    }
                }
            }
        }
        return reason
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.name == "fixture", let data = message.body as? [String:Any] {
            if let next = data["phase"] as? String { phase = next }
            else if sectionFixture || author != nil || inlineRetryFixture || shortcutFixture || archiveFixture || reviewContinuity != nil ||
                        checkingMessageReading { fixtureCommand(data) }
            if data["acceptDialogue"] as? Bool == true { dialogueAccepted = true }
            if data["publishReadingHistory"] as? Bool == true { readingHistory = true }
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
            if archiveFixture {
                reply["state"] = ["workspace":["name":"Synthetic archive", "path":"/archive-fixture", "kind":"archive", "returnPath":"/fixture-v3"],
                                  "session":NSNull(), "sessions":[], "theme":theme, "manuscripts":[]]
            } else {
                reply["state"] = ["workspace": ["name": "The Harbour Ledger", "path": "/fixture", "kind": "writing"],
                                  "session": "harbour-draft", "theme": theme, "manuscripts": scenario == "shortcut-hierarchy" ? ["manuscript/part-01/새,·/chapter.md"] : ["manuscript/chapter-01.md"]]
            }
        case "archive-list" where archiveFixture:
            reply["result"] = ["schema_version":2, "read_only":true, "sessions":[["id":"session_a", "conversations":[
                ["id":"conversation_unknown", "subject":"가운데·점", "status":"active", "event_count":1],
                ["id":"conversation_completed", "subject":"다른 대화", "status":"active", "event_count":1]]]]]
        case "archive-read" where archiveFixture:
            archiveReadArguments = args
            reply["result"] = ["events":[["event_id":"event_a", "sequence":1, "kind":"message", "sender":["kind":"user"],
                "requires_inspection":false, "fields":[["key":"text", "text":"원문 · / › manuscript/part-01/새,·/chapter.md"]]]]]
        case "archive-search" where archiveFixture:
            reply["result"] = ["matches":[["session":"session_a", "conversation":"conversation_unknown", "sequence":1]]]
        case "archive-copy-sources" where archiveFixture:
            reply["result"] = ["paths":["manuscript/part-01/새,·/chapter.md"]]
        case "archive-copy-sessions" where archiveFixture:
            reply["result"] = ["path":"/fixture-v3", "name":"Synthetic destination", "sessions":[["name":"validation", "ready":true]]]
        case "archive-copy-preview" where archiveFixture:
            archivePreviewArguments = args
            reply["result"] = ["source":args["source"] ?? "", "target":args["destination"] ?? "", "destination":args["destination"] ?? "", "session":args["session"] ?? "", "token":"synthetic-preview"]
        case "archive-copy-cancel" where archiveFixture:
            reply["result"] = ["status":"canceled"]
        case "editor-open":
            if shortcutFixture { shortcutOpenArguments = args }
            reply["result"] = ["status": "completed", "document": ["path": args["path"] ?? "core_documents/global_outline.md", "mode": args["mode"] ?? "core_documents/global_outline.md", "text": outline, "sha256": String(repeating: "1", count: 64)]]
        case "editor-save" where shortcutFixture:
            if scenario == "shortcut-hierarchy" &&
                (args["path"] as? String != "manuscript/part-01/새,·/chapter.md" || args["buffer"] as? String != legacyOutline) {
                print("nested document save changed raw path or original buffer"); exit(2)
            }
            shortcutSaveArguments = args
            reply["result"] = ["status":"completed", "document":["path":args["path"] ?? "", "mode":shortcutOpenArguments?["mode"] ?? args["path"] ?? "", "text":args["buffer"] ?? "", "sha256":String(repeating:"2", count:64)]]
        case "advice-provider" where shortcutFixture:
            guard let agent = args["agent"] as? String, !agent.isEmpty else {
                print("invalid advice-provider agent"); exit(2)
            }
            reply["result"] = ["provider":"codex"]
        case "editor-advice-list":
            for index in requests.indices { refreshAdvice(index:index) }
            reply["result"] = ["requests": requests]
        case "editor-advice-start":
            if shortcutFixture { shortcutAdviceArguments = args }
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
            reply["result"] = ["paths": shortcutFixture ? ["manuscript/chapter-01.md"] : [], "specialists": [["id":"execution_specialist","label":"Execution Specialist"]]]
        case "editor-outline":
            if let action = args["operation"] as? String { keys["outline."+action, default:0] += 1 }
            if reviewContinuity != nil, let operation = args["operation"] as? String,
               ["apply-edit", "start-applied-review", "cancel-applied-review", "reevaluate", "cancel-queued-review", "view"].contains(operation) {
                let arguments = args["arguments"] as? [String: Any] ?? [:]
                guard reviewContinuity?.request(operation, args: arguments) == true else {
                    print("unexpected review continuity request", operation, arguments); exit(2)
                }
                reply["result"] = state()
                receive(reply)
                return
            }
            switch args["operation"] as? String {
            case "start":
                if scenario == "outline-sections-recovery" { recovering = true }
                if workSelectionFixture {
                    let arguments = args["arguments"] as? [String: Any] ?? [:]
                    guard arguments["item_review"] as? Bool == true, arguments["auto_continue"] as? Bool == true else {
                        print("missing WebKit item review or automatic continuation opt-in"); exit(2)
                    }
                }
                if reviewContinuity != nil, (args["arguments"] as? [String: Any])?["separate_review"] as? Bool != true {
                    print("missing WebKit separate review opt-in", args); exit(2)
                }
                reply["result"] = state()
            case "preview": preview = true; reply["result"] = state()
            case "document":
                let arguments = args["arguments"] as? [String:Any] ?? [:]
                let source = arguments["source"] as? String ?? "draft"
                var document: [String: Any] = ["buffer": source == "draft" || source == "recovered" ? draftBuffer ?? outline : outline,
                                               "revision": revision, "state_revision": stateRevision]
                if source == "draft" {
                    let projection = author?.document()
                    let available = projection != nil && author?.rawOverride == nil
                    if let projection { document["buffer"] = projection.buffer }
                    document["structured_editor"] = ["available": available,
                        "reason": available ? NSNull() as Any : author == nil ? "기존 개요 형식입니다." : AuthorFixture.fallbackReason,
                        "problem_scope": available ? NSNull() as Any : "overall",
                        "revision": revision, "state_revision": stateRevision, "nodes": projection?.nodes ?? []]
                    if let fixture = reviewContinuity {
                        document["buffer"] = fixture.draft(outline)
                        document["revision"] = fixture.revision
                        document["state_revision"] = fixture.stateRevision
                    }
                }
                reply["result"] = document
            case let operation? where author != nil && ["edit-structured", "edit"].contains(operation):
                let arguments = args["arguments"] as? [String: Any] ?? [:]
                if let reason = authorEdit(operation, arguments: arguments) {
                    reply["ok"] = false
                    reply["error"] = reason
                } else { reply["result"] = state() }
            case "start-todo" where author != nil:
                let arguments = args["arguments"] as? [String: Any] ?? [:]
                guard Set(arguments.keys) == ["revision", "state_revision", "todo_id"],
                      arguments["revision"] as? Int == revision, arguments["state_revision"] as? Int == stateRevision,
                      let todo = arguments["todo_id"] as? String,
                      author?.todos.contains(where: { $0["id"] as? String == todo }) == true else {
                    print("invalid fixture work start", arguments); exit(2)
                }
                author?.currentTodo = todo
                author?.paused = false
                if visitedAuthorTodos.contains(todo) {
                    phase = "complete"
                    pending = nil
                } else {
                    firstAuthorTurns.append(todo)
                    phase = "pending"
                    pending = "start-todo"
                }
                stateRevision += 1
                reply["result"] = state()
            case let operation? where author != nil && ["finish-work", "resume-work"].contains(operation):
                let arguments = args["arguments"] as? [String: Any] ?? [:]
                guard arguments["revision"] as? Int == revision, arguments["state_revision"] as? Int == stateRevision else {
                    print("invalid fixture pause/resume", arguments); exit(2)
                }
                author?.paused = operation == "finish-work"
                stateRevision += 1
                reply["result"] = state()
            case "retry-checkpoint" where author != nil:
                let arguments = args["arguments"] as? [String: Any] ?? [:]
                guard authorCheckpointFailed, Set(arguments.keys) == ["revision", "state_revision"],
                      arguments["revision"] as? Int == revision, arguments["state_revision"] as? Int == stateRevision else {
                    print("invalid fixture checkpoint retry", arguments); exit(2)
                }
                authorCheckpointFailed = false
                authorCheckpointBuffer = author?.document().buffer
                reply["result"] = state()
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
            case "resolve-recovery" where sectionFixture:
                recovering = false
                preview = true
                reply["result"] = state()
            case "close" where sectionFixture:
                reply["result"] = ["closed":true]
            case let operation? where workSelectionFixture && ["guide", "discuss", "reject-edit", "review-items"].contains(operation):
                let arguments = args["arguments"] as? [String: Any] ?? [:]
                authorPlotRequests.append(["operation": operation, "arguments": arguments])
                if operation == "review-items" {
                    let current = author?.todos.first { $0["id"] as? String == author?.currentTodo }
                    let related = current?["related_sections"] as? [String] ?? []
                    let choosingCurrent = arguments["mode"] as? String == "current"
                    let scopes = choosingCurrent ? related : authorReviewChanged
                    guard !scopes.isEmpty else { print("empty fixture item review"); exit(2) }
                    if choosingCurrent {
                        // An affected record group can remain pending after its individual fields are reviewed.
                        let broader = AuthorFixture.group
                        authorReviewChanged.removeAll { authorScopeContains(broader, $0) }
                        authorReviewChanged.insert(broader, at: 0)
                        staleAuthorReviewScopes.insert(broader)
                    }
                    let items = scopes.map { ["scope": $0, "coverage": "complete", "summary": "개선 방향 · 대목 확인 " + $0] }
                    let result: [String: Any] = [
                        "id": "fixture-review-\(authorReviewResults.count + 1)", "message": "항목 검토 결과",
                        "items": items, "current": related, "current_todo_id": (author?.currentTodo as Any?) ?? NSNull(),
                        "relationship": related.count > 1 ? ["coverage": "complete", "summary": "목표와 결말의 관계 확인"] as Any : NSNull()
                    ]
                    let complete = !related.isEmpty && related.allSatisfy(scopes.contains) ? author?.currentTodo : nil
                    pendingAuthorReview = (result, scopes, complete, revision)
                } else if operation == "reject-edit" {
                    authorProposalStatus = "rejected"
                }
                phase = "pending"
                pending = operation == "reject-edit" ? "follow-up" : operation
                stateRevision += 1
                reply["result"] = state()
            case "retry-request" where inlineRetryFixture:
                guard let arguments = args["arguments"] as? [String: Any],
                      Set(arguments.keys) == ["revision", "state_revision", "retry_id"],
                      arguments["revision"] as? Int == revision,
                      arguments["state_revision"] as? Int == stateRevision,
                      arguments["retry_id"] as? String == inlineRetryID, inlineRetryArguments == nil else {
                    print("invalid or duplicate inline retry", args); exit(2)
                }
                inlineRetryArguments = arguments
                pending = "guide"
                phase = "pending"
                reply["result"] = state()
            case "reevaluate", "guide", "propose":
                if checkingMessageReading {
                    let arguments = args["arguments"] as? [String: Any]
                    readingQuestion = arguments?["answer"] as? String ?? ""
                }
                if checkingDialogue || author != nil { phase = "pending"; tick = 0; dialogueAccepted = false }
                pending = args["operation"] as? String
                reply["result"] = state()
            case "view":
                tick += 1
                if inlineRetryFixture, inlineRetryArguments != nil {
                    phase = "complete"
                }
                if holdNextAuthorView {
                    holdNextAuthorView = false
                    heldAuthorView = reply
                    return
                }
                reply["result"] = state()
            case "close":
                pending = nil; phase = "pending"; preview = false
                reply["result"] = ["closed":true]
            default: print("unhandled outline request", args); exit(2)
            }
        case "editor-outline-reading":
            guard args["group_id"] as? String == "plot-fixture-group", let incoming = args["state"] else {
                print("invalid fixture reading state request", args); exit(2)
            }
            if incoming is NSNull {
                keys["outline-reading.load", default: 0] += 1
                reply["result"] = ["state": readingState as Any? ?? NSNull()]
            } else if let snapshot = incoming as? [String: Any],
                      ["unread", "anchor", "width"].allSatisfy({ snapshot[$0] != nil }),
                      Set(snapshot.keys).isSubset(of: ["unread", "anchor", "width", "review"]),
                      snapshot["unread"] is [String],
                      snapshot["review"] == nil || (snapshot["review"] as? [String: Any]).map({
                          Set($0.keys) == ["unread", "anchor"] && $0["unread"] is [String]
                      }) == true {
                keys["outline-reading.save", default: 0] += 1
                readingState = snapshot
                reply["result"] = ["saved": true]
            } else {
                print("invalid fixture reading snapshot", args); exit(2)
            }
        case "editor-outline-dialogue":
            if let fixture = reviewContinuity {
                reply["result"] = ["turns": fixture.history(), "next_cursor": NSNull()]
            } else if inlineRetryFixture {
                var turns: [[String: Any]] = [
                    ["id": inlineRetryFailedRecord, "text": "The original failed question.",
                     "response": NSNull(), "error": inlineRetryError, "accepted": true,
                     "state": "failed", "phase": "outline_guide", "work_key": "scope:overall"]
                ]
                if phase == "complete" {
                    turns.insert(["id": inlineRetryCompletedRecord, "text": NSNull(), "response": inlineRetryResponse,
                                  "accepted": true, "state": "completed", "phase": "outline_guide",
                                  "work_key": "scope:overall"], at: 0)
                }
                reply["result"] = ["turns": turns, "next_cursor": NSNull()]
            } else if checkingDialogue && !scenario.hasSuffix("-empty") && !scenario.hasSuffix("-history-error") {
                guard args["group_id"] as? String == "plot-fixture-group" else { print("wrong history group", args); exit(2) }
                let olderPage = args["before"] as? String == "older-page"
                let numbers = olderPage ? [4, 3, 2, 1] : [9, 8, 7, 6, 5]
                var turns: [[String:Any]] = numbers.map { number in
                    ["id":"history-\(number)", "text":number == 6 ? NSNull() as Any : "History question \(number)",
                     "response":number == 2 ? NSNull() as Any : "History answer \(number)",
                     "accepted":true, "state":number == 2 ? "failed" : "completed"]
                }
                if checkingMessageReading && readingHistory && !olderPage {
                    let restored = readingResponses.reversed().map { response -> [String: Any] in
                        let record = response["record_id"] as! String
                        return ["id": record, "phase": response["phase"]!, "response": response["response"]!,
                                "response_metadata": response["response_metadata"]!,
                                "text": record == "reading-1" ? readingQuestion as Any : NSNull(),
                                "accepted": true, "state": "completed", "plot_accepted": true]
                    }
                    turns.insert(contentsOf: restored, at: 0)
                    keys["outline-reading.history-merge", default: 0] += 1
                }
                reply["result"] = ["turns":turns, "next_cursor":olderPage ? NSNull() as Any : "older-page"]
                if olderPage && scenario.hasSuffix("-late") && !didHoldDialogueHistory {
                    didHoldDialogueHistory = true
                    heldHistoryReply = reply
                    return
                }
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
    func finishObservations(_ value: Any) {
        guard let observations = value as? [String: Any] else {
            print("invalid observations", value); exit(2)
        }
        var evidence: [String: Any] = ["observations": observations, "bridge_requests": keys]
        if inlineRetryFixture {
            guard let arguments = inlineRetryArguments, keys["outline.retry-request"] == 1,
                  keys["outline.guide"] == nil, keys["outline.reevaluate"] == nil else {
                print("unexpected inline retry requests", keys); exit(2)
            }
            evidence["retry_arguments"] = arguments
        }
        if let fixture = reviewContinuity, !scenario.hasSuffix("-live-input") {
            let cancel = scenario.hasSuffix("-cancel")
            let three = scenario.hasSuffix("-three")
            guard keys["outline.apply-edit"] == (cancel ? 1 : three ? 3 : 2), fixture.focusedRuns == (cancel ? 0 : 1),
                  keys["outline.start-applied-review", default: 0] == (cancel || three ? 0 : 1),
                  keys["outline.reevaluate", default: 0] == (three ? 0 : 1),
                  keys["outline.cancel-queued-review", default: 0] == (cancel || three ? 0 : 1),
                  keys["outline.cancel-applied-review", default: 0] == (cancel ? 1 : 0), fixture.wholeRuns == 0,
                  keys["outline.submit-reply", default: 0] == 0, keys["outline.start-todo", default: 0] == 0 else {
                print("unexpected review continuity bridge requests", keys); exit(2)
            }
        }
        guard let json = try? JSONSerialization.data(withJSONObject: evidence, options: [.prettyPrinted, .sortedKeys]) else {
            print("invalid observations", value); exit(2)
        }
        do { try json.write(to: output.deletingPathExtension().appendingPathExtension("json")) }
        catch { print(error); exit(2) }
        capture(to: output) { exit(0) }
    }
    private var authorScript: String { #"""
        const q = selector => document.querySelector(selector);
        const find = (attribute, value, container = document) =>
            [...container.querySelectorAll(`[${attribute}]`)].find(item => item.getAttribute(attribute) === value);
        const visible = item => Boolean(item && !item.closest('[hidden]') && item.getBoundingClientRect().width &&
            item.getBoundingClientRect().height && getComputedStyle(item).visibility !== 'hidden');
        function assert(condition, message) { if (!condition) throw new Error(message); }
        const frame = () => new Promise(resolve => {
            const fallback = setTimeout(resolve, 50);
            requestAnimationFrame(() => { clearTimeout(fallback); resolve(); });
        });
        async function until(predicate, description) {
            const deadline = performance.now() + 4000;
            do {
                const value = await predicate();
                if (value) return value;
                await new Promise(resolve => setTimeout(resolve, 25));
            } while (performance.now() < deadline);
            throw new Error(`Timed out: ${description}; ${document.body.innerText.slice(-800)}`);
        }
        let serial = 0;
        const awaiting = new Map();
        window.authorFixtureAck = (id, observation) => {
            const finish = awaiting.get(id);
            awaiting.delete(id);
            finish?.(observation);
        };
        const command = (command, details = {}) => new Promise(resolve => {
            const id = ++serial;
            awaiting.set(id, resolve);
            window.webkit.messageHandlers.fixture.postMessage({command, serial: id, ...details});
        });
        const observe = () => command('author-observe');
        const milestone = stage => command('author-stage', {stage});
        const requests = count => until(async () => {
            const stage = await observe();
            return stage.requests.length >= count && stage;
        }, `${count} author requests`);
        const check = (stage, index, expected, accepted = true) => {
            const request = stage.requests[index];
            assert(request?.operation === 'edit-structured' && request.accepted === accepted &&
                Object.keys(request.arguments).sort().join(',') === 'change,revision,state_revision' &&
                Object.entries(expected).every(([key, value]) => request.arguments.change[key] === value) &&
                Object.keys(request.arguments.change).length === Object.keys(expected).length,
                `Unexpected structured request ${index}: ${JSON.stringify(request)}`);
        };
        const action = name => find('data-outline-action', name);
        const tab = name => find('data-outline-view', name);
        const row = key => find('data-outline-editor-key', key);
        const field = key => find('data-outline-field-key', key);
        const todo = id => find('data-outline-todo-id', id);
        const editor = q('#outline-structured-editor'), scroll = q('#outline-structured-scroll');
        const composerReady = () => !q('#outline-reply').disabled && !q('#outline-reply').readOnly;
        const raw = q('#outline-draft'), banner = q('#outline-scope-banner');
        const related = q('#outline-related-toggle'), relatedTargets = q('#outline-related-targets');
        const group = 'characters/r:character:', lead = group + '가 › 나', other = group + '다~1~0라';
        const goal = lead + '/f:goal', motivation = other + '/f:motivation', ending = 'ending/f:destination';
        const theme = 'intent/f:theme', unsent = q('#outline-editor-unsent');
        const checks = [], geometry = {};
        let inspected = 0;
        async function expect(change, accepted = true) {
            const stage = await requests(inspected + 1);
            assert(stage.requests.length === inspected + 1, 'A single operation sent multiple author requests');
            check(stage, inspected++, change, accepted);
            return stage;
        }
        async function expectRaw(value) {
            const stage = await requests(inspected + 1);
            const request = stage.requests[inspected++];
            assert(stage.requests.length === inspected && request.operation === 'edit' && request.accepted &&
                request.arguments.buffer === value && stage.buffer === value, 'Raw edit did not send the exact shared buffer');
            return stage;
        }
        const click = item => {
            assert(visible(item) && !item.disabled, `Missing/disabled visible control ${item?.outerHTML}`);
            item.click();
        };
        async function choose(name) {
            if (!visible(action(name))) click(action('more'));
            click(await until(() => visible(action(name)) && action(name), name));
        }
        async function openHelp() {
            await until(() => visible(q('#editor-tools')) && q('#core-choices [aria-current="page"]'), 'editor ready');
            if (scenario === 'outline-work-selection') {
                assert(q('#editor-file').title === '파일 (Ctrl+X / F10)' &&
                    q('#editor-documents').title === '문서 (Ctrl+G / F2)' &&
                    q('#editor-tools').title === '도구 (Ctrl+R / F8)' &&
                    q('#editor-documents').getAttribute('aria-keyshortcuts') === 'Control+G F2',
                    'Shortcut tooltips or machine-readable shortcuts changed unexpectedly');
            }
            click(q('#editor-tools'));
            const item = await until(() => [...q('#editor-dropdown').querySelectorAll('button')]
                .find(button => button.textContent.trim() === '전체 개요 작성' && visible(button)), 'Korean Outline Help action');
            click(item);
            await until(() => q('#outline-help').open && !action('close').disabled, 'open Outline Help');
        }
        async function pane(name) {
            const panel = {draft: 'document', guide: 'plot', todo: 'todo'}[name];
            const target = q(`#outline-${panel}-panel`);
            if (!visible(target) && visible(tab(name))) click(tab(name));
            await until(() => visible(target), `${name} pane`);
        }
        function input(key, value, composing = false) {
            const item = field(key);
            assert(visible(item) && !item.readOnly && !item.disabled, `Uneditable ${key}`);
            item.focus();
            item.value = value;
            item.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'insertText', data: value, isComposing: composing}));
            return item;
        }
        function inScroll(item) {
            if (!visible(item)) return false;
            const box = item.getBoundingClientRect(), viewport = scroll.getBoundingClientRect();
            return box.bottom > viewport.top + 1 && box.top < viewport.bottom - 1;
        }
        function scope(kind, key) {
            return visible(banner) && banner.dataset.outlinePrimaryKind === kind && banner.dataset.outlinePrimaryKey === key;
        }
        function noCompositionWarning() {
            assert(!q('#outline-status').textContent.includes('계속하기 전에 개요 작성을 마치세요.'),
                'Implicit Plot refresh reported an author action during composition');
        }
        function box(item) {
            const {left, top, right, bottom, width, height} = item.getBoundingClientRect();
            return {left, top, right, bottom, width, height};
        }
        const near = (actual, expected, allowance = 1) => Math.abs(actual - expected) <= allowance;
        const sameLine = (a, b) => a.top < b.bottom && b.top < a.bottom;
        function fieldBox(key) {
            const control = field(key), parent = row(key);
            const label = control?.labels?.[0] || parent?.querySelector('label');
            assert(label && label.textContent.trim(), `No associated field label: ${key}`);
            const fieldRect = box(control), labelRect = box(label), rowRect = box(parent);
            const fieldStyle = getComputedStyle(control), labelStyle = getComputedStyle(label);
            const vertical = getComputedStyle(parent, '::before'), horizontal = getComputedStyle(parent, '::after');
            const marker = parent.querySelector('.outline-editor-marker');
            const markerRect = visible(marker) ? box(marker) : null;
            const fieldStart = markerRect?.top ?? fieldRect.top + parseFloat(fieldStyle.paddingTop) + parseFloat(fieldStyle.borderTopWidth);
            const labelStart = labelRect.top + parseFloat(labelStyle.paddingTop) + parseFloat(labelStyle.borderTopWidth);
            assert(Math.abs(fieldStart - labelStart) <= 5 && labelRect.right <= fieldRect.left + 1,
                `Field label and top of value column do not align: ${key} (${labelStart}, ${fieldStart})`);
            assert(rowRect.height >= 44 && fieldRect.bottom <= rowRect.bottom + 1,
                `Field exceeds its row: ${key}`);
            assert(parseFloat(fieldStyle.lineHeight) === 23, `Unexpected authored line height: ${key}`);
            const gap = fieldRect.left - labelRect.right;
            const divider = rowRect.left + parseFloat(getComputedStyle(parent).borderLeftWidth) + parseFloat(vertical.left);
            assert(near(labelRect.width, 112) && near(gap, 24) && near(divider - labelRect.right, 12) &&
                near(fieldRect.left - divider - parseFloat(vertical.width), 12),
                `Incorrect label width, value gap or divider alignment: ${key} (${labelRect.width}, ${gap}, ${divider})`);
            assert(vertical.width === '1px' && horizontal.height === '1px' &&
                vertical.backgroundColor === horizontal.backgroundColor && horizontal.backgroundColor !== 'rgba(0, 0, 0, 0)' &&
                parseFloat(vertical.height) >= rowRect.height - 10 && parseFloat(horizontal.width) > rowRect.width - 28,
                'Column/row separators do not extend with the field');
            return {row: rowRect, label: labelRect, value: fieldRect, marker: markerRect, gap, divider, line: parseFloat(fieldStyle.lineHeight),
                horizontal: {height: horizontal.height, width: horizontal.width, color: horizontal.backgroundColor},
                vertical: {width: vertical.width, height: vertical.height, color: vertical.backgroundColor}};
        }
        function placeholderColors(control) {
            const canvas = document.createElement('canvas');
            canvas.width = canvas.height = 1;
            const paint = canvas.getContext('2d');
            const pixel = () => [...paint.getImageData(0, 0, 1, 1).data].slice(0, 3);
            const palette = getComputedStyle(control);
            const token = name => {
                paint.clearRect(0, 0, 1, 1);
                paint.fillStyle = palette.getPropertyValue(name).trim();
                paint.fillRect(0, 0, 1, 1);
                return pixel();
            };
            const foreground = token('--subtle'), surface = token('--surface');
            paint.clearRect(0, 0, 1, 1);
            const backgrounds = [];
            for (let node = control; node; node = node.parentElement) backgrounds.unshift(getComputedStyle(node).backgroundColor);
            for (const color of backgrounds) {
                paint.fillStyle = color;
                paint.fillRect(0, 0, 1, 1);
            }
            const background = pixel();
            const linear = value => value <= 10 ? value / 3294.6 : ((value / 255 + 0.055) / 1.055) ** 2.4;
            const luminance = ([red, green, blue]) => 0.2126 * linear(red) + 0.7152 * linear(green) + 0.0722 * linear(blue);
            const tones = [luminance(foreground), luminance(background)].sort((a, b) => b - a);
            const contrast = (tones[0] + 0.05) / (tones[1] + 0.05);
            assert(control.placeholder && contrast >= (expectedTheme === 'light' ? 5.2 : 4.5) &&
                background.every((value, index) => near(value, surface[index])),
                `Empty-field placeholder colors or contrast differ from theme tokens: ${foreground} / ${background} (${contrast})`);
            return {foreground, background, contrast, bounds: box(control)};
        }
        function relatedLayout(links) {
            const container = box(relatedTargets), toggle = box(related);
            const scope = box(q('#outline-primary-scope')), jump = box(q('#outline-primary-jump'));
            const [first, second] = links.map(box);
            assert(sameLine(scope, jump), 'Scope and primary jump do not share the first row');
            assert(expectedWidth === 650 ? toggle.top >= Math.max(scope.bottom, jump.bottom) - 1 : sameLine(scope, toggle),
                `Related toggle placement differs at ${expectedWidth}px`);
            assert(near(first.top, second.top) && near(first.width, second.width) && first.right < second.left &&
                first.left >= container.left - 1 && second.right <= container.right + 1 && container.top >= toggle.bottom - 1,
                `Related path buttons are not paired below the toggle at ${expectedWidth}px`);
            const borders = links.map(link => {
                const style = getComputedStyle(link);
                assert(style.borderTopWidth === '1px' && style.borderTopStyle !== 'none' &&
                    style.borderTopColor !== 'transparent' && style.borderTopColor !== 'rgba(0, 0, 0, 0)' &&
                    link.scrollWidth <= link.clientWidth + 1 && link.scrollHeight <= link.clientHeight + 1,
                    'Related path lacks a visible border or its text overflows');
                return {width: style.borderTopWidth, color: style.borderTopColor};
            });
            return {scope, jump, toggle, container, links: [first, second], borders};
        }
        async function recordAction(key, name) {
            assert(visible(row(key)), `Missing visible record owner: ${key}`);
            const control = () => find('data-outline-record-action', name, row(key));
            if (!visible(control())) click(find('data-outline-record-action', 'manage', row(key)));
            click(await until(() => visible(control()) && !control().disabled && control(), `${name} ${key}`));
        }
        async function recordForm(title, confirm) {
            await until(() => visible(q('#outline-record-form')), 'record confirmation');
            if (title !== undefined) {
                const control = q('#outline-record-title');
                assert(visible(control), 'title entry missing');
                control.value = title;
                control.dispatchEvent(new Event('input', {bubbles: true}));
            }
            const selector = confirm ? '#outline-record-confirm' : '#outline-record-cancel';
            click(await until(() => visible(q(selector)) && !q(selector).disabled && q(selector), 'record form available'));
        }
        const recordDialog = () => q('#outline-record-form')?.closest('dialog');
        async function checkRecordModal(kind) {
            const modal = await until(() => recordDialog()?.open && recordDialog(), `${kind} modal open`);
            const rect = box(modal);
            const title = q('#outline-record-title');
            const focus = await until(() => modal.contains(document.activeElement) && visible(document.activeElement) && document.activeElement,
                `${kind} modal owns visible focus`);
            const accessibleName = modal.getAttribute('aria-label') ||
                (modal.getAttribute('aria-labelledby') || '').split(/\s+/).map(id => document.getElementById(id)?.textContent).join(' ');
            assert(modal.matches(':modal') && accessibleName.trim() &&
                near(rect.left + rect.right, innerWidth, 2) && near(rect.top + rect.bottom, innerHeight, 2) &&
                rect.left >= 12 && rect.right <= innerWidth - 12 && rect.top >= 12 && rect.bottom <= innerHeight - 12 &&
                (expectedWidth !== 1360 || near(rect.width, 440)), `Uncentered or inaccessible record modal: ${kind}`);
            assert(kind === 'delete' ? !visible(title) && focus === q('#outline-record-cancel') : visible(title) && focus === title,
                `Unexpected initial focus in ${kind} modal`);
            const behind = action('close'), target = box(behind);
            behind.focus();
            const hit = document.elementFromPoint((target.left + target.right) / 2, (target.top + target.bottom) / 2);
            assert(document.activeElement === focus && hit !== behind && !behind.contains(hit) && q('#outline-help').open,
                'A background Outline Help action receives focus or pointer hits while the record modal is open');
            geometry[`record-${kind}`] = {rect, accessibleName, focus: focus.id, backdropHit: hit?.id || null};
            if (kind === 'add') {
                await command('key', {code: 48, characters: String.fromCharCode(9)});
                await until(() => modal.contains(document.activeElement) && document.activeElement !== focus && visible(document.activeElement),
                    'Tab stays inside the record modal');
                focus.focus();
            }
            await command('snapshot', {suffix: `record-${kind}`});
        }
        async function tinyLayout() {
            async function reach(control, description) {
                control.scrollIntoView({block: 'center', inline: 'nearest'});
                return until(() => {
                    const bounds = box(control);
                    const x = (bounds.left + bounds.right) / 2;
                    const top = Math.max(0, bounds.top), bottom = Math.min(innerHeight, bounds.bottom);
                    return top < bottom && [0.15, 0.5, 0.85].some(fraction =>
                        control.contains(document.elementFromPoint(x, top + (bottom - top) * fraction))) && bounds;
                }, `tiny reachable ${description}`);
            }
            const toggle = q('#outline-section-toggle');
            await reach(toggle, 'status control');
            click(toggle);
            assert(toggle.getAttribute('aria-expanded') === 'true', 'Tiny status did not open');
            const first = q('#outline-section-states [data-outline-section]');
            const status = await reach(first, 'expanded status row');
            await command('snapshot', {suffix: 'tiny-status'});
            const draft = await reach(field(goal), 'authored draft field');
            await command('snapshot', {suffix: 'tiny-draft'});
            const close = await reach(action('close'), 'footer Close action');
            assert((await observe()).requests.length === 0, 'Tiny view navigation authored the draft');
            return {checks: ['AC-93/99 tiny status, authored draft and footer are reachable'], dimensions: [innerWidth, innerHeight],
                theme: expectedTheme, geometry: {status, draft, close}};
        }

        await milestone('open');
        await openHelp();
        await pane('draft');
        await until(() => visible(editor) && visible(field(goal)), 'document-style default');
        await milestone('fonts');
        const fonts = await Promise.race([document.fonts.ready.then(() => 'ready'),
            new Promise(resolve => setTimeout(() => resolve('loading'), 800))]);
        await milestone(`initial geometry; fonts ${fonts}`);
        assert(innerWidth === expectedWidth && innerHeight === expectedHeight &&
            document.documentElement.dataset.theme === expectedTheme, 'Unexpected fixture viewport or theme');
        if (scenario === 'outline-structured-small') return await tinyLayout();
        if (scenario === 'outline-structured-editor') {
            const review = q('#outline-section-review'), toggle = q('#outline-section-toggle');
            const content = q('#outline-section-content'), area = q('#outline-working-area');
            const px = value => parseFloat(value) || 0;
            async function collapsedGeometry(label) {
                await frame(); await frame();
                assert(visible(review) && visible(toggle) && content.hidden && toggle.getAttribute('aria-expanded') === 'false',
                    `${label}: structured review is not collapsed`);
                const style = getComputedStyle(area), reviewStyle = getComputedStyle(review), buttonStyle = getComputedStyle(toggle);
                const children = [...area.children].filter(child => getComputedStyle(child).display !== 'none');
                const reviewChildren = [...review.children].filter(child => getComputedStyle(child).display !== 'none');
                assert(reviewChildren.length === 1 && reviewChildren[0] === toggle && children.includes(editor) && children.includes(review),
                    `${label}: unexpected visible structured layout children`);
                const fixed = children.filter(child => child !== editor && child !== review)
                    .reduce((sum, child) => sum + child.getBoundingClientRect().height, 0);
                const margins = children.reduce((sum, child) => {
                    const css = getComputedStyle(child);
                    return sum + px(css.marginTop) + px(css.marginBottom);
                }, 0);
                const insets = px(style.paddingTop) + px(style.paddingBottom) + px(style.borderTopWidth) + px(style.borderBottomWidth);
                const gaps = px(style.rowGap) * Math.max(0, children.length - 1);
                const available = area.getBoundingClientRect().height - insets - fixed - margins - gaps;
                const natural = toggle.getBoundingClientRect().height + px(buttonStyle.marginTop) + px(buttonStyle.marginBottom) +
                    px(reviewStyle.paddingTop) + px(reviewStyle.paddingBottom) + px(reviewStyle.borderTopWidth) + px(reviewStyle.borderBottomWidth);
                const actual = {available, natural, review: review.getBoundingClientRect().height,
                    draft: editor.getBoundingClientRect().height, fixed, margins, insets, gaps};
                geometry[label] = actual;
                assert(available > 0 && Math.abs(actual.review - natural) <= 1 &&
                    Math.abs(actual.draft - (available - actual.review)) <= 1,
                    `${label}: structured collapsed geometry ${JSON.stringify(actual)}`);
            }
            await collapsedGeometry('structured-initial-collapsed');
            const initialValue = field(goal).value;
            click(toggle);
            await until(() => toggle.getAttribute('aria-expanded') === 'true', 'structured review expanded');
            click(toggle);
            await until(() => toggle.getAttribute('aria-expanded') === 'false', 'structured review recollapsed');
            await collapsedGeometry('structured-recollapsed');
            assert(field(goal).value === initialValue && (await observe()).requests.length === 0,
                'Structured review toggle changed or submitted authored content');
            checks.push('AC-93 structured collapsed natural height and draft remainder');
        }
        if (scenario === 'outline-work-selection') {
            await milestone('selection, first-turn failure, retry and return');
            await pane('todo');
            const active = id => todo(id)?.hasAttribute('data-current');
            const plot = () => observe().then(snapshot => snapshot.plot_requests);
            const first = () => observe().then(snapshot => snapshot.first_turns);
            const reply = q('#outline-reply'), target = q('#outline-opinion-target');
            const review = q('#outline-item-review');
            async function enterReviewArea() {
                const compact = q('[data-outline-view=review]');
                click(visible(compact) ? compact : q('#outline-review-tab'));
                await until(() => visible(q('#outline-review-panel')), 'review area');
            }
            const evidenceControls = () => [...q('#outline-todo-evidence-entries').querySelectorAll('button')];
            function evidenceStates(expected, stage) {
                const controls = evidenceControls();
                assert(controls.length === expected.length && controls.every((control, index) => {
                    const quote = document.getElementById(control.getAttribute('aria-controls'));
                    return visible(control) && quote && quote.hidden === !expected[index] &&
                        control.getAttribute('aria-expanded') === String(expected[index]);
                }), `Unexpected evidence disclosure: ${stage}`);
                return controls;
            }
            function typeReply(value) {
                reply.focus();
                reply.value = value;
                reply.dispatchEvent(new InputEvent('input', {bubbles: true, data: value, inputType: 'insertText'}));
            }
            function keyReply(key, options = {}) {
                return reply.dispatchEvent(new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true, ...options}));
            }
            const suggested = todo('fixture-active'), otherTodo = todo('fixture-idle');
            assert(visible(suggested) && visible(otherTodo) &&
                !q('#outline-todo-list [data-recommended], #outline-todo-list [data-current], #outline-todo-list [aria-pressed=true]') &&
                !suggested.textContent.includes('추천'), 'Recommendation marked or selected an open TODO');
            const suggestedStyle = getComputedStyle(suggested), otherStyle = getComputedStyle(otherTodo);
            assert(['color', 'backgroundColor', 'borderColor', 'fontWeight'].every(key => suggestedStyle[key] === otherStyle[key]),
                'Recommendation changed the TODO row appearance');
            await pane('guide');
            const initialWork = await observe();
            assert(q('#outline-focus').textContent.trim() === '현재 작업 없음' &&
                !visible(q('#outline-selected-target')) && !q('#outline-recommended, #outline-recommendation-reason') &&
                !visible(action('start-recommended')) && !visible(q('[data-outline-todo-action=start]')),
                'Initial recommendation appeared in the dialogue or exposed a start action');
            assert(!initialWork.current_todo_id && !initialWork.first_turns.length && !initialWork.plot_requests.length &&
                !initialWork.counts['outline.start-todo'] && !initialWork.counts['outline.reevaluate'] && !visible(q('#outline-composer-pending')),
                'Opening started a provider request before the author selected a task');
            await pane('todo');
            click(todo('fixture-active'));
            await until(() => active('fixture-active'), 'first click selects current work');
            const activeHeading = q('#outline-focus').textContent;
            assert(activeHeading.includes('현재 작업') && activeHeading.includes('첫 인물의 목표 정리') &&
                !activeHeading.includes(' · '), 'Current work heading lost its task or retained the separator');
            assert(q('#outline-todo-related').textContent ===
                '관련: 주요 인물 › 인물 › 가 › 나 › 목표, 주요 인물 › 인물 › 다/~라 › 동기, 결말 › 도달점',
                'Related work labels lost their spacing, order, or comma separators');
            await command('snapshot', {suffix:'accepted'});
            await command('author-settle');
            await until(composerReady, 'ready for a reply');
            assert(action('guide').disabled, 'Empty normal composer should not send');
            await pane('todo');
            await milestone('selected work evidence and independent collapse');
            const [firstEvidence, secondEvidence] = evidenceStates([false, false], 'first visit to A');
            const sourceName = control => control.querySelector('.outline-todo-evidence-source').textContent;
            assert(q('#outline-todo-reason').textContent === '작업 근거를 확인합니다.' &&
                sourceName(firstEvidence).endsWith('가 › 나 › 목표') && sourceName(firstEvidence) === sourceName(secondEvidence),
                'The reason or shared source label was lost');
            const beforeEvidence = await observe();
            click(firstEvidence);
            evidenceStates([true, false], 'expand the first quote');
            click(secondEvidence);
            evidenceStates([true, true], 'expand the second quote without collapsing the first');
            assert([firstEvidence, secondEvidence].map(control => document.getElementById(control.getAttribute('aria-controls')).textContent)
                .join('\n') === '항구의 기록을 지킨다.\n폭풍이 오기 전 등대를 살핀다.', 'Evidence changed the exact quotes');
            click(firstEvidence);
            evidenceStates([false, true], 'collapse only the first quote');
            const afterEvidence = await observe();
            assert(active('fixture-active') && todo('fixture-active').getAttribute('aria-pressed') === 'true' &&
                afterEvidence.buffer === beforeEvidence.buffer && afterEvidence.checkpoint === beforeEvidence.checkpoint &&
                afterEvidence.current_todo_id === beforeEvidence.current_todo_id &&
                afterEvidence.revision === beforeEvidence.revision && afterEvidence.state_revision === beforeEvidence.state_revision &&
                afterEvidence.counts['outline.start-todo'] === beforeEvidence.counts['outline.start-todo'] &&
                afterEvidence.counts['outline.decide-todo'] === beforeEvidence.counts['outline.decide-todo'] &&
                afterEvidence.plot_requests.length === beforeEvidence.plot_requests.length, 'Evidence issued a work or content action');
            click(todo('fixture-idle'));
            await until(() => active('fixture-idle'), 'explicitly selected different work');
            await command('author-fail-turn');
            await pane('guide');
            await until(() => visible(action('retry-start-todo')) && active('fixture-idle'), 'failed first turn keeps its selection');
            click(action('retry-start-todo'));
            await until(async () => (await first()).length === 3, 'explicit first-turn retry');
            await command('author-settle');
            await until(composerReady, 'retry settled');
            await pane('todo');
            const [legacyEvidence] = evidenceStates([false], 'B does not inherit A expansion');
            click(legacyEvidence);
            evidenceStates([true], 'expand legacy evidence');
            assert(document.getElementById(legacyEvidence.getAttribute('aria-controls')).textContent === '항구를 떠난다.',
                'The legacy evidence lost its full text');
            click(todo('fixture-active'));
            await until(() => active('fixture-active') && composerReady(), 'return restores current work');
            await pane('todo');
            evidenceStates([false, true], 'return restores A’s second quote only');
            click(todo('fixture-active'));
            await pane('guide');
            assert((await first()).join(',') === 'fixture-active,fixture-idle,fixture-idle', 'Reopened work regenerated a first response');
            await milestone('inline cards and shared input');
            const latest = q('#outline-edit-review');
            const previous = await until(() => {
                const card = find('data-outline-proposal-id', 'fixture-author-earlier');
                return visible(latest) && visible(card) && card;
            }, 'latest and previous cards');
            assert(q('#outline-edit-before').textContent.includes('기록을 지킨다.') &&
                q('#outline-edit-after').textContent.includes('등대에서 장부를 지킨다.') &&
                previous.querySelector('.outline-prior-before')?.textContent.includes('첫 목표 문안.') &&
                previous.querySelector('.outline-prior-after')?.textContent.includes('이전 목표 문안.') &&
                !action('preview-edit') && !q('[data-outline-compare]') &&
                [...previous.querySelectorAll('button')].filter(visible).map(button => button.textContent.trim()).join() === '추가 논의',
                'Missing inline wording or obsolete past-card actions');
            typeReply('보내지 않은 일반 메시지');
            const shortcutHint = q('#outline-reply-shortcuts');
            await until(() => document.activeElement === reply && visible(shortcutHint) &&
                shortcutHint.textContent.trim() === 'Enter 줄바꿈' && visible(action('guide')) &&
                getComputedStyle(action('guide'), '::after').content.includes('⌘+Enter'), 'composer line-break hint and send shortcut badge');
            click(action('reject-edit'));
            await until(() => visible(target) && document.activeElement === reply, 'rejection uses the shared composer');
            assert(!(await plot()).length, 'Opening rejection sent an opinion');
            typeReply('취소할 거절 사유');
            keyReply('Escape');
            await until(() => !visible(target) && reply.value === '보내지 않은 일반 메시지', 'cancel restores general message');
            assert(!(await plot()).length, 'Cancel sent an opinion');

            click(action('discuss-edit'));
            await until(() => visible(target), 'discussion uses the shared composer');
            typeReply('문장을 더 짧게 다듬어 주세요.');
            assert(keyReply('Enter'), 'Plain Enter default line break was suppressed');
            keyReply('F5');
            reply.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true, data: '문'}));
            keyReply('Enter', {metaKey: true, isComposing: true});
            reply.dispatchEvent(new CompositionEvent('compositionend', {bubbles: true, data: '문'}));
            keyReply('Enter', {metaKey: true, repeat: true});
            assert(!(await plot()).length, 'Plain Enter, F5, composition or key repeat sent an opinion');
            keyReply('Enter', {metaKey: true});
            const discussion = await until(async () => (await plot())[0], '⌘+Enter confirms the discussion');
            assert(discussion.operation === 'discuss' && discussion.arguments.proposal_id === 'fixture-author-proposal' &&
                discussion.arguments.topic === '문장을 더 짧게 다듬어 주세요.', 'Discussion sent the wrong card or free text');
            await command('author-settle');
            await until(() => !visible(target) && !action('guide').disabled && reply.value === '보내지 않은 일반 메시지',
                'submission restores general message');

            click(action('reject-edit'));
            await until(() => visible(target), 'rejection confirmation');
            click(action('omit-opinion'));
            const rejection = await until(async () => (await plot())[1], 'explicit omission sends rejection');
            assert(rejection.operation === 'reject-edit' && rejection.arguments.proposal_id === 'fixture-author-proposal' &&
                rejection.arguments.reason == null, 'Omission sent unintended rejection text');
            await command('author-settle');
            await until(composerReady, 'rejection settled');

            await milestone('direct edits, review choices and results');
            await pane('draft');
            input(goal, '등대에서 장부를 지킨다.');
            await expect({kind: 'set-field', key: goal, value: '등대에서 장부를 지킨다.'});
            input(theme, '폭풍에 대비하는 책임');
            await expect({kind: 'set-field', key: theme, value: '폭풍에 대비하는 책임'});
            const otherChange = lead + '/f:motivation';
            input(otherChange, '장부에는 이웃의 약속이 적혀 있다.');
            await expect({kind: 'set-field', key: otherChange, value: '장부에는 이웃의 약속이 적혀 있다.'});
            await enterReviewArea();
            await until(() => visible(review) && visible(action('review-current-items')) && visible(action('review-changed-items')),
                'two selectable scopes in the review controls');
            assert(!visible(reply) && !q('#outline-conversation-panel').contains(review) && (await plot()).length === 2,
                'Review controls were mixed with the composer or local edits called Plot');
            const reviewDisclosure = q('#outline-item-review-scopes');
            const reviewHeading = reviewDisclosure.querySelector('summary');
            const reviewScroll = q('#outline-review-scroll');
            const reviewChooserHeight = {closed: reviewScroll.clientHeight};
            await command('snapshot', {suffix:'review-choices'});
            click(reviewHeading);
            const currentScope = q('#outline-item-review-current-scope');
            const changedScope = q('#outline-item-review-changed-scope');
            await until(() => reviewDisclosure.open && visible(currentScope) && visible(changedScope), 'expand the two review ranges');
            assert(currentScope.textContent.includes('가 › 나 › 목표') && currentScope.textContent.includes('다/~라 › 동기') &&
                currentScope.textContent.includes('도달점') && !currentScope.textContent.includes('핵심 주제') &&
                !currentScope.textContent.includes('가 › 나 › 동기') &&
                changedScope.textContent.includes('가 › 나 › 목표') && changedScope.textContent.includes('가 › 나 › 동기') &&
                !changedScope.textContent.includes('다/~라 › 동기') &&
                changedScope.textContent.includes('핵심 주제') && !changedScope.textContent.includes('도달점'),
                'Current-work range and changed-items range are missing their distinct targets');
            reviewChooserHeight.open = reviewScroll.clientHeight;
            assert(reviewChooserHeight.closed > 0 && reviewChooserHeight.open > 0, 'Scope chooser hides review reading area');
            await command('snapshot', {suffix:'review-ranges'});
            click(reviewHeading);
            await until(() => !reviewDisclosure.open, 'close review ranges');
            click(action('review-current-items'));
            const currentReview = await until(async () => (await plot())[2], 'requested current-work review');
            assert(currentReview.operation === 'review-items' && currentReview.arguments.mode === 'current',
                'Current-work review requested an unintended mode');
            const remainingReview = action('review-changed-items');
            await until(() => !visible(action('review-current-items')) && visible(remainingReview) &&
                remainingReview.disabled && visible(q('#outline-review-controls-reason')) &&
                q('#outline-review-controls-reason').textContent.includes('항목 검토 진행 중'),
                'Pending review hides its own action and explains why the distinct range is disabled');
            remainingReview.click();
            const countsBeforeSettlement = (await observe()).counts;
            assert(countsBeforeSettlement['outline.review-items'] === 1,
                'The disabled changed range requested a second review');
            await command('author-settle');
            const detail = await until(() => {
                const card = q('[data-outline-item-review-id="fixture-review-1"]');
                return visible(card) && !active('fixture-active') &&
                    visible(review) && visible(action('review-changed-items')) && card;
            }, 'review result retained after completion, other edited item available');
            const completed = await observe();
            assert(!detail.querySelector('details') && detail.textContent.includes('목표와 결말의 관계 확인'),
                'The completed work lost its detailed review');
            assert(!completed.current_todo_id && q('#outline-focus').textContent.trim() === '현재 작업 없음' &&
                completed.first_turns.length === 3 &&
                completed.counts['outline.start-todo'] === countsBeforeSettlement['outline.start-todo'] &&
                completed.plot_requests.length === 3 && !visible(q('#outline-composer-pending')),
                'A completed review without an automatic handoff started another task');
            function showsReviewState(card, title, state) {
                const label = state === 'current' ? '검토 완료' : '이전 검토 결과';
                const rows = [...card.querySelectorAll('[data-outline-review-state]')];
                if (!rows.length) return card.textContent.includes(`${title}: ${label}`);
                const row = rows.find(item => item.querySelector('[data-outline-review-title]')?.textContent.trim() === title);
                if (!row || row.dataset.outlineReviewState !== state) return false;
                return state === 'current' ? !row.innerText.includes(label) : row.innerText.includes(label);
            }
            const goalReviewTitle = '주요 인물 › 인물 › 가 › 나 › 목표';
            const broaderPending = () => action('review-changed-items').title.split(', ').includes('주요 인물 › 인물');
            assert(broaderPending() && showsReviewState(detail, goalReviewTitle, 'current'),
                'The pending parent suppressed the child’s current completed result');
            await command('snapshot', {suffix:'child-current-parent-pending'});
            await pane('draft');
            input(goal, '등대에서 장부를 옮기기로 한다.');
            await expect({kind: 'set-field', key: goal, value: '등대에서 장부를 옮기기로 한다.'});
            await enterReviewArea();
            await until(() => {
                const card = q('[data-outline-item-review-id="fixture-review-1"]');
                return visible(card) && showsReviewState(card, goalReviewTitle, 'previous') && visible(review) && broaderPending();
            }, 'direct child edit makes its result historical while broader scope remains pending');
            await command('snapshot', {suffix:'child-stale-parent-pending'});
            click(action('review-changed-items'));
            const allReview = await until(async () => (await plot())[3], 'requested remaining edited scope');
            assert(allReview.operation === 'review-items' && allReview.arguments.mode === 'changed', 'Changed-item review requested an unintended mode');
            await command('author-settle');
            const summary = await until(() => q('[data-outline-item-review-id="fixture-review-2"] details:not([open])'), 'no-current-work collapsed summary');
            assert(!visible(review), 'Completed review still had an active review prompt');
            click(summary.querySelector('summary'));
            await until(() => summary.open && visible(summary.querySelector('p')), 'expand review summary');
            const refreshed = await observe();
            const earlierFinding = q('[data-outline-item-review-id="fixture-review-1"]');
            const groupFinding = q('[data-outline-item-review-id="fixture-review-2"]');
            assert(!refreshed.stale_review_scopes.includes(goal) &&
                showsReviewState(groupFinding, '주요 인물 › 인물', 'current') &&
                showsReviewState(earlierFinding, goalReviewTitle, 'previous'),
                'Reviewing the parent again relabelled a finding from the earlier child version');
            earlierFinding.scrollIntoView({block: 'center'});
            await command('snapshot', {suffix:'child-historical-parent-reviewed'});
            return {checks: ['recommendation absent on open without starting a task',
                'explicit first selection, failure retry, restoration without a new provider turn',
                'independent evidence quotes from one source, legacy quote, and A-to-B-to-A restoration without a write',
                'inline wording and previous card actions', 'shared composer, key hints, Escape, modifiers and omission',
                'distinct review scopes, completion and expandable summary',
                'broader pending scope preserves a current child result until that child is edited',
                'fresh parent review does not relabel the earlier result for the modified child'],
                reviewChooserHeight, theme: expectedTheme, width: expectedWidth, height: expectedHeight};
        }
        assert(!visible(raw) && !visible(banner), 'Raw mode or automatic TODO selection replaced the default document');
        const original = await observe();
        const multiline = field(goal).value;
        assert(multiline.split('\n').length === 5 && multiline.includes('\n\n'), 'Authored paragraph breaks changed');
        assert(visible(field(other + '/f:goal')) && field(other + '/f:goal').value === '' && visible(field(motivation)) &&
            !visible(field(lead + '/f:identity')), 'Required blanks and authored optionals must precede other empty fields');
        const depth = key => Number(row(key).style.getPropertyValue('--outline-editor-depth'));
        assert(depth(goal) > depth(lead) && depth(motivation) > depth(other) &&
            field(goal).getAttribute('aria-label').includes('가 › 나') && field(motivation).getAttribute('aria-label').includes('다/~라') &&
            row(lead).textContent.includes('가 › 나') && row(other).textContent.includes('다/~라'), 'Record hierarchy or titles lost');
        assert(editor.textContent.includes('작품 메모 🧭') && editor.textContent.includes('| 항구 | 원문 유지 |'), 'Unclassified source is missing');
        const optional = find('data-outline-optional-toggle', lead);
        click(optional);
        await until(() => visible(field(lead + '/f:identity')), 'optional fields are reachable');
        click(optional);
        const status = q('#outline-section-toggle');
        click(status);
        await frame();
        assert(status.getAttribute('aria-expanded') === 'true' && !visible(field(lead + '/f:identity')), 'Status disclosure changed body disclosure');
        const area = q('#outline-working-area'), working = box(area), statusBox = box(q('#outline-section-review'));
        const editorBox = box(editor);
        const available = working.height - parseFloat(getComputedStyle(area).rowGap);
        geometry.columns = {available, status: statusBox.height, editor: editorBox.height};
        assert(statusBox.height <= available / 3 + 1 && editorBox.height >= available * 2 / 3 - 1,
            `Working-area 1/3 and 2/3 ratio lost: ${JSON.stringify(geometry.columns)}`);
        assert(scroll.scrollHeight > scroll.clientHeight, 'Long document does not have its own scroll area');
        click(status);
        row(goal).scrollIntoView({block: 'start'});
        await milestone(`multiline layout client=${field(goal).clientHeight} scroll=${field(goal).scrollHeight} ` +
            `inline=${field(goal).style.height || 'unset'} visibility=${document.visibilityState}`);
        await until(() => inScroll(row(goal)) && field(goal).clientHeight >= 113, 'multiline field laid out in draft viewport');
        geometry.multiline = fieldBox(goal);
        geometry.next = fieldBox(lead + '/f:motivation');
        assert(geometry.multiline.value.height >= geometry.multiline.line * 5 - 2 &&
            geometry.multiline.row.height > geometry.next.row.height && geometry.multiline.row.bottom <= geometry.next.row.top + 1,
            `Multiline growth or next row overlap: ${JSON.stringify({multiline: geometry.multiline, next: geometry.next})}`);
        await command('snapshot', {suffix: 'multiline'});
        const blank = field(other + '/f:goal');
        row(other + '/f:goal').scrollIntoView({block: 'center'});
        await until(() => inScroll(row(other + '/f:goal')), 'required blank visible for placeholder check');
        geometry.placeholder = placeholderColors(blank);
        await command('snapshot', {suffix: 'placeholder'});
        checks.push('SC-01 hierarchy, blanks, separate disclosures, multiline, readable placeholders and inner scroll');

        await milestone('no-op Markdown and original');
        await choose('markdown-mode');
        await until(() => visible(raw) && !raw.readOnly && raw.value === original.buffer, 'same raw buffer');
        await choose('structured-mode');
        await until(() => visible(editor), 'return to structured mode');
        const roundtrip = await observe();
        assert(roundtrip.revision === original.revision && roundtrip.buffer === original.buffer && roundtrip.requests.length === 0 &&
            !roundtrip.counts['outline.reevaluate'] && !roundtrip.counts['outline.guide'], 'No-op mode roundtrip changed the draft or evaluated it');
        await choose(visible(action('original')) ? 'original' : 'more-original');
        await until(() => visible(q('#outline-original')) && q('#outline-original').value === original.original, 'read-only original');
        assert(q('#outline-original').readOnly && q('#outline-original').value === original.original, 'Original was editable or changed');
        click(action('return-draft'));
        await until(() => visible(editor), 'return from original');

        await milestone('explicit selection and active work');
        await pane('todo');
        click(todo('fixture-idle'));
        await until(async () => (await observe()).current_todo_id === 'fixture-idle', 'ending task accepted');
        if (visible(tab('guide'))) await until(() => tab('guide').getAttribute('aria-pressed') === 'true', 'Plot pane after ending start');
        await pane('draft');
        await until(() => scope('work', ending) && inScroll(row(ending)), 'explicit ending task visible');
        assert(!visible(related) && (await observe()).requests.length === 0, 'Ending task fabricated related work or authored');
        await command('author-settle');
        await until(composerReady, 'ending task settled');
        await pane('todo');
        click(todo('fixture-active'));
        await until(async () => (await observe()).current_todo_id === 'fixture-active', 'Plot start accepted');
        if (visible(tab('guide'))) await until(() => tab('guide').getAttribute('aria-pressed') === 'true', 'Plot pane after start');
        await pane('draft');
        await until(() => scope('work', goal) && inScroll(row(goal)), 'active Plot target visible');
        assert(visible(related) && related.getAttribute('aria-expanded') === 'false' && relatedTargets.hidden,
            'Related targets are not independently collapsed');
        click(related);
        const relatedLink = key => find('data-outline-related-key', key, relatedTargets);
        assert(!relatedTargets.hidden && relatedTargets.querySelectorAll('[data-outline-related-key]').length === 2,
            'Wrong related count or inclusion of primary target');
        geometry.relatedPaths = relatedLayout([relatedLink(motivation), relatedLink(ending)]);
        click(relatedLink(motivation));
        await until(() => inScroll(row(motivation)) && row(motivation).hasAttribute('data-outline-related-focus'), 'related jump');
        assert(scope('work', goal) && relatedLink(motivation).getAttribute('aria-pressed') === 'true', 'Related jump replaced active work');
        if (expectedWidth === 650) {
            field(motivation).dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}));
            await pane('guide');
            const current = q('#outline-focus .outline-work-compact');
            const selected = q('#outline-selected-target .outline-work-compact');
            assert(visible(current) && visible(selected) && current.textContent.includes('현재 작업:') &&
                selected.textContent.includes('선택한 항목:'), 'Compact current and selected headings are missing');
            const tokenColor = token => {
                const probe = document.createElement('span');
                probe.style.color = `var(${token})`;
                document.body.append(probe);
                const color = getComputedStyle(probe).color;
                probe.remove();
                return color;
            };
            assert(getComputedStyle(current).color === tokenColor('--accent') &&
                getComputedStyle(selected).color === tokenColor('--muted') &&
                getComputedStyle(current).color !== getComputedStyle(selected).color,
                'Compact current and selected headings lost accent/muted distinction');
            await pane('draft');
            await until(() => inScroll(row(motivation)), 'return to related field');
        }
        geometry.related = fieldBox(motivation);
        await command('snapshot', {suffix: 'related'});
        relatedLink(ending).focus();
        await command('key', {code: 36, characters: String.fromCharCode(13)});
        await until(() => inScroll(row(ending)) && relatedLink(ending).getAttribute('aria-pressed') === 'true', 'keyboard related jump');
        click(q('#outline-primary-jump'));
        await until(() => inScroll(row(goal)), 'return to primary');
        geometry.active = fieldBox(goal);
        if (!relatedTargets.hidden) click(related);
        assert(scope('work', goal), 'Inspecting a related field replaced active work');
        const afterNavigation = await observe();
        assert(afterNavigation.requests.length === 0 && afterNavigation.buffer === original.buffer &&
            afterNavigation.counts['outline.start-todo'] === 2 && !afterNavigation.counts['outline.guide'] &&
            !afterNavigation.counts['outline.reevaluate'], 'Navigation changed draft or Plot work');
        checks.push('SC-05/06 explicit jump, active-work precedence, related exact scopes and return without writes');

        await milestone('controlled composition');
        row(motivation).scrollIntoView({block: 'center'});
        await until(() => inScroll(row(motivation)), 'field visible before entering composition');
        await command('author-hold-view');
        const prior = await until(async () => {
            const snapshot = await observe();
            return snapshot.held_view && snapshot;
        }, 'in-flight Plot poll');
        const target = field(motivation);
        target.focus();
        target.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true, data: ''}));
        input(motivation, 'ㅎ', true);
        target.setSelectionRange(0, 1);
        await command('author-release-view');
        await frame();
        assert(document.activeElement === target && target.value === 'ㅎ' && scope('work', goal) &&
            target.selectionStart === 0 && target.selectionEnd === 1 &&
            (await observe()).requests.length === 0, 'Composition lost focus/value or submitted before commit');
        noCompositionWarning();
        const committed = '한글 조합 완료';
        input(motivation, committed, true);
        target.dispatchEvent(new CompositionEvent('compositionend', {bubbles: true, data: committed}));
        input(motivation, committed);
        let stage = await expect({kind: 'set-field', key: motivation, value: committed});
        assert(stage.requests[0].arguments.state_revision > prior.state_revision &&
            stage.buffer === original.buffer.replace('친구를 지키고 싶다.', committed), 'State-only refresh did not preserve exact committed bytes');
        assert(document.activeElement === target && row(motivation).hasAttribute('data-outline-edit-focus') && scope('work', goal),
            'Other field focus replaced primary Plot scope');
        noCompositionWarning();
        geometry.focus = fieldBox(motivation);
        const focusedViewport = box(scroll);
        assert(geometry.focus.row.top >= focusedViewport.top - 1 && geometry.focus.row.bottom <= focusedViewport.bottom + 1,
            'Focused row was clipped outside the visible draft during composition refresh');
        await command('snapshot', {suffix: 'focus'});
        await command('author-settle');
        await until(composerReady, 'Plot settles');
        checks.push('SC-03/07 CompositionEvent guard, state refresh, qualified commit, independent focus');

        await choose(visible(action('finish-work')) ? 'finish-work' : 'more-finish-work');
        await until(() => scope('selection', motivation), 'paused work exposes last directly edited field');

        await milestone('keyboard entry into a different empty field');
        await pane('draft');
        await until(() => scope('selection', motivation), 'previous direct target belongs to the edited field');
        const keyboardGoal = other + '/f:goal', keyboardField = field(keyboardGoal);
        row(keyboardGoal).scrollIntoView({block: 'center'});
        assert(inScroll(keyboardField) && keyboardField.value === '', 'Keyboard target must start as a visible empty field');
        keyboardField.focus();
        assert(document.activeElement === keyboardField && scope('selection', motivation), 'Focus alone changed the previous target');
        const keyboardEvents = [];
        keyboardField.addEventListener('input', event => keyboardEvents.push({
            value: keyboardField.value, start: keyboardField.selectionStart, end: keyboardField.selectionEnd,
            inputType: event.inputType,
        }));
        const keyboardBasis = await observe();
        const otherHeading = '### 다/~라\n\n- 이름: 온\n';
        assert(keyboardBasis.buffer.includes(otherHeading), 'Keyboard fixture record source is missing');
        async function typeWithCaret(code, character, expected, basis) {
            const eventIndex = keyboardEvents.length;
            await command('key', {code, characters: character});
            const seen = await until(() => keyboardEvents[eventIndex], `keyboard input ${character}`);
            assert(seen.value === expected && seen.start === expected.length && seen.end === expected.length,
                `Keyboard caret or typing order changed after ${character}: ${JSON.stringify(seen)}`);
            const committed = await expect({kind: 'set-field', key: keyboardGoal, value: expected});
            const sent = committed.requests.at(-1).arguments;
            assert(sent.revision === basis.revision && sent.state_revision === basis.state_revision &&
                committed.revision === basis.revision + 1 && committed.state_revision === basis.state_revision + 1 &&
                committed.buffer === keyboardBasis.buffer.replace(otherHeading, `${otherHeading}- 목표: ${expected}\n`),
                `Keyboard edit did not commit exactly one value at the expected revisions: ${JSON.stringify(sent)}`);
            await until(() => q('#outline-draft-status').textContent.includes('자동 보존'), 'keyboard field reload settled');
            assert(document.activeElement === keyboardField && keyboardField.selectionStart === expected.length &&
                keyboardField.selectionEnd === expected.length, 'Accepted keyboard edit moved focus or caret');
            return committed;
        }
        const firstKey = await typeWithCaret(0, 'a', 'a', keyboardBasis);
        await typeWithCaret(11, 'b', 'ab', firstKey);
        geometry.keyboardCaret = keyboardEvents;
        checks.push('Keyboard focus on the next empty record field keeps first-character caret and commits ab in order');

        await choose(visible(action('resume-work')) ? 'resume-work' : 'more-resume-work');
        await until(() => scope('work', goal), 'resume restores actual work');
        assert((await observe()).counts['outline.reevaluate'] === undefined, 'Resume launched an unsolicited evaluation');

        await milestone('stale edit and explicit retry');
        await command('author-stale-next');
        input(motivation, '재시도할 입력');
        stage = await expect({kind: 'set-field', key: motivation, value: '재시도할 입력'}, false);
        await until(() => visible(unsent) || q('#outline-status').textContent.includes('변경되었습니다'), 'stale input reported');
        const retry = () => find('data-outline-retry-field', motivation);
        assert(stage.buffer.includes(committed) && !stage.buffer.includes('재시도할 입력') &&
            (field(motivation)?.value === '재시도할 입력' || unsent.textContent.includes('재시도할 입력')), 'Stale rejected value was lost or committed');
        await milestone(`retained value shown, retry disabled=${retry()?.disabled}`);
        click(await until(() => visible(retry()) && !retry().disabled && retry(), 'retry retained field after synchronization'));
        await milestone('retry clicked; awaiting exact accepted bridge request');
        stage = await expect({kind: 'set-field', key: motivation, value: '재시도할 입력'});
        assert(stage.buffer.includes('재시도할 입력'), 'Explicit retry failed to store retained value');

        const refused = '표현 불가\n## 새 구역';
        input(motivation, refused);
        stage = await expect({kind: 'set-field', key: motivation, value: refused}, false);
        await until(() => visible(unsent) && unsent.textContent.includes('이 값을 표현할 수 없습니다.'), 'unrepresentable value error');
        assert(field(motivation).value === refused && !stage.buffer.includes('## 새 구역'), 'Rejected multiline value changed existing draft');
        const discardPending = () => [...unsent.querySelectorAll('button')].find(button => button.textContent === '이 입력 버리기');
        click(await until(() => visible(discardPending()) && !discardPending().disabled && discardPending(), 'discard rejected input available'));
        await until(() => !visible(unsent) && field(motivation).value === '재시도할 입력', 'discard rejected local value only');

        const beforeCheckpoint = await observe();
        await command('author-fail-checkpoint');
        input(theme, '책임의 의미');
        stage = await expect({kind: 'set-field', key: theme, value: '책임의 의미'});
        assert(stage.buffer.includes('## 주제 및 창작 의도\n\n- 핵심 주제: 책임의 의미'), 'Missing parent was not created by explicit edit');
        const checkpoint = q('#outline-checkpoint-local'), retryCheckpoint = action('retry-checkpoint');
        await until(() => visible(checkpoint) && visible(retryCheckpoint) && !retryCheckpoint.disabled, 'draft-local checkpoint retry available');
        assert(stage.checkpoint_failed && stage.checkpoint === beforeCheckpoint.buffer && stage.buffer !== stage.checkpoint &&
            field(theme).value === '책임의 의미' && !visible(unsent) && !visible(q('#outline-recovery-warning')) &&
            checkpoint.querySelector('[role="alert"]')?.textContent.includes('입력을 유지합니다') &&
            checkpoint.contains(retryCheckpoint) && box(checkpoint).bottom <= box(banner).top + 1 &&
            q('#outline-draft-status').textContent.includes('미보관'), 'Checkpoint failure escaped draft-local presentation or lost entered value');
        await command('snapshot', {suffix: 'checkpoint-retry'});
        click(retryCheckpoint);
        await until(() => !visible(checkpoint) && !visible(retryCheckpoint), 'checkpoint warning cleared after retry');
        const savedCheckpoint = await observe();
        assert(!savedCheckpoint.checkpoint_failed && savedCheckpoint.checkpoint === stage.buffer &&
            savedCheckpoint.revision === stage.revision && savedCheckpoint.requests.length === inspected &&
            savedCheckpoint.counts['outline.retry-checkpoint'] === 1 && !savedCheckpoint.counts['editor-save'],
            'Checkpoint retry changed the draft, repeated the edit or saved the file');
        checks.push('SC-08 checkpoint copy stays draft-local, retains accepted input and retries only checkpoint');
        input(theme, '');
        stage = await expect({kind: 'set-field', key: theme, value: ''});
        assert(!stage.buffer.includes('책임의 의미'), 'Cleared field stayed authored');

        await milestone('record operations');
        await recordAction(group, 'add');
        await checkRecordModal('add');
        await command('key', {code: 53, characters: String.fromCharCode(27)});
        await until(() => !recordDialog()?.open && q('#outline-help').open, 'Escape cancels only the record modal');
        assert(row(group).contains(document.activeElement) && (await observe()).requests.length === inspected,
            'Escape did not restore the owning control or sent a mutation');
        await recordAction(group, 'add');
        await recordForm('새 기록', true);
        const added = group + '새 기록';
        await expect({kind: 'add-record', key: group, title: '새 기록'});
        await until(() => visible(row(added)), 'new record displayed');
        input(added + '/f:name', '별빛 안내');
        await expect({kind: 'set-field', key: added + '/f:name', value: '별빛 안내'});
        await recordAction(group, 'add');
        await recordForm('새 기록', true);
        await expect({kind: 'add-record', key: group, title: '새 기록'}, false);
        await until(() => visible(q('#outline-record-form')) && q('#outline-record-form').textContent.includes('같은 구분 제목이 이미 있습니다.'),
            'duplicate-title explanation');
        await recordForm(undefined, false);
        assert((await observe()).requests.length === inspected, 'Cancel sent a record mutation');
        await recordAction(added, 'move-up');
        await expect({kind: 'move-record', key: added, direction: 'up'});
        await until(() => row(added).compareDocumentPosition(row(other)) & Node.DOCUMENT_POSITION_FOLLOWING, 'record reordered');
        await recordAction(added, 'rename');
        await checkRecordModal('rename');
        const renameCopy = recordDialog().textContent;
        assert(['새 기록', '실제 이름은 이름 필드에 보존', '유효한 작업과 결정은 이어집니다', '이전 근거, 승인 및 제안은 당시 이력']
            .every(fragment => renameCopy.includes(fragment)), 'Rename modal lacks record identity and history explanation');
        await recordForm('항해사', true);
        const renamed = group + '항해사';
        await expect({kind: 'rename-record', key: added, title: '항해사', confirmed: true});
        await until(() => visible(row(renamed)) && !row(added) && field(renamed + '/f:name')?.value === '별빛 안내',
            'confirmed rename displayed with actual name retained');
        await recordAction(renamed, 'delete');
        await checkRecordModal('delete');
        assert(recordDialog().textContent.includes('항해사') && recordDialog().textContent.includes('별빛 안내'),
            'Delete modal does not identify the confirmed record and its content');
        await recordForm(undefined, false);
        await until(() => !recordDialog()?.open && row(renamed).contains(document.activeElement), 'cancel restores record action');
        assert((await observe()).requests.length === inspected && visible(row(renamed)) && field(renamed + '/f:name').value === '별빛 안내',
            'Cancel deleted record content or sent a mutation');
        await recordAction(renamed, 'delete');
        await recordForm(undefined, true);
        await expect({kind: 'delete-record', key: renamed, confirmed: true});
        await until(() => !row(renamed) && visible(row(lead)) && visible(row(other)), 'only confirmed record removed');
        checks.push('SC-04 centered record dialogs, focus and Escape isolation, exact author operations and cancel/delete');

        await milestone('raw ambiguity and repair');
        const clean = (await observe()).buffer;
        await choose('markdown-mode');
        await until(() => visible(raw) && raw.value === clean, 'edited raw buffer');
        const duplicate = clean.replace('- 이름: 온', '- 이름: 온\n- 이름: 중복');
        const editRaw = value => {
            raw.focus(); raw.value = value;
            raw.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'insertText', data: value}));
        };
        editRaw(duplicate);
        await expectRaw(duplicate);
        assert(visible(raw), 'Raw ambiguity auto-switched mode');
        await choose('structured-mode');
        await until(() => q('#outline-help').innerText.includes('같은 이름의 필드가 중복되었습니다.'), 'full raw fallback explanation');
        assert(visible(raw) && !visible(editor) && raw.value === duplicate, 'Fallback hid raw buffer');
        await command('snapshot', {suffix: 'fallback'});
        editRaw(clean);
        await expectRaw(clean);
        assert(visible(raw), 'Repair auto-switched mode');
        await choose('structured-mode');
        await until(() => visible(editor), 'explicit structured return after repair');
        checks.push('SC-02 exact original, shared draft, explicit mode roundtrip and ambiguous source fallback');

        await milestone('evaluation and re-entry');
        await choose(visible(action('reevaluate')) ? 'reevaluate' : 'more-reevaluate');
        await until(() => visible(q('#outline-evaluation-overlay')) && scope('evaluation', 'overall'), 'whole evaluation lock and scope');
        assert(field(goal).readOnly || field(goal).disabled || field(goal).closest('[inert]'), 'Field editable during evaluation');
        await command('author-settle');
        await until(() => !visible(q('#outline-evaluation-overlay')) && !field(goal).readOnly && !field(goal).disabled,
            'evaluation protection released');
        const documents = q('#editor-documents'), tools = q('#editor-tools');
        assert(q('#outline-help').contains(documents) && q('#outline-help').contains(tools) &&
            documents.title === '문서 (Ctrl+G)' && tools.title === '도구 (Ctrl+R)' &&
            documents.getAttribute('aria-keyshortcuts') === 'Control+G' && tools.getAttribute('aria-keyshortcuts') === 'Control+R',
            'Outline Help did not retain its own shortcut keys with the shared menu bar');
        click(action('close'));
        await until(() => !q('#outline-help').open, 'ordinary close');
        assert(q('#writing-editor').contains(documents) && q('#writing-editor').contains(tools) &&
            documents.title === '문서 (Ctrl+G / F2)' && tools.title === '도구 (Ctrl+R / F8)' &&
            documents.getAttribute('aria-keyshortcuts') === 'Control+G F2' && tools.getAttribute('aria-keyshortcuts') === 'Control+R F8',
            'Returning to the editor did not restore the slash display and document shortcuts');
        await openHelp();
        await pane('draft');
        await until(() => visible(editor) && field(motivation)?.value === '재시도할 입력', 'working draft re-entry');
        const final = await observe();
        assert(q('#outline-section-toggle').getAttribute('aria-expanded') === 'false' && !visible(field(lead + '/f:identity')),
            'Re-entry kept a disclosure from the previous session');
        assert(final.buffer === clean && final.original === original.original && final.requests.length === inspected &&
            !final.counts['editor-save'] && !final.counts['outline.apply'] && !final.counts['outline.discard'], 'Temporary edits crossed file/Apply/discard boundary');
        checks.push('SC-07/08 whole evaluation protection, menu shortcuts and close/reopen without file writes');
        return {checks, geometry, dimensions: [innerWidth, innerHeight], theme: expectedTheme, bridge: final};
        """# }

    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        if author != nil { authorMilestone = "page loaded" }
        let script = author != nil ? authorScript : """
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
            const viewport={width:innerWidth,height:innerHeight,theme:document.documentElement.dataset.theme};
            assert(viewport.width===expectedWidth&&viewport.height===expectedHeight&&viewport.theme===expectedTheme,
                'Unexpected section fixture viewport or theme: '+JSON.stringify(viewport));
            const measures={viewport}, checks=[], keyboardEvents=[];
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
            async function checkNaturalHeight(label, expanded, preserveScroll=false) {
                const focus=active(), value=draft.value, start=draft.selectionStart, end=draft.selectionEnd;
                const listBefore=list.scrollTop, detailBefore=detail.scrollTop;
                const samples=[];
                let expected=null;
                for(let i=0;i<4;i++) {
                    await nextFrame();
                    const raw=review.style.getPropertyValue('--outline-review-natural-height');
                    samples.push({raw,height:review.getBoundingClientRect().height,
                        listScroll:list.scrollTop,detailScroll:detail.scrollTop});
                }
                assert(active()===focus&&draft.value===value&&draft.selectionStart===start&&draft.selectionEnd===end,
                    label+' natural height changed focus or draft selection');
                if(preserveScroll) assert(Math.abs(list.scrollTop-listBefore)<=1&&Math.abs(detail.scrollTop-detailBefore)<=1,
                    label+' natural height changed an intentional scroll');
                if(!expanded) {
                    assert(samples.every(sample=>sample.raw===''),label+' retained hidden natural height: '+JSON.stringify(samples));
                } else {
                    const childExtent=container=>{
                        if(container.hidden) return 0;
                        const children=Array.from(container.children).filter(child=>child.getClientRects().length);
                        const bottom=Math.max(0,...children.map(child=>child.getBoundingClientRect().bottom+
                            (parseFloat(getComputedStyle(child).marginBottom)||0)));
                        return children.length ? bottom-container.getBoundingClientRect().top+container.scrollTop+
                            (parseFloat(getComputedStyle(container).paddingBottom)||0) : 0;
                    };
                    const css=getComputedStyle(review);
                    expected=Math.ceil(toggle.getBoundingClientRect().height+
                        (parseFloat(css.paddingTop)||0)+(parseFloat(css.paddingBottom)||0)+(parseFloat(css.rowGap)||0)+
                        Math.max(childExtent(list),childExtent(detail)));
                    const heights=samples.map(sample=>parseFloat(sample.raw));
                    assert(heights.every(height=>Number.isFinite(height)&&Math.abs(height-expected)<=1),
                        label+' natural height mismatches content: '+JSON.stringify({expected,samples}));
                    assert(Math.max(...heights)-Math.min(...heights)<=1&&
                        Math.max(...samples.map(sample=>sample.height))-Math.min(...samples.map(sample=>sample.height))<=1,
                        label+' natural height did not converge: '+JSON.stringify(samples));
                }
                (measures.naturalHeight ||= []).push({label,expanded,expected,samples});
            }
            function bounds(name, enforceRatio=true) {
                const area=q('#outline-working-area'), style=getComputedStyle(area), ar=area.getBoundingClientRect();
                const rr=review.getBoundingClientRect(), dr=draft.getBoundingClientRect(), pr=pane.getBoundingClientRect();
                assert(style.display==='flex'&&style.flexDirection==='column'&&style.flexWrap==='nowrap',
                    'Unexpected working-area layout');
                const px=value=>parseFloat(value)||0;
                const inset={paddingTop:px(style.paddingTop),paddingBottom:px(style.paddingBottom),
                    borderTop:px(style.borderTopWidth),borderBottom:px(style.borderBottomWidth)};
                const children=Array.from(area.children).filter(child=>getComputedStyle(child).display!=='none');
                const parts=children.map(child=>{
                    const css=getComputedStyle(child), rect=child.getBoundingClientRect();
                    assert(child.id&&css.visibility==='visible'&&!['absolute','fixed'].includes(css.position),
                        'Unexpected working-area child '+child.id);
                    return {id:child.id,height:rect.height,marginTop:px(css.marginTop),marginBottom:px(css.marginBottom)};
                });
                const ids=parts.map(part=>part.id);
                assert(ids.includes('outline-draft')&&ids.includes('outline-section-review')===visible(review),
                    'Working-area draft/review missing or inconsistent');
                assert(ids.every(id=>['outline-draft','outline-section-review','outline-markdown-tools','outline-markdown-notice'].includes(id)),
                    'Unexpected visible working-area child: '+ids.join(', '));
                if(scenario==='outline-sections-short') assert(ids.includes('outline-markdown-tools')&&ids.includes('outline-markdown-notice'),
                    'Short legacy fixture missing fixed controls');
                const fixed=parts.filter(part=>part.id!=='outline-draft'&&part.id!=='outline-section-review');
                const fixedHeight=fixed.reduce((sum,part)=>sum+part.height,0);
                const margins=parts.reduce((sum,part)=>sum+part.marginTop+part.marginBottom,0);
                const gapSize=px(style.rowGap), gapCount=Math.max(0,parts.length-1), gaps=gapSize*gapCount;
                const insetHeight=Object.values(inset).reduce((sum,value)=>sum+value,0);
                const available=ar.height-insetHeight-fixedHeight-margins-gaps;
                assert(available>0,'Non-positive working-area availability');
                const shown=intersection(dr,pr);
                const reviewHeight=visible(review)?rr.height:0;
                measures[name]={width:innerWidth,height:innerHeight,area:ar.height,inset,parts,fixedHeight,margins,gapSize,gapCount,gaps,
                    available,review:reviewHeight,draft:dr.height,shown,
                    listScroll:list.scrollHeight, listClient:list.clientHeight,detailScroll:detail.scrollHeight,detailClient:detail.clientHeight,
                    paneScroll:pane.scrollHeight,paneClient:pane.clientHeight,selected:selected()?.dataset.outlineSection||null};
                if(enforceRatio) {
                    assert(reviewHeight<=available/3+1,'Review exceeds one third: '+JSON.stringify(measures[name]));
                    assert(shown>=2*available/3-1,'Visible draft below two thirds: '+JSON.stringify(measures[name]));
                    assert(pane.scrollHeight<=pane.clientHeight+1,'Draft requires outer scroll: '+JSON.stringify(measures[name]));
                }
            }
            async function collapsedGeometry(label) {
                await nextFrame();
                assertCollapsed();
                const content=q('#outline-section-content'), css=getComputedStyle(review), button=getComputedStyle(toggle);
                const px=value=>parseFloat(value)||0;
                const children=Array.from(review.children).filter(child=>getComputedStyle(child).display!=='none');
                assert(content.hidden&&children.length===1&&children[0]===toggle,label+' collapsed children are unexpected');
                const expected=toggle.getBoundingClientRect().height+px(button.marginTop)+px(button.marginBottom)+
                    px(css.paddingTop)+px(css.paddingBottom)+px(css.borderTopWidth)+px(css.borderBottomWidth);
                bounds(label);
                const actual=measures[label];
                actual.collapsedNatural=expected;
                assert(Math.abs(actual.review-expected)<=1,label+' collapsed review is not natural height: '+JSON.stringify(actual));
                assert(Math.abs(actual.draft-(actual.available-actual.review))<=1,
                    label+' remaining space not returned to draft: '+JSON.stringify(actual));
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
                const menu=await waitFor(()=>Array.from(document.querySelectorAll('#editor-dropdown button')).find(b=>b.textContent.includes('전체 개요 작성')));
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
            async function tinyReach(target,label) {
                const before=pane.scrollTop;
                let point=null;
                for(const block of ['nearest','center']) {
                    target.scrollIntoView({block,inline:'nearest'});
                    await nextFrame();
                    const rect=target.getBoundingClientRect(), container=pane.getBoundingClientRect();
                    const left=Math.max(0,rect.left,container.left), right=Math.min(innerWidth,rect.right,container.right);
                    const top=Math.max(0,rect.top,container.top), bottom=Math.min(innerHeight,rect.bottom,container.bottom);
                    if(right<=left||bottom<=top) continue;
                    for(const fy of [0.5,0.2,0.8]) for(const fx of [0.5,0.2,0.8]) {
                        const x=left+(right-left)*fx, y=top+(bottom-top)*fy;
                        if(target.contains(document.elementFromPoint(x,y))) { point={x,y}; break; }
                    }
                    if(point) break;
                }
                assert(point,label+' is not pointer reachable in the actual viewport');
                const events=[];
                for(const type of ['mousedown','mouseup']) target.addEventListener(type,event=>events.push({type,trusted:event.isTrusted}),{once:true});
                await command({command:'inline-retry-pointer',...point});
                await waitFor(()=>events.length===2);
                assert(events.every(event=>event.trusted),label+' did not receive trusted native pointer events');
                measures['tiny-'+label]={beforeScroll:before,afterScroll:pane.scrollTop,point,events};
            }
            async function checkTinyAccess(label) {
                const value=draft.value, selection=[draft.selectionStart,draft.selectionEnd];
                await tinyReach(toggle,label+'-toggle');
                await waitFor(()=>!opened());
                toggle.focus();
                assert(active()===toggle,'Tiny status toggle cannot receive keyboard focus');
                await key(49,' ');
                await waitFor(opened);
                await tinyReach(draft,label+'-draft');
                assert(active()===draft,'Tiny draft cannot receive pointer focus');
                await key(124,String.fromCharCode(0xF703));
                assert(active()===draft&&draft.value===value,'Tiny draft did not retain keyboard focus and content');
                draft.setSelectionRange(...selection);
                checks.push(label+' tiny viewport pointer and keyboard access');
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
                await collapsedGeometry('grouped-initial-collapsed');
                const initial=draft.value;
                const total=roots.length+workChildren.length+characterChildren.length;
                expectTotal(total);
                await expand(true);
                visibleOrder(roots,'All top-level groups initially collapsed');
                expectCollapsedCount('work',3);
                expectCollapsedCount('characters',3+2*fieldNames.length);
                assert(disclosures().length===2&&['overall','ending','unknown/f:item'].every(id=>!group(id)),
                    'Standalone rows gained a fake disclosure');
                await checkNaturalHeight('grouped initial',true);
                await capture('groups-collapsed');
                bounds('groups-collapsed');
                checkHeader('필수 1건, 개선 2건, 보류 1건',['필수 내용 미충족']);
                list.scrollTop=0;
                await nextFrame();
                measures.ordinaryRows=rows().map(control=>measureRow(control,true));
                const ordinary=rows(), listRect=list.getBoundingClientRect();
                const rowRects=ordinary.map(control=>control.getBoundingClientRect());
                assert(list.clientHeight>0&&rowRects.length>0,'Grouped list has no visible space or rows');
                assert(listRect.top>=review.getBoundingClientRect().top-1&&listRect.bottom<=review.getBoundingClientRect().bottom+1,
                    'Grouped list exceeds its review area');
                assert(rowRects[0].top<=listRect.top+list.clientTop+1,'Grouped list has unused leading space');
                for(let i=1;i<rowRects.length;i++) assert(Math.abs(rowRects[i].top-rowRects[i-1].bottom)<=1,
                    'Grouped rows overlap or leave unused space');
                const pitch=Math.max(...rowRects.map(rect=>rect.height),
                    ...rowRects.slice(1).map((rect,i)=>rect.top-rowRects[i].top));
                const fullVisible=ordinary.filter(control=>intersection(control.getBoundingClientRect(),listRect)>=control.getBoundingClientRect().height-1);
                const target=innerWidth===1360?5:3, targetHeight=innerWidth===1360?151:97;
                const desired=list.clientHeight>=targetHeight?target:Math.min(ordinary.length,Math.floor((list.clientHeight+1)/pitch));
                const firstVisible=intersection(rowRects[0],listRect);
                measures.ordinaryCapacity={clientHeight:list.clientHeight,scrollHeight:list.scrollHeight,
                    rowHeights:rowRects.map(rect=>rect.height),pitch,targetHeight,target,desired,
                    fullVisible:fullVisible.length,firstVisible};
                assert(firstVisible>0&&fullVisible.length>=desired,
                    'Grouped list does not fill available height: '+JSON.stringify(measures.ordinaryCapacity));
                const visibleRows=ordinary.filter(control=>intersection(control.getBoundingClientRect(),listRect)>0);
                await waitFor(()=>visibleRows.some(control=>control.dataset.storyShortcut));
                assert(visibleRows.some(control=>getComputedStyle(control,'::after').content!=='none'),'No visible shortcut on ordinary rows');
                list.scrollTop=list.scrollHeight;
                await nextFrame();
                const lastVisible=intersection(ordinary.at(-1).getBoundingClientRect(),list.getBoundingClientRect());
                measures.ordinaryCapacity.lastVisible=lastVisible;
                assert(lastVisible>=Math.min(ordinary.at(-1).getBoundingClientRect().height,list.clientHeight)-1,
                    'Last grouped row is unreachable by list scrolling');
                if(list.scrollTop>0) await checkNaturalHeight('grouped scrolled list',true,true);
                list.scrollTop=0;
                await nextFrame();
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
                    ['relationship',['선택','개선 가능'],['선택','필수 충족, 개선 가능']],
                    ['identity',['선택','미작성'],['선택','미작성']],
                    ['change',['선택','개선 가능','보류'],['선택','필수 충족, 개선 가능','작성 보류']],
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
                await checkNaturalHeight('grouped collapsed',false);
                await collapsedGeometry('grouped-recollapsed');
                await expand(true);
                await checkNaturalHeight('grouped reopened',true);
                assert(expanded('work')&&expanded('characters'),'Outer toggle reset group states');
                if(visible(tab('context'))) tab('context').click(); else action('working-context').click();
                await waitFor(()=>visible(q('#outline-context')));
                assert(!visible(review),'Review leaked into context pane');
                await checkNaturalHeight('grouped hidden context',false);
                if(visible(tab('draft'))) tab('draft').click(); else await key(99,String.fromCharCode(0xF706));
                await waitFor(()=>visible(draft)&&!draft.readOnly);
                await checkNaturalHeight('grouped returned from context',true);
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
                await checkNaturalHeight('grouped compact resize',true);
                bounds('groups-resized');
                await resize(420,300);
                await checkTinyAccess('grouped');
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
                    assert(q('#outline-writing-status').textContent==='평가 필요',
                        'Dirty draft header lost evaluation-needed writing state');
                    assert(q('#outline-evaluation-state').textContent==='전체 평가 갱신 필요',
                        'Dirty draft header lost whole-review freshness');
                    // The held grouped bridge keeps one required todo, two improvements,
                    // and one deferred item at every topology stage.
                    assert(q('#outline-counts').textContent==='필수 1건, 개선 2건, 보류 1건, 필수 내용 미충족',
                        'Dirty draft header counts do not match the grouped fixture view at stage '+stage);
                }
                updateDraft(1,workCaret);
                row('work/f:title_status').focus();
                await waitFor(()=>!group('work')&&!row(first)&&!row('work/f:title_status'));
                assert(expanded('characters')&&!visible(detail)&&!selected(),'Refresh retained disappeared selection/detail');
                assert(list.contains(active())&&active().getClientRects().length>0,'Disappeared focused descendant stranded keyboard focus');
                expectTotal(total-3-recordRows(first).length);
                await checkNaturalHeight('grouped refreshed and reduced',true);
                await toggleGroup('characters',false);
                await checkNaturalHeight('grouped descendants collapsed',true);
                expectCollapsedCount('characters',10);
                await toggleGroup('characters',true);
                // Retain the last field, switch selection to draft, and confirm
                // refresh leaves the editor focus/offset and current group intact.
                await clickInList(row(longKey));
                const stableCaret=draft.selectionStart;
                assert(list.scrollTop>0,'Grouped refresh did not start from a scrolled list');
                measures.groupedRefreshScrollBefore=list.scrollTop;
                updateDraft(2,stableCaret);
                await waitFor(()=>!row('work')&&!!group('intent')&&!!row(first)&&!!row(third));
                assert(active()===draft&&draft.selectionStart===stableCaret&&expanded('characters')&&!expanded('intent'),
                    'Refresh stole editor focus or opened new group');
                assert(list.scrollTop>0,'Grouped refresh discarded the nonzero list scroll');
                await checkNaturalHeight('grouped scrolled refresh',true,true);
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
                await checkNaturalHeight('grouped closed',false);
                await openHelp();
                await waitFor(()=>visible(draft)&&!draft.readOnly&&draft.value===stored);
                assertCollapsed();
                await checkNaturalHeight('grouped reentry collapsed',false);
                await collapsedGeometry('grouped-reentry-collapsed');
                await expand(true);
                await checkNaturalHeight('grouped reentry expanded',true);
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
                await collapsedGeometry('recovery-collapsed');
                checks.push('recovery source and resume restore draft with collapsed review');
                bounds('recovery-resumed');
                return {scenario,measures,checks};
            }
            if(scenario==='outline-sections-unopened') {
                await waitFor(()=>visible(q('#outline-draft-prompt'))&&!visible(draft)&&visible(action('preview')));
                assert(q('#outline-writing-status').textContent==='평가를 마치지 못했습니다. 다시 평가하세요.','Incomplete evaluation header is not Korean');
                assertCollapsed();
                action('preview').click();
                await waitFor(()=>visible(draft)&&!draft.readOnly);
                assertCollapsed();
                await collapsedGeometry('opened-collapsed');
                checks.push('unopened draft prompt remains reachable');
                bounds('opened');
                return {scenario,measures,checks};
            }
            await waitFor(()=>visible(draft)&&!draft.readOnly&&draft.value.length>0);
            assert(visible(q('#outline-writing-status'))&&visible(q('#outline-counts')),'Missing writing summary or counts');
            if(scenario==='outline-sections-empty') {
                assert(!visible(review)&&!visible(toggle)&&rows().length===0&&list.querySelectorAll('[data-outline-group-toggle]').length===0,'Empty review uses working space');
                bounds('empty');
                assert(Math.abs(measures.empty.draft-measures.empty.available)<=1,
                    'Empty review did not return available space to draft: '+JSON.stringify(measures.empty));
                return {scenario,measures,checks:['empty section review removed']};
            }
            assertCollapsed();
            await collapsedGeometry('initial-collapsed-geometry');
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
            await checkNaturalHeight('section collapsed',false);
            await collapsedGeometry('recollapsed-geometry');
            assert(draft.value===buffer&&draft.selectionStart===2&&draft.selectionEnd===8,'Keyboard collapse changed draft/selection');
            async function checkCollapsedTab(target, label) {
                try {
                    await key(48,String.fromCharCode(9));
                    await waitFor(()=>active()===target);
                    assert(!review.querySelector('#outline-section-content').contains(active()),label+' focused collapsed content');
                    assert(draft.value===buffer&&draft.selectionStart===2&&draft.selectionEnd===8,label+' changed draft/selection');
                } catch(error) {
                    const focused=active();
                    throw new Error(label+' focus: '+JSON.stringify({
                        active:focused?.id||focused?.tagName||null,
                        returnVisible:visible(q('#outline-structured-return')),
                        returnDisabled:q('#outline-structured-return').disabled,
                        events:keyboardEvents.slice(-4)
                    })+'; '+error.message);
                }
            }
            await checkCollapsedTab(q('#outline-structured-return'),'First Tab');
            await checkCollapsedTab(draft,'Second Tab');
            checks.push('collapsed content skipped by native Tab');
            toggle.focus();
            await key(36,String.fromCharCode(13));
            await waitFor(opened);
            await checkNaturalHeight('section expanded',true);
            bounds('expanded');
            assert(list.querySelectorAll('[data-outline-group-toggle]').length===0,'Flat status gained a fake group toggle');
            if(scenario==='outline-sections-short') {
                assert(rows().length===2&&list.clientHeight>0,'Short status list has no rows or visible space');
                const shortListRect=list.getBoundingClientRect(), shortReviewRect=review.getBoundingClientRect();
                assert(shortListRect.top>=shortReviewRect.top-1&&shortListRect.bottom<=shortReviewRect.bottom+1,
                    'Short list exceeds its review area');
                const shortOverflow=Math.max(0,list.scrollHeight-list.clientHeight);
                const naturalReview=measures.expanded.review+shortOverflow;
                const reviewLimit=measures.expanded.available/3;
                measures.shortCapacity={clientHeight:list.clientHeight,scrollHeight:list.scrollHeight,
                    overflow:shortOverflow,naturalReview,reviewLimit};
                if(naturalReview<=reviewLimit+1) {
                    assert(shortOverflow<=1,'Short status list forced to scroll despite available space');
                } else {
                    assert(shortOverflow>0,'Constrained short list lost its internal scroll');
                    list.scrollTop=list.scrollHeight;
                    await nextFrame();
                    assert(intersection(rows().at(-1).getBoundingClientRect(),list.getBoundingClientRect())>=
                        Math.min(rows().at(-1).getBoundingClientRect().height,list.clientHeight)-1,
                        'Last short status row is unreachable by list scrolling');
                    list.scrollTop=0;
                    await nextFrame();
                }
                assert(intersection(rows()[0].getBoundingClientRect(),list.getBoundingClientRect())>0,
                    'First short status row is not visible');
                checkHeader('필수 0건, 개선 0건, 보류 0건');
                assert(rows()[0].querySelector('span').textContent==='주제 및 기획 의도'&&
                    rows()[1].querySelector('span').textContent==='주요 인물','Legacy item names are not canonical Korean');
                assert(rows()[0].getAttribute('aria-label').includes('주제 및 기획 의도')&&
                    rows()[1].getAttribute('aria-label').includes('주요 인물'),'Legacy accessibility item names are not Korean');
                for(const [index,control] of rows().entries()) {
                    const need=index===0?'필수':'선택';
                    measureRow(control,true);
                    checkRowStatus(control,[need,'개선 가능'],[need,'필수 충족, 개선 가능']);
                }
                const legacy=rows()[0];
                legacy.click();
                assert(visible(detail),'Legacy selection has no detailed status');
                checkDetailStatus(['필수','필수 충족, 개선 가능']);
                await checkNaturalHeight('short selected detail',true);
                await nextFrame();
                if(naturalReview<reviewLimit-1) assert(measures.expanded.review<reviewLimit-1,
                    'Short list fails to return unused space');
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
            await checkNaturalHeight('many scrolled detail',true,true);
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
            await checkNaturalHeight('many hidden context',false);
            if(visible(tab('draft'))) tab('draft').click(); else await key(99,String.fromCharCode(0xF706));
            await waitFor(()=>visible(draft)&&!draft.readOnly);
            await checkNaturalHeight('many returned from context',true);
            assert(opened()&&selected()?.dataset.outlineSection===lastKey,'Context excursion changed state');
            if(visible(action('original'))) action('original').click();
            else { action('more').click(); action('more-original').click(); }
            await waitFor(()=>visible(q('#outline-original'))&&q('#outline-original').value.length>0);
            assert(!visible(review)&&q('#outline-original').readOnly,'Review leaked into original');
            await returnFromReader();
            assert(opened()&&selected()?.dataset.outlineSection===lastKey&&draft.value===buffer,'Original excursion changed draft state');
            if(visible(tab('guide'))) tab('guide').click();
            await waitFor(()=>visible(q('#outline-edit-review')));
            assert(q('#outline-edit-before').textContent.includes('The harbour keeper makes a concrete choice.') &&
                q('#outline-edit-after').textContent.includes('The keeper chooses loyalty.') &&
                !visible(action('preview-edit')) && !q('[data-outline-compare]') && draft.value===buffer,
                'Inline proposal wording is missing or changed the draft');
            if(visible(tab('draft'))) tab('draft').click();
            await waitFor(()=>opened()&&selected()?.dataset.outlineSection===lastKey&&draft.value===buffer);
            checks.push('context/original excursions and inline proposal preserve draft and current review');
            // A selected row that owns keyboard focus must remain visible when its
            // label wraps and the list viewport shrinks. Merely retaining DOM focus
            // or the old scroll offset is insufficient.
            await resize(1360,860);
            toggle.focus();
            await key(48,String.fromCharCode(9));
            await waitFor(()=>active()===rows().at(-1));
            list.scrollTop=list.scrollHeight;
            await nextFrame();
            assert(list.scrollTop>0,'Many-row list did not scroll');
            await checkNaturalHeight('many scrolled list',true,true);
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
            assert(list.scrollTop>0,'Compact resize discarded the many-row scroll position');
            await checkNaturalHeight('many scrolled resize',true,true);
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
            await checkNaturalHeight('many resize with selection',true);
            bounds('resized');
            await resize(420,300);
            assert(visible(toggle)&&visible(draft)&&opened(),'Small viewport loses available controls');
            await checkTinyAccess('many');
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
            await waitFor(()=>q('#outline-draft-status').textContent.includes('자동 보존')&&!draft.readOnly);
            assert(opened()&&active()===draft&&draft.value===buffer+'Added local text.'&&draft.selectionStart===end,'State refresh lost edit, focus, or expansion');
            await checkNaturalHeight('many refreshed draft',true);
            await expand(false);
            await checkNaturalHeight('many collapsed after refresh',false);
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
            await collapsedGeometry('reentry-collapsed-geometry');
            assert(draft.value===buffer+'Added local text.','Re-entry did not restore kept draft');
            checks.push('closed/reopened: default collapsed and persisted edit');
            bounds('reopened');
            return {scenario,measures,checks,keyboardEvents};
        }
        if(scenario==='archive-hierarchy') {
            const source='manuscript/part-01/새,·/chapter.md';
            const destination='manuscript/part-02/새,·/target.md';
            const rawText='원문 · / › manuscript/part-01/새,·/chapter.md';
            let serial=0, observations={};
            window.archiveFixtureAck=(id,value)=>{observations[id]=value;window.fixtureDone=id;};
            async function observe() {
                const id=++serial;
                window.webkit.messageHandlers.fixture.postMessage({command:'archive-observe',serial:id});
                await waitFor(()=>window.fixtureDone===id);
                return observations[id];
            }
            const button=(root,label)=>[...root.querySelectorAll('button')].find(item=>item.textContent.trim()===label);
            const cards=()=>[...q('.archive-conversation-list').querySelectorAll('.archive-conversation')];
            await waitFor(()=>q('.archive-find')&&cards().length===2);
            for(const query of ['session_a / conversation_unknown','session_a/conversation_unknown','session_a › conversation_unknown','']) {
                q('.archive-find').click();
                const input=await waitFor(()=>q('#archive-dialog').open&&q('#archive-dialog').dataset.view==='find'&&q('#archive-keyword'));
                input.value=query;
                button(q('.archive-dialog-actions'),'대화 찾기').click();
                await waitFor(()=>!q('#archive-dialog').open);
                assert(cards().length===(query?1:2),'Archive filter mismatch: '+query+' '+cards().length);
                assert(cards()[0].textContent.includes('session_a › conversation_unknown: 이벤트 1개'),
                    'Archive identity display changed after filter: '+query);
            }
            button(cards()[0],'대화 기록 열기').click();
            await waitFor(()=>q('.archive-event-field'));
            assert(q('.archive-description.path').textContent==='session_a › conversation_unknown: 가운데·점',
                'Archive transcript identity display changed');
            assert(q('.archive-event-field').textContent===rawText,'Archive original transcript changed');
            let observed=await observe();
            assert(observed.read?.session==='session_a'&&observed.read?.conversation==='conversation_unknown',
                'Archive read changed raw identity');
            q('.archive-range-control').click();
            await waitFor(()=>q('#archive-dialog').open);
            assert(q('#archive-dialog .selector').textContent.includes('session_a › conversation_unknown'),
                'Archive range selector identity display changed');
            q('#archive-dialog').dispatchEvent(new Event('cancel',{cancelable:true}));
            await waitFor(()=>!q('#archive-dialog').open);
            button(q('.archive-range-controls'),'대화로 돌아가기').click();
            await waitFor(()=>q('.archive-filters'));
            button(q('.archive-filters'),'기록 검색').click();
            const searchInput=await waitFor(()=>q('#archive-dialog').open&&q('#archive-dialog').dataset.view==='find'&&q('#archive-keyword'));
            searchInput.value='원문';
            button(q('.archive-dialog-actions'),'기록 검색').click();
            await waitFor(()=>q('.archive-match-count'));
            assert(cards().length===1&&cards()[0].textContent.includes('session_a › conversation_unknown: 저장된 이벤트에서 일치'),
                'Archive record search identity display changed');
            q('.archive-copy').click();
            await waitFor(()=>q('#archive-copy-source')&&q('#archive-copy-session')&&!q('#archive-copy-session').disabled);
            assert(q('#archive-copy-source').textContent.includes('Part 01 › 새,· › Chapter'),
                'Archive copy source hierarchy changed');
            assert(q('#archive-copy-target').value===source,'Archive default destination path changed');
            q('#archive-copy-source').click();
            const sourceButton=await waitFor(()=>[...(q('.archive-picker-list')?.querySelectorAll('button')||[])].find(item=>item.title===source));
            assert(sourceButton.textContent.includes('Part 01 › 새,· › Chapter'),'Archive source picker label changed');
            sourceButton.click();
            const target=await waitFor(()=>q('#archive-copy-target'));
            target.value=destination;
            target.dispatchEvent(new Event('input',{bubbles:true}));
            button(q('.archive-dialog-actions'),'복사 검토').click();
            await waitFor(()=>q('.archive-copy-paths'));
            assert(q('.archive-copy-paths').textContent.includes('V2 원본: '+source)&&
                q('.archive-copy-paths').textContent.includes('V3 대상: '+destination), 'Archive preview path changed');
            observed=await observe();
            assert(observed.preview?.source===source&&observed.preview?.destination===destination&&
                observed.preview?.workspace==='/fixture-v3'&&observed.preview?.session==='validation',
                'Archive copy preview bridge changed raw paths');
            assert(!observed.counts['archive-copy-confirm'],'Archive fixture unexpectedly confirmed copy');
            return {scenario,filters:4,rawText,preview:observed.preview,counts:observed.counts};
        }
        await waitFor(()=>visible(q('#editor-tools'))&&q('#core-choices [aria-current="page"]'));
        await document.fonts.ready;
        if (scenario.startsWith("shortcut-")) {
            const metadata=[
                ['#editor-documents','문서 (Ctrl+G / F2)','Control+G F2'],
                ['#editor-tools','도구 (Ctrl+R / F8)','Control+R F8'],
                ['#editor-file','파일 (Ctrl+X / F10)','Control+X F10'],
                ['#editor-save',null,'Control+S F9']
            ];
            for(const [selector,title,keys] of metadata) {
                const control=q(selector);
                assert(control.getAttribute('aria-keyshortcuts')===keys,'Shortcut machine-readable value changed: '+selector);
                if(title) assert(control.title===title,'Alternative shortcut display changed: '+selector);
            }
            if(scenario==='shortcut-display') {
                q('#editor-tools').click();
                const help=await waitFor(()=>[...q('#editor-dropdown').querySelectorAll('button')]
                    .find(item=>item.textContent.includes('도움말')&&visible(item)));
                help.click();
                const pairs=await waitFor(()=>visible(q('#editor-dialog'))&&q('.editor-help-keys'));
                const found=Object.fromEntries([...pairs.children].map(item=>[item.querySelector('dt')?.textContent,item.querySelector('dd')?.textContent]));
                for(const [label,value] of [['문서','Ctrl+G / F2'],['도구','Ctrl+R / F8'],
                    ['파일 메뉴','Ctrl+X / F10'],['저장','Ctrl+S / F9']])
                    assert(found[label]===value,'Shortcut help changed: '+label+' '+found[label]);
                return {scenario,help:found};
            }
            const cases={
                'shortcut-control-g':{code:5,characters:String.fromCharCode(7),ignoring:'g',control:true,key:'g',domCode:'KeyG',menu:'#editor-documents'},
                'shortcut-f2':{code:120,characters:String.fromCharCode(0xF705),key:'F2',domCode:'F2',menu:'#editor-documents'},
                'shortcut-control-r':{code:15,characters:String.fromCharCode(18),ignoring:'r',control:true,key:'r',domCode:'KeyR',menu:'#editor-tools'},
                'shortcut-f8':{code:100,characters:String.fromCharCode(0xF70B),key:'F8',domCode:'F8',menu:'#editor-tools'},
                'shortcut-control-x':{code:7,characters:String.fromCharCode(24),ignoring:'x',control:true,key:'x',domCode:'KeyX',menu:'#editor-file'},
                'shortcut-f10':{code:109,characters:String.fromCharCode(0xF70D),key:'F10',domCode:'F10',menu:'#editor-file'},
                'shortcut-control-s':{code:1,characters:String.fromCharCode(19),ignoring:'s',control:true,key:'s',domCode:'KeyS',save:true},
                'shortcut-f9':{code:101,characters:String.fromCharCode(0xF70C),key:'F9',domCode:'F9',save:true},
                'shortcut-hierarchy':{code:101,characters:String.fromCharCode(0xF70C),key:'F9',domCode:'F9',save:true,hierarchy:true},
                'shortcut-form-f9':{code:101,characters:String.fromCharCode(0xF70C),key:'F9',domCode:'F9',form:true},
                'shortcut-reference-f9':{code:101,characters:String.fromCharCode(0xF70C),key:'F9',domCode:'F9',reference:true}
            };
            const spec=cases[scenario];
            assert(spec,'Unknown shortcut scenario');
            const events=[];
            for(const type of ['keydown','keyup']) document.addEventListener(type,event=>events.push({
                type,key:event.key,code:event.code,control:event.ctrlKey,trusted:event.isTrusted,
                target:event.target.id||event.target.tagName
            }),true);
            let serial=0, observations={};
            window.shortcutFixtureAck=(id,value)=>{ observations[id]=value; window.fixtureDone=id; };
            async function command(fields) {
                const id=++serial;
                window.webkit.messageHandlers.fixture.postMessage({...fields,serial:id});
                await waitFor(()=>window.fixtureDone===id);
                return observations[id];
            }
            const observe=()=>command({command:'shortcut-observe'});
            async function waitForCount(name,count) {
                for(let i=0;i<240;i++) {
                    const state=await observe();
                    if((state.counts[name]||0)===count) return state;
                    await new Promise(resolve=>setTimeout(resolve,25));
                }
                throw new Error('Timed out waiting for bridge count '+name+': '+JSON.stringify(await observe()));
            }
            const rawPath='manuscript/part-01/새,·/chapter.md';
            if(spec.hierarchy) {
                q('#editor-documents').click();
                const item=await waitFor(()=>[...q('#editor-dropdown').querySelectorAll('button')].find(button=>button.title===rawPath));
                assert(q('#editor-dropdown').textContent.includes('원고 › 제1부 › 새,·'),
                    'Nested document menu lost hierarchy');
                item.click();
                await waitFor(()=>q('#editor-location').textContent==='원고 › 제1부 › 새,·');
                const active=await waitFor(()=>q('#manuscript-choices [aria-current="page"]'));
                assert(active.title===rawPath,'Nested rail lost raw path');
                const opened=await observe();
                assert(opened.open?.path===rawPath&&opened.open?.mode==='manuscript',
                    'Nested document bridge lost raw path or mode');
                q('#editor-file').click();
                const newItem=await waitFor(()=>[...q('#editor-dropdown').querySelectorAll('button')]
                    .find(button=>button.textContent.includes('새 원고…')));
                newItem.click();
                const part=await waitFor(()=>q('.editor-new-file-inputs .selector'));
                part.click();
                const partChoice=await waitFor(()=>[...(q('.document-dialog-rows')?.querySelectorAll('button')||[])]
                    .find(button=>button.textContent==='Part 01 › 새,·'));
                partChoice.click();
                await waitFor(()=>q('#editor-dialog').dataset.view==='new'&&q('#editor-dialog .path'));
                assert(q('#editor-dialog .path').textContent==='manuscript/part-01/새,·/chapter-01.md',
                    'New document raw path changed');
                [...q('#editor-dialog-actions').querySelectorAll('button')].find(button=>button.textContent==='취소').click();
                await waitFor(()=>!q('#editor-dialog').open);
                const afterPart=await observe();
                assert(!afterPart.counts['editor-new'],'Part selection unexpectedly created a document');
            }
            const editor=await waitFor(()=>[q('#manuscript-body'),q('#manuscript-plain-body')].find(visible));
            editor.focus();
            assert(document.activeElement===editor,'Document did not receive focus');
            const before=await observe();
            assert((before.counts['editor-save']||0)===0,'Fixture did not start without saves');
            let expectedTarget=editor;
            if(spec.form) {
                q('#editor-ask').click();
                const input=await waitFor(()=>q('#advice-panel-fields textarea'));
                input.value='Fixture question'; input.dispatchEvent(new Event('input',{bubbles:true})); input.focus();
                assert(document.activeElement===input,'Question form did not receive focus');
                assert(q('#advice-panel-actions button.primary').getAttribute('aria-keyshortcuts')==='F9','Form F9 badge changed');
                expectedTarget=input;
            } else if(spec.reference) {
                q('#editor-reference-picker').click();
                const row=await waitFor(()=>q('#advice-panel-fields [role=checkbox]'));
                row.click();
                await waitFor(()=>row.getAttribute('aria-checked')==='true');
                row.focus();
                assert(document.activeElement===row,'Reference selector did not receive focus');
                assert(q('#advice-panel-actions button.primary').getAttribute('aria-keyshortcuts')==='F9','Reference F9 badge changed');
                expectedTarget=row;
            }
            const target=expectedTarget.id||expectedTarget.tagName;
            assert(document.activeElement===expectedTarget,'Focus changed before shortcut');
            await command({command:'key',code:spec.code,characters:spec.characters,ignoring:spec.ignoring||spec.characters,control:!!spec.control});
            await waitFor(()=>events.some(event=>event.type==='keyup'));
            const down=events.filter(event=>event.type==='keydown'), up=events.filter(event=>event.type==='keyup');
            assert(down.length===1&&up.length===1&&down[0].trusted&&up[0].trusted&&
                down[0].target===target&&down[0].key.toLowerCase()===spec.key.toLowerCase()&&
                down[0].code===spec.domCode&&down[0].control===!!spec.control&&
                up[0].code===spec.domCode&&up[0].control===!!spec.control,
                'Unexpected native key dispatch: '+JSON.stringify(events));
            if(spec.menu) {
                await waitFor(()=>q(spec.menu).getAttribute('aria-expanded')==='true'&&visible(q('#editor-dropdown')));
                for(const selector of ['#editor-documents','#editor-tools','#editor-file'])
                    assert(q(selector).getAttribute('aria-expanded')===String(selector===spec.menu),'Wrong shortcut menu '+selector);
            } else if(spec.save) {
                await waitForCount('editor-save',1);
            } else if(spec.form) {
                await waitForCount('editor-advice-start',1);
            } else {
                await waitFor(()=>q('#editor-references').textContent.includes('1'));
                assert(!visible(q('#advice-panel')),'Reference F9 did not return to editor');
            }
            await new Promise(resolve=>setTimeout(resolve,100));
            const after=await observe();
            assert((after.counts['editor-save']||0)===(spec.save?1:0),'Shortcut caused incorrect save count');
            if(spec.save) assert(after.save?.path===(spec.hierarchy?rawPath:'core_documents/global_outline.md')&&
                typeof after.save.buffer==='string','Save did not receive the active raw path and buffer');
            if(spec.form) assert((after.counts['editor-advice-start']||0)===1&&after.advice?.action==='editor-ask'&&
                after.advice.arguments?.question==='Fixture question','Form action not dispatched exactly once with its question');
            return {scenario,events,focusBefore:target,focusAfter:document.activeElement?.id||document.activeElement?.tagName,
                counts:after.counts,open:after.open,save:after.save,advice:after.advice};
        }
        if (scenario.startsWith("outline")) {
            q('#editor-tools').click();
            const menu = await waitFor(()=>[...document.querySelectorAll('#editor-dropdown button')].find(b=>b.textContent.includes('전체 개요 작성')));
            menu.click();
            if (scenario.startsWith("outline-review-continuity")) {
                const action = name => q('[data-outline-action="'+name+'"]');
                const ready = element => visible(element) && !element.disabled;
                const pointer = (element, name) => {
                    assert(ready(element), name+' is unavailable');
                    element.click();
                };
                const conversation = q('#outline-conversation-panel'), review = q('#outline-review-panel');
                const scroll = q('#outline-guide-scroll'), reply = q('#outline-reply');
                const now = action('start-applied-review');
                const results = q('#outline-review-results');
                assert(innerWidth===expectedWidth&&innerHeight===expectedHeight&&document.documentElement.dataset.theme===expectedTheme,
                       'Unexpected review fixture window or theme');
                assert(q('#outline-area-tabs').getAttribute('role')==='tablist'&&conversation.parentElement===review.parentElement,
                       'The conversation and review are not independently selectable sibling areas');
                let serial = 0;
                const command = async (name, details = {}) => {
                    const id = ++serial;
                    window.webkit.messageHandlers.fixture.postMessage({command:name,serial:id,...details});
                    await waitFor(()=>window.fixtureDone===id);
                    return window.fixtureReview;
                };
                const observe = () => command('review-continuity-observe');
                const advance = () => command('review-continuity-advance');
                const capture = suffix => command('snapshot',{suffix});
                const area = async purpose => {
                    const compact = q('[data-outline-view="'+(purpose==='review'?'review':'guide')+'"]');
                    const control = visible(compact) ? compact : q('#outline-'+purpose+'-tab');
                    pointer(control, purpose+' tab');
                    await waitFor(()=>visible(purpose==='review'?review:conversation));
                    assert(control.getAttribute('aria-controls')===(purpose==='review'?review.id:conversation.id),
                           purpose+' tab is missing its panel association');
                };
                const apply = async () => {
                    await area('conversation');
                    pointer(await waitFor(()=>ready(action('apply-edit')) && action('apply-edit')), 'Apply');
                };
                const scopeLabels = ['주제 및 기획 의도','주요 인물','줄거리 전개'];
                const lineage = (owner, count) => {
                    const items = [...owner.querySelectorAll('[data-outline-applied-proposal]')];
                    return items.length===count && items.every((item,index)=>
                        item.dataset.outlineAppliedProposal==='fixture-proposal-'+(index+1) &&
                        item.textContent===scopeLabels[index]+' · 초안 '+(index+2));
                };
                const reservationLineage = q('#outline-review-applications');
                const count = selector => q(selector).textContent.trim();
                const unread = () => ['#outline-unread-count','#outline-tab-unread-count'].map(count).join('/');
                const reviewUnread = () => ['#outline-review-unread-count','#outline-tab-review-unread-count'].some(id=>count(id)==='1');
                const three = scenario.endsWith('-three');
                await waitFor(()=>q('#outline-help').open&&!action('close').disabled);
                if (ready(action('preview'))) {
                    pointer(action('preview'), 'Draft preview');
                    await waitFor(()=>!ready(action('preview')));
                }
                await apply();
                await area('review');
                await waitFor(()=>visible(now)&&now.disabled&&lineage(reservationLineage,1));
                assert(action('review-current-items').disabled,'Manual review was selectable during the continuing Guide');
                assert(!(await observe()).focusedRuns, 'The continuing Guide started a focused review');
                if (!three) {
                    pointer(action('review-full-outline'), 'Queue whole evaluation');
                    await waitFor(()=>ready(action('cancel-queued-review')));
                    assert(now.disabled, 'A queued evaluation changed Review now eligibility during Guide');
                    await capture('dual-reservations');
                    if (scenario.endsWith('-cancel')) {
                        const cancelApplied = action('cancel-applied-review');
                        const cancelEvaluation = action('cancel-queued-review');
                        assert(ready(cancelApplied)&&ready(cancelEvaluation), 'The two independent cancel actions were unavailable');
                        pointer(cancelApplied, 'Cancel the applied review reservation only');
                        await waitFor(()=>!visible(now)&&!visible(cancelApplied)&&ready(cancelEvaluation));
                        const interrupted = await waitFor(()=>results.querySelector('[data-outline-applied-review-id="fixture-focused-review"][data-state="interrupted"]'));
                        const observed = await observe();
                        assert(lineage(interrupted,1)&&!observed.focusedRuns&&!observed.wholeRuns,
                               'Cancel changed the applied proposal or started a provider review');
                        return {scenario,theme:expectedTheme,dimensions:[innerWidth,innerHeight],applications:1,
                                focusedRuns:observed.focusedRuns,wholeRuns:observed.wholeRuns,
                                wholeReservationPreserved:true,appliedReservationCanceled:true};
                    }
                    pointer(action('cancel-queued-review'), 'Cancel the whole evaluation only');
                    await waitFor(()=>!visible(action('cancel-queued-review'))&&visible(now));
                    assert(!(await observe()).wholeRuns, 'A canceled queue entry executed a whole evaluation');
                }
                await advance();
                await waitFor(()=>ready(now));
                await apply();
                await area('review');
                await waitFor(()=>visible(now)&&now.disabled&&lineage(reservationLineage,2));
                await advance();
                await waitFor(()=>ready(now));
                assert(lineage(reservationLineage,2),
                       'The pending third proposal was counted as an application');
                assert(!(await observe()).focusedRuns, 'Two applications started review before the next selection');
                assert(ready(action('review-current-items'))&&!visible(action('review-changed-items')),
                       'The matching manual review scope did not offer exactly one independent action');
                await capture('selection-wait');
                if (three) await apply();
                else pointer(now, 'Review now');
                await waitFor(()=>now.hidden&&q('#outline-review-reservation-status').textContent.includes('진행 중'));
                await area('review');
                await capture('focused-running');
                await area('conversation');
                assert((await observe()).focusedRuns===1,'Expected one focused review after the trigger');
                if (!three) assert(visible(action('apply-edit')), 'Review now removed the pending third proposal');
                if (scenario.endsWith('-live-input')) {
                    reply.focus();
                    window.outlineReviewFixture = {advance, observe};
                    await new Promise(resolve=>window.finishOutlineReviewFixture=resolve);
                    return {scenario,theme:expectedTheme,dimensions:[innerWidth,innerHeight],manualFixture:true};
                }
                const unsent = '아직 보내지 않은 문장';
                await waitFor(()=>ready(reply) && scroll.scrollHeight>scroll.clientHeight+110);
                reply.focus();
                reply.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true,data:''}));
                reply.value = unsent;
                reply.setSelectionRange(2,4);
                reply.dispatchEvent(new InputEvent('input',{bubbles:true,inputType:'insertCompositionText',data:unsent,isComposing:true}));
                assert(action('guide').disabled,'The composer allowed send during the composition guard');
                scroll.scrollTop = 100;
                await waitFor(()=>Math.abs(scroll.scrollTop-100)<2);
                const conversationTop = scroll.scrollTop;
                const conversationUnread = unread();
                let protectedWork = null;
                for (let i=0;i<12&&!protectedWork;i++) {
                    protectedWork = (await observe()).protectedWork;
                    if (!protectedWork) await new Promise(resolve=>setTimeout(resolve,80));
                }
                assert(protectedWork==='todo:fixture-review-work','The composer did not protect its original work');
                await advance();
                await waitFor(()=>reviewUnread());
                assert(visible(conversation)&&!visible(review)&&document.activeElement===reply&&reply.value===unsent&&
                       reply.selectionStart===2&&reply.selectionEnd===4,'Late review changed the conversation composer, selection or tab');
                const completion = q('#outline-reply-state').textContent;
                assert(completion.includes('현재 작업 완료')&&completion.includes('다음 작업 이동을 보류'),
                       'The held completion did not explain why the next work would wait');
                const bounds = element => element.getBoundingClientRect().toJSON();
                const composer = bounds(q('#outline-conversation-panel .outline-composer'));
                const footer = q('#outline-help .outline-footer');
                const footerTop = visible(footer) ? bounds(footer).top : bounds(q('#outline-help')).bottom;
                const composerGeometry = {composer,footerTop,transcript:bounds(scroll),scrollHeight:scroll.scrollHeight};
                for (const [key, control] of [['notice',q('#outline-reply-state')],['input',reply],['send',action('guide')]]) {
                    const rect = composerGeometry[key] = bounds(control);
                    const hit = document.elementFromPoint((rect.left+rect.right)/2,(rect.top+rect.bottom)/2);
                    assert(visible(control)&&control.contains(hit)&&rect.left>=composer.left-1&&rect.right<=composer.right+1&&
                           rect.top>=composer.top-1&&rect.bottom<=Math.min(composer.bottom,footerTop)+1,
                           'Held composer '+key+' is clipped or obscured: '+JSON.stringify(composerGeometry));
                }
                assert(composerGeometry.transcript.height>0&&composerGeometry.transcript.bottom<=composer.top+1&&
                       scroll.scrollHeight>scroll.clientHeight&&/^(auto|scroll)$/.test(getComputedStyle(scroll).overflowY),
                       'Held composer prevented independent transcript scrolling: '+JSON.stringify(composerGeometry));
                assert(Math.abs(scroll.scrollTop-conversationTop)<2,'Late review changed the conversation reading position');
                assert(unread()===conversationUnread&&!q('#outline-transcript').textContent.includes('Fixture focused finding'),
                       'Focused review entered the conversation or changed its unread count');
                await capture('result-during-composition');
                reply.dispatchEvent(new CompositionEvent('compositionend',{bubbles:true,data:unsent}));
                await area('review');
                await waitFor(()=>results.querySelectorAll('.outline-review-entry').length===1);
                assert(!visible(now)&&results.textContent.includes('Fixture focused finding')&&lineage(results,three?3:2),
                       'Accepted review displayed the wrong included applications');
                const observed = await observe();
                return {scenario,theme:expectedTheme,dimensions:[innerWidth,innerHeight],applications:three?3:2,
                        focusedRuns:observed.focusedRuns,wholeRuns:observed.wholeRuns,composerPreserved:true,
                        readingPreserved:true,conversationUnreadPreserved:true,protectedWork,composerGeometry,syntheticComposition:true};
            }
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
            if (scenario.startsWith("outline-inline-retry-")) {
                const selector = "[data-outline-retry-id]";
                const transcript = q('#outline-transcript');
                if (!visible(q('#outline-guide-scroll'))) {
                    q('[data-outline-view=guide]').click();
                    await waitFor(()=>visible(q('#outline-guide-scroll')));
                }
                const button = await waitFor(()=>visible(q(selector)) && !q(selector).disabled && q(selector));
                assert(button instanceof HTMLButtonElement && button.textContent.trim() === "요청 재시도" &&
                       transcript.contains(button) && document.querySelectorAll(selector).length === 1,
                       "Expected one native inline retry button");
                await waitFor(()=>draft.value.length > 0 && !reply.disabled);
                const draftBefore = draft.value;
                const unsent = "Keep this reply in the composer.";
                reply.value = unsent;
                reply.dispatchEvent(new InputEvent('input', {bubbles:true, data:unsent, inputType:'insertText'}));
                const focusedButton = q(selector);
                assert(visible(focusedButton) && !focusedButton.disabled, "Typing disabled the retry");
                const retryID = focusedButton.dataset.outlineRetryId;
                const events = [];
                for (const type of ['mousedown', 'mouseup', 'click', 'keydown']) {
                    document.addEventListener(type, event=>{
                        if (event.target.closest?.(selector)?.dataset.outlineRetryId === retryID) {
                            events.push({type, trusted:event.isTrusted, detail:event.detail, key:event.key || null});
                        }
                    }, true);
                }
                let serial = 0;
                async function command(fields) {
                    const id = ++serial;
                    window.webkit.messageHandlers.fixture.postMessage({...fields, serial:id});
                    await waitFor(()=>window.fixtureDone === id);
                }
                const keyboard = scenario.endsWith("-keyboard");
                if (keyboard) {
                    assert(focusedButton.tabIndex >= 0, "Retry excluded from keyboard navigation");
                    focusedButton.focus();
                    assert(document.activeElement === focusedButton, "Retry cannot receive keyboard focus");
                    await command({command:'key', code:36, characters:String.fromCharCode(13)});
                } else {
                    focusedButton.scrollIntoView({block:'center'});
                    const bounds = focusedButton.getBoundingClientRect();
                    const x = bounds.x + bounds.width / 2, y = bounds.y + bounds.height / 2;
                    assert(focusedButton.contains(document.elementFromPoint(x,y)), "Native pointer target is obscured");
                    await command({command:'inline-retry-pointer', x, y});
                }
                await waitFor(()=>transcript.textContent.includes("Retry completed for the original question.") && !q(selector));
                const required = keyboard ? ['keydown', 'click'] : ['mousedown', 'mouseup', 'click'];
                assert(required.every(type=>events.filter(event=>event.type === type && event.trusted).length === 1),
                       "Missing or duplicate trusted native activation: " + JSON.stringify(events));
                assert(events.some(event=>keyboard ? event.type === 'keydown' && event.key === 'Enter' :
                       event.type === 'click' && event.detail === 1), "Unexpected native activation mode");
                assert(reply.value === unsent && draft.value === draftBefore, "Retry changed composer or draft");
                assert(transcript.textContent.split("The original failed question.").length === 2,
                       "Original author text duplicated or disappeared");
                return {scenario, retryID, mode:keyboard ? "keyboard" : "pointer", events,
                        completed:true, draftPreserved:true, composerPreserved:true};
            }
            if (scenario === "outline-message-reading") {
                const dialog=q('#outline-help'), scroll=q('#outline-guide-scroll'), transcript=q('#outline-transcript');
                const tab=q('[data-outline-view=guide]'), jump=q('#outline-dialogue-jump'), focus=q('#outline-dialogue-focus');
                const count=q('#outline-unread-count'), tabCount=q('#outline-tab-unread-count');
                const nav=name=>q('#outline-message-'+name);
                const compact=visible(tab);
                const checks=[];
                const navigation=[];
                let screenshot=0;
                const capture=async suffix=>{
                    const serial=++screenshot;
                    window.webkit.messageHandlers.fixture.postMessage({command:'snapshot',suffix,serial});
                    await waitFor(()=>window.fixtureDone===serial);
                };
                const card=id=>transcript.querySelector('[data-outline-history-id="'+id+'"]');
                const startVisible=item=>{
                    if (!item || !visible(scroll)) return false;
                    const box=item.getBoundingClientRect(), view=scroll.getBoundingClientRect();
                    return box.top>=view.top-2 && box.top<view.bottom-24;
                };
                const selectGuide=async ()=>{
                    if (!visible(scroll)) tab.click();
                    await waitFor(()=>visible(scroll));
                };
                const paint=()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
                const stable=top=>Math.abs(scroll.scrollTop-top)<=2;
                const readingCards=()=>[...transcript.querySelectorAll('[data-outline-history-id^="reading-"]')];
                const number=()=>nav('position').textContent.split(' ').join('');
                function measureNavigation(expected) {
                    const steps=q('.outline-message-steps');
                    const controls=[...steps.children];
                    const bounds=steps.getBoundingClientRect();
                    const boxes=controls.map(control=>control.getBoundingClientRect());
                    assert(number()===expected && controls.every((control,i)=>
                        visible(control) && boxes[i].left>=bounds.left-1 && boxes[i].right<=bounds.right+1 &&
                        control.scrollWidth<=control.clientWidth+1 &&
                        (!i || boxes[i-1].right<=boxes[i].left+1)),
                        'Navigation overlaps or clips at '+bounds.width+'px: '+number());
                    navigation.push({position:number(),width:bounds.width,
                        gap:Math.min(...boxes.slice(1).map((box,i)=>box.left-boxes[i].right))});
                }
                await selectGuide();
                await waitFor(()=>!reply.disabled && card('history-9'));
                assert(count.hidden && tabCount.hidden, 'Previous history changed the unread count');
                const previousTotal=Number(number().split('/')[1]);
                assert(previousTotal===8, 'Historical results were not separated from author messages and errors');

                const idleReplyHeight = reply.clientHeight;
                reply.value = Array.from({length:8}, (_,i) => 'Review choice ' + (i + 1) + ' at the harbour.').join(String.fromCharCode(10));
                reply.dispatchEvent(new InputEvent('input', {bubbles:true,inputType:'insertText'}));
                await waitFor(()=>!q('[data-outline-action=guide]').disabled && reply.clientHeight>idleReplyHeight*2);
                q('[data-outline-action=guide]').click();
                await waitFor(()=>reply.disabled && transcript.querySelector('[data-state=sending]'));
                window.webkit.messageHandlers.fixture.postMessage({acceptDialogue:true});
                await waitFor(()=>transcript.querySelector('[data-state=waiting]'));
                assert(visible(reply) && reply.disabled && reply.value==='' &&
                    Math.abs(reply.clientHeight-idleReplyHeight)<=2,
                    'Accepted answer did not reveal the blank one-line composer while waiting');
                checks.push('accepted multi-line answer resets to a visible blank one-line field');
                scroll.scrollTop=0;
                await waitFor(()=>number().startsWith('1/'));
                await paint();
                const oldPosition=scroll.scrollTop;
                if (compact) {
                    q('[data-outline-view=draft]').click();
                    await waitFor(()=>!visible(scroll) && visible(pane));
                }
                window.webkit.messageHandlers.fixture.postMessage({phase:'complete'});
                await waitFor(()=>readingCards().length===3 && count.textContent==='3');
                if (compact) {
                    assert(visible(tabCount) && tabCount.textContent==='3' && visible(pane) && !visible(scroll),
                           'Hidden dialogue did not report three arrivals without opening the tab');
                    checks.push('hidden tab retains draft and reports unread 3');
                    await selectGuide();
                }
                await paint();
                assert(stable(oldPosition), 'Arrival moved away from the earlier dialogue: '+oldPosition+' to '+scroll.scrollTop);
                assert(readingCards().map(item=>item.dataset.outlineHistoryId).join() === 'reading-1,reading-2,reading-3',
                       'Batch responses are not in chronological order');
                assert(number().endsWith('/'+(previousTotal+3)), 'Live responses not counted exactly once');
                checks.push('stored messages read, three chronological live responses unread, prior position retained');

                assert(visible(jump) && jump.textContent.includes('새 메시지'), 'No unread jump from earlier dialogue');
                jump.click();
                await waitFor(()=>startVisible(card('reading-1')));
                assert(count.textContent==='3' && number()===(previousTotal+1)+'/'+(previousTotal+3),
                       'Unread jump should select the first unseen response without marking it read');
                measureNavigation('9/11');
                await capture('arrival');
                nav('last').click();
                await waitFor(()=>number()===(previousTotal+3)+'/'+(previousTotal+3));
                assert(count.textContent==='3', 'Last changed unread state');
                nav('prev').click();
                await waitFor(()=>startVisible(card('reading-2')));
                assert(count.textContent==='3', 'Previous changed unread state');
                nav('prev').click();
                await waitFor(()=>startVisible(card('reading-1')));
                nav('next').click();
                await waitFor(()=>startVisible(card('reading-2')) && count.textContent==='2');
                assert(card('reading-1').querySelector('.outline-read-message').disabled &&
                    !card('reading-2').querySelector('.outline-read-message').disabled, 'Next marked the wrong response');
                const mark=card('reading-2').querySelector('.outline-read-message');
                const beforeMark=scroll.scrollTop;
                if (compact) mark.click();
                else {
                    draft.focus({preventScroll:true});
                    draft.setSelectionRange(3,9);
                    const bounds=mark.getBoundingClientRect();
                    const x=bounds.x+bounds.width/2, y=bounds.y+bounds.height/2;
                    assert(document.activeElement===draft && mark.contains(document.elementFromPoint(x,y)),
                           'Native mark target or draft focus unavailable');
                    const serial=++screenshot;
                    const events=[];
                    const recordPointer=event=>{
                        if (event.target.closest('[data-outline-read-key]')?.dataset.outlineReadKey===mark.dataset.outlineReadKey)
                            events.push([event.type,event.isTrusted]);
                    };
                    const inputEvents=['mousedown','mouseup','click'];
                    for (const type of inputEvents) document.addEventListener(type,recordPointer,true);
                    window.webkit.messageHandlers.fixture.postMessage({command:'inline-retry-pointer',serial,x,y});
                    await waitFor(()=>window.fixtureDone===serial);
                    for (const type of inputEvents) document.removeEventListener(type,recordPointer,true);
                    assert(JSON.stringify(events)===JSON.stringify([['mousedown',true],['mouseup',true],['click',true]]),
                           'Expected one trusted native pointer activation for mark read');
                    assert(document.activeElement===draft && draft.selectionStart===3 && draft.selectionEnd===9 &&
                        visible(pane) && visible(scroll), 'Marking read moved the draft focus, selection, or visible pane');
                    checks.push('native mark read keeps the open draft and its active selection');
                }
                await waitFor(()=>count.textContent==='1');
                await paint();
                assert(stable(beforeMark) && !card('reading-3').querySelector('.outline-read-message').disabled,
                       'Marking one response read moved the message or marked the subsequent response');
                checks.push('unread jump and end/previous are passive, next and manual read affect only one message');

                window.webkit.messageHandlers.fixture.postMessage({publishReadingHistory:true});
                q('[data-outline-action=preview]').click();
                await waitFor(()=>!q('[data-outline-action=preview]').disabled);
                await selectGuide();
                await paint();
                assert(readingCards().length===3 && count.textContent==='1',
                       'Repeated settlement or History merge changed the unread count');
                assert(card('reading-3').querySelector('.outline-read-message') &&
                    !card('reading-3').querySelector('.outline-read-message').disabled,
                    'Unread mark was lost at History merge');
                checks.push('repeated settlement and History merge preserve single-copy unread state');

                let splitWidth=null;
                const divider=q('#outline-dialogue-divider');
                if (!compact) {
                    assert(visible(divider) && divider.getAttribute('role')==='separator' && divider.tabIndex===0,
                           'Wide split control is not reachable');
                    const original=Number(divider.getAttribute('aria-valuenow'));
                    divider.focus();
                    const resize=(key,shiftKey=false)=>divider.dispatchEvent(new KeyboardEvent('keydown',{bubbles:true,key,shiftKey}));
                    resize('Home');
                    await waitFor(()=>Number(divider.getAttribute('aria-valuenow'))===292);
                    nav('last').click();
                    await waitFor(()=>number()==='11/11');
                    nav('prev').click();
                    await waitFor(()=>number()==='10/11');
                    nav('prev').click();
                    await waitFor(()=>number()==='9/11');
                    await paint();
                    measureNavigation('9/11');
                    await capture('minimum-first');
                    nav('next').click();
                    await waitFor(()=>number()==='10/11');
                    await paint();
                    measureNavigation('10/11');
                    await capture('minimum-second');
                    for (let step=0;step<4;step++) resize('ArrowLeft',true);
                    for (let step=0;step<4;step++) resize('ArrowLeft');
                    splitWidth=await waitFor(()=>{
                        const width=Number(divider.getAttribute('aria-valuenow'));
                        return width>original && width;
                    });
                }
                const viewport=scroll.getBoundingClientRect(), controls=q('#outline-message-nav').getBoundingClientRect();
                assert(scroll.scrollHeight>scroll.clientHeight && scroll.clientWidth>=scroll.scrollWidth-1 &&
                    viewport.height>0 && controls.bottom<=innerHeight+1 && controls.top>=viewport.bottom-2,
                    'Long content or navigation is clipped by the dialogue layout');
                const input='Unsent first line.\\nUnsent second line.\\nUnsent third line.';
                reply.value=input;
                reply.dispatchEvent(new Event('input',{bubbles:true}));
                const toggle=q('#outline-reply-toggle');
                await waitFor(()=>visible(toggle));
                nav('last').click();
                await waitFor(()=>number()==='11/11');
                nav('prev').click();
                await waitFor(()=>startVisible(card('reading-2')));
                await paint();
                const passage=card('reading-2').querySelector('.advice-copy').textContent;
                const offset=()=>card('reading-2').getBoundingClientRect().top-scroll.getBoundingClientRect().top;
                const beforeFocus=offset();
                await capture('expanded');
                focus.click();
                await waitFor(()=>focus.getAttribute('aria-pressed')==='true' && startVisible(card('reading-2')));
                assert(visible(reply) && reply.value===input && card('reading-2').querySelector('.advice-copy').textContent===passage,
                       'Focus mode lost the visible message or draft reply');
                await capture('focused');
                focus.click();
                await waitFor(()=>focus.getAttribute('aria-pressed')==='false' && Math.abs(offset()-beforeFocus)<=2);
                if (splitWidth!==null) assert(Number(divider.getAttribute('aria-valuenow'))===splitWidth,
                    'Leaving focus mode changed the width');
                await capture('restored');
                toggle.click();
                await waitFor(()=>toggle.getAttribute('aria-expanded')==='false');
                focus.click();
                await waitFor(()=>focus.getAttribute('aria-pressed')==='true');
                focus.click();
                await waitFor(()=>focus.getAttribute('aria-pressed')==='false');
                toggle.click();
                await waitFor(()=>visible(reply));
                assert(reply.value===input && count.textContent==='1', 'Layout changed draft reply or unread result');
                checks.push('navigation fits at default and minimum panel widths; message, anchor, reply and unread state survive focus mode');

                nav('last').click();
                await waitFor(()=>number()===(previousTotal+3)+'/'+(previousTotal+3));
                nav('prev').click();
                await waitFor(()=>startVisible(card('reading-2')));
                await paint();
                const savedOffset=card('reading-2').getBoundingClientRect().top-scroll.getBoundingClientRect().top;
                q('[data-outline-action=close]').click();
                await waitFor(()=>!dialog.open);
                q('#editor-tools').click();
                const reopen=await waitFor(()=>[...document.querySelectorAll('#editor-dropdown button')].find(b=>b.textContent.includes('전체 개요 작성')));
                reopen.click();
                await waitFor(()=>dialog.open && !reply.disabled);
                await selectGuide();
                await waitFor(()=>readingCards().length===3 && count.textContent==='1');
                await waitFor(()=>Math.abs(card('reading-2').getBoundingClientRect().top-
                    scroll.getBoundingClientRect().top-savedOffset)<=2);
                assert(!card('reading-3').querySelector('.outline-read-message').disabled,
                       'Unread record did not survive reopening the dialogue');
                if (splitWidth!==null) {
                    assert(Number(q('#outline-dialogue-divider').getAttribute('aria-valuenow'))===splitWidth,
                           'Explicit reopen did not restore the preferred split width');
                }
                checks.push('explicit reopen reloads unread, reading anchor and preferred split through the fixture bridge');
                return {scenario, checks, compact, splitWidth, navigation, position:number(), unread:Number(count.textContent),
                        dimensions:[innerWidth,innerHeight], theme:expectedTheme};
            }
            if (scenario.startsWith("outline-dialogue-order")) {
                await waitFor(()=>!draft.hidden && draft.value.length>0 && !reply.disabled);
                if (!visible(q('#outline-guide-scroll'))) {
                    q('[data-outline-view=guide]').click();
                    await waitFor(()=>visible(q('#outline-guide-scroll')));
                }
                const scroll=q('#outline-guide-scroll'), transcript=q('#outline-transcript');
                const cards=()=>[...transcript.children].filter(item=>
                    item.querySelector('.advice-copy') || item.dataset.outlineDialogueKey?.startsWith('error:'));
                const messages=()=>cards().map(item=>{
                    const author=item.querySelector('strong'), copy=item.querySelector('.advice-copy');
                    return copy ? author.textContent+': '+copy.textContent : 'Error: '+item.textContent;
                });
                const hasHistory=!scenario.endsWith("-empty") && !scenario.endsWith("-history-error");
                const late=scenario.endsWith("-late");
                const history=[];
                for(let n=1;n<=(hasHistory?9:0);n++) {
                    if(n!==6) history.push('나: History question '+n);
                    history.push(n===2 ? 'Error: 요청 미완료' : '플롯 및 구성 설계: History answer '+n);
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
                const paint=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
                const move=async top=>{
                    await paint();
                    scroll.scrollTop=top;
                    await paint();
                };
                await waitFor(()=>messages().length===(late?0:history.length));
                assertMessages(late?[]:history,'Restored paginated dialogue order');
                if (!late && hasHistory) await waitFor(()=>startVisible(cards().at(-2)));
                if (hasHistory && !late) assert(scroll.scrollHeight>scroll.clientHeight,'History cannot scroll');
                const longQuestion='New question: '+('Where should the central choice become clear? ').repeat(220);
                const failingQuestion='Failing question: '+('What risks should Mara consider? ').repeat(220);
                const submit=async (text,scrollable)=>{
                    await move(0);
                    if (scrollable) assert(scroll.scrollHeight>scroll.clientHeight,'Cannot scroll prior dialogue');
                    reply.value=text;
                    reply.dispatchEvent(new Event('input',{bubbles:true}));
                    q('[data-outline-action=guide]').click();
                    await waitFor(()=>cards().at(-1)?.dataset.state==='sending' && messages().at(-1)==='나: '+text);
                    assertStart(cards().at(-1),'New authored message start not visible');
                    assert(cards().at(-1).clientHeight>scroll.clientHeight,'Long question fixture did not exceed viewport');
                    await waitFor(()=>reply.disabled && q('[data-outline-action=guide]').disabled);
                    await move(160);
                    const readingTop=scroll.scrollTop;
                    assert(readingTop>0,'Pending state fixture cannot scroll');
                    window.webkit.messageHandlers.fixture.postMessage({acceptDialogue:true});
                    await waitFor(()=>cards().at(-1)?.dataset.state==='waiting');
                    exactTop(readingTop,'Acceptance-only refresh moved the reading position');
                };
                await submit(longQuestion,hasHistory && !late);
                if (late) {
                    assertMessages(['나: '+longQuestion],'Live question before history restoration');
                    const authoredOffset=()=>cards().at(-1).getBoundingClientRect().top-scroll.getBoundingClientRect().top;
                    const beforeHistory=authoredOffset();
                    window.webkit.messageHandlers.fixture.postMessage({releaseHistory:true});
                    await waitFor(()=>messages().length===history.length+1);
                    assert(Math.abs(authoredOffset()-beforeHistory)<=2,'Late history moved the visible text of the live question');
                }
                assertMessages([...history,'나: '+longQuestion],'Live question order');
                await move(scroll.scrollHeight);
                const hideGuide=scenario.endsWith('-hidden');
                if (hideGuide) {
                    q('[data-outline-view=draft]').click();
                    await waitFor(()=>!visible(scroll));
                }
                window.webkit.messageHandlers.fixture.postMessage({phase:'complete'});
                await waitFor(()=>!reply.disabled && messages().at(-1)?.startsWith('플롯 및 구성 설계: The goal'));
                if (hideGuide) {
                    assert(!visible(scroll),'Plot result unexpectedly navigated from the draft');
                    q('[data-outline-view=guide]').click();
                    await waitFor(()=>visible(scroll));
                }
                const response='플롯 및 구성 설계: The goal and stakes are clear.\\nWhat does Mara fear losing?';
                assertMessages([...history,'나: '+longQuestion,response],'Completed question and response order');
                if (!hideGuide) assertStart(cards().at(-1),'Following the latest result did not show its start');
                const responseTop=scroll.scrollTop;
                q('#outline-message-first').click();
                await waitFor(()=>!startVisible(cards().at(-1)));
                await paint();
                const userTop=scroll.scrollTop;
                q('[data-outline-action=preview]').click();
                q('[data-outline-action=more]').click();
                q('[data-outline-action=more]').click();
                await new Promise(r=>setTimeout(r,350));
                exactTop(userTop,'Repeated completed snapshot or render moved reading position');
                const completed=[...history,'나: '+longQuestion,response];
                await submit(failingQuestion,true);
                const beforeFailure=scroll.scrollTop;
                window.webkit.messageHandlers.fixture.postMessage({phase:'failed'});
                await waitFor(()=>!reply.disabled && messages().at(-1)==='Error: Fixture evaluation timed out');
                const failed=[...completed,'나: '+failingQuestion,'Error: Fixture evaluation timed out'];
                exactTop(beforeFailure,'An error interrupted the earlier reading position');
                const errorTop=scroll.scrollTop;
                assert(draft.value.includes("A lighthouse keeper finds a ledger"),'History availability changed the working draft');
                assertMessages(failed,'Failed question and error order');
                assert(reply.value===failingQuestion,'Failed request did not restore submitted input');
                await move(160);
                const beforeReassess=scroll.scrollTop;
                const reassess=q('[data-outline-action=reevaluate]');
                if (visible(reassess)) reassess.click();
                else { q('[data-outline-action=more]').click(); q('[data-outline-action=more-reevaluate]').click(); }
                await waitFor(()=>reply.disabled);
                exactTop(beforeReassess,'Response-only request without message moved reading position');
                window.webkit.messageHandlers.fixture.postMessage({acceptDialogue:true});
                window.webkit.messageHandlers.fixture.postMessage({phase:'complete'});
                await waitFor(()=>!reply.disabled && messages().length===failed.length+1);
                const reassessed=[...failed,response];
                assertMessages(reassessed,'New response-only result order');
                exactTop(beforeReassess,'Response-only result interrupted the earlier reading position');
                const responseOnlyTop=scroll.scrollTop;
                await move(160);
                const afterReassess=scroll.scrollTop;
                q('[data-outline-action=more]').click(); q('[data-outline-action=more]').click();
                exactTop(afterReassess,'Rerender moved from the user-selected reading position');
                await move(scroll.scrollHeight);
                q('[data-outline-action=close]').click();
                await waitFor(()=>!q('#outline-help').open && visible(q('#editor-tools')));
                q('#editor-tools').click();
                const reopen=await waitFor(()=>[...document.querySelectorAll('#editor-dropdown button')].find(b=>b.textContent.includes('전체 개요 작성')));
                reopen.click();
                await waitFor(()=>q('#outline-help').open && !reply.disabled && !draft.hidden && draft.value.length>0);
                if (!visible(scroll)) {
                    q('[data-outline-view=guide]').click();
                    await waitFor(()=>visible(scroll));
                }
                await waitFor(()=>messages().length>=history.length);
                assertMessages(history,'Reopened stored dialogue order');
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
                const global=await waitFor(()=>q('#editor-dropdown [title="core_documents/global_outline.md"]')||[...q('#editor-dropdown').querySelectorAll('button')].find(b=>b.textContent.includes('전체 개요')));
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
            const global=await waitFor(()=>q('#editor-dropdown [title="core_documents/global_outline.md"]')||[...q('#editor-dropdown').querySelectorAll('button')].find(b=>b.textContent.includes('전체 개요')));
            global.click();
            await waitFor(()=>q('#core-choices .rail-row[aria-current="page"]'));
            q('#editor-ask').click();
            await waitFor(()=>q('.advice-transcript')?.textContent.includes('strengthen Mara'));
            assert(!q('.advice-transcript').textContent.includes('What is the chapter pacing?'),"Unrelated request leaked into prior lane");
        }
        const pending=await waitFor(()=>visible(q('.advice-composer-pending'))&&q('.advice-composer-pending'));
        const transcript=await waitFor(()=>q('.advice-transcript')?.textContent.includes('How can I strengthen Mara')&&q('.advice-transcript'));
        await waitFor(()=>[...transcript.querySelectorAll('.advice-message.author')].at(-1)?.textContent.includes('전송됨'));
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
        view.callAsyncJavaScript(script, arguments:["scenario":scenario, "expectedTheme":theme,
                                                   "expectedWidth":width, "expectedHeight":height], in:nil, in:.page) { result in
            switch result {
            case .success(let value):
                print("observations:", value)
                if self.checkingMessageReading {
                    guard self.keys["outline.guide"] == 1, self.keys["outline.start"] == 2,
                          self.keys["outline-reading.load"] == 2,
                          (self.keys["outline-reading.save"] ?? 0) > 0,
                          (self.keys["outline-reading.history-merge"] ?? 0) > 0 else {
                        print("unexpected message reading bridge requests", self.keys); exit(2)
                    }
                    self.finishObservations(value)
                    return
                }
                if self.author != nil || self.inlineRetryFixture || self.shortcutFixture || self.archiveFixture || self.reviewContinuity != nil {
                    self.finishObservations(value)
                    return
                }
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
                    self.finishObservations(value)
                    return
                }
                self.capture(to:self.output) {
                    if self.checkingDialogueOrder {
                        let historyPages = self.scenario.hasSuffix("-empty") || self.scenario.hasSuffix("-history-error") ? 1 : 2
                        if self.keys["editor-outline-dialogue", default: 0] < historyPages || self.keys["outline.guide", default: 0] != 2 || self.keys["outline.reevaluate", default: 0] != 1 || self.keys["outline.start", default: 0] != 2 {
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
            case .failure(let error):
                if self.author != nil { print("author stage", self.authorMilestone) }
                print("JS",error,"bridge requests",self.keys)
                self.capture(to:self.output.deletingPathExtension().appendingPathExtension("failed.png")){exit(2)}
            }
        }
    }
}
guard CommandLine.arguments.count == 7, let w=Int(CommandLine.arguments[5]), let h=Int(CommandLine.arguments[6]) else { exit(2) }
let check = Check(entry: URL(fileURLWithPath:CommandLine.arguments[1]), output:URL(fileURLWithPath:CommandLine.arguments[2]), scenario:CommandLine.arguments[3], theme:CommandLine.arguments[4], width:w, height:h)
check.start()
