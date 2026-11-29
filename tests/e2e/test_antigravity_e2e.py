import asyncio
import uuid

import pytest

from agent_shell.models.agent import (
    AgentExecutionError,
    AgentType,
    MCPServerSpec,
    MCPServerType,
    StreamEvent,
)
from agent_shell.shell import AgentShell

pytestmark = pytest.mark.e2e


# Real `agy` binary, signed in. Local smoke only (excluded from CI via the e2e marker).
# Measured against agy 1.5.20.

EFFORT_SUFFIXES = ("-low", "-medium", "-high", "-xhigh", "-max")


class TestStreamE2E:
    async def test_stream_yields_text_result_and_session_events(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        events: list[StreamEvent] = [
            event async for event in shell.stream(
                cwd="/tmp", prompt="Reply with exactly the word PONG and nothing else.",
            )
        ]

        # Assert
        text_events = [e for e in events if e.type == "text"]
        result_events = [e for e in events if e.type == "result"]
        assert len(text_events) >= 1, "Expected at least one text event"
        assert [e.content for e in result_events] == ["ok"]
        assert any(e.session_id for e in events), "Expected an event with a session id"


class TestExecuteE2E:
    async def test_execute_returns_text_session_and_output_tokens(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        response = await shell.execute(
            cwd="/tmp", prompt="Reply with exactly the word PONG and nothing else.",
        )

        # Assert
        assert "PONG" in response.response.upper()
        assert response.session_id
        assert response.output_tokens > 0

    async def test_prompt_starting_with_a_dash_is_sent_as_the_prompt(self):
        # Arrange — LLM-written briefings often start with a markdown list item.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        response = await shell.execute(
            cwd="/tmp", prompt="- Reply with exactly the word PONG and nothing else.",
        )

        # Assert
        assert "PONG" in response.response.upper()


class TestSessionResumeE2E:
    async def test_resume_continues_the_same_conversation(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        first = await shell.execute(
            cwd="/tmp", prompt="Remember the codeword ZEBRA-41. Reply with just OK.",
        )
        resumed = await shell.execute(
            cwd="/tmp", prompt="What was the codeword? Reply with only the codeword.",
            session_id=first.session_id,
        )
        fresh = await shell.execute(cwd="/tmp", prompt="Reply with just OK.")

        # Assert
        assert resumed.session_id == first.session_id
        assert "ZEBRA-41" in resumed.response.upper()
        assert fresh.session_id != first.session_id

    async def test_unknown_session_id_is_rejected(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act / Assert
        with pytest.raises(AgentExecutionError, match="not found"):
            await shell.execute(
                cwd="/tmp", prompt="Reply with just OK.",
                session_id="00000000-1111-4222-8333-444444444444",
            )


class TestModelAndEffortE2E:
    async def test_real_catalog_lists_each_model_once_without_an_effort_suffix(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        models = await shell.list_models(cwd="/tmp")

        # Assert
        assert models
        assert len(models) == len(set(models))
        assert not [m for m in models if m.endswith(EFFORT_SUFFIXES)]

    async def test_listed_model_runs_with_a_separate_effort(self):
        # Arrange — take an advertised pair from agy's own catalog, independent of the adapter.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        process = await asyncio.create_subprocess_exec(
            "agy", "models", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await process.communicate()
        slugs = [line.split("\t")[0] for line in stdout.decode().splitlines() if "\t" in line]
        pairs = [slug.rsplit("-", 1) for slug in slugs if slug.endswith(EFFORT_SUFFIXES)]
        if not pairs:
            pytest.skip("this account lists no model with effort levels")
        model, effort = pairs[0]

        # Act
        response = await shell.execute(
            cwd="/tmp", prompt="Reply with just OK.", model=model, effort=effort,
        )

        # Assert
        assert "OK" in response.response.upper()

    async def test_full_slug_with_a_different_effort_runs_and_warns(self):
        # Arrange — agy itself rejects this pair; the adapter must reconcile it.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        with pytest.warns(UserWarning, match="already selects effort"):
            response = await shell.execute(
                cwd="/tmp", prompt="Reply with just OK.",
                model="gemini-4-neon-high", effort="low",
            )

        # Assert
        assert "OK" in response.response.upper()

    async def test_model_without_effort_levels_runs_and_warns(self):
        # Arrange — agy rejects any --effort for these models.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        models = await shell.list_models(cwd="/tmp")
        orchestrators = [m for m in models if "orchestrator" in m]
        if not orchestrators:
            pytest.skip("this account lists no model without effort levels")

        # Act
        with pytest.warns(UserWarning, match="has no effort levels"):
            response = await shell.execute(
                cwd="/tmp", prompt="Reply with just OK.",
                model=orchestrators[0], effort="high",
            )

        # Assert
        assert "OK" in response.response.upper()


class TestToolPermissionsE2E:
    async def test_denied_edit_and_bash_cannot_create_a_file_even_with_auto_approve(
            self, tmp_path):
        # Arrange — an agent can create a file with its write tool OR a shell command, so
        # both are denied. The control run proves the same prompt does create the file.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        def prompt(name: str) -> str:
            return (f"Create a file named {name} in the current directory containing the "
                    "word hello. Then reply DONE.")

        # Act
        await shell.execute(cwd=str(tmp_path), prompt=prompt("control.txt"),
                            auto_approve=True)
        try:
            await shell.execute(cwd=str(tmp_path), prompt=prompt("denied.txt"),
                                auto_approve=True, disallowed_tools=["edit", "bash"])
        except AgentExecutionError as error:
            # Only a denial may end this run; a rejected flag must fail the test.
            assert "denied" in error.reason, error.reason

        # Assert
        assert (tmp_path / "control.txt").exists(), "control run did not create its file"
        assert not (tmp_path / "denied.txt").exists(), "deny rules did not stop the write"


class TestMcpE2E:
    async def test_add_list_and_remove_round_trip_in_a_private_home(
            self, tmp_path, monkeypatch):
        # Arrange — the real `agy mcp` commands, writing only under a throwaway HOME.
        monkeypatch.setenv("HOME", str(tmp_path))
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        stdio = MCPServerSpec(name="fs", type=MCPServerType.STDIO, command="npx",
                              args=["-y", "some-server", "--flag"], env={"TOKEN": "abc"})
        http = MCPServerSpec(name="api", type=MCPServerType.HTTP,
                             url="https://example.com/mcp",
                             headers={"Authorization": "Bearer x"})

        updated = MCPServerSpec(name="api", type=MCPServerType.HTTP,
                                url="https://example.com/mcp",
                                headers={"Authorization": "Bearer rotated"})
        switched = MCPServerSpec(name="fs", type=MCPServerType.HTTP,
                                 url="https://fs.example/mcp")

        # Act
        await shell.add_mcp_server(stdio)
        await shell.add_mcp_server(http)
        listed = await shell.list_mcp_servers()
        await shell.add_mcp_server(updated)    # same name: update, not a second entry
        await shell.add_mcp_server(switched)   # same name, other transport: no stale fields
        after_updates = await shell.list_mcp_servers()
        await shell.remove_mcp_server("fs")
        remaining = await shell.list_mcp_servers()
        with pytest.warns(UserWarning, match="not found"):
            await shell.remove_mcp_server("fs")

        # Assert
        assert sorted(listed, key=lambda server: server.name) == [http, stdio]
        assert sorted(after_updates, key=lambda server: server.name) == [updated, switched]
        assert remaining == [updated]


class TestAllowRulesE2E:
    async def test_allow_rule_pre_approves_a_command_without_auto_approve(
            self, tmp_path, monkeypatch):
        # Arrange — only a real shell can print this process-environment value. Without
        # the allow rule, headless agy auto-denies the command (the control).
        marker = f"AGY{uuid.uuid4().hex[:12].upper()}"
        monkeypatch.setenv("AGY_E2E_MARKER", marker)
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        prompt = ("Run this exact shell command: echo $AGY_E2E_MARKER\n"
                  "Then reply with only its output.")

        # Act — the control may end with an auto-denial error or with an explanation.
        try:
            control = (await shell.execute(cwd=str(tmp_path), prompt=prompt,
                                           auto_approve=False)).response
        except AgentExecutionError as error:
            assert "denied" in error.reason, error.reason
            control = error.response
        allowed = await shell.execute(cwd=str(tmp_path), prompt=prompt, auto_approve=False,
                                      allowed_tools=["command(echo)"])

        # Assert
        assert marker not in control, "the command ran without an allow rule"
        assert marker in allowed.response
