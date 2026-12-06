# Execution Hosts, Isolation Policies, and Interactive Sessions

Load this reference when configuring signal isolation, visible execution hosts, or interactive terminal sessions.

```python
from agent_shell import (
    HerdrExecutionHost,
    InteractiveConnection,
    SubprocessTerminalLauncher,
    TerminalWindowExecutionHost,
    TerminalWindowLauncher,
    TerminalWindowUnavailableError,
    TmuxExecutionHost,
    TmuxPlacement,
    TmuxTarget,
    TmuxUnavailableError,
)
from agent_shell.execution import (
    IsolationUnavailableError,
    LinuxPidNamespaceIsolation,
    NativeExecutionHost,
    NoIsolation,
)
```

## Isolation Policies

Execution location (`execution_host`) and process protection (`isolation_policy`) are independent axes. Defaults: `NativeExecutionHost()` + `NoIsolation()`.

### `LinuxPidNamespaceIsolation`
Protects AgentShell's ancestor processes from broad same-user signals (such as `pkill -f`) and kills background descendants when the namespace exits. Runs a tiny PID 1 reaper with the agent CLI at PID 2 or later.

```python
shell = AgentShell(
    agent_type=AgentType.CODEX,
    isolation_policy=LinuxPidNamespaceIsolation(),  # mount_proc=True by default
)
```

- **Environment default**: `export AGENTSHELL_ISOLATION_POLICY=linux-pid-namespace` (accepted: `none`, `linux-pid-namespace`; empty or unknown raises `ValueError`). Explicit `isolation_policy=` overrides the environment. The env var always selects strict `mount_proc=True`.
- **Restricted containers**: pass `LinuxPidNamespaceIsolation(mount_proc=False)` when a private `/proc` mount is denied. Retains the PID/signal boundary, reaper, and descendant cleanup while inheriting the outer `/proc` view (`ps` may expose host PIDs).
- **Fail-closed**: requires Linux, `unshare`, and kernel support for unprivileged user/PID namespaces; raises `IsolationUnavailableError` before launch when unavailable.
- **Boundary**: direct-signal protection only — **not a sandbox** (filesystem, credentials, network, tools, and resources remain accessible). Applies to `execute()`, `stream()`, and `health_check()`; `list_models()`, MCP, and package management stay local.

## Experimental Execution Hosts

`NativeExecutionHost` is the stable default. Three visible hosts are **experimental, opt-in APIs** whose options and lifecycle may change in minor releases. All three are **fail-closed** (never fall back to native execution) and support `NoIsolation` and `DEVNULL`/`PIPE` stdin only in v1.

| Host | Placement | Prerequisite | Notes |
|---|---|---|---|
| `TmuxExecutionHost(placement=None)` | Owned session (default), owned window in existing/current session, or owned split pane | `tmux` | Also supports `open_interactive()` and `attach_interactive()`. Raises `TmuxUnavailableError`. |
| `HerdrExecutionHost(*, client=None, herdr_command="herdr", session=None, startup_timeout=15.0, cleanup_timeout=5.0)` | One-shot owned Herdr pane/workspace | `herdr` | Linux parent-death guard prevents orphan targets on abrupt pane exit. Raises `HerdrUnavailableError`. |
| `TerminalWindowExecutionHost(launcher=None, *, startup_timeout=10.0)` | New graphical terminal window (headless/machine-controlled run mirrored to window) | Linux X11/Wayland + terminal emulator | Discovers common Linux emulators; override with `AGENTSHELL_TERMINAL_LAUNCHER` or inject `SubprocessTerminalLauncher`. Raises `TerminalWindowUnavailableError`. |

`TmuxPlacement` constructors:
```python
TmuxPlacement.new_session(name=None)              # owns new session
TmuxPlacement.new_window(session, focus=False)    # borrows session, owns window
TmuxPlacement.current_session(focus=False)        # current tmux session, owns window
TmuxPlacement.split_pane(focus=False, *, direction="right")  # "right" or "down", owns pane
```

## Interactive Sessions (Experimental)

### `open_interactive()` — Launch a Real Harness UI
Requires an interactive host (`TmuxExecutionHost`) and `NoIsolation()`. Caller owns the session and must close it (`async with`). Native harness permission prompts stay active (`disallowed_tools` and `auto_approve` are absent).

```python
shell = AgentShell(AgentType.PI, execution_host=TmuxExecutionHost(TmuxPlacement.new_session()))

async with await shell.open_interactive(cwd="/path/to/project", prompt="Inspect tests") as session:
    print("Capabilities:", session.capabilities)
    async for event in session.events():
        if event.type == "text":
            print(event.content)
        if event.type == "result":
            break
```

- Only **one** reader may iterate `session.events()` at a time (`RuntimeError` otherwise). Events come from harness hooks/extensions, never terminal screen scraping.
- When launching with `resources=SessionResources(...)`, consume `session.events()` so AgentShell records the reported `session_id` before closing.
- `session.terminal` exposes `send_text(text, *, submit=False)`, `send_key(key)`, `capture_screen()`, `resize(*, columns=..., rows=...)`, `wait()`, and `close()`.

**Per-harness interactive limits:**

| Harness | `open_interactive` | `allowed_tools` | `effort` | `session.capabilities` |
|---|---|---|---|---|
| **Pi** | ✓ | Raises `NotImplementedError` | ✓ (`--thinking`) | `text`, `session_id`, `tool_use`, `turn_complete`, `output_tokens`, `cost` |
| **Grok** | ✓ | ✓ (`--tools`; rejects empty or `,` with `ValueError`) | ✓ | `session_id`, `text`, `tool_use`, `turn_complete`, `output_tokens`, `duration` |
| **Codex** | ✓ | Raises `NotImplementedError` | ✓ | `text`, `session_id`, `turn_complete` |
| **Claude Code** | ✓ | Raises `NotImplementedError` | ✓ | `text`, `session_id`, `tool_use`, `stop_requested` (provisional, not `turn_complete`) |
| **Copilot CLI** | ✓ | Raises `NotImplementedError` | ✓ (validated) | `session_id`, `tool_use`, `stop_requested` (no `text`) |
| **OpenCode** | ✓ | Raises `NotImplementedError` | Raises `ValueError` | `session_id`, `text`, `tool_use` (emits `status: idle` / error) |
| **Cursor** | ✓ | Raises `NotImplementedError` | Raises `ValueError` | `{"session_id"}` on new session; **empty** on resume |
| **Antigravity** | Raises `NotImplementedError` | — | — | — |

### `attach_interactive(target)` — Borrow an Existing Tmux Pane
Sends input to or inspects an already-running interactive agent without launching or resuming a process. Requires `TmuxExecutionHost` and `NoIsolation()` (non-`NoIsolation` raises `IsolationUnavailableError`; pass `isolation_policy=NoIsolation()` explicitly if `AGENTSHELL_ISOLATION_POLICY` is set).

```python
shell = AgentShell(AgentType.CODEX, execution_host=TmuxExecutionHost(), isolation_policy=NoIsolation())
target = await TmuxTarget.capture("%50")  # or await TmuxTarget.current() from inside the agent's pane

async with await shell.attach_interactive(target) as conn:
    await conn.terminal.send_text("The build finished; check the results.", submit=True)
    screen = await conn.terminal.capture_screen()
# Disconnected; the agent and pane keep running.
```

- Obtain a `TmuxTarget` via `TmuxTarget.capture(pane_id, socket_path=...)`, `TmuxTarget.current()` (run inside the target pane, not the watcher), or `session.terminal.target` (narrow with `isinstance(session.terminal, TmuxTerminalConnection)` from `agent_shell.interactive_terminal`). Serialize across processes via `dataclasses.asdict(target)` / `TmuxTarget(**fields)`.
- `InteractiveConnection` exposes `TerminalControl` only (`send_text`, `send_key`, `capture_screen`, `close`) — no structured events, exit status, or resize; closing never kills the process or pane.
- Identities (`server_pid`, `server_started`, `pane_pid`) are verified before operations (`TmuxUnavailableError` on dead/replaced panes), but `pane_pid` is the pane's initial process — it does **not** prove the agent (rather than a shell) is still in the foreground.
- `send_text(..., submit=True)` sends paste and Enter as separate operations without automatic retry; input delivery is not completion acknowledgement.
