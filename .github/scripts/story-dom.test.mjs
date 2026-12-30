import { test } from 'node:test';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';

const run = code => execFileSync('python3', ['-c', code], { encoding: 'utf8' });
const load = `
import importlib.util
spec = importlib.util.spec_from_file_location('story_dom', '.agents/skills/subagent-routing/scripts/story-dom.py')
dom = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dom)
`;

test('bridge gates page execution and capture on live host and viewport state', () => {
  const source = readFileSync('.agents/skills/subagent-routing/scripts/story-dom.js', 'utf8');
  function exercise({ active = false, key = false, visible = false, initial = [650, 740],
                      final = initial, capture = false, snapshotFailure = false,
                      activateDuringProbe = false } = {}) {
    const command = { id: 'a'.repeat(32), js: 'sideEffect()', capture };
    const calls = [];
    let reply;
    const $ = value => ({ value, writeToFileAtomicallyEncodingError() { reply = JSON.parse(value); } });
    $.NSFileManager = { defaultManager: { fileExistsAtPath: () => true } };
    $.NSString = { stringWithContentsOfFileEncodingError: () => JSON.stringify(command) };
    $.NSProcessInfo = { processInfo: { processIdentifier: 99 } };
    $.WKSnapshotConfiguration = { alloc: { init: {} } };
    $.NSBitmapImageRep = { alloc: { initWithData: () => ({ representationUsingTypeProperties: () => ({
      writeToFileAtomically: () => true,
    }) }) } };
    $.NSDictionary = { dictionary: {} };
    const app = { isActive: active };
    const win = { isKeyWindow: key, isVisible: visible };
    const web = {
      evaluateJavaScriptCompletionHandler(source, callback) {
        calls.push(source);
        if (calls.length === 1) {
          if (activateDuringProbe) app.isActive = true;
          callback(JSON.stringify(initial), null);
        } else callback(JSON.stringify({ value: 'done', viewport: final }), null);
      },
      takeSnapshotWithConfigurationCompletionHandler(_config, callback) {
        calls.push('snapshot');
        callback(snapshotFailure ? null : { isNil: () => false, TIFFRepresentation: {} }, null);
      },
    };
    const context = vm.createContext({ $, ObjC: { unwrap: value => value }, app, window: win, web, ready: true,
      TEST_CONTROL_PATH: '/tmp/story-dom-test', TEST_VIEWPORT: [650, 740] });
    vm.runInContext(source + '\nstoryTestTick();', context);
    return { calls, reply };
  }
  for (const state of [{ active: true }, { key: true }, { visible: true }]) {
    const result = exercise(state);
    assert.equal(result.calls.length, 0);
    assert.match(result.reply.error, /active, key or visible/);
  }
  for (const state of [{ initial: [651, 740] }, { initial: null }, { activateDuringProbe: true }]) {
    const result = exercise(state);
    assert.equal(result.calls.length, 1);
    assert.ok(result.reply.error);
  }
  const normal = exercise();
  assert.equal(normal.calls.length, 2);
  assert.equal(normal.reply.result, 'done');
  assert.deepEqual(normal.reply.viewport, [650, 740]);
  const changed = exercise({ final: [651, 740], capture: true });
  assert.equal(changed.calls.length, 2);
  assert.match(changed.reply.error, /viewport/);
  const failed = exercise({ capture: true, snapshotFailure: true });
  assert.equal(failed.calls.at(-1), 'snapshot');
  assert.match(failed.reply.error, /snapshot failed/);
  const captured = exercise({ capture: true });
  assert.equal(captured.reply.screenshot, '/tmp/story-dom-test/' + 'a'.repeat(32) + '.png');
});

test('viewport parser accepts complete bounded dimensions and rejects malformed values', () => {
  run(load + `
import argparse
assert dom.viewport_size('650x740') == (650, 740)
assert dom.viewport_size('1360x860') == (1360, 860)
assert dom.viewport_size('1x2048') == (1, 2048)
assert dom.viewport_size('2048x1') == (2048, 1)
for value in ('', '650', '650x', 'x740', '0x740', '650x0', '2049x740', '650x2049', '-1x740', '650X740', '650x740x1'):
    try: dom.viewport_size(value)
    except argparse.ArgumentTypeError: pass
    else: raise AssertionError(value)
`);
});

test('launch preserves the default host and injects only verified viewport markers', () => {
  run(load + `
import sys, tempfile, types
from pathlib import Path
from unittest.mock import patch
package = types.ModuleType('story_writing_agents'); package.__path__ = []
desktop = types.ModuleType('story_writing_agents.writing_desktop')
desktop.__file__ = str(dom.CANDIDATE / 'src/story_writing_agents/writing_desktop.py')
cli = types.ModuleType('story_writing_agents.cli'); cli.main = lambda args: 0
package.writing_desktop = desktop
modules = {'story_writing_agents': package, 'story_writing_agents.writing_desktop': desktop,
           'story_writing_agents.cli': cli}
original_read = Path.read_text
for viewport, damage in ((None, None), ((650, 740), None), ((650, 740), 'missing'), ((650, 740), 'duplicate')):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp); (root / 'workspace').mkdir()
        def read(path, *args, **kwargs):
            text = original_read(path, *args, **kwargs)
            if path.name == 'host.js' and damage:
                marker = 'const width = Math.max(1, Math.min(1360, visible.width - 16));'
                text = text.replace(marker, '' if damage == 'missing' else marker + marker)
            return text
        with patch.dict(sys.modules, modules), patch.object(sys, 'prefix', str(dom.CANDIDATE / '.venv')), patch.object(Path, 'read_text', read):
            try: dom.launch(root, viewport); success = True
            except ValueError: success = False
        assert success is (damage is None), damage
        if success:
            host = original_read(root / 'dom/host.js')
            assert 'NSApplicationActivationPolicyAccessory' in host and 'window.orderOut(null)' in host
            assert 'TEST_CONTROL_PATH' not in host and 'TEST_VIEWPORT' not in host
            assert ('const width = 650;' in host) is (viewport is not None)
            assert ('const height = 740;' in host) is (viewport is not None)
`);
});

test('bridge rejects unsafe, mismatched and missing capture responses', () => {
  run(load + `
import contextlib, io, json, tempfile
from pathlib import Path
from unittest.mock import patch
class Identifier: hex = 'a' * 32
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp); control = root / 'dom'; control.mkdir()
    image = control / 'image.png'; image.write_bytes(b'fixture')
    good = {'id': Identifier.hex, 'host': {'active': False, 'key': False, 'visible': False},
            'viewport': [650, 740], 'expectedViewport': [650, 740], 'screenshot': str(image)}
    cases = [(good, True, True), ({**good, 'expectedViewport': None}, False, True),
             ({**good, 'viewport': [651, 740]}, False, False),
             ({**good, 'viewport': None}, False, False),
             ({**good, 'host': {**good['host'], 'visible': True}}, False, False),
             ({**good, 'host': {**good['host'], 'key': True}}, False, False),
             ({**good, 'host': {**good['host'], 'active': True}}, False, False),
             ({**good, 'unsupportedNativeAction': 'open'}, False, False),
             ({**good, 'error': 'failure'}, False, False),
             ({**good, 'screenshot': str(control / 'missing')}, True, False)]
    with patch.object(dom, 'uuid4', return_value=Identifier()):
        for response, capture, expected in cases:
            (control / 'response.json').write_text(json.dumps(response))
            with contextlib.redirect_stdout(io.StringIO()):
                try: dom.evaluate(root, 'document.title', capture); passed = True
                except SystemExit: passed = False
            assert passed is expected, response
            sent = json.loads((control / 'command.json').read_text())
            assert sent == {'id': Identifier.hex, 'js': 'document.title', 'capture': capture}
`);
});
