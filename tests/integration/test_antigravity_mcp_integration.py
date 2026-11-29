import json
import logging
from unittest.mock import AsyncMock, patch

import pytest

from agent_shell.models.agent import AgentType, MCPServerSpec, MCPServerType
from agent_shell.shell import AgentShell

# The file `agy mcp add` writes (agy 1.5.20). http servers use `serverUrl`.
CONFIG_WRITTEN_BY_AGY = {
    "mcpServers": {
        "myhttp": {
            "disabled": False,
            "headers": {"Authorization": "Bearer x"},
            "serverUrl": "https://example.com/mcp",
        },
        "mystdio": {
            "args": ["some-server", "--flag"],
            "command": "uvx",
            "disabled": False,
            "env": {"FOO": "bar"},
        },
    }
}


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def _write_config(home, content: str) -> None:
    path = home / ".gemini" / "config" / "mcp_config.json"
    path.parent.mkdir(parents=True)
    path.write_text(content)


def _make_mock_process(returncode: int = 0, stdout: bytes = b"", stderr: bytes = b""):
    process = AsyncMock()
    process.communicate = AsyncMock(return_value=(stdout, stderr))
    process.returncode = returncode
    process.pid = 12345
    return process


class TestAddMcpServer:
    async def test_stdio_server_is_added_with_its_environment(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        spec = MCPServerSpec(name="forgetful", type=MCPServerType.STDIO, command="uvx",
                             args=["forgetful-ai", "--port", "8020"], env={"FOO": "bar"})

        # Act
        with patch("asyncio.create_subprocess_exec",
                   return_value=_make_mock_process()) as mock_exec:
            await shell.add_mcp_server(spec)

        # Assert — flags must precede the name; `--` keeps dash-leading args literal.
        assert mock_exec.call_args.args == (
            "agy", "mcp", "add", "--type", "stdio", "--env", "FOO=bar",
            "forgetful", "--", "uvx", "forgetful-ai", "--port", "8020",
        )

    async def test_http_server_is_added_with_its_headers(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        spec = MCPServerSpec(name="api", type=MCPServerType.HTTP,
                             url="https://example.com/mcp",
                             headers={"Authorization": "Bearer x"})

        # Act
        with patch("asyncio.create_subprocess_exec",
                   return_value=_make_mock_process()) as mock_exec:
            await shell.add_mcp_server(spec)

        # Assert
        assert mock_exec.call_args.args == (
            "agy", "mcp", "add", "--type", "http", "--header", "Authorization: Bearer x",
            "api", "https://example.com/mcp",
        )

    async def test_every_env_and_header_entry_is_passed_in_one_upsert(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        stdio = MCPServerSpec(name="s", type=MCPServerType.STDIO, command="uvx",
                              env={"A": "1", "B": "2"})
        http = MCPServerSpec(name="h", type=MCPServerType.HTTP, url="https://h.example/mcp",
                             headers={"X-One": "1", "X-Two": "2"})

        # Act
        with patch("asyncio.create_subprocess_exec",
                   return_value=_make_mock_process()) as mock_exec:
            await shell.add_mcp_server(stdio)
            await shell.add_mcp_server(http)

        # Assert — no pre-remove: `agy mcp add` is already add-or-update (measured).
        assert mock_exec.call_count == 2
        stdio_args, http_args = (call.args for call in mock_exec.call_args_list)
        assert stdio_args[5:9] == ("--env", "A=1", "--env", "B=2")
        assert http_args[5:9] == ("--header", "X-One: 1", "--header", "X-Two: 2")

    async def test_credentials_never_reach_the_log(self, caplog):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        spec = MCPServerSpec(name="api", type=MCPServerType.HTTP, url="https://a.example/mcp",
                             headers={"Authorization": "Bearer top-secret"})
        caplog.set_level(logging.DEBUG)

        # Act
        with patch("asyncio.create_subprocess_exec", return_value=_make_mock_process()):
            await shell.add_mcp_server(spec)

        # Assert
        assert "top-secret" not in caplog.text

    @pytest.mark.parametrize("spec", [
        MCPServerSpec(name="--help", type=MCPServerType.STDIO, command="uvx"),
        MCPServerSpec(name="api", type=MCPServerType.HTTP, url="--help"),
    ], ids=["name", "url"])
    async def test_a_value_agy_would_read_as_an_option_is_rejected(self, spec):
        # Arrange — agy reads `--help` as an option, prints help, exits 0 and adds nothing.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act / Assert
        with (
            patch("asyncio.create_subprocess_exec") as mock_exec,
            pytest.raises(ValueError, match="--help"),
        ):
            await shell.add_mcp_server(spec)
        assert mock_exec.call_count == 0

    async def test_a_failed_add_raises_with_the_cli_reason(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        spec = MCPServerSpec(name="x", type=MCPServerType.STDIO, command="uvx")
        failed = _make_mock_process(returncode=1, stderr=b"Error: invalid server name\n")

        # Act / Assert
        with (
            patch("asyncio.create_subprocess_exec", return_value=failed),
            pytest.raises(RuntimeError, match="invalid server name"),
        ):
            await shell.add_mcp_server(spec)


class TestRemoveMcpServer:
    async def test_server_is_removed_by_name(self):
        # Arrange
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        with patch("asyncio.create_subprocess_exec",
                   return_value=_make_mock_process()) as mock_exec:
            await shell.remove_mcp_server("forgetful")

        # Assert — `--` keeps a name such as `-x` positional (measured on agy 1.5.20).
        assert mock_exec.call_args.args == ("agy", "mcp", "remove", "--", "forgetful")

    async def test_removing_an_unknown_server_warns_instead_of_raising(self):
        # Arrange — measured: agy exits 1 with `Error: MCP server "nosuch" not found`.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        missing = _make_mock_process(
            returncode=1, stderr=b'Error: MCP server "nosuch" not found\n',
        )

        # Act / Assert
        with (
            patch("asyncio.create_subprocess_exec", return_value=missing),
            pytest.warns(UserWarning, match="not found"),
        ):
            await shell.remove_mcp_server("nosuch")


    @pytest.mark.parametrize(("returncode", "stderr"), [
        (1, b"Error: permission denied\n"),
        (1, b"Error: configuration directory not found\n"),
        (-9, b'Error: MCP server "fs" not found\n'),
    ], ids=["permission", "other-not-found", "killed"])
    async def test_a_real_removal_failure_raises(self, returncode, stderr):
        # Arrange — only agy's measured missing-server exit (1 + its message) is a warning.
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)
        failed = _make_mock_process(returncode=returncode, stderr=stderr)

        # Act / Assert
        with (
            patch("asyncio.create_subprocess_exec", return_value=failed),
            pytest.raises(RuntimeError, match="agy mcp remove failed"),
        ):
            await shell.remove_mcp_server("fs")


class TestListMcpServers:
    async def test_lists_the_servers_agy_wrote(self, isolated_home):
        # Arrange
        _write_config(isolated_home, json.dumps(CONFIG_WRITTEN_BY_AGY))
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        servers = await shell.list_mcp_servers()

        # Assert
        assert servers == [
            MCPServerSpec(name="myhttp", type=MCPServerType.HTTP,
                          url="https://example.com/mcp",
                          headers={"Authorization": "Bearer x"}),
            MCPServerSpec(name="mystdio", type=MCPServerType.STDIO, command="uvx",
                          args=["some-server", "--flag"], env={"FOO": "bar"}),
        ]

    async def test_url_alias_is_accepted_for_http_servers(self, isolated_home):
        # Arrange — agy's docs accept `url` as an alias of `serverUrl`.
        _write_config(isolated_home,
                      json.dumps({"mcpServers": {"api": {"url": "https://a.example/mcp"}}}))
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        servers = await shell.list_mcp_servers()

        # Assert
        assert servers == [MCPServerSpec(name="api", type=MCPServerType.HTTP,
                                         url="https://a.example/mcp")]

    @pytest.mark.parametrize("content", [None, ""], ids=["missing", "empty"])
    async def test_no_configuration_means_no_servers(self, isolated_home, content):
        # Arrange — a fresh agy install leaves a 0-byte file.
        if content is not None:
            _write_config(isolated_home, content)
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        servers = await shell.list_mcp_servers()

        # Assert
        assert servers == []

    async def test_malformed_configuration_warns_and_lists_nothing(self, isolated_home):
        # Arrange
        _write_config(isolated_home, "{not json")
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act / Assert
        with pytest.warns(UserWarning, match="Could not read Antigravity MCP config"):
            servers = await shell.list_mcp_servers()
        assert servers == []

    async def test_entries_with_wrong_field_types_are_skipped_with_a_warning(
            self, isolated_home):
        # Arrange — coercing these would invent a different server (`"--port"` -> 6 args).
        _write_config(isolated_home, json.dumps({"mcpServers": {
            "string-args": {"command": "uvx", "args": "--port"},
            "list-command": {"command": ["uvx", "pkg"]},
            "number-env": {"command": "uvx", "env": {"PORT": 8080}},
            "list-headers": {"serverUrl": "https://x.example/mcp", "headers": ["A"]},
            "ok": {"command": "uvx", "args": ["pkg"], "env": {"K": "v"}},
        }}))
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act
        with pytest.warns(UserWarning) as caught:
            servers = await shell.list_mcp_servers()

        # Assert
        assert [server.name for server in servers] == ["ok"]
        messages = " ".join(str(w.message) for w in caught)
        for name in ("string-args", "list-command", "number-env", "list-headers"):
            assert name in messages

    @pytest.mark.parametrize("content", [
        b"[]", b'{"mcpServers": ["fs"]}', b"\xff\xfe not utf-8",
    ], ids=["list-root", "list-servers", "invalid-utf8"])
    async def test_a_config_of_the_wrong_shape_warns_and_lists_nothing(
            self, isolated_home, content):
        # Arrange
        path = isolated_home / ".gemini" / "config" / "mcp_config.json"
        path.parent.mkdir(parents=True)
        path.write_bytes(content)
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act / Assert
        with pytest.warns(UserWarning, match="Antigravity MCP config"):
            servers = await shell.list_mcp_servers()
        assert servers == []

    async def test_entry_without_command_or_url_is_skipped_with_a_warning(
            self, isolated_home):
        # Arrange
        _write_config(isolated_home, json.dumps({"mcpServers": {
            "broken": {"disabled": False},
            "ok": {"command": "uvx"},
        }}))
        shell = AgentShell(agent_type=AgentType.ANTIGRAVITY)

        # Act / Assert
        with pytest.warns(UserWarning, match="broken"):
            servers = await shell.list_mcp_servers()
        assert [server.name for server in servers] == ["ok"]
