import asyncio
from contextlib import aclosing
import os
from pathlib import Path
from typing import AsyncIterator

from agent_shell.ports.agent import AgentAdapter
from agent_shell.models.resources import SessionResources
from agent_shell.resources import ResourceSelection, resource_session
from agent_shell.adapters.antigravity_adapter import AntigravityAdapter
from agent_shell.adapters.claude_code_adapter import ClaudeCodeAdapter
from agent_shell.adapters.codex_adapter import CodexAdapter
from agent_shell.adapters.copilot_cli_adapter import CopilotCLIAdapter
from agent_shell.adapters.cursor_adapter import CursorAdapter
from agent_shell.adapters.grok_adapter import GrokAdapter
from agent_shell.adapters.opencode_adapter import OpenCodeAdapter
from agent_shell.adapters.pi_adapter import PiAdapter
from agent_shell.adapters.response import collect_stream_response
from agent_shell.execution import (
    ExecutionHost,
    IsolationPolicy,
    IsolationUnavailableError,
    LinuxPidNamespaceIsolation,
    NativeExecutionHost,
    NoIsolation,
)
from agent_shell.interactive import InteractiveAttachmentHost, InteractiveConnection
from agent_shell.models.agent import (
    AgentResponse,
    AgentType,
    HealthCheckResult,
    MCPServerSpec,
    PackageSpec,
    StreamEvent,
)

# Every AgentType must appear here. The lookup below still guards against a member that
# does not, because adding an AgentType and forgetting the registry entry is an easy miss
# and the failure should be a clear error at construction, not an AttributeError later.
_ADAPTERS: dict[AgentType, type[AgentAdapter]] = {
        AgentType.CLAUDE_CODE: ClaudeCodeAdapter,
        AgentType.OPENCODE: OpenCodeAdapter,
        AgentType.COPILOT_CLI: CopilotCLIAdapter,
        AgentType.CODEX: CodexAdapter,
        AgentType.PI: PiAdapter,
        AgentType.CURSOR: CursorAdapter,
        AgentType.GROK: GrokAdapter,
        AgentType.ANTIGRAVITY: AntigravityAdapter,
}

_ISOLATION_POLICY_ENV = "AGENTSHELL_ISOLATION_POLICY"


def _isolation_policy_from_environment() -> IsolationPolicy:
    value = os.environ.get(_ISOLATION_POLICY_ENV)
    if value is None:
        return NoIsolation()
    if value == "none":
        return NoIsolation()
    if value == "linux-pid-namespace":
        return LinuxPidNamespaceIsolation()
    raise ValueError(
        f"Unsupported {_ISOLATION_POLICY_ENV} value {value!r}: "
        "expected 'none' or 'linux-pid-namespace'"
    )


class AgentShell():
    def __init__(
            self,
            agent_type: AgentType,
            execution_host: ExecutionHost | None = None,
            isolation_policy: IsolationPolicy | None = None,
    ):
        self.execution_host = (
            execution_host if execution_host is not None else NativeExecutionHost()
        )
        self.isolation_policy = (
            isolation_policy
            if isolation_policy is not None
            else _isolation_policy_from_environment()
        )
        self._agent_type = agent_type
        self._adapter = self._resolve_adapter(agent_type=agent_type)

    def _resolve_adapter(self, agent_type: AgentType) -> AgentAdapter:
        adapter_cls = _ADAPTERS.get(agent_type)

        if not adapter_cls:
            raise ValueError(f"Unsupported agent: {agent_type}")

        return adapter_cls(
            execution_host=self.execution_host,
            isolation_policy=self.isolation_policy,
        )

    async def open_interactive(
        self, cwd: str, *, prompt: str | None = None, model: str | None = None,
        effort: str | None = None, session_id: str | None = None,
        allowed_tools: list[str] | None = None,
        resources: SessionResources | None = None,
    ):
        """Open the real harness UI (experimental). The caller owns the returned session.

        Requires an interactive-capable host and adapter. Native harness permission prompts
        remain enabled. Structured feature support is exposed by session.capabilities.
        """
        from agent_shell.interactive import (
            InteractiveAdapter, InteractiveExecutionHost, open_interactive_session,
        )

        if not Path(cwd).is_dir():
            raise ValueError(f"Directory does not exist: {cwd}")
        if not isinstance(self._adapter, InteractiveAdapter):
            raise NotImplementedError("This adapter does not support interactive sessions")
        if not isinstance(self.execution_host, InteractiveExecutionHost):
            raise NotImplementedError("This execution host does not support interactive sessions")
        selection = ResourceSelection(self._agent_type, cwd, resources, session_id)
        return await open_interactive_session(
            self._adapter, self.execution_host, self.isolation_policy, cwd,
            prompt=prompt, model=model, effort=effort,
            session_id=session_id, allowed_tools=allowed_tools, resources=selection.resources,
            on_session=selection.record,
        )

    async def attach_interactive(self, target: object) -> InteractiveConnection:
        """Borrow an existing terminal (experimental), without launching an agent.

        The target is host-specific (currently TmuxTarget). Attachment does not require an
        interactive-launch-capable adapter. Closing the connection leaves the process running.
        Requires NoIsolation: an existing process cannot be retroactively isolated.
        """
        if not isinstance(self.execution_host, InteractiveAttachmentHost):
            raise NotImplementedError(
                "This execution host does not support attaching to interactive terminals"
            )
        if not isinstance(self.isolation_policy, NoIsolation):
            raise IsolationUnavailableError("Cannot apply isolation to an existing terminal")
        terminal = await self.execution_host.attach_interactive(target)
        return InteractiveConnection(terminal)

    async def execute(
            self,
            cwd: str,
            prompt: str,
            allowed_tools: list[str] | None = None,
            model: str | None = None,
            effort: str | None = None,
            include_thinking: bool = False,
            auto_approve: bool = True,
            session_id: str | None = None,
            disallowed_tools: list[str] | None = None,
            resources: SessionResources | None = None,
    ) -> AgentResponse:

        async with aclosing(self.stream(
                cwd=cwd,
                prompt=prompt,
                allowed_tools=allowed_tools,
                disallowed_tools=disallowed_tools,
                model=model,
                effort=effort,
                include_thinking=include_thinking,
                auto_approve=auto_approve,
                session_id=session_id,
                resources=resources,
        )) as stream:
            return await collect_stream_response(stream)

    async def stream(
            self,
            cwd: str,
            prompt: str,
            allowed_tools: list[str] | None = None,
            model: str | None = None,
            effort: str | None = None,
            include_thinking: bool = False,
            auto_approve: bool = True,
            session_id: str | None = None,
            disallowed_tools: list[str] | None = None,
            resources: SessionResources | None = None,
    ) -> AsyncIterator[StreamEvent]:

        if not Path(cwd).is_dir():
            raise ValueError(f"Directory does not exist: {cwd}")

        selection = ResourceSelection(self._agent_type, cwd, resources, session_id)
        try:
            async with resource_session(
                self._adapter, cwd, selection.resources, auto_approve=auto_approve,
            ) as launch:
                async with aclosing(self._adapter.stream(
                        cwd=cwd,
                        prompt=prompt,
                        allowed_tools=allowed_tools,
                        disallowed_tools=disallowed_tools,
                        model=model,
                        effort=effort,
                        include_thinking=include_thinking,
                        auto_approve=auto_approve,
                        session_id=session_id,
                        **({"resource_launch": launch} if launch is not None else {}),
                )) as stream:
                    async for chunk in stream:
                        selection.record(chunk.session_id)
                        yield chunk
        except (KeyboardInterrupt, asyncio.CancelledError):
            await self._adapter.cancel()
            raise

    async def health_check(
            self,
            cwd: str,
            model: str | None = None,
            timeout: float = 60.0,
            *, effort: str | None = None,
    ) -> HealthCheckResult:

        if not Path(cwd).is_dir():
            raise ValueError(f"Directory does not exist: {cwd}")

        return await self._adapter.health_check(
            cwd=cwd, model=model, timeout=timeout, effort=effort,
        )

    async def list_models(
            self,
            cwd: str,
            timeout: float = 30.0,
    ) -> list[str]:
        if not Path(cwd).is_dir():
            raise ValueError(f"Directory does not exist: {cwd}")

        return await self._adapter.list_models(cwd=cwd, timeout=timeout)

    async def add_mcp_server(self, mcp_server: MCPServerSpec) -> None:
        await self._adapter.add_mcp_server(mcp_server)

    async def remove_mcp_server(self, mcp_server_name: str) -> None:
        await self._adapter.remove_mcp_server(mcp_server_name)

    async def list_mcp_servers(self) -> list[MCPServerSpec]:
        return await self._adapter.list_mcp_servers()

    async def list_packages(self) -> list[PackageSpec]:
        """List configured user-scope packages, not individual loaded resources."""
        return await self._adapter.list_packages()

    async def add_package(self, package: PackageSpec, *, timeout: float = 120.0) -> None:
        """Install/register a user-scope package for subsequent agent runs."""
        await self._adapter.add_package(package, timeout=timeout)

    async def remove_package(self, source: str, *, timeout: float = 120.0) -> None:
        """Remove a user-scope package using its harness-native source or identity."""
        await self._adapter.remove_package(source, timeout=timeout)
