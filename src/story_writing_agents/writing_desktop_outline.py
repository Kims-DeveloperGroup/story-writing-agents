"""Connect the private WebKit bridge to one attached outline help session."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from dataclasses import asdict
from threading import Lock

from .writing_commands import AuthoringTarget
from .writing_history_presentation import warning_payload, warning_text
from .writing_outline import OutlineBusy, OutlineError, OutlineHelp, OutlinePreset, OutlineView

OUTLINE_ACTION = "editor-outline"
OUTLINE_ACTION_FIELDS = {"operation", "arguments"}

_OPERATIONS = {
    "start": {"path", "buffer"},
    "view": set(),
    "document": {"source"},
    "guide": {"revision", "answer", "focus"},
    "preview": {"revision", "preset"},
    "edit": {"revision", "buffer"},
    "defer": {"revision", "section", "deferred"},
    "add": {"revision", "answer_ids"},
    "propose": {"revision", "request"},
    "apply-edit": {"revision", "proposal_id"},
    "transform": {"revision", "preset", "proposal_id"},
    "decline": {"revision", "proposal_id"},
    "apply": {"revision", "path", "buffer"},
    "discard": {"revision"},
}
_WRITES = {"add", "transform"}


class _PlotJob:
    def __init__(
        self, operation: str, worker: ThreadPoolExecutor, run: Callable[[], Awaitable[OutlineView]],
    ) -> None:
        self.operation = operation
        self._guard = Lock()
        self._active: tuple[asyncio.AbstractEventLoop, asyncio.Task[None]] | None = None
        self._retired = False
        self.future: Future[None] = worker.submit(lambda: asyncio.run(self._receive(run)))

    async def _receive(self, run: Callable[[], Awaitable[OutlineView]]) -> None:
        async def work() -> None:
            await run()

        with self._guard:
            if self._retired:
                return
            task = asyncio.create_task(work())
            self._active = asyncio.get_running_loop(), task
        try:
            await task
        finally:
            with self._guard:
                self._active = None

    def retire(self) -> None:
        with self._guard:
            self._retired = True
            if self._active is not None:
                loop, task = self._active
                loop.call_soon_threadsafe(task.cancel)


class DesktopOutline:
    """Keep provider work off the desktop request loop while serving the draft."""

    def __init__(self, open_help: Callable[..., OutlineHelp]) -> None:
        self._open_help = open_help
        self._help: OutlineHelp | None = None
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="story-outline")
        self._job: _PlotJob | None = None

    def close(self) -> None:
        if self._help is not None:
            self._help.close()
            self._help = None
        self._retire_job()
        self._worker.shutdown(wait=False, cancel_futures=True)

    def dispatch(self, data: dict[str, object]) -> dict[str, object]:
        action, args = data["operation"], data["arguments"]
        if (
            not isinstance(action, str) or action not in _OPERATIONS
            or not isinstance(args, dict) or args.keys() != _OPERATIONS[action]
        ):
            raise OutlineError("Unknown outline action or invalid fields.")
        if action == "start":
            self._help = self._open_help(_text(args["buffer"]), path=_text(args["path"]))
            return self._state(self._help)
        help_session = self._help
        if help_session is None:
            raise OutlineError("Open outline help first.")

        error = self._finished_error() if action == "view" else None
        if action == "document":
            return _document(help_session.view(), _text(args["source"]))
        if action == "view":
            return self._state(help_session, error)

        revision = args["revision"]
        if type(revision) is not int:
            raise OutlineError("Choose a current outline revision.")
        writing = self._job is not None and self._job.operation in _WRITES and not self._job.future.done()
        if writing:
            raise OutlineBusy("Plot is updating the outline. You can continue editing when it finishes.")
        match action:
            case "guide":
                self._launch(action, lambda: help_session.guide(
                    revision, _optional_text(args["answer"]), focus=_optional_text(args["focus"]),
                ))
            case "preview":
                help_session.open_preview(revision, _preset(args["preset"]) if args["preset"] is not None else None)
            case "edit":
                help_session.edit(revision, _text(args["buffer"]))
            case "defer":
                help_session.defer(revision, _text(args["section"]), args["deferred"])
            case "add":
                ids = args["answer_ids"]
                if not isinstance(ids, list) or any(not isinstance(id_, str) for id_ in ids):
                    raise OutlineError("Choose one or more outline answers.")
                self._launch(action, lambda: help_session.add_answers(revision, tuple(ids)))
            case "propose":
                self._launch(action, lambda: help_session.propose_edit(revision, _text(args["request"])))
            case "apply-edit":
                help_session.apply_edit(revision, _text(args["proposal_id"]))
            case "transform":
                preset = _preset(args["preset"])
                proposal = _optional_text(args["proposal_id"])
                self._launch(action, lambda: help_session.transform(revision, preset, proposal))
            case "decline":
                help_session.decline_transform(revision, _text(args["proposal_id"]))
            case "apply":
                if args["path"] != AuthoringTarget.GLOBAL_OUTLINE.value:
                    raise OutlineError("Return to the overall outline before applying the draft.")
                buffer = help_session.apply_to_editor(revision, _text(args["buffer"]))
                self._help = None
                self._retire_job()
                return {"buffer": buffer, **self._warnings(help_session)}
            case "discard":
                help_session.discard(revision)
                self._help = None
                self._retire_job()
                return self._warnings(help_session)
        return self._state(help_session)

    def _launch(self, operation: str, run: Callable[[], Awaitable[OutlineView]]) -> None:
        if self._job is not None:
            raise OutlineBusy("Wait for the current Plot request before starting another.")

        self._job = _PlotJob(operation, self._worker, run)

    def _retire_job(self) -> None:
        job, self._job = self._job, None
        if job is not None:
            job.retire()
            # Cancellation and recording cleanup run inside the worker. Wait
            # before handing the writer a closed/retired result.
            try:
                job.future.result()
            except (asyncio.CancelledError, CancelledError, OutlineError, OSError, RuntimeError):
                # This operation is deliberately being retired, not retried.
                pass

    def _finished_error(self) -> str | None:
        if self._job is None or not self._job.future.done():
            return None
        job = self._job.future
        self._job = None
        try:
            job.result()
        except (asyncio.CancelledError, CancelledError):
            return "Plot request interrupted."
        except (OutlineError, OSError, RuntimeError) as error:
            return str(error)
        return None

    @staticmethod
    def _warnings(session: OutlineHelp) -> dict[str, object]:
        warnings = session.take_history_warnings()
        return {"history_warnings": warning_payload(warnings), "history_warning": warning_text(warnings)}

    def _state(self, session: OutlineHelp, error: str | None = None) -> dict[str, object]:
        view = session.view()
        return {
            "pending": self._job.operation if self._job is not None else None,
            "error": error,
            **(self._warnings(session) if self._job is None else {"history_warnings": [], "history_warning": ""}),
            "outline": {
                "revision": view.revision,
                "preset": view.preset,
                "blank": view.structure.blank,
                "deferred": sorted(view.structure.deferred),
                "sections": [
                    {"key": section.key, "start": section.start, "end": section.end}
                    for section in view.structure.sections
                ],
                "preview_open": view.preview_open,
                "can_preview": view.can_preview,
                "writing": view.writing,
                "guidance": asdict(view.guidance) if view.guidance is not None else None,
                "answers": [asdict(answer) for answer in view.answers],
                "default_answer_id": view.default_answer_id,
                "preset_suggestion": asdict(view.preset_suggestion) if view.preset_suggestion is not None else None,
                "switch_suggestion": asdict(view.switch_suggestion) if view.switch_suggestion is not None else None,
                "proposed_edit": asdict(view.proposed_edit) if view.proposed_edit is not None else None,
                "has_conversion_original": view.conversion_original is not None,
                "notice": view.notice,
            },
        }


def _document(view: OutlineView, source: str) -> dict[str, object]:
    if source == "draft":
        buffer = view.text
    elif source == "original":
        buffer = view.original
    elif source == "conversion" and view.conversion_original is not None:
        buffer = view.conversion_original
    else:
        raise OutlineError("Choose an available outline document.")
    return {"buffer": buffer, "revision": view.revision}


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise OutlineError("Expected outline text.")
    return value


def _optional_text(value: object) -> str | None:
    return None if value is None else _text(value)


def _preset(value: object) -> OutlinePreset:
    try:
        return OutlinePreset(_text(value))
    except ValueError:
        raise OutlineError("Choose a supported outline preset.") from None
