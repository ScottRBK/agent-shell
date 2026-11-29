import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agent_shell.adapters.antigravity_adapter import AntigravityAdapter
from agent_shell.execution import IsolationUnavailableError, NoIsolation
from agent_shell.models.agent import AgentExecutionError, AgentType
from agent_shell.shell import AgentShell
from tests.unit.antigravity_fixtures import (
    DENIED_TOOL_RUN,
    DENY_RESPONSE,
    INIT_EVENT,
    MODELS_OUTPUT,
    PLAIN_REPLY_RUN,
    SESSION_ID,
    SOFT_DENIED_RUN,
    SOFT_DENY_SESSION_ID,
    TEXT_ACTIVE_STEP,
    UNKNOWN_CONVERSATION_RUN,
    UNKNOWN_CONVERSATION_STDERR,
)


def _make_mock_process(ndjson_lines: list[dict], returncode: int = 0, stderr: bytes = b""):
    encoded = "".join(json.dumps(line) + "\n" for line in ndjson_lines)
    process = AsyncMock()
    process.stdout = MagicMock()
    process.stdout.read = AsyncMock(side_effect=[encoded.encode("utf-8"), b""])
    process.stderr = MagicMock()
    process.stderr.read = AsyncMock(return_value=stderr)
    process.returncode = returncode
    process.wait = AsyncMock()
    process.pid = 12345
    return process


# Above Linux's maximum pid_max, so cleanup of a fake discovery process cannot signal a real one.
MOCK_DISCOVERY_PID = 999_999_999


def _make_models_process(stdout: str = MODELS_OUTPUT, returncode: int = 0, stderr: str = ""):
    process = AsyncMock()
    process.communicate = AsyncMock(return_value=(stdout.encode(), stderr.encode()))
    process.stdout = MagicMock()
    process.stdout.read = AsyncMock(return_value=stdout.encode())
    process.stderr = MagicMock()
    process.stderr.read = AsyncMock(return_value=stderr.encode())
    process.returncode = returncode
    process.kill = MagicMock()
    process.wait = AsyncMock()
    process.release = MagicMock()
    process.pid = MOCK_DISCOVERY_PID
    return process


class RecordingHost:
    """An ExecutionHost that records every launch and serves canned agy processes."""

    def __init__(self, models_process=None):
        self.launches: list[tuple[tuple[str, ...], object]] = []
        self.models_process = models_process

    async def launch(self, command, cwd, *, env=None, stdin=None, isolation_policy=None):
        self.launches.append((tuple(command), isolation_policy))
        if command[:2] == ["agy", "models"]:
            return self.models_process or _make_models_process()
        process = _make_mock_process(PLAIN_REPLY_RUN)
        process.release = MagicMock()
        return process


async def _launched_command(models_process=None, **stream_args) -> tuple[list[str], list]:
    """Run one stream and return the `agy -p` argv plus every argv that was spawned."""
    spawned: list[tuple[str, ...]] = []

    def spawn(*argv, **_kwargs):
        spawned.append(argv)
        if argv[:2] == ("agy", "models"):
            return models_process or _make_models_process()
        return _make_mock_process(PLAIN_REPLY_RUN)

    shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
    with patch("asyncio.create_subprocess_exec", side_effect=spawn):
        [e async for e in shell.stream(cwd="/tmp", prompt="Reply OK", **stream_args)]
    run = next(argv for argv in spawned if argv[:2] == ("agy", "-p"))
    return list(run), spawned


async def _collect(stream) -> list:
    return [event async for event in stream]


def _flag(command: list[str], name: str) -> str | None:
    return command[command.index(name) + 1] if name in command else None


class TestExecute:
    async def test_plain_reply_returns_text_session_and_usage(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        with patch("asyncio.create_subprocess_exec",
                   return_value=_make_mock_process(PLAIN_REPLY_RUN)):
            response = await shell.execute(cwd="/tmp", prompt="Reply with exactly AGY_OK")

        # Assert
        assert response.response == "AGY_OK\n"
        assert response.session_id == SESSION_ID
        assert response.output_tokens == 48
        assert response.duration == 3.9335842789999997
        assert response.cost == 0.0

    async def test_soft_denied_run_with_no_reply_fails_with_the_denied_permission(self):
        # Arrange — agy reports SUCCESS and exits 0, yet the turn produced no answer.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        with (
            patch("asyncio.create_subprocess_exec",
                  return_value=_make_mock_process(SOFT_DENIED_RUN)),
            pytest.raises(AgentExecutionError) as caught,
        ):
            await shell.execute(cwd="/tmp", prompt="Run echo AGY_TOOL_TEST")

        # Assert
        assert "no response" in caught.value.reason
        assert "command (Bash)" in caught.value.reason
        assert "allowed_tools rules such as command(<target>)" in caught.value.reason
        assert caught.value.session_id == SOFT_DENY_SESSION_ID

    async def test_run_killed_mid_answer_keeps_the_text_already_received(self):
        # Arrange — SIGTERM after an ACTIVE fragment: no DONE update and no result.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        process = _make_mock_process([INIT_EVENT, TEXT_ACTIVE_STEP], returncode=-15)

        # Act
        with (
            patch("asyncio.create_subprocess_exec", return_value=process),
            pytest.raises(AgentExecutionError) as caught,
        ):
            await shell.execute(cwd="/tmp", prompt="Reply with exactly AGY_OK")

        # Assert
        assert caught.value.response == "AGY_OK"
        assert caught.value.signal == 15

    async def test_soft_denied_run_that_still_answered_succeeds(self):
        # Arrange — a denied tool only fails the run when it left no answer.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        *steps, result = SOFT_DENIED_RUN
        answer = {"event": "step_update", "step_update": {
            "conversation_id": SOFT_DENY_SESSION_ID, "step_index": 3, "state": "DONE",
            "step_type": "agent_response", "text_delta": "I could not run it."}}
        answered = {"event": "result",
                    "result": {**result["result"], "response": "I could not run it."}}

        # Act
        with patch("asyncio.create_subprocess_exec",
                   return_value=_make_mock_process([*steps, answer, answered])):
            response = await shell.execute(cwd="/tmp", prompt="Run echo AGY_TOOL_TEST")

        # Assert
        assert response.response == "I could not run it."
        assert response.session_id == SOFT_DENY_SESSION_ID

    async def test_unknown_conversation_fails_with_the_cli_reason(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        process = _make_mock_process(
            UNKNOWN_CONVERSATION_RUN, returncode=1, stderr=UNKNOWN_CONVERSATION_STDERR,
        )

        # Act
        with (
            patch("asyncio.create_subprocess_exec", return_value=process),
            pytest.raises(AgentExecutionError) as caught,
        ):
            await shell.execute(cwd="/tmp", prompt="x",
                                session_id="00000000-1111-4222-8333-444444444444")

        # Assert
        assert caught.value.reason == (
            'conversation "00000000-1111-4222-8333-444444444444" not found'
        )
        assert caught.value.returncode == 1


class TestStream:
    async def test_tool_step_emits_one_tool_event_and_fragments_join_into_one_text(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        with patch("asyncio.create_subprocess_exec",
                   return_value=_make_mock_process(DENIED_TOOL_RUN)):
            events = [e async for e in shell.stream(cwd="/tmp", prompt="Run echo")]

        # Assert
        assert [e.content for e in events if e.type == "tool_use"] == ["run_command"]
        assert [e.content for e in events if e.type == "text"] == [DENY_RESPONSE]


class TestCommand:
    async def test_thinking_cannot_be_streamed_and_warns(self):
        # Act — stream-json reports thinking_tokens but never the thinking text.
        with pytest.warns(UserWarning, match="include_thinking"):
            await _launched_command(include_thinking=True)

    async def test_prompt_and_stream_json_output_are_requested(self):
        # Act
        command, _ = await _launched_command()

        # Assert
        assert command[:3] == ["agy", "-p", "Reply OK"]
        assert _flag(command, "--output-format") == "stream-json"

    async def test_resume_passes_the_conversation_id(self):
        # Act
        command, _ = await _launched_command(session_id=SESSION_ID)

        # Assert
        assert _flag(command, "--conversation") == SESSION_ID

    async def test_auto_approve_skips_permission_prompts_only_when_requested(self):
        # Act
        approved, _ = await _launched_command(auto_approve=True)
        cautious, _ = await _launched_command(auto_approve=False)

        # Assert
        assert "--dangerously-skip-permissions" in approved
        assert "--dangerously-skip-permissions" not in cautious


class TestModelAndEffort:
    """Callers pass a model name and an effort, as for every other agent.

    agy encodes effort in its model slugs (gemini-4-neon-high) and rejects a slug whose
    suffix disagrees with --effort, so the adapter reconciles the two.
    """

    async def test_base_name_without_effort_is_passed_unchanged(self):
        # Act
        command, spawned = await _launched_command(model="gemini-4-neon")

        # Assert
        assert _flag(command, "--model") == "gemini-4-neon"
        assert "--effort" not in command
        assert len(spawned) == 1

    async def test_effort_without_model_is_passed_unchanged(self):
        # Act
        command, spawned = await _launched_command(effort="low")

        # Assert
        assert _flag(command, "--effort") == "low"
        assert "--model" not in command
        assert len(spawned) == 1

    async def test_base_name_with_an_offered_effort_sends_both(self):
        # Act
        command, spawned = await _launched_command(model="gemini-4-neon", effort="high")

        # Assert
        assert _flag(command, "--model") == "gemini-4-neon"
        assert _flag(command, "--effort") == "high"
        assert spawned[0][:2] == ("agy", "models")

    async def test_full_slug_without_effort_is_passed_unchanged(self):
        # Act
        command, spawned = await _launched_command(model="gemini-4-neon-high")

        # Assert
        assert _flag(command, "--model") == "gemini-4-neon-high"
        assert "--effort" not in command
        assert len(spawned) == 1

    async def test_full_slug_with_the_same_effort_uses_the_base_name(self, recwarn):
        # Act
        command, spawned = await _launched_command(model="gemini-4-neon-high", effort="high")

        # Assert
        assert _flag(command, "--model") == "gemini-4-neon"
        assert _flag(command, "--effort") == "high"
        assert len(spawned) == 1
        assert not [w for w in recwarn if issubclass(w.category, UserWarning)]

    async def test_full_slug_with_a_different_effort_uses_the_effort_field_and_warns(self):
        # Act
        with pytest.warns(UserWarning, match="gemini-4-neon-high"):
            command, spawned = await _launched_command(
                model="gemini-4-neon-high", effort="low",
            )

        # Assert
        assert _flag(command, "--model") == "gemini-4-neon"
        assert _flag(command, "--effort") == "low"
        assert len(spawned) == 1

    async def test_model_without_effort_levels_drops_effort_and_warns(self):
        # Act
        with pytest.warns(UserWarning, match="gemini-pro-orchestrator"):
            command, _ = await _launched_command(
                model="gemini-pro-orchestrator", effort="high",
            )

        # Assert
        assert _flag(command, "--model") == "gemini-pro-orchestrator"
        assert "--effort" not in command

    async def test_model_missing_from_the_catalog_is_left_for_agy_to_judge(self):
        # Act
        command, _ = await _launched_command(model="gemini-9-unknown", effort="high")

        # Assert
        assert _flag(command, "--model") == "gemini-9-unknown"
        assert _flag(command, "--effort") == "high"

    async def test_failed_model_catalog_never_blocks_the_run(self):
        # Arrange
        broken = _make_models_process(stdout="", returncode=1, stderr="network down")

        # Act
        command, _ = await _launched_command(
            models_process=broken, model="gemini-pro-orchestrator", effort="high",
        )

        # Assert
        assert _flag(command, "--model") == "gemini-pro-orchestrator"
        assert _flag(command, "--effort") == "high"

    async def test_model_lookup_runs_through_the_execution_host_and_isolation_policy(self):
        # Arrange — the host/policy contract covers everything stream() launches.
        host, policy = RecordingHost(), NoIsolation()
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY, execution_host=host,
                           isolation_policy=policy)

        # Act
        with pytest.warns(UserWarning, match="has no effort levels"):
            [e async for e in shell.stream(cwd="/tmp", prompt="Reply OK",
                                            model="gemini-pro-orchestrator", effort="high")]

        # Assert
        assert [command[:2] for command, _ in host.launches] == [
            ("agy", "models"), ("agy", "-p"),
        ]
        assert all(launched is policy for _, launched in host.launches)
        assert "--effort" not in host.launches[1][0]

    async def test_a_lookup_that_never_exits_times_out_and_the_run_continues(
            self, monkeypatch):
        # Arrange — stdout closes but the process never exits.
        monkeypatch.setattr(
            "agent_shell.adapters.antigravity_adapter._CATALOG_TIMEOUT_SECONDS", 0.05,
        )
        stuck = _make_models_process()
        stuck.wait = AsyncMock(side_effect=asyncio.Event().wait)
        stuck.returncode = None
        host = RecordingHost(models_process=stuck)
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY, execution_host=host)

        # Act
        events = await asyncio.wait_for(
            _collect(shell.stream(cwd="/tmp", prompt="x", model="gemini-pro-orchestrator",
                                  effort="high")),
            timeout=5,
        )

        # Assert — the lookup failed, so both values pass unchanged for agy to judge.
        run = host.launches[-1][0]
        assert run[:2] == ("agy", "-p")
        assert _flag(list(run), "--effort") == "high"
        assert [e.content for e in events if e.type == "result"] == ["ok"]
        stuck.cancel.assert_awaited()

    async def test_cancel_during_the_lookup_stops_the_run_from_starting(self):
        # Arrange — a lookup that only ends when it is cancelled.
        released = asyncio.Event()
        blocked = _make_models_process()

        async def read_until_cancelled():
            await released.wait()
            return b""

        async def cancel():
            blocked.returncode = -15
            released.set()

        blocked.stdout.read = AsyncMock(side_effect=read_until_cancelled)
        blocked.cancel = AsyncMock(side_effect=cancel)
        host = RecordingHost(models_process=blocked)
        adapter = AntigravityAdapter(execution_host=host)

        # Act
        run = asyncio.ensure_future(_collect(adapter.stream(
            cwd="/tmp", prompt="x", model="gemini-4-neon", effort="high")))
        while not host.launches:
            await asyncio.sleep(0)
        await adapter.cancel()
        events = await asyncio.wait_for(run, timeout=5)

        # Assert
        assert [command[:2] for command, _ in host.launches] == [("agy", "models")]
        assert events[-1].type == "error"
        assert "cancelled" in events[-1].content

    async def test_an_execution_host_failure_is_raised_once_not_retried(self):
        # Arrange — e.g. requested PID-namespace isolation is unavailable.
        class FailingHost:
            launches = 0

            async def launch(self, command, cwd, **_options):
                self.launches += 1
                raise IsolationUnavailableError("unshare is not available")

        host = FailingHost()
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY, execution_host=host)

        # Act / Assert
        with pytest.raises(IsolationUnavailableError):
            await _collect(shell.stream(cwd="/tmp", prompt="x", model="gemini-4-neon",
                                        effort="high"))
        assert host.launches == 1


def _permissions(command: list[str]) -> dict | None:
    settings = _flag(command, "--settings")
    return json.loads(settings)["permissions"] if settings else None


class TestToolPermissions:
    """agy has no tool flags; per-run permission rules travel in `--settings`.

    Measured on agy 1.5.20: these rules merge with the user's own settings.json rules
    (a user deny rule still applies) and a deny rule applies even with auto-approve.
    """

    async def test_canonical_denies_become_agy_deny_rules(self):
        # Act
        command, _ = await _launched_command(
            disallowed_tools=["bash", "edit", "read", "web_fetch"],
        )

        # Assert
        assert _permissions(command) == {"deny": [
            "command(*)", "write_file(*)", "read_file(*)", "read_url(*)", "execute_url(*)",
        ]}

    async def test_web_search_cannot_be_denied_and_warns(self):
        # Act — measured: read_url/execute_url denies do not stop agy's search_web tool.
        with pytest.warns(UserWarning, match="web_search"):
            command, _ = await _launched_command(disallowed_tools=["web_search"])

        # Assert
        assert "--settings" not in command

    async def test_one_ignored_deny_does_not_drop_the_enforceable_ones(self):
        # Act
        with pytest.warns(UserWarning):
            command, _ = await _launched_command(
                disallowed_tools=["web_search", "Bash(git:*)", "bash"],
            )

        # Assert
        assert _permissions(command) == {"deny": ["command(*)"]}

    async def test_allow_rules_are_sent_without_auto_approve(self):
        # Act — selective pre-approval is the point of allowed_tools.
        command, _ = await _launched_command(
            auto_approve=False, allowed_tools=["command(git status)"],
        )

        # Assert
        assert _permissions(command) == {"allow": ["command(git status)"]}
        assert "--dangerously-skip-permissions" not in command

    async def test_no_auto_approve_overrides_a_permissive_user_configuration(self):
        # Arrange — measured: a user setting of toolPermission=always-proceed made agy run
        # commands with no approval; pinning request-review for the run restored denial.

        # Act
        command, _ = await _launched_command(auto_approve=False)

        # Assert
        settings = json.loads(_flag(command, "--settings"))
        assert settings == {"toolPermission": "request-review", "agentMode": ""}

    async def test_auto_approve_pins_no_permission_mode(self):
        # Act
        command, _ = await _launched_command(auto_approve=True)

        # Assert
        assert "--dangerously-skip-permissions" in command
        assert "--settings" not in command

    async def test_an_ignored_deny_warns_on_every_call(self):
        # Arrange — a security warning must not be shown once and then go quiet.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        async def run_twice():
            for _ in range(2):
                with patch("asyncio.create_subprocess_exec",
                           return_value=_make_mock_process(PLAIN_REPLY_RUN)):
                    await _collect(shell.stream(cwd="/tmp", prompt="x",
                                                disallowed_tools=["web_search"]))

        # Act
        with pytest.warns(UserWarning) as caught:
            await run_twice()

        # Assert
        assert sum("web_search" in str(w.message) for w in caught) == 2

    async def test_native_rules_pass_through_verbatim(self):
        # Act
        command, _ = await _launched_command(
            allowed_tools=["command(git status)"], disallowed_tools=["mcp(github/*)"],
        )

        # Assert
        assert _permissions(command) == {
            "allow": ["command(git status)"], "deny": ["mcp(github/*)"],
        }

    async def test_names_agy_cannot_parse_warn_instead_of_being_silently_ignored(self):
        # Act — agy silently drops rules it cannot parse, so a deny would not be enforced.
        with pytest.warns(UserWarning) as caught:
            command, _ = await _launched_command(
                allowed_tools=["view_file"], disallowed_tools=["Bash(git:*)"],
            )

        # Assert
        messages = " ".join(str(w.message) for w in caught)
        assert "allow rules ['view_file']" in messages
        assert "deny rules ['Bash(git:*)']" in messages
        assert "--settings" not in command

    async def test_an_empty_allow_list_adds_no_settings(self):
        # Act — the shared health probe passes allowed_tools=[].
        command, _ = await _launched_command(allowed_tools=[])

        # Assert
        assert "--settings" not in command
