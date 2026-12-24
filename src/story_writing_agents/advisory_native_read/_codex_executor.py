"""Authenticated, read-only virtual executor for one native Codex advice turn."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from hmac import compare_digest
from http import HTTPStatus
from secrets import token_urlsafe

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from ..writing_artifacts.references import MAX_REFERENCE_COUNT
from ._invocation import MAX_VIRTUAL_READ_COUNT, NativeReadInvocation, NativeReadRequest, _NativeReadRejected
from ._observation import ExchangeObserver, observe_exchange
from ._wire import decode_evidence_line

_EXECUTOR_HOST = "127.0.0.1"
_EXECUTOR_VERSION = "0.172.0"
_MAX_REQUEST_BYTES = 64 * 1024
_MAX_REQUESTS = 256
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,100}")
_PROCESS_PREFIXES = (["/bin/zsh", "-c"], ["/bin/zsh", "-lc"])


@dataclass(frozen=True, slots=True)
class CodexVirtualRead:
    request: NativeReadRequest
    process_id: str
    execution_id: str
    stdout: str
    error_code: str | None = None
    error_message: str | None = None


class CodexReadExecutor:
    """Handle a pinned client's virtual RPCs without filesystem or process access."""

    def __init__(self, invocation: NativeReadInvocation, *, observer: ExchangeObserver | None = None) -> None:
        self._invocation = invocation
        self._observer = observer
        self._token = token_urlsafe(32)
        self._connected = False
        self._revoked = False
        self._thread_id: str | None = None
        self.cwd = f"/story-advice-{invocation.call_id}"
        self._processes: dict[str, CodexVirtualRead] = {}
        self._by_execution: dict[str, CodexVirtualRead] = {}

    def bind_thread(self, thread_id: str) -> None:
        if self._thread_id is not None or not _identifier(thread_id):
            raise ValueError("invalid Codex executor thread binding")
        self._thread_id = thread_id

    def revoke(self) -> None:
        """Withdraw this executor's authority before closing its socket."""
        self._revoked = True

    def admitted_read(self, execution_id: str) -> CodexVirtualRead | None:
        return self._by_execution.get(execution_id)

    @asynccontextmanager
    async def listen(self) -> AsyncIterator[tuple[str, str]]:
        """Expose one authenticated loopback endpoint and close it on every exit."""
        async with serve(
            self._handle,
            _EXECUTOR_HOST,
            0,
            compression=None,
            process_request=self._authenticate,
            max_size=_MAX_REQUEST_BYTES,
            max_queue=4,
            open_timeout=3,
            close_timeout=1,
            ping_interval=None,
        ) as server:
            address = server.sockets[0].getsockname()
            yield f"ws://{_EXECUTOR_HOST}:{address[1]}", self._token

    def _authenticate(self, connection: ServerConnection, request: Request) -> Response | None:
        authorization = request.headers.get_all("Authorization")
        if (
            self._revoked
            or request.path != "/"
            or len(authorization) != 1
            or not compare_digest(authorization[0].encode("utf-8"), f"Bearer {self._token}".encode())
        ):
            return connection.respond(HTTPStatus.UNAUTHORIZED, "Codex executor capability required")
        return None

    async def _handle(self, connection: ServerConnection) -> None:
        if self._connected:
            await connection.close(1008, "Codex executor already connected")
            return
        self._connected = True
        try:
            await self._exchange(connection)
        except ConnectionClosed:
            return

    async def _exchange(self, connection: ServerConnection) -> None:
        handshake = 0
        count = 0
        request_limit = 2 * _MAX_REQUESTS if self._invocation.is_virtual else _MAX_REQUESTS
        async for message in connection:
            count += 1
            if self._revoked or type(message) is not str or count > request_limit:
                await connection.close(1008, "Codex executor request limit")
                return
            try:
                payload = decode_evidence_line(message.encode() + b"\n", _MAX_REQUEST_BYTES + 1)
                method = payload.get("method")
                params = payload.get("params", {})
                if type(method) is not str or type(params) is not dict:
                    raise ValueError
                if handshake == 1 and method == "initialized" and "id" not in payload:
                    handshake = 2
                    continue
                request_id = payload.get("id")
                if type(request_id) not in (str, int):
                    raise ValueError
                if handshake < 2:
                    if handshake != 0 or method != "initialize" or params.get("resumeSessionId") is not None:
                        raise ValueError
                    handshake = 1
                result, read = self._dispatch(method, params, initializing=handshake == 1)
            except (TypeError, ValueError):
                await connection.close(1008, "invalid Codex executor request")
                return
            response = {"id": request_id}
            if result is None:
                response["error"] = {"code": -32001, "message": "Operation is outside the approved read scope."}
            else:
                response["result"] = result
            await connection.send(json.dumps(response, separators=(",", ":")))
            if read is not None:
                await _send_completed_read(
                    connection, read, on_output=lambda: self._observe_tool_return(read, "process/output"),
                )
            elif method == "process/read" and result is not None and result.get("chunks"):
                process_id = params.get("processId")
                if type(process_id) is str:
                    returned = self._processes.get(process_id)
                    if returned is not None:
                        self._observe_tool_return(returned, "process/read")
            elif result is None and method in ("process/start", "process/read", "process/terminate"):
                metadata: dict[str, object] = {}
                if self._invocation.is_virtual and method == "process/start":
                    argv = params.get("argv")
                    if type(argv) is list and len(argv) == 3 and argv[:2] in _PROCESS_PREFIXES and type(argv[2]) is str:
                        request = NativeReadRequest.from_command(argv[2])
                        if request is not None:
                            metadata = self._invocation._denied_virtual_read(request)
                observe_exchange(self._observer, "tool_return", {
                    **metadata,
                    "transport": method, "status": "denied", "error": response["error"],
                })

    def _observe_tool_return(self, read: CodexVirtualRead, transport: str) -> None:
        if self._observer is None:
            return
        if read.error_code is not None:
            observe_exchange(self._observer, "tool_return", {
                **self._invocation._denied_virtual_read(read.request),
                "execution_id": read.execution_id, "transport": transport, "status": "denied",
                "error": {"code": read.error_code, "message": read.error_message},
                "output": read.stdout,
            })
            return
        observe_exchange(self._observer, "tool_return", {
            **self._invocation._read_observation(read.request),
            "execution_id": read.execution_id, "transport": transport, "status": "returned",
            "output": read.stdout,
        })

    def _dispatch(
        self, method: str, params: dict[str, object], *, initializing: bool
    ) -> tuple[dict[str, object] | None, CodexVirtualRead | None]:
        virtual_uri = f"file://{self.cwd}"
        if initializing:
            return {
                "sessionId": self._invocation.call_id,
                "environmentInfo": self._environment_info(),
            }, None
        if method == "environment/info":
            return self._environment_info(), None
        if method == "process/start":
            read = self._start_read(params)
            return ({"processId": read.process_id}, read) if read is not None else (None, None)
        if method == "process/read":
            process_id = params.get("processId")
            read = self._processes.get(process_id) if type(process_id) is str else None
            after = params.get("afterSeq")
            maximum = params.get("maxBytes")
            if (
                read is None
                or (after is not None and (type(after) is not int or not 0 <= after <= 3))
                or (maximum is not None and (type(maximum) is not int or maximum < len(read.stdout.encode())))
            ):
                return None, None
            return {
                "chunks": [_stdout_chunk(read)] if after in (None, 0) else [],
                "nextSeq": 3, "exited": True, "exitCode": 0, "closed": True, "failure": None,
            }, None
        if method == "process/terminate":
            process_id = params.get("processId")
            if type(process_id) is str and process_id in self._processes:
                return {}, None
        if params.get("path") in (self.cwd, virtual_uri):
            if method == "fs/canonicalize":
                return {"path": virtual_uri}, None
            if method == "fs/getMetadata":
                return {
                    "isDirectory": True, "isFile": False, "isSymlink": False, "size": 0,
                    "createdAtMs": 0, "modifiedAtMs": 0,
                }, None
            if method == "fs/readDirectory":
                return {"entries": []}, None
        return None, None

    def _start_read(self, params: dict[str, object]) -> CodexVirtualRead | None:
        argv = params.get("argv")
        process_id = params.get("processId")
        metadata = params.get("metadata")
        process_limit = 2 * MAX_VIRTUAL_READ_COUNT if self._invocation.is_virtual else MAX_REFERENCE_COUNT
        if (
            self._thread_id is None
            or params.get("cwd") != f"file://{self.cwd}"
            or type(argv) is not list
            or len(argv) != 3
            or argv[:2] not in _PROCESS_PREFIXES
            or type(argv[2]) is not str
            or type(process_id) is not str
            or not _identifier(process_id)
            or process_id in self._processes
            or len(self._processes) >= process_limit
            or type(metadata) is not dict
            or metadata.get("threadId") != self._thread_id
        ):
            return None
        execution_id = metadata.get("toolCallId")
        request = NativeReadRequest.from_command(argv[2])
        if (
            type(execution_id) is not str
            or not _identifier(execution_id)
            or execution_id in self._by_execution
            or request is None
        ):
            return None
        try:
            output = self._invocation.serve(request)
        except _NativeReadRejected as error:
            if not self._invocation.is_virtual:
                return None
            # A completed helper command can carry an application error.
            # Witness it as an error, never as a successful source receipt.
            output = self._invocation._virtual_error_frame(request, error)
            read = CodexVirtualRead(request, process_id, execution_id, output, error.code, str(error))
        except ValueError:
            return None
        else:
            read = CodexVirtualRead(request, process_id, execution_id, output)
        self._processes[process_id] = read
        self._by_execution[execution_id] = read
        return read

    def _environment_info(self) -> dict[str, object]:
        uri = f"file://{self.cwd}"
        return {
            "shell": {"name": "zsh", "path": "/bin/zsh"},
            "executorVersion": _EXECUTOR_VERSION,
            "cwd": uri,
            "userHomeDir": uri,
            "os": "macos",
            "capabilities": {},
        }


def _identifier(candidate: str) -> bool:
    return _IDENTIFIER.fullmatch(candidate) is not None


def _stdout_chunk(read: CodexVirtualRead) -> dict[str, object]:
    return {"seq": 1, "stream": "stdout", "chunk": base64.b64encode(read.stdout.encode()).decode("ascii")}


async def _send_completed_read(
    connection: ServerConnection, read: CodexVirtualRead, *, on_output: Callable[[], None] | None = None,
) -> None:
    for name, result in (
        ("output", _stdout_chunk(read)),
        ("exited", {"seq": 2, "exitCode": 0}),
        ("closed", {"seq": 3}),
    ):
        await connection.send(json.dumps({
            "method": f"process/{name}",
            "params": {"processId": read.process_id, **result},
        }, separators=(",", ":")))
        if name == "output" and on_output is not None:
            on_output()
