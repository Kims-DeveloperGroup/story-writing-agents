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
    var heldHistoryReply: [String: Any]?
    var dialogueAccepted = false
    var checkingDialogueOrder: Bool { scenario.hasPrefix("outline-dialogue-order") }
    let outline = "# Global outline\n\n## Premise\nA lighthouse keeper finds a ledger with missing entries.\n\n## Characters\nMara, the keeper, wants to protect her brother.\n\n## Plot\nA storm approaches the harbour. Mara must decide who to trust."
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
        window.orderFront(nil)
        web.navigationDelegate = self
        web.loadFileURL(entry, allowingReadAccessTo: entry.deletingLastPathComponent())
        DispatchQueue.main.asyncAfter(deadline: .now() + 30) { print("fixture timeout"); exit(2) }
        app.run()
    }
    func state() -> [String: Any] {
        let startsCurrent = checkingDialogueOrder || ["outline-current", "outline-proposal", "outline-reassess", "outline-guide"].contains(scenario)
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
            "progress": active == nil ? NSNull() as Any : ["elapsed_seconds": tick, "reasoning_observed": tick > 0],
            "evaluating": evaluating,
            "error": phase == "failed" ? "Fixture evaluation timed out" : NSNull() as Any,
            "outline": [
                "state_revision": 1, "draft_sha256": String(repeating: "1", count: 64),
                "status": finished && phase != "failed" ? "in_progress" : "evaluation_needed", "evaluation_state": finished && phase != "failed" ? "current" : "missing",
                "evaluated_sha256": NSNull(), "evaluation": NSNull(), "evaluation_needs_refresh": true,
                "required_remaining": 0, "improvement_remaining": 0, "deferred_remaining": 0,
                "section_states": [], "assessment": [], "complete": false, "todos": [],
                "current_todo_id": NSNull(), "current_section": NSNull(), "recommended_todo_id": NSNull(),
                "working_context": ["ideas": [], "open_questions": []],
                "recovery": "ready", "restored_work": false, "needs_initial_evaluation": pending == nil && !startsCurrent,
                "document_sources": ["draft","original"], "history_group_id":"plot-fixture-group", "revision": 1, "preset": "novel", "blank": false,
                "deferred": [], "sections": [], "preview_open": preview, "can_preview": true,
                "writing": false, "evaluating": evaluating,
                "guidance": finished && phase != "failed" ? ["message":"The goal and stakes are clear.", "question":"What does Mara fear losing?"] as [String:Any] : NSNull() as Any, "answers": [], "default_answer_id": NSNull(),
                "preset_suggestion": NSNull(), "switch_suggestion": NSNull(), "proposed_edit": NSNull(),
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
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.name == "fixture", let data = message.body as? [String:Any] {
            if let next = data["phase"] as? String { phase = next }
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
            case "start": reply["result"] = state()
            case "preview": preview = true; reply["result"] = state()
            case "document": reply["result"] = ["buffer": outline, "revision": 1, "state_revision": 1, "source": "draft", "draft_sha256": String(repeating:"1",count:64)]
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
        await waitFor(()=>visible(q('#editor-tools'))&&q('#core-choices [aria-current="page"]'));
        await document.fonts.ready;
        if (scenario.startsWith("outline")) {
            q('#editor-tools').click();
            const menu = await waitFor(()=>[...document.querySelectorAll('#editor-dropdown button')].find(b=>b.textContent.includes('Get outline help')));
            menu.click();
            const draft = q('#outline-draft'), pane=q('#outline-document-panel'), reply=q('#outline-reply');
            if (!visible(pane)) {
                const tab=q('[data-outline-view=draft]'); tab?.click();
                await waitFor(()=>visible(pane));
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
                assert(!visible(overlay),"Compact Plot tab still displays draft overlay");
                assert(reply.disabled&&q('[data-outline-action=guide]').disabled,"Plot composer is not locked");
                return {scenario,text:composer.textContent.trim(),animation:await animation(composer)};
            }
            if (scenario === "outline-suspend") {
                q('[data-outline-action=close]').click();
                const editorOverlay=await waitFor(()=>visible(q('#editor-outline-pending'))&&q('#editor-outline-pending'));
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
            await new Promise(r=>setTimeout(r,700));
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
