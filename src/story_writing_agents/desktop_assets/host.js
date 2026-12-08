// System JavaScript for Automation host for the locally installed Story window.
ObjC.import("AppKit");
ObjC.import("WebKit");
ObjC.bindFunction("exit", ["void", ["int"]]);
ObjC.bindFunction("getppid", ["int", []]);

const app = $.NSApplication.sharedApplication;
const input = $.NSFileHandle.fileHandleWithStandardInput;
const output = $.NSFileHandle.fileHandleWithStandardOutput;
const notices = $.NSNotificationCenter.defaultCenter;
const requestLimit = 4096;
const responseLimit = 1048576;
const parent = $.getppid();
let window;
let web;
let sourceURL;
let ready = false;
let received = "";
const earlyRequests = [];

function writeJSON(value) {
    output.writeData($(JSON.stringify(value) + "\n").dataUsingEncoding($.NSUTF8StringEncoding));
}

function emitRequest(message) {
    const frame = message.frameInfo;
    if (frame.isMainFrame !== true || ObjC.unwrap(frame.securityOrigin.protocol) !== "file") return;
    const location = frame.request.URL;
    if (!location || location.isNil() || ObjC.unwrap(location.absoluteString) !== sourceURL) return;
    const value = ObjC.deepUnwrap(message.body);
    const packet = $(JSON.stringify(value) + "\n").dataUsingEncoding($.NSUTF8StringEncoding);
    if (packet.length > requestLimit) return;
    if (ready) output.writeData(packet);
    else if (earlyRequests.length < 16) earlyRequests.push(packet);
}

function receiveReplies(notice) {
    const chunk = notice.userInfo.objectForKey($.NSFileHandleNotificationDataItem);
    if (!chunk.length) {
        $.exit(0);
        return;
    }
    received += ObjC.unwrap($.NSString.alloc.initWithDataEncoding(chunk, $.NSASCIIStringEncoding));
    let newline = received.indexOf("\n");
    while (newline !== -1) {
        if (newline < responseLimit) {
            const line = received.slice(0, newline);
            if (line === '{"event":"shutdown"}') {
                $.exit(0);
                return;
            }
            web.evaluateJavaScriptCompletionHandler(
                "window.storyReceive(" + line + ")",
                function (_result, _error) {},
            );
        }
        received = received.slice(newline + 1);
        newline = received.indexOf("\n");
    }
    if (received.length > responseLimit) {
        $.exit(2);
        return;
    }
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
                    for (const packet of earlyRequests) output.writeData(packet);
                    earlyRequests.length = 0;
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
        "windowWillClose:": {
            types: ["void", ["id"]],
            implementation: function (_notice) {
                $.exit(0);
            },
        },
        "storyQuit:": {
            types: ["void", ["id"]],
            implementation: function (_sender) {
                $.exit(0);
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
