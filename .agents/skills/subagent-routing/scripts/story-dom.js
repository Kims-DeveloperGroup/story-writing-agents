// Inserted only into the disposable copy of host.js. Product page and pipe remain intact.
const storyTestRoot = TEST_CONTROL_PATH;
const storyTestViewport = TEST_VIEWPORT;
let storyTestLast = "";
let storyTestBusy = false;
let storyTestUnsupportedNativeAction = null;

function storyTestRejectNativePicker(id, action) {
    storyTestUnsupportedNativeAction = action;
    rejectRequest(id, "Native file pickers are outside background DOM client verification.");
}

function storyTestReply(reply) {
    reply.host = {
        pid: $.NSProcessInfo.processInfo.processIdentifier,
        active: app.isActive,
        key: window.isKeyWindow,
        visible: window.isVisible
    };
    if (storyTestUnsupportedNativeAction !== null) {
        reply.unsupportedNativeAction = storyTestUnsupportedNativeAction;
    }
    $(JSON.stringify(reply)).writeToFileAtomicallyEncodingError(
        $(storyTestRoot + "/response.json"), true, $.NSUTF8StringEncoding, null
    );
    storyTestBusy = false;
}

function storyTestInactive() {
    return !app.isActive && !window.isKeyWindow && !window.isVisible;
}

function storyTestTick() {
    if (!ready || storyTestBusy) return;
    const path = storyTestRoot + "/command.json";
    if (!$.NSFileManager.defaultManager.fileExistsAtPath($(path))) return;
    let command;
    try {
        const data = $.NSString.stringWithContentsOfFileEncodingError(
            $(path), $.NSUTF8StringEncoding, null
        );
        command = JSON.parse(ObjC.unwrap(data));
    } catch (_error) {
        return;
    }
    if (!/^[a-f0-9]{32}$/.test(command.id) || command.id === storyTestLast) return;
    storyTestLast = command.id;
    storyTestBusy = true;
    if (!storyTestInactive()) {
        storyTestReply({id: command.id, error: "Test host is active, key or visible"});
        return;
    }
    web.evaluateJavaScriptCompletionHandler("JSON.stringify([window.innerWidth, window.innerHeight])", function (size, error) {
        if (error && !error.isNil()) {
            storyTestReply({id: command.id, error: ObjC.unwrap(error.localizedDescription)});
            return;
        }
        let viewport;
        try { viewport = JSON.parse(ObjC.unwrap(size)); } catch (_error) { viewport = null; }
        if (!Array.isArray(viewport) || viewport.length !== 2 ||
            !viewport.every(value => Number.isInteger(value) && value > 0) ||
            (storyTestViewport && viewport.some((value, i) => value !== storyTestViewport[i]))) {
            storyTestReply({id: command.id, error: "Unexpected CSS viewport", viewport,
                expectedViewport: storyTestViewport});
            return;
        }
        if (!storyTestInactive()) {
            storyTestReply({id: command.id, error: "Test host is active, key or visible", viewport,
                expectedViewport: storyTestViewport});
            return;
        }
        storyTestEvaluate(command, viewport);
    });
}

function storyTestEvaluate(command, initialViewport) {
    const source = "JSON.stringify({value: (" + command.js + "), viewport: [window.innerWidth, window.innerHeight]})";
    web.evaluateJavaScriptCompletionHandler(source, function (value, error) {
        if (error && !error.isNil()) {
            storyTestReply({id: command.id, error: ObjC.unwrap(error.localizedDescription)});
            return;
        }
        let result;
        try {
            result = JSON.parse(ObjC.unwrap(value));
        } catch (_error) {
            storyTestReply({id: command.id, error: "Unserializable page result"});
            return;
        }
        const reply = {id: command.id, result: result.value, viewport: result.viewport,
            expectedViewport: storyTestViewport};
        if (!Array.isArray(result.viewport) || result.viewport.length !== 2 ||
            !result.viewport.every(value => Number.isInteger(value) && value > 0) ||
            result.viewport.some((value, i) => value !== initialViewport[i]) ||
            (storyTestViewport && result.viewport.some((value, i) => value !== storyTestViewport[i])) ||
            !storyTestInactive()) {
            storyTestReply({...reply, error: "Unexpected host state or CSS viewport"});
            return;
        }
        if (!command.capture) {
            storyTestReply(reply);
            return;
        }
        web.takeSnapshotWithConfigurationCompletionHandler(
            $.WKSnapshotConfiguration.alloc.init, function (image, failure) {
                if (!image || image.isNil() || (failure && !failure.isNil())) {
                    storyTestReply({id: command.id, error: "WKWebView snapshot failed"});
                    return;
                }
                const png = $.NSBitmapImageRep.alloc.initWithData(image.TIFFRepresentation)
                    .representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $.NSDictionary.dictionary);
                const target = storyTestRoot + "/" + command.id + ".png";
                if (!png.writeToFileAtomically($(target), true)) {
                    storyTestReply({id: command.id, error: "Cannot write PNG"});
                    return;
                }
                reply.screenshot = target;
                storyTestReply(reply);
            }
        );
    });
}
