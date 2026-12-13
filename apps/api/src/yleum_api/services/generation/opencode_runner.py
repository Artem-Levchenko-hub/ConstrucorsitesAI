from __future__ import annotations

import asyncio
import json
import math
import os
import re
import secrets
import signal
import sys
import tempfile
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

_HOST = "127.0.0.1"
_SERVER = "cell"
_AGENT = "max-demo"
_PROVIDER = "bridge"
_MODEL = "demo"
_TITLE = "MAX demo"
_TITLE_SYSTEM = "Return a title for the MAX demo session."
_MAX_BODY = 16 * 1024 * 1024
_TOOL_NAME = re.compile(r"[a-z][a-z0-9_]{0,58}")
_JSON = "application/json"
_SSE = "text/event-stream"


class OpenCodeRunnerError(RuntimeError):
    """Stable failure code. Subprocess output can contain customer data."""


def _encode(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _permission(action: str, effect: str) -> dict[str, str]:
    return {"action": action, "resource": "*", "effect": effect}


def _check_system_config() -> None:
    # This CLI release always discovers managed config. A shared installation
    # could load plugins before its permission policy takes effect.
    if sys.platform == "win32":
        path = Path(os.environ["SYSTEMROOT"]).anchor + "ProgramData/opencode"
    elif sys.platform == "darwin":
        if Path("/Library/Managed Preferences").exists():
            raise OpenCodeRunnerError("opencode_managed_config_present")
        path = "/Library/Application Support/opencode"
    else:
        path = "/etc/opencode"
    if os.path.lexists(path):
        raise OpenCodeRunnerError("opencode_managed_config_present")


def _environment(
    directory: Path, port: int, token: str, model: str, names: list[str], timeout_seconds: float,
    system: str,
) -> dict[str, str]:
    url = f"http://{_HOST}:{port}"
    authorization = {"Authorization": f"Bearer {token}"}
    config = {
        "providers": {
            _PROVIDER: {
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": f"{url}/v1", "headers": authorization},
                "models": {
                    _MODEL: {
                        "modelID": model,
                        "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                        "limit": {"context": 131072, "output": 16384},
                    }
                },
            }
        },
        "policies": [
            {"action": "provider.use", "resource": "*", "effect": "deny"},
            {"action": "provider.use", "resource": _PROVIDER, "effect": "allow"},
        ],
        "agents": {
            _AGENT: {
                "mode": "primary",
                "system": system,
            },
            "title": {"system": _TITLE_SYSTEM},
        },
        "permissions": [
            _permission("*", "deny"),
            *(_permission(name, "allow") for name in names),
        ],
        "mcp": {
            "servers": {
                _SERVER: {
                    "type": "remote",
                    "url": f"{url}/mcp",
                    "headers": authorization,
                    "oauth": False,
                    "codemode": False,
                    "protocol": "legacy",
                    "pool": False,
                    "timeout": {"execution": math.ceil(timeout_seconds * 1000)},
                }
            }
        },
        "compaction": {"auto": False},
        "snapshots": False,
        "formatter": False,
        "lsp": False,
        "plugins": [],
    }
    config_path = directory / "opencode.json"
    config_path.write_bytes(_encode(config))
    return {
        **({"SYSTEMROOT": os.environ["SYSTEMROOT"]} if os.name == "nt" else {}),
        "HOME": str(directory),
        "USERPROFILE": str(directory),
        "APPDATA": str(directory / "config"),
        "LOCALAPPDATA": str(directory / "data"),
        "XDG_CONFIG_HOME": str(directory / "config"),
        "XDG_DATA_HOME": str(directory / "data"),
        "XDG_CACHE_HOME": str(directory / "cache"),
        "XDG_STATE_HOME": str(directory / "state"),
        "XDG_RUNTIME_DIR": str(directory),
        "TMP": str(directory),
        "TEMP": str(directory),
        "TMPDIR": str(directory),
        "PATH": str(directory / "bin"),
        "OPENCODE_CONFIG": str(config_path),
        "OPENCODE_DB": ":memory:",
        "HTTP_PROXY": f"http://{_HOST}:1",
        "HTTPS_PROXY": f"http://{_HOST}:1",
        "NO_PROXY": f"{_HOST},localhost,::1",
        "OPENCODE_DISABLE_AUTOUPDATE": "1",
        "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
        "OPENCODE_DISABLE_FREE_MODELS": "1",
        "OPENCODE_DISABLE_MODELS_FETCH": "1",
        "OPENCODE_DISABLE_CLAUDE_CODE": "1",
        "OPENCODE_DISABLE_FILEWATCHER": "1",
        "OPENCODE_DISABLE_FFF": "1",
    }


def _completion_parts(
    response: dict[str, Any], expected_names: set[str]
) -> tuple[str, dict[str, Any], Counter[str]]:
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise OpenCodeRunnerError("opencode_model_invalid_response")
    choice = choices[0]
    reason = choice.get("finish_reason")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise OpenCodeRunnerError("opencode_model_invalid_response")
    if reason == "content_filter" or message.get("refusal"):
        raise OpenCodeRunnerError("opencode_model_refusal")
    if reason == "length":
        raise OpenCodeRunnerError("opencode_model_truncated")
    text = message.get("content")
    if text is not None and not isinstance(text, str):
        raise OpenCodeRunnerError("opencode_model_invalid_response")
    delta: dict[str, Any] = {"role": "assistant"}
    if isinstance(text, str):
        delta["content"] = text
    for key in ("reasoning", "reasoning_content"):
        if isinstance(message.get(key), str):
            delta[key] = message[key]
    calls = message.get("tool_calls") or []
    if not isinstance(calls, list):
        raise OpenCodeRunnerError("opencode_model_invalid_response")
    ids: set[str] = set()
    names: Counter[str] = Counter()
    for index, call in enumerate(calls):
        if not isinstance(call, dict) or call.get("type") != "function":
            raise OpenCodeRunnerError("opencode_model_invalid_tool")
        call_id = call.get("id")
        function = call.get("function")
        if not isinstance(call_id, str) or not call_id or call_id in ids:
            raise OpenCodeRunnerError("opencode_model_invalid_tool")
        if not isinstance(function, dict):
            raise OpenCodeRunnerError("opencode_model_invalid_tool")
        name = function.get("name")
        if not isinstance(name, str) or name not in expected_names:
            raise OpenCodeRunnerError("opencode_model_unavailable_tool")
        try:
            arguments = json.loads(function.get("arguments", ""))
        except (TypeError, ValueError):
            raise OpenCodeRunnerError("opencode_model_invalid_tool") from None
        if not isinstance(arguments, dict):
            raise OpenCodeRunnerError("opencode_model_invalid_tool")
        ids.add(call_id)
        names[name] += 1
        delta.setdefault("tool_calls", []).append({**call, "index": index})
    if reason not in ("stop", "tool_calls") or bool(calls) != (reason == "tool_calls"):
        raise OpenCodeRunnerError("opencode_model_invalid_response")
    if not calls and (not text or not text.strip()):
        raise OpenCodeRunnerError("opencode_model_empty_response")
    return reason, delta, names


def _as_sse(response: dict[str, Any], model: str, reason: str, delta: dict[str, Any]) -> bytes:
    base = {
        "id": response.get("id") or "chatcmpl-opencode",
        "created": response.get("created") or 0,
        "model": model,
        "object": "chat.completion.chunk",
    }
    content = {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
    finish = {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": reason}]}
    usage = response.get("usage")
    chunks = [content, finish]
    if isinstance(usage, dict):
        chunks.append({**base, "choices": [], "usage": usage})
    return b"".join(b"data: " + _encode(chunk) + b"\n\n" for chunk in chunks) + b"data: [DONE]\n\n"


type _Json = dict[str, Any]
type _Callback = Callable[[str, _Json], Awaitable[_Json]]
type _Complete = Callable[[list[_Json], list[_Json]], Awaitable[_Json]]
type _Response = tuple[str, str, bytes]


class _Bridge:
    def __init__(
        self, model: str, tools: list[_Json], execute: _Callback, complete: _Complete
    ) -> None:
        self.model = model
        self.tools: dict[str, _Json] = {}
        for tool in tools:
            name = tool.get("name")
            if (
                not isinstance(name, str)
                or not _TOOL_NAME.fullmatch(name)
                or name in self.tools
                or not isinstance(tool.get("inputSchema"), dict)
            ):
                raise OpenCodeRunnerError("opencode_invalid_tools")
            self.tools[name] = tool
        self.model_tools = {f"{_SERVER}_{name}" for name in self.tools}
        self.execute = execute
        self.complete = complete
        self.token = secrets.token_urlsafe(32)
        self.failure: asyncio.Future[Exception] = asyncio.get_running_loop().create_future()
        self.clients: set[asyncio.Task[Any]] = set()
        self.expected_tool_results = 0
        self.pending_tools: Counter[str] = Counter()
        self.lock = asyncio.Lock()
        self.finished = False
        self.closing = False

    async def _chat(self, request: _Json) -> bytes:
        messages = request.get("messages")
        offered = request.get("tools", [])
        if (
            request.get("model") != self.model
            or not isinstance(messages, list)
            or not messages
            or any(not isinstance(message, dict) for message in messages)
            or not isinstance(offered, list)
        ):
            raise OpenCodeRunnerError("opencode_invalid_model_request")
        if not offered and any(
            message.get("role") == "system" and message.get("content") == _TITLE_SYSTEM
            for message in messages
        ):
            return _as_sse({}, self.model, "stop", {"role": "assistant", "content": _TITLE})
        tools: list[_Json] = []
        names: set[str] = set()
        for tool in offered:
            function = tool.get("function") if isinstance(tool, dict) else None
            name = function.get("name") if isinstance(function, dict) else None
            if isinstance(name, str) and name in self.model_tools:
                tools.append(tool)
                names.add(name)
        if names != self.model_tools or len(tools) != len(names):
            raise OpenCodeRunnerError("opencode_mcp_tools_unavailable")
        results = sum(item.get("role") == "tool" for item in messages)
        async with self.lock:
            if self.failure.done() or self.finished:
                raise OpenCodeRunnerError("opencode_model_request_after_finish")
            # OpenCode may normalize call IDs for the model family. A new paid
            # turn still requires one new result for each call in the last turn.
            if results < self.expected_tool_results:
                raise OpenCodeRunnerError("opencode_model_request_repeated")
            response = await self.complete(messages, tools)
            reason, delta, calls = _completion_parts(response, names)
            data = _as_sse(response, self.model, reason, delta)
            self.expected_tool_results = results + calls.total()
            self.pending_tools = calls
            self.finished = reason == "stop"
            return data

    async def _mcp(self, request: _Json) -> tuple[str, bytes]:
        method = request.get("method")
        request_id = request.get("id")
        reply: _Json = {"jsonrpc": "2.0", "id": request_id}
        params = request.get("params") or {}
        if request.get("jsonrpc") != "2.0" or not isinstance(params, dict):
            reply["error"] = {"code": -32600, "message": "Invalid request"}
        elif request_id is None and method == "notifications/initialized":
            return "202 Accepted", b""
        elif method == "initialize" and request_id is not None:
            reply["result"] = {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "Project Cell", "version": "1"},
            }
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            reply["result"] = {"tools": list(self.tools.values())}
        elif method == "tools/call" and request_id is not None:
            name = params.get("name")
            arguments = params.get("arguments", {})
            if (
                not isinstance(name, str)
                or name not in self.tools
                or not isinstance(arguments, dict)
            ):
                reply["error"] = {"code": -32602, "message": "Unknown tool or invalid arguments"}
            else:
                async with self.lock:
                    key = f"{_SERVER}_{name}"
                    if self.failure.done() or self.pending_tools[key] <= 0:
                        raise OpenCodeRunnerError("opencode_unrequested_tool")
                    self.pending_tools[key] -= 1
                    result = await self.execute(name, arguments)
                reply["result"] = {"content": [{"type": "text", "text": _encode(result).decode()}]}
        else:
            reply["error"] = {"code": -32601, "message": "Unknown method"}
        return "200 OK", _encode(reply)

    async def _request(self, reader: asyncio.StreamReader) -> _Response:
        try:
            start, *lines = (await reader.readuntil(b"\r\n\r\n"))[:-4].split(b"\r\n")
            method, path, version = start.split(b" ")
            headers = dict(
                (key.lower(), value.strip())
                for key, value in (line.split(b":", 1) for line in lines)
            )
        except (ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            return "400 Bad Request", _JSON, b"{}"
        auth = f"Bearer {self.token}".encode()
        if not secrets.compare_digest(headers.get(b"authorization", b""), auth):
            return "401 Unauthorized", _JSON, b"{}"
        if b"origin" in headers or version not in (b"HTTP/1.1", b"HTTP/1.0"):
            return "403 Forbidden", _JSON, b"{}"
        if path not in (b"/mcp", b"/v1/chat/completions"):
            return "404 Not Found", _JSON, b"{}"
        if method != b"POST":
            return "405 Method Not Allowed", _JSON, b"{}"
        size = headers.get(b"content-length", b"")
        if not size.isdigit() or len(size) > 9 or b"transfer-encoding" in headers:
            return "400 Bad Request", _JSON, b"{}"
        if int(size) > _MAX_BODY:
            return "413 Content Too Large", _JSON, b"{}"
        try:
            request = json.loads(await reader.readexactly(int(size)))
        except (ValueError, asyncio.IncompleteReadError):
            return "400 Bad Request", _JSON, b"{}"
        if not isinstance(request, dict):
            return "400 Bad Request", _JSON, b"{}"
        if path == b"/mcp":
            status, payload = await self._mcp(request)
            return status, _JSON, payload
        return "200 OK", _SSE, await self._chat(request)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self.clients.add(task)
        try:
            if self.closing:
                return
            try:
                status, content_type, payload = await self._request(reader)
            except Exception as exc:
                if not self.failure.done():
                    self.failure.set_result(exc)
                status, content_type, payload = "400 Bad Request", _JSON, b"{}"
            headers = (
                f"HTTP/1.1 {status}\r\nContent-Type: {content_type}\r\n"
                f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n"
            )
            writer.write(headers.encode("ascii") + payload)
            await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()
            try:
                with suppress(ConnectionError, OSError):
                    await writer.wait_closed()
            finally:
                self.clients.discard(task)

    async def close(self, server: asyncio.Server) -> None:
        self.closing = True
        server.close()
        clients = tuple(self.clients)
        for client in clients:
            client.cancel()
        await asyncio.gather(*clients, return_exceptions=True)
        await server.wait_closed()


async def _read_cli(process: asyncio.subprocess.Process, prompt: str) -> str:
    assert process.stdin is not None and process.stdout is not None
    try:
        process.stdin.write(prompt.encode())
        await process.stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        process.stdin.close()
    texts: list[str] = []
    while line := await process.stdout.readline():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "error":
            raise OpenCodeRunnerError("opencode_cli_error")
        if kind == "step_start":
            texts.clear()
        if kind == "text":
            part = event.get("part")
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                texts.append(part["text"])
    if await process.wait() or not texts:
        raise OpenCodeRunnerError("opencode_cli_incomplete")
    return "".join(texts).strip()


async def _drain_cli(process: asyncio.subprocess.Process) -> None:
    if process.stdout is not None:
        while await process.stdout.read(65536):
            pass
    await process.wait()


async def _stop_cli(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    if sys.platform != "win32":
        # SIGTERM allows OpenCode to terminate its standalone server and jobs.
        with suppress(ProcessLookupError):
            process.terminate()
    try:
        await asyncio.wait_for(_drain_cli(process), timeout=4)
        return
    except TimeoutError:
        pass
    with suppress(ProcessLookupError):
        if sys.platform == "win32":
            killer = await asyncio.create_subprocess_exec(
                str(Path(os.environ["SYSTEMROOT"]) / "System32" / "taskkill.exe"),
                "/F",
                "/T",
                "/PID",
                str(process.pid),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
            if process.returncode is None:
                process.kill()
        else:
            # The private server's lease also closes on stdin EOF if the CLI is killed.
            os.killpg(process.pid, signal.SIGKILL)
    await _drain_cli(process)


@asynccontextmanager
async def _workspace() -> AsyncIterator[str]:
    directory = tempfile.TemporaryDirectory(prefix="yleum-opencode-")
    try:
        yield directory.name
    finally:
        # Windows may briefly keep Bun's extracted DLL mapped after taskkill.
        for attempt in range(11):
            try:
                directory.cleanup()
                break
            except PermissionError:
                if sys.platform != "win32" or attempt == 10:
                    raise
                await asyncio.sleep(0.1)


async def run_opencode(
    *,
    binary: str,
    prompt: str,
    model: str,
    tools: list[dict[str, Any]],
    execute: _Callback,
    complete: _Complete,
    timeout_seconds: float,
    system: str = "Address the user's request using the Project Cell tools.",
) -> str:
    """Run a private OpenCode session with only the supplied Project Cell tools."""
    if not Path(binary).is_absolute():
        raise OpenCodeRunnerError("opencode_binary_not_absolute")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise OpenCodeRunnerError("opencode_invalid_timeout")
    _check_system_config()
    bridge = _Bridge(model, tools, execute, complete)
    spawn: asyncio.Task[asyncio.subprocess.Process] | None = None
    read: asyncio.Task[str] | None = None
    async with _workspace() as scratch:
        server = await asyncio.start_server(bridge.handle, _HOST, 0)
        deadline = asyncio.timeout(timeout_seconds)
        try:
            async with deadline:
                directory = Path(scratch)
                work = directory / "work"
                work.mkdir()
                port = server.sockets[0].getsockname()[1]
                environment = _environment(
                    directory,
                    port,
                    bridge.token,
                    model,
                    sorted(bridge.model_tools),
                    timeout_seconds,
                    system,
                )
                spawn = asyncio.create_task(
                    asyncio.create_subprocess_exec(
                        binary,
                        "--standalone",
                        "run",
                        "--format",
                        "json",
                        "--title",
                        _TITLE,
                        "--agent",
                        _AGENT,
                        "--model",
                        f"{_PROVIDER}/{_MODEL}",
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                        cwd=work,
                        env=environment,
                        start_new_session=os.name == "posix",
                        limit=_MAX_BODY,
                    )
                )
                try:
                    process = await asyncio.shield(spawn)
                except OSError:
                    raise OpenCodeRunnerError("opencode_binary_start_failed") from None
                read = asyncio.create_task(_read_cli(process, prompt))
                await asyncio.wait((read, bridge.failure), return_when=asyncio.FIRST_COMPLETED)
                if bridge.failure.done():
                    raise bridge.failure.result()
                result = read.result()
                if not result or not bridge.finished:
                    raise OpenCodeRunnerError("opencode_cli_incomplete")
                return result
        except TimeoutError:
            if not deadline.expired():
                raise
            raise OpenCodeRunnerError("opencode_timeout") from None
        finally:
            if read is not None:
                read.cancel()
                await asyncio.gather(read, return_exceptions=True)
            try:
                await bridge.close(server)
            finally:
                if spawn is not None:
                    with suppress(OSError):
                        await _stop_cli(await asyncio.shield(spawn))
