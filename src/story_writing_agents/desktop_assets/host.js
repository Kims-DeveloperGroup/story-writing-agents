// System JavaScript for Automation host for the locally installed Story window.
ObjC.import("AppKit");
ObjC.import("WebKit");
ObjC.bindFunction("exit", ["void", ["int"]]);
ObjC.bindFunction("getppid", ["int", []]);

const app = $.NSApplication.sharedApplication;
const input = $.NSFileHandle.fileHandleWithStandardInput;
const output = $.NSFileHandle.fileHandleWithStandardOutput;
const notices = $.NSNotificationCenter.defaultCenter;
// Match the private Python pipe's bounds. One 8 MiB item can expand sixfold in JSON.
const requestLimit = 56 * 1024 * 1024;
const responseLimit = 56 * 1024 * 1024;
const deliveryChunk = 512 * 1024;
const parent = $.getppid();
let window;
let web;
let sourceURL;
let ready = false;
let responseLength = 0;
let responseParts = [];
let queuedBytes = 0;
let active = null;
let closeToken = null;
let nativePanel = null;
const queued = [];

function writeJSON(value) {
    output.writeData($(JSON.stringify(value) + "\n").dataUsingEncoding($.NSUTF8StringEncoding));
}

function validRequestID(id) {
    return (typeof id === "string" && id.length > 0 && id.length <= 128 && [...id].length <= 64)
        || (Number.isSafeInteger(id) && id >= 0);
}

function writeNextRequest() {
    if (!ready || active !== null || !queued.length) return;
    active = queued.shift();
    queuedBytes -= active.bytes;
    output.writeData(active.packet);
}

function writeNativeReply(reply) {
    const message = JSON.stringify(JSON.stringify(reply));
    web.evaluateJavaScriptCompletionHandler(
        "window.storyReceive(JSON.parse(" + message + ")); void 0;",
        function (_result, _error) {},
    );
}

function rejectRequest(id, detail) {
    writeNativeReply({id, ok: false, error: detail});
}

function choosePath(id, action, data) {
    if (!data || Object.keys(data).length !== 1 || (data.path !== null &&
        (typeof data.path !== "string" || !data.path.startsWith("/") || data.path.length > 4096 || data.path.includes("\0")))) {
        rejectRequest(id, "Choose an absolute path for the native file picker.");
        return;
    }
    if (nativePanel !== null) {
        rejectRequest(id, "Complete the open file picker first.");
        return;
    }
    const folder = action === "choose-folder";
    const newFolder = action === "choose-new-folder";
    try {
        const panel = folder ? $.NSOpenPanel.openPanel : $.NSSavePanel.savePanel;
        panel.canCreateDirectories = false;
        if (folder) {
            panel.canChooseDirectories = true;
            panel.canChooseFiles = false;
            panel.allowsMultipleSelection = false;
            panel.resolvesAliases = false;
        } else {
            panel.nameFieldStringValue = $(newFolder ? "New Story workspace" : "story-archive.json");
            panel.extensionHidden = false;
            if (newFolder) {
                panel.title = $("Choose a new workspace folder");
                panel.prompt = $("Choose Folder");
                panel.nameFieldLabel = $("Folder name:");
            }
        }
        if (data.path !== null) {
            const directory = Ref();
            if ($.NSFileManager.defaultManager.fileExistsAtPathIsDirectory($(data.path), directory) && directory[0]) {
                panel.directoryURL = $.NSURL.fileURLWithPathIsDirectory($(data.path), true);
            } else if (!folder) {
                const target = $.NSURL.fileURLWithPath($(data.path));
                panel.directoryURL = target.URLByDeletingLastPathComponent;
                panel.nameFieldStringValue = target.lastPathComponent;
            }
        }
        nativePanel = panel;
        panel.beginSheetModalForWindowCompletionHandler(window, function (response) {
            nativePanel = null;
            if (response === $.NSModalResponseCancel) {
                writeNativeReply({id, ok: true, result: {path: null}});
                return;
            }
            const url = panel.URL;
            if (response !== $.NSModalResponseOK || !url || url.isNil() || !url.isFileURL) {
                rejectRequest(id, "The native file picker did not return a local path.");
                return;
            }
            const path = ObjC.unwrap(url.path);
            if (!folder) {
                const entry = $.NSFileManager.defaultManager.attributesOfItemAtPathError($(path), null);
                if (entry && !entry.isNil()) {
                    rejectRequest(id, newFolder ? "Choose a folder name that does not exist yet." :
                        "The archive destination already exists. Choose a new file.");
                    return;
                }
            }
            writeNativeReply({id, ok: true, result: {path}});
        });
    } catch (_error) {
        nativePanel = null;
        rejectRequest(id, "The native file picker is unavailable.");
    }
}

function requestWindowClose() {
    if (!ready) return true;
    if (closeToken === null) {
        const token = ObjC.unwrap($.NSUUID.UUID.UUIDString);
        closeToken = token;
        web.evaluateJavaScriptCompletionHandler(
            "window.storyWindowCloseRequested(" + JSON.stringify(token) + "); void 0;",
            function (_result, error) {
                // Keep the window open if its draft owner cannot answer.
                if (error && !error.isNil() && closeToken === token) closeToken = null;
            },
        );
    }
    return false;
}

function resolveWindowClose(id, data) {
    if (!data || Object.keys(data).length !== 2 || closeToken === null
        || data.token !== closeToken || typeof data.approved !== "boolean") {
        rejectRequest(id, "This window close request is no longer current.");
        return;
    }
    const approved = data.approved;
    closeToken = null;
    const reply = JSON.stringify({id, ok: true});
    web.evaluateJavaScriptCompletionHandler(
        "window.storyReceive(" + reply + "); void 0;",
        function (_result, error) {
            if (approved && (!error || error.isNil())) window.close;
        },
    );
}

function emitRequest(message) {
    const frame = message.frameInfo;
    if (frame.isMainFrame !== true || ObjC.unwrap(frame.securityOrigin.protocol) !== "file") return;
    const location = frame.request.URL;
    if (!location || location.isNil() || ObjC.unwrap(location.absoluteString) !== sourceURL) return;
    const value = ObjC.deepUnwrap(message.body);
    if (!value || !validRequestID(value.id)) return;
    if (Object.keys(value).length !== 3 || typeof value.action !== "string" ||
        !value.data || typeof value.data !== "object" || Array.isArray(value.data)) {
        rejectRequest(value.id, "Unknown desktop action or invalid fields.");
        return;
    }
    if (value.action === "window-close-decision") {
        resolveWindowClose(value.id, value.data);
        return;
    }
    if (value.action === "choose-folder" || value.action === "choose-new-folder" || value.action === "choose-export") {
        choosePath(value.id, value.action, value.data);
        return;
    }
    if (value.action === "quit-window") {
        if (Object.keys(value.data).length !== 0) {
            rejectRequest(value.id, "Quit requires no fields.");
            return;
        }
        writeNativeReply({id: value.id, ok: true, result: {}});
        window.performClose(null);
        return;
    }
    // Keep the bounded ID first so the backend can report an oversized frame.
    const line = JSON.stringify({id: value.id, action: value.action, data: value.data});
    const packet = $(line + "\n").dataUsingEncoding($.NSUTF8StringEncoding);
    const bytes = Number(packet.length);
    if (!Number.isSafeInteger(bytes) || bytes <= 0 || bytes > requestLimit) {
        rejectRequest(value.id, "The desktop request exceeds the message limit.");
        return;
    }
    if (queued.length >= 16 || queuedBytes + bytes > requestLimit) {
        rejectRequest(value.id, "The desktop is busy. Try this action again.");
        return;
    }
    queued.push({id: value.id, packet, bytes});
    queuedBytes += bytes;
    // One request at a time prevents both pipes filling during a long reply.
    writeNextRequest();
}

function completeReply(line) {
    if (line === '{"event":"shutdown"}') {
        $.exit(0);
        return;
    }
    if (active === null) {
        $.exit(2);
        return;
    }
    // A bounded progress frame belongs to the active request. It must not
    // release the pipe slot or resolve that request before its terminal reply.
    if (line.length <= 32768) {
        const message = JSON.parse(line);
        if (Object.prototype.hasOwnProperty.call(message, "progress")) {
            const snapshot = message.snapshot;
            const legacy = Object.keys(message).length === 2 && message.progress === "reasoning_activity";
            const current = Object.keys(message).length === 3 && message.progress === "request_progress"
                && snapshot && Object.keys(snapshot).length === 4
                && Number.isSafeInteger(snapshot.elapsed_seconds) && snapshot.elapsed_seconds >= 0
                && typeof snapshot.reasoning_observed === "boolean"
                && (snapshot.activity === null || typeof snapshot.activity === "string")
                && typeof snapshot.reasoning_summary === "string" && snapshot.reasoning_summary.length <= 4096;
            if (message.id === active.id && (legacy || current)) writeNativeReply(message);
            return;
        }
    }
    function finish(_result, error) {
        if (error && !error.isNil()) {
            rejectRequest(active.id, "The desktop could not display the response.");
        }
        active = null;
        writeNextRequest();
    }
    if (line.length <= deliveryChunk) {
        web.evaluateJavaScriptCompletionHandler(
            "window.storyReceive(JSON.parse(" + JSON.stringify(line) + ")); void 0;",
            finish,
        );
        return;
    }
    // Transfer large responses in bounded WebKit calls. The page parses exactly
    // one response after the last part, so a partial snapshot is never displayed.
    let offset = 0;
    function deliver(_result, error) {
        if (error && !error.isNil()) {
            finish(null, error);
            return;
        }
        const part = JSON.stringify(line.slice(offset, offset + deliveryChunk));
        const initialize = offset === 0 ? "window.storyNativeReplyParts = [];" : "";
        offset += deliveryChunk;
        let script = initialize + "window.storyNativeReplyParts.push(" + part + ");";
        const last = offset >= line.length;
        if (last) {
            script += "{ const storyReply = window.storyNativeReplyParts.join('');"
                + "delete window.storyNativeReplyParts; window.storyReceive(JSON.parse(storyReply)); }";
        }
        web.evaluateJavaScriptCompletionHandler(script + "void 0;", last ? finish : deliver);
    }
    deliver();
}

function appendResponsePart(part) {
    responseLength += part.length;
    if (responseLength >= responseLimit + 1) {
        $.exit(2);
        return;
    }
    if (part.length) responseParts.push(part);
}

function receiveReplies(notice) {
    const chunk = notice.userInfo.objectForKey($.NSFileHandleNotificationDataItem);
    if (Number(chunk.length) === 0) {
        $.exit(0);
        return;
    }
    const incoming = ObjC.unwrap($.NSString.alloc.initWithDataEncoding(chunk, $.NSASCIIStringEncoding));
    let start = 0;
    let end = incoming.indexOf("\n");
    while (end !== -1) {
        appendResponsePart(incoming.slice(start, end));
        const line = responseParts.join("");
        responseParts = [];
        responseLength = 0;
        completeReply(line);
        start = end + 1;
        end = incoming.indexOf("\n", start);
    }
    appendResponsePart(incoming.slice(start));
    input.readInBackgroundAndNotify;
}

ObjC.registerSubclass({
    name: "StoryDesktopBridge",
    methods: {
        "userContentController:didReceiveScriptMessage:": {
            types: ["void", ["id", "id"]],
            implementation: function (_controller, message) {
                emitRequest(message);
            },
        },
        "webView:didFinishNavigation:": {
            types: ["void", ["id", "id"]],
            implementation: function (view, _navigation) {
                if (ready || ObjC.unwrap(view.URL.absoluteString) !== sourceURL) return;
                view.evaluateJavaScriptCompletionHandler("typeof window.storyReceive", function (value, _error) {
                    if (ObjC.unwrap(value) !== "function") {
                        $.exit(2);
                        return;
                    }
                    ready = true;
                    writeJSON({event: "ready"});
                    writeNextRequest();
                    window.makeKeyAndOrderFront(null);
                    app.activateIgnoringOtherApps(true);
                });
            },
        },
        "storyDataAvailable:": {
            types: ["void", ["id"]],
            implementation: function (notice) {
                receiveReplies(notice);
            },
        },
        "windowShouldClose:": {
            types: ["bool", ["id"]],
            implementation: function (_sender) {
                return requestWindowClose();
            },
        },
        "windowWillClose:": {
            types: ["void", ["id"]],
            implementation: function (_notice) {
                $.exit(0);
            },
        },
        "storyQuit:": {
            types: ["void", ["id"]],
            implementation: function (_sender) {
                window.performClose(null);
            },
        },
        "storyParentWatch:": {
            types: ["void", ["id"]],
            implementation: function (_timer) {
                if ($.getppid() !== parent) $.exit(0);
            },
        },
    },
});

function literalURL(url) {
    return ObjC.unwrap(url.absoluteString).replace(/[.*+?^$(){}|\[\]\\]/g, "\\$&");
}

function loadRules(entry, directory, storePath) {
    // A local file is the only document. Styles, scripts, fonts and images can
    // load from the installed assets directory. Every other URL stays blocked.
    const rules = [
        {trigger: {"url-filter": ".*"}, action: {type: "block"}},
        {trigger: {"url-filter": "^" + literalURL(entry) + "$", "url-filter-is-case-sensitive": true},
         action: {type: "ignore-previous-rules"}},
        {trigger: {"url-filter": "^" + literalURL(directory), "url-filter-is-case-sensitive": true,
                   "resource-type": ["style-sheet", "script", "font", "image"]},
         action: {type: "ignore-previous-rules"}},
    ];
    const store = $.WKContentRuleListStore.storeWithURL($.NSURL.fileURLWithPath(storePath));
    let finished = false;
    let compiled;
    store.compileContentRuleListForIdentifierEncodedContentRuleListCompletionHandler(
        "StoryDesktop", JSON.stringify(rules), function (value, _error) {
            compiled = value;
            finished = true;
        },
    );
    const loop = $.NSRunLoop.currentRunLoop;
    const deadline = Date.now() + 4000;
    while (!finished && Date.now() < deadline) {
        loop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.02));
    }
    if (!compiled || compiled.isNil()) throw Error("Story could not apply its local content policy.");
    return compiled;
}

function run(args) {
    if (parent <= 1) throw Error("The Story window has no backend process.");
    const entry = $.NSURL.fileURLWithPath(args[0]);
    const directory = $.NSURL.fileURLWithPathIsDirectory(ObjC.unwrap(entry.URLByDeletingLastPathComponent.path), true);
    sourceURL = ObjC.unwrap(entry.absoluteString);
    const rules = loadRules(entry, directory, args[1]);
    const configuration = $.WKWebViewConfiguration.alloc.init;
    configuration.websiteDataStore = $.WKWebsiteDataStore.nonPersistentDataStore;
    configuration.limitsNavigationsToAppBoundDomains = true;
    configuration.preferences.javaScriptCanOpenWindowsAutomatically = false;
    const bridge = $.StoryDesktopBridge.alloc.init;
    const controller = configuration.userContentController;
    controller.addContentRuleList(rules);
    controller.addScriptMessageHandlerName(bridge, "story");

    app.setActivationPolicy($.NSApplicationActivationPolicyRegular);
    const screen = $.NSScreen.mainScreen;
    if (!screen || screen.isNil()) throw Error("No macOS display supports the Story window.");
    const visible = screen.visibleFrame.size;
    const width = Math.max(1, Math.min(1360, visible.width - 16));
    const height = Math.max(1, Math.min(860, visible.height - 44));
    const content = $.NSMakeRect(0, 0, width, height);
    const style = $.NSWindowStyleMaskTitled | $.NSWindowStyleMaskClosable
        | $.NSWindowStyleMaskMiniaturizable | $.NSWindowStyleMaskResizable;
    window = $.NSWindow.alloc.initWithContentRectStyleMaskBackingDefer(content, style, $.NSBackingStoreBuffered, false);
    window.title = "Story";
    window.releasedWhenClosed = false;
    window.minSize = $.NSMakeSize(Math.min(width, 420), Math.min(height, 360));
    window.delegate = bridge;
    web = $.WKWebView.alloc.initWithFrameConfiguration(content, configuration);
    web.navigationDelegate = bridge;
    window.contentView = web;
    window.center;

    const mainMenu = $.NSMenu.alloc.init;
    const appItem = $.NSMenuItem.alloc.init;
    const storyMenu = $.NSMenu.alloc.initWithTitle("Story");
    const quit = $.NSMenuItem.alloc.initWithTitleActionKeyEquivalent("Quit Story", "storyQuit:", "q");
    quit.target = bridge;
    storyMenu.addItem(quit);
    appItem.submenu = storyMenu;
    mainMenu.addItem(appItem);
    app.mainMenu = mainMenu;

    notices.addObserverSelectorNameObject(
        bridge, "storyDataAvailable:", $.NSFileHandleReadCompletionNotification, input,
    );
    input.readInBackgroundAndNotify;
    $.NSTimer.scheduledTimerWithTimeIntervalTargetSelectorUserInfoRepeats(
        1, bridge, "storyParentWatch:", null, true,
    );
    web.loadFileURLAllowingReadAccessToURL(entry, directory);
    app.run;
    notices.removeObserver(bridge);
}
