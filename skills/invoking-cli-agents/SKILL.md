---
name: invoking-cli-agents
description: >-
  AgentShell Python library for invoking CLI coding agents (Claude Code, OpenCode,
  Copilot CLI, Codex, Pi, Cursor, Grok, Antigravity) — use when executing or streaming
  headless runs, discovering models, restricting tools, configuring SessionResources or
  MCP/packages, setting PID isolation or visible/interactive tmux hosts, or when another
  skill points here for AgentShell mechanics.
---

# Invoking CLI Agents with AgentShell

AgentShell (`uv add agent-shell-py`) runs CLI coding agents as child subprocesses behind one async Python API. Install and authenticate the target CLI separately — AgentShell passes `model` strings verbatim and manages no credentials.

## Core Invocation

### Execute and Resume

`execute()` collects the full text response and raises `AgentExecutionError` when an `error` event arrives, the final `result` is `"error"`, or no `result` arrives (e.g., a truncated run). Catch it to avoid treating a failed run as an empty answer; `str(e)` holds the cause and partial `e.response`/`e.output_tokens`/`e.session_id`/`e.returncode`/`e.signal` ride along.

```python
import asyncio
from agent_shell.models.agent import AgentExecutionError, AgentType
from agent_shell.shell import AgentShell

shell = AgentShell(agent_type=AgentType.CLAUDE_CODE)

try:
    first = await asyncio.wait_for(
        shell.execute(
            cwd="/path/to/project",
            prompt="Analyse the auth module and list refactoring priorities.",
            model="sonnet",
            disallowed_tools=["edit", "bash"],  # canonical deny; holds under auto_approve=True
        ),
        timeout=300,
    )
    followup = await shell.execute(
        cwd="/path/to/project",
        prompt="Implement priority 1.",
        model="sonnet",
        session_id=first.session_id,
    )
except AgentExecutionError as e:
    print(f"Run failed: {e} (partial output: {len(e.response)} chars)")
    raise
```

Neither `execute()` nor `stream()` sets a timeout — wrap calls in `asyncio.wait_for`.

### Stream Events

`stream()` yields `StreamEvent`s without raising on agent errors. Judge success positively from the final `result` event (some harnesses emit multiple loops on retry; the last `result` wins):

```python
saw_ok = False
error = None
async for event in shell.stream(
    cwd="/path/to/project",
    prompt="Refactor the auth module",
    model="sonnet",
    effort="high",
    include_thinking=True,
):
    if event.type in {"system", "session"}:  # Codex emits "session"
        session_id = event.session_id
    elif event.type == "error":
        error = event.content
    elif event.type == "result":
        saw_ok = event.content == "ok"
    elif event.type == "text":
        print(event.content)

succeeded = saw_ok and error is None
```

`include_thinking=True` applies to `stream()` only; `execute()` collects `text` events.

### Model Discovery and Health Checks

- `models = await shell.list_models(cwd)` — reads the CLI's live account/workspace catalog with zero inference spend. Pass returned strings back unchanged (including `auto`/`default`). Returns `[]` only for a genuine empty catalog; CLI/auth errors raise.
- `check = await shell.health_check(cwd, model=selected, effort="high")` — runs a trivial live turn to verify credentials, quota, and entitlement; returns `HealthCheckResult(healthy, exception)`.

## Harness Control Limits

AgentShell's controls cannot overcome what an underlying CLI lacks. Unsupported options fall into three behaviours:

- **Fail-closed** — raises before launch (`ValueError`, `NotImplementedError`, `IsolationUnavailableError`): unsupported `SessionResources`, invalid Copilot `effort`, unsupported interactive options, unavailable host/isolation.
- **Fail-loud** — emits `UserWarning` and runs **unenforced**: unsupported `disallowed_tools` (warns every call), Codex `web_search` at `effort="minimal"`, Codex/Cursor `allowed_tools`, Cursor `effort`, Codex/Antigravity `include_thinking`, Antigravity invalid rules or no-level effort.
- **Silent no-op** — neither raises nor warns: OpenCode `allowed_tools`/`effort`/`include_thinking`, `allowed_tools=[]` everywhere, `allowed_tools` under `auto_approve=True` on Claude Code/Copilot CLI, unknown verbatim `--deny-tool` names on Copilot CLI, unknown `session_id` on Pi/Cursor (upserts), and `auto_approve` on Codex `resume`.

| `AgentType` | `allowed_tools` | `disallowed_tools` (canonical) | `effort` | `SessionResources` | MCP / Pkgs |
|---|---|---|---|---|---|
| `CLAUDE_CODE` | Native (needs `auto_approve=False`) | All 5 | ✓ | `plugins`, `mcp_servers` | MCP ✓ / Pkgs ✗ |
| `OPENCODE` | Silent no-op | All 5 (`OPENCODE_PERMISSION`) | Silent no-op | `skills`, `plugins` | MCP ✓ / Pkgs ✗ |
| `COPILOT_CLI` | Native (needs `auto_approve=False`) | `bash`, `edit` only | ✓ (strict) | `plugins`, `include_instruction_files` | MCP ✓ / Pkgs ✗ |
| `CODEX` | Warns | `web_search` only (not at `minimal`) | ✓ | None | MCP ✓* / Pkgs ✗ |
| `PI` | Native (`--tools`) | `bash`, `edit`, `read` | ✓ | `skills`, `extensions`, `packages`, `mcp_servers=[]`, exclusions | MCP ✗ / Pkgs ✓ |
| `CURSOR` | Warns | None (all warn) | Warns | `plugins` | MCP ✓ / Pkgs ✗ |
| `GROK` | Native (`--tools`) | All 5 | ✓ | None | MCP ✓ / Pkgs ✗ |
| `ANTIGRAVITY` | Agy rules, pre-approve only | `bash`, `edit`, `read`, `web_fetch` | ✓ | None | MCP ✓ / Pkgs ✗ |

*\*Codex MCP ignores HTTP `headers` with a warning.*

Key rules:
- **Prefer `disallowed_tools`** (`bash`, `edit`, `read`, `web_search`, `web_fetch`) for cross-harness restriction — deny beats `auto_approve` everywhere it is supported. Monitor `UserWarning`s so an unenforceable deny is treated as unenforced.
- **Whitelist with `allowed_tools` carefully**: pass a non-empty list of that harness's native tool names (`[]` is falsy and grants full access), and set `auto_approve=False` on Claude Code and Copilot CLI.
- **Treat tool controls as defence-in-depth, not a sandbox**: deny both `edit` and `bash` to block built-in file writes; close or inspect inherited MCP tools (`SessionResources(mcp_servers=[])` on Claude/Pi, or `await shell.list_mcp_servers()`); use an OS sandbox (read-only mount or container) when untrusted code or hostile input demands a hard guarantee — or when running Codex/Cursor.
- **Use `output_tokens` for portable usage tracking**: it is populated (reasoning-inclusive) on every harness, while `cost` is `0.0` on most.

## Reference Files

Load the matching reference file before writing code on that branch:

- **Choosing a harness, restricting tools, setting `auto_approve=False`, using `effort`/`include_thinking`, resuming sessions, or passing `SessionResources`**: read [harnesses-and-tools.md](harnesses-and-tools.md) for exact native tool vocabularies, per-harness caveats, silent no-ops, and the full `SessionResources` matrix.
- **Exact method signatures, model fields, `StreamEvent` types, MCP/package management, or logging**: read [api-reference.md](api-reference.md).
- **Signal isolation (`LinuxPidNamespaceIsolation`), visible hosts (`Tmux`, `Herdr`, `TerminalWindow`), or interactive sessions (`open_interactive`, `attach_interactive`)**: read [hosts-and-interactive.md](hosts-and-interactive.md).
