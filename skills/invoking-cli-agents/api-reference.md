# AgentShell API Reference

Exact public signatures, models, event schemas, and management APIs.
For per-harness flags, tool-control gaps, and `SessionResources` support, see [harnesses-and-tools.md](harnesses-and-tools.md).
For PID isolation, visible execution hosts, and interactive sessions, see [hosts-and-interactive.md](hosts-and-interactive.md).

## Models

### `AgentType`
```python
from agent_shell.models.agent import AgentType

class AgentType(StrEnum):
    CLAUDE_CODE = "claude_code"
    OPENCODE = "opencode"
    COPILOT_CLI = "copilot_cli"
    CODEX = "codex"
    PI = "pi"
    CURSOR = "cursor"
    GROK = "grok"
    ANTIGRAVITY = "antigravity"
```

### `AgentResponse`
Returned by `execute()` on success.
```python
@dataclass
class AgentResponse:
    response: str                  # Full text output from the agent
    cost: float                    # Total cost in USD (0.0 if unreported)
    session_id: str | None = None  # Pass back to resume
    duration: float = 0.0          # Wall-clock seconds (0.0 if unreported)
    output_tokens: int = 0         # Billed generated tokens (reasoning-inclusive)
```

### `AgentExecutionError`
Raised by `execute()` when an `error` event arrives, the final `result` event has `content == "error"`, or no `result` event arrives. `str(e)` equals `e.reason`; partial output and accounting ride along.
```python
from agent_shell.models.agent import AgentExecutionError

class AgentExecutionError(Exception):
    reason: str
    response: str = ""
    cost: float = 0.0
    session_id: str | None = None
    duration: float = 0.0
    output_tokens: int = 0
    returncode: int | None = None  # Negative indicates signal termination
    signal: int | None = None      # Positive signal number when terminated by signal
```

### `StreamEvent`
Yielded by `stream()` and `InteractiveSession.events()`.
```python
@dataclass
class StreamEvent:
    type: str
    content: str
    cost: float = 0.0
    duration: float = 0.0
    session_id: str | None = None
    output_tokens: int = 0
    error: str | None = None       # Structured failure reason on failing "result" (e.g. Pi, Grok, Antigravity)
    returncode: int | None = None  # Process exit code on process-level "error" or "process_exit"
    signal: int | None = None      # Positive signal number when returncode < 0
```

| `type` | When | `content` | Notes |
|---|---|---|---|
| `system` | Session starts | `""` | Carries `session_id`. **Codex emits `type="session"`** — match both. |
| `text` | Agent outputs text | Complete block or chunk | Joined with `"\n"` by `execute()`. |
| `thinking` | Agent reasons (`include_thinking=True`) | Reasoning text | Claude Code, Copilot CLI, Pi, Cursor, Grok (`stream()` only). |
| `tool_use` | Agent invokes a tool | Tool name (or shell command on Codex / Cursor) | |
| `result` | Agent loop finishes | `"ok"` or `"error"` | Carries `cost`, `duration`, `output_tokens`, `session_id`, optional `error`. Multiple may arrive (e.g. Pi retries); last wins. |
| `error` | Agent or CLI fails | Error message or stderr head+tail | Stderr >1000 chars keeps first 500 + last 500 chars (`... [truncated] ...`). |
| `status` | Interactive hook/lifecycle update | e.g. `"turn_started"`, `"stop_requested"`, `"idle"` | `open_interactive()` only. |
| `process_exit` | Interactive process exits | `"Harness process exited"` | `open_interactive()` only; carries `returncode` / `signal`. |

### `HealthCheckResult`
```python
@dataclass
class HealthCheckResult:
    healthy: bool
    exception: str | None = None
```

### `MCPServerSpec`
Validated in `__post_init__`: `STDIO` requires `command` and forbids `url`/`headers`; `HTTP` requires `url` and forbids `command`/`args`/`env`.
```python
from agent_shell.models.agent import MCPServerSpec, MCPServerType

class MCPServerType(StrEnum):
    STDIO = "stdio"
    HTTP = "http"

@dataclass
class MCPServerSpec:
    name: str
    type: MCPServerType
    command: str | None = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
```

### `PackageSpec`
```python
from agent_shell.models.agent import PackageSpec

@dataclass(frozen=True)
class PackageSpec:
    source: str  # Non-empty string without NUL; format is harness-specific
```

### `SessionResources`
```python
from agent_shell.models.resources import SessionResources

@dataclass(frozen=True)
class SessionResources:
    skills: list[str] = field(default_factory=list)
    plugins: list[str] = field(default_factory=list)
    extensions: list[str] = field(default_factory=list)
    packages: list[PackageSpec] = field(default_factory=list)
    mcp_servers: list[MCPServerSpec] | None = None  # None = inherit native; [] = exclude all
    inherit_personal_resources: bool = True
    inherit_project_resources: bool = True
    include_instruction_files: bool = True
    include_home_system_prompt: bool = True
```

## `AgentShell` Class

```python
from agent_shell.shell import AgentShell

class AgentShell:
    def __init__(
        self,
        agent_type: AgentType,
        execution_host: ExecutionHost | None = None,      # default NativeExecutionHost()
        isolation_policy: IsolationPolicy | None = None,  # env AGENTSHELL_ISOLATION_POLICY, else NoIsolation()
    ): ...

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
    ) -> AgentResponse: ...

    def stream(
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
    ) -> AsyncIterator[StreamEvent]: ...  # iterate with `async for`

    async def health_check(
        self, cwd: str, model: str | None = None, timeout: float = 60.0, *, effort: str | None = None,
    ) -> HealthCheckResult: ...

    async def list_models(self, cwd: str, timeout: float = 30.0) -> list[str]: ...

    async def add_mcp_server(self, mcp_server: MCPServerSpec) -> None: ...
    async def remove_mcp_server(self, mcp_server_name: str) -> None: ...
    async def list_mcp_servers(self) -> list[MCPServerSpec]: ...

    async def add_package(self, package: PackageSpec, *, timeout: float = 120.0) -> None: ...
    async def list_packages(self) -> list[PackageSpec]: ...
    async def remove_package(self, source: str, *, timeout: float = 120.0) -> None: ...

    async def open_interactive(
        self, cwd: str, *, prompt: str | None = None, model: str | None = None,
        effort: str | None = None, session_id: str | None = None,
        allowed_tools: list[str] | None = None, resources: SessionResources | None = None,
    ) -> InteractiveSession: ...

    async def attach_interactive(self, target: object) -> InteractiveConnection: ...
```

### Method Semantics

- **Preconditions**: missing `cwd` raises `ValueError`; unregistered `AgentType` raises `ValueError`; `KeyboardInterrupt` / `asyncio.CancelledError` cleanly cancels active subprocesses and re-raises.
- **`list_models()`**: queries the CLI's account/workspace catalog locally with no inference spend and no static fallback. Preserves harness order and aliases (`auto`, `default`). Genuine empty catalog returns `[]`; CLI/auth/timeout/parse failures raise `RuntimeError`. Advertised ≠ proven runnable — use `health_check(cwd, model=..., effort=...)` to verify execution.
- **MCP management**: user-scope persistent config, run locally outside `execution_host` / `isolation_policy`. `add_mcp_server` is idempotent (overwrites same name); `remove_mcp_server` warns (`UserWarning`) when absent. Pi raises `NotImplementedError`; Codex ignores HTTP `headers`; Antigravity rejects leading `-` in name/URL.
- **Package management**: implemented on **Pi only** (all other harnesses raise `NotImplementedError`). Runs locally using `PI_CODING_AGENT_DIR` (default `~/.pi/agent`). Accepts pinned npm (`npm:pkg@1.2.3`), explicit-ref Git (`git:...@ref`), or existing local files/dirs (relative paths resolve against Python process cwd, symlinks preserved). Verifies persistence after `pi install`/`remove`; invalid sources raise `ValueError`, CLI/timeout failures raise `RuntimeError`.

## Logging

```python
import logging

logging.getLogger("agent_shell").setLevel(logging.INFO)  # DEBUG adds raw JSON events & commands
logging.getLogger("agent_shell").addHandler(logging.StreamHandler())
```
