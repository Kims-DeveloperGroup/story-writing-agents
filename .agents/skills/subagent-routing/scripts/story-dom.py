"""Control a disposable copy of the candidate's real graphical host."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import shlex
import sys
import time
from uuid import uuid4


HERE = Path(__file__).resolve().parent
CANDIDATE = HERE.parents[3]


def viewport_size(value: str) -> tuple[int, int]:
    import re
    match = re.fullmatch(r"([0-9]{1,5})x([0-9]{1,5})", value)
    if not match or not all(1 <= int(part) <= 16384 for part in match.groups()):
        raise argparse.ArgumentTypeError("viewport must be WIDTHxHEIGHT, each between 1 and 16384")
    return tuple(map(int, match.groups()))


def launch(run: Path, viewport: tuple[int, int] | None = None) -> int:
    from story_writing_agents import writing_desktop
    from story_writing_agents.cli import main

    if (Path(sys.prefix).resolve() != CANDIDATE / ".venv"
            or Path(writing_desktop.__file__).resolve().parent
            != CANDIDATE / "src/story_writing_agents"):
        raise ValueError("Use this candidate's worktree Python")
    workspace = run / "workspace"
    if not workspace.is_dir() or workspace.resolve() != workspace:
        raise ValueError("Prepare the disposable workspace inside the run directory")
    control = run / "dom"
    control.mkdir(mode=0o700)
    host = (Path(writing_desktop.__file__).parent / "desktop_assets/host.js").read_text()
    injection = (HERE / "story-dom.js").read_text()
    for marker, value in (("TEST_CONTROL_PATH", str(control)), ("TEST_VIEWPORT", viewport)):
        if injection.count(marker) != 1:
            raise ValueError(f"Test control point changed: {marker}")
        injection = injection.replace(marker, json.dumps(value), 1)
    replacements = {
        "app.setActivationPolicy($.NSApplicationActivationPolicyRegular);":
            "app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);",
        "window.makeKeyAndOrderFront(null);\n                    app.activateIgnoringOtherApps(true);":
            "window.orderOut(null);",
        "choosePath(value.id, value.action, value.data);":
            "storyTestRejectNativePicker(value.id, value.action);",
        "ObjC.registerSubclass({": injection + "\nObjC.registerSubclass({",
        '        "storyParentWatch:": {': '''        "storyTestControl:": {
            types: ["void", ["id"]],
            implementation: function (_timer) { storyTestTick(); },
        },
        "storyParentWatch:": {''',
        "    web.loadFileURLAllowingReadAccessToURL(": '''    $.NSTimer.scheduledTimerWithTimeIntervalTargetSelectorUserInfoRepeats(
        0.10, bridge, "storyTestControl:", null, true,
    );
    web.loadFileURLAllowingReadAccessToURL(''',
    }
    if viewport is not None:
        replacements.update({
            "const width = Math.max(1, Math.min(1360, visible.width - 16));":
                f"const width = {viewport[0]};",
            "const height = Math.max(1, Math.min(860, visible.height - 44));":
                f"const height = {viewport[1]};",
        })
    for marker, replacement in replacements.items():
        if host.count(marker) != 1:
            raise ValueError(f"Candidate host control point changed: {marker}")
        host = host.replace(marker, replacement, 1)
    controlled = control / "host.js"
    controlled.write_text(host)
    wrapper = control / "host"
    wrapper.write_text(
        "#!/bin/sh\nexec /usr/bin/osascript -l JavaScript "
        + shlex.quote(str(controlled)) + ' "$4" "$5"\n'
    )
    wrapper.chmod(0o700)
    for name in ("home", "config"):
        path = run / name
        path.mkdir(mode=0o700, exist_ok=True)
        if path.resolve() != path:
            raise ValueError("Use private run-local home and config directories")
    os.environ.clear()
    os.environ.update({
        "HOME": str(run / "home"),
        "XDG_CONFIG_HOME": str(run / "config"),
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "GIT_AUTHOR_NAME": "Story Client Test",
        "GIT_AUTHOR_EMAIL": "story-client-test@example.invalid",
        "GIT_COMMITTER_NAME": "Story Client Test",
        "GIT_COMMITTER_EMAIL": "story-client-test@example.invalid",
    })
    writing_desktop._HOST = wrapper
    return main(["gui", "--workspace", str(workspace)])


def evaluate(run: Path, expression: str, capture: bool) -> None:
    control = run / "dom"
    identifier = uuid4().hex
    request = {"id": identifier, "js": expression, "capture": capture}
    with (control / "command.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        outgoing = control / "pending.json"
        outgoing.write_text(json.dumps(request))
        outgoing.replace(control / "command.json")
        end = time.monotonic() + 10
        while time.monotonic() < end:
            try:
                response = json.loads((control / "response.json").read_text())
            except (FileNotFoundError, ValueError):
                time.sleep(0.1)
                continue
            if response.get("id") == identifier:
                print(json.dumps(response, ensure_ascii=False))
                host = response.get("host", {})
                actual = response.get("viewport")
                valid_viewport = (isinstance(actual, list) and len(actual) == 2
                                  and all(type(value) is int and value > 0 for value in actual))
                screenshot = response.get("screenshot")
                valid_capture = not capture or (isinstance(screenshot, str) and Path(screenshot).is_file())
                if ("error" in response or response.get("unsupportedNativeAction")
                        or not valid_viewport or not valid_capture
                        or any(host.get(key) is not False for key in ("active", "key", "visible"))
                        or (response.get("expectedViewport") is not None
                            and response.get("viewport") != response["expectedViewport"])):
                    raise SystemExit(1)
                return
            time.sleep(0.1)
        raise TimeoutError("No response from the test-only WebKit host")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    sub = parser.add_subparsers(dest="action", required=True)
    launch_parser = sub.add_parser("launch")
    launch_parser.add_argument("--viewport", type=viewport_size, metavar="WIDTHxHEIGHT")
    command = sub.add_parser("eval")
    command.add_argument("expression", help="JavaScript expression in the test page")
    command.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    run = args.run.resolve(strict=True)
    if not run.is_dir() or run.stat().st_uid != os.getuid() or run.stat().st_mode & 0o077:
        parser.error("Use an owned private mktemp directory")
    if args.action == "launch":
        return launch(run, args.viewport)
    evaluate(run, args.expression, args.capture)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
