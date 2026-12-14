"""Preload one bounded Codex model catalog for a Story application launch."""

from __future__ import annotations

from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from .provider_catalog import ProviderCatalogDiscovery, ProviderCatalogService, ProviderCatalogState
from .writing_codex_path import WRITING_CODEX_VERSION, find_story_codex


class WritingAdviceCatalog:
    """Own the startup job and expose only its immutable result to Settings."""

    def __init__(self, root: Path) -> None:
        self._cancel = Event()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="story-advice-catalog")
        self._result: Future[ProviderCatalogDiscovery]
        try:
            self._result = self._worker.submit(self._discover, root)
        except RuntimeError:
            self.close()
            self._result = Future()
            self._result.set_result(ProviderCatalogDiscovery("codex", ProviderCatalogState.FAILED))

    def __enter__(self) -> WritingAdviceCatalog:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._cancel.set()
        self._worker.shutdown(wait=False, cancel_futures=True)

    def snapshot(self) -> ProviderCatalogDiscovery | None:
        """Return None during startup and retain success or failure thereafter."""
        if not self._result.done():
            return None
        try:
            return self._result.result()
        except CancelledError:
            return ProviderCatalogDiscovery("codex", ProviderCatalogState.UNAVAILABLE)

    def _discover(self, root: Path) -> ProviderCatalogDiscovery:
        try:
            executable = find_story_codex(root)
            if executable is None or not executable.current():
                return ProviderCatalogDiscovery("codex", ProviderCatalogState.UNAVAILABLE)
            with TemporaryDirectory(prefix="story-advice-catalog-") as directory:
                result = ProviderCatalogService(
                    Path(directory), codex_executable=str(executable.path),
                    required_codex_version=WRITING_CODEX_VERSION, cancel=self._cancel,
                ).discover("codex")
            if not executable.current():
                return ProviderCatalogDiscovery("codex", ProviderCatalogState.UNAVAILABLE)
            return result
        except (OSError, RuntimeError, ValueError):
            return ProviderCatalogDiscovery("codex", ProviderCatalogState.FAILED)
