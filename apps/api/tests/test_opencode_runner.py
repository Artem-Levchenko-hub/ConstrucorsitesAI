from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from yleum_api.services.generation import opencode_agent as demo
from yleum_api.services.generation.contracts import GenerationIds
from yleum_api.services.generation.opencode_runner import (
    _TITLE_SYSTEM,
    OpenCodeRunnerError,
    _Bridge,
    run_opencode,
)

_MODEL = "test/project-coder"
_TOOL = {
    "name": "read_file",
    "description": "Read a file from the project.",
    "inputSchema": {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
        "additionalProperties": False,
    },
}


@pytest.fixture
def binary() -> str:
    if path := os.environ.get("YLEUM_TEST_OPENCODE_BINARY"):
        return path
    pytest.skip("Set YLEUM_TEST_OPENCODE_BINARY to an official OpenCode 2.5.1 executable")


def _response(reason: str, text: str | None = None, **fields: object) -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "created": 1,
        "model": _MODEL,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text, **fields},
                "finish_reason": reason,
            }
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
    }


async def _forbidden_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    raise AssertionError(f"Unexpected tool {name}")


async def test_real_cli_runs_only_the_cell_tool_and_returns_final_text(
    binary: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    turns: list[list[dict[str, Any]]] = []
    file = tmp_path / "outside-cell.txt"
    file.write_text("NOT_PROJECT_DATA", encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", "PARENT_PROVIDER_KEY_FIXTURE")

    async def execute(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"content": "Текст из ячейки"}

    async def complete(
        messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        turns.append(messages)
        assert [tool["function"]["name"] for tool in tools] == ["cell_read_file"]
        if len(turns) == 1:
            supplied = json.dumps(messages, ensure_ascii=False)
            assert "Обнови проект." in supplied
            assert "NOT_PROJECT_DATA" not in supplied
            assert "PARENT_PROVIDER_KEY_FIXTURE" not in supplied
            return _response(
                "tool_calls",
                "Сначала посмотрю файл.",
                tool_calls=[
                    {
                        "type": "function",
                        "id": "call_read",
                        "function": {
                            "name": "cell_read_file",
                            "arguments": '{"path":"src/page.tsx"}',
                        },
                    }
                ],
            )
        assert any(
            message["role"] == "tool"
            and message["tool_call_id"] == "call_read"
            and "Текст из ячейки" in str(message["content"])
            for message in messages
        )
        return _response("stop", "Проект обновлён.")

    result = await run_opencode(
        binary=binary,
        prompt=f"Обнови проект. Проверь @{file.as_posix()}.",
        model=_MODEL,
        tools=[_TOOL],
        execute=execute,
        complete=complete,
        timeout_seconds=35,
    )

    assert calls == [("read_file", {"path": "src/page.tsx"})]
    assert len(turns) == 2
    assert result == "Проект обновлён."


async def test_real_cli_finishes_after_48_responses_without_restarting(
    binary: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise the authoring budget and the pinned CLI together, with no external provider."""
    path = "src/app/page.tsx"
    files: dict[str, str] = {}
    turns = 0
    builds = []

    async def complete(job, free, messages, tools, budget):
        nonlocal turns
        turns += 1
        if turns == 50:
            assert builds == ["revision 48"]
            return _response("stop", "Сборка прошла.\nMAX_READY")
        assert turns < 50
        name, args = ("cell_write_file", {"path": path, "content": f"revision {turns}"})
        if turns == 49:
            name, args = "cell_build", {}
        return _response("tool_calls", tool_calls=[{
            "type": "function", "id": f"call_{turns}",
            "function": {"name": name, "arguments": json.dumps(args)},
        }])

    async def execute(action):
        if action.name == "build":
            builds.append(files[path])
        else:
            assert action.name == "write_file" and action.path == path
            files[path] = action.args["content"]
        return {"ok": True}

    async def cli(**kwargs):
        kwargs["binary"] = binary
        return await run_opencode(**kwargs)

    monkeypatch.setattr(demo, "_complete", complete)
    monkeypatch.setattr(demo, "run_opencode", cli)
    result = await demo.author_in_cell(
        task="Доработай дневник бега", ids=GenerationIds(*(uuid4() for _ in range(5))),
        operations=SimpleNamespace(
            snapshot_files=AsyncMock(side_effect=files.copy), emit=AsyncMock(),
        ),
        execute=execute, check=lambda *_: None, free=False,
        deadline=datetime.now(UTC) + timedelta(seconds=120),
    )
    assert turns == 50
    assert result.done and result.steps == 49 and result.files == {path: "revision 48"}


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (_response("content_filter"), "opencode_model_refusal"),
        (_response("stop", refusal="Denied"), "opencode_model_refusal"),
        (_response("length", "partial result"), "opencode_model_truncated"),
        (
            _response(
                "tool_calls",
                tool_calls=[
                    {
                        "type": "function",
                        "id": "call_shell",
                        "function": {"name": "shell", "arguments": "{}"},
                    }
                ],
            ),
            "opencode_model_unavailable_tool",
        ),
    ],
)
async def test_real_cli_does_not_retry_failed_completion(
    binary: str, response: dict[str, Any], code: str
) -> None:
    calls = 0

    async def complete(
        messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return response

    with pytest.raises(OpenCodeRunnerError, match=code):
        await run_opencode(
            binary=binary,
            prompt="Проверь проект.",
            model=_MODEL,
            tools=[_TOOL],
            execute=_forbidden_tool,
            complete=complete,
            timeout_seconds=25,
        )

    assert calls == 1


async def test_real_cli_cancel_cancels_active_provider_callback(binary: str) -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def complete(
        messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()
        raise AssertionError("Provider call resumed without a response")

    task = asyncio.create_task(
        run_opencode(
            binary=binary,
            prompt="Проверь проект.",
            model=_MODEL,
            tools=[_TOOL],
            execute=_forbidden_tool,
            complete=complete,
            timeout_seconds=35,
        )
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=20)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=10)
    assert cancelled.is_set()


async def test_local_title_does_not_call_provider() -> None:
    async def no_model(
        messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        raise AssertionError("A title request reached the model")

    bridge = _Bridge(_MODEL, [_TOOL], _forbidden_tool, no_model)
    response = await bridge._chat(
        {
            "model": _MODEL,
            "messages": [
                {"role": "system", "content": _TITLE_SYSTEM},
                {"role": "user", "content": "Compose a title."},
            ],
        }
    )
    assert b'"content":"MAX demo"' in response
    assert not bridge.finished


async def test_bridge_rejects_request_without_token() -> None:
    calls = 0

    async def complete(
        messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return _response("stop", "Finished")

    bridge = _Bridge(_MODEL, [], _forbidden_tool, complete)
    reader = asyncio.StreamReader()
    reader.feed_data(b"POST /v1/chat/completions HTTP/1.1\r\nContent-Length: 2\r\n\r\n{}")
    assert (await bridge._request(reader))[0] == "401 Unauthorized"
    assert calls == 0


async def test_bridge_rejects_same_completion_after_result() -> None:
    calls = 0

    async def complete(
        messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return _response("stop", "Finished")

    bridge = _Bridge(_MODEL, [], _forbidden_tool, complete)
    request = {"model": _MODEL, "messages": [{"role": "user", "content": "Test"}]}
    await bridge._chat(request)
    with pytest.raises(OpenCodeRunnerError, match="opencode_model_request_after_finish"):
        await bridge._chat(request)
    assert calls == 1


async def test_bridge_waits_for_tool_results_before_next_paid_turn() -> None:
    calls = 0

    async def complete(
        messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return _response(
            "tool_calls",
            tool_calls=[
                {
                    "type": "function",
                    "id": "call_read",
                    "function": {"name": "cell_read_file", "arguments": "{}"},
                }
            ],
        )

    bridge = _Bridge(_MODEL, [_TOOL], _forbidden_tool, complete)
    request = {
        "model": _MODEL,
        "messages": [{"role": "user", "content": "Test"}],
        "tools": [{"type": "function", "function": {"name": "cell_read_file"}}],
    }

    await bridge._chat(request)
    with pytest.raises(OpenCodeRunnerError, match="opencode_model_request_repeated"):
        await bridge._chat(request)
    assert calls == 1
