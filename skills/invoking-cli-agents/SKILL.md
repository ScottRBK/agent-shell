---
name: invoking-cli-agents
description: >-
  Use when invoking a CLI coding agent from Python, delegating to a sub-agent, discovering
  available model strings, orchestrating agents, streaming output, resuming sessions,
  restricting tools, or checking agent/model health. Supports Claude Code, OpenCode,
  Copilot CLI, Codex, Pi, Cursor, Grok, and Antigravity. Keywords: AgentShell, list_models, headless
  agent, model discovery, subprocess, allowed_tools, disallowed_tools, session_id, cost,
  output_tokens, execution host, PID namespace, isolation policy.
---

# Invoking CLI Agents with AgentShell

AgentShell is a Python library that runs CLI coding agents headlessly and returns
structured output. It hides agent-specific CLI differences behind a unified interface so
your code works regardless of which agent runs underneath.

It shells out to the agent's own CLI as a child subprocess (inheriting `cwd` and the parent
environment). The target CLI must be **installed and authenticated separately** — AgentShell
passes `model` strings through verbatim and does not manage credentials.

## When to Use

- You need to invoke Claude Code, OpenCode, Copilot CLI, Codex, Pi, Cursor, Grok, or Antigravity from Python
- You want to delegate a coding task to a sub-agent and collect the result
- You need to orchestrate multi-step workflows across agents
- You want to stream agent output in real-time
- You need to restrict what tools a delegated agent can run
- You need the exact model strings currently advertised by a selected CLI
- You want to check whether an agent/model combination works before relying on it

## When NOT to Use

- You want to call the Anthropic API directly (use the SDK instead)
- The CLI agent is already running interactively and you just need its output

## Installation

```bash
uv add agent-shell-py
```

## Core Concepts

AgentShell has two invocation methods — `execute()` collects a complete response, `stream()`
yields events in real-time — plus helpers for model discovery, health checks, and MCP server
management. All are async. Invocation has three independent choices:

- `agent_type`: which CLI (Claude Code, Codex, etc.)
- `execution_host`: where/how the process is owned (native by default; experimental visible hosts
  are available explicitly)
- `isolation_policy`: what protection surrounds it (`NoIsolation` or Linux PID isolation)

### Execution Host and Isolation Policy

Existing code is backward-compatible: when `AGENTSHELL_ISOLATION_POLICY` is unset, omitting both
execution settings selects native execution with no isolation.

```python
shell = AgentShell(agent_type=AgentType.CODEX)
# Equivalent to NativeExecutionHost() + NoIsolation()
```

For a process-wide deployment default, set the environment before constructing a shell:

```bash
export AGENTSHELL_ISOLATION_POLICY=linux-pid-namespace
```

Accepted values are `none` and `linux-pid-namespace`. Empty or unknown values raise `ValueError`.
An explicit `isolation_policy=` object wins over the environment, which remains the way to select
a custom policy or override the deployment default for one shell.

Opt into direct-signal protection when an agent may run broad same-user cleanup commands such as
`pkill -f`:

```python
from agent_shell.execution import LinuxPidNamespaceIsolation

shell = AgentShell(
    agent_type=AgentType.CODEX,
    isolation_policy=LinuxPidNamespaceIsolation(),
)
```

The Linux policy puts a tiny init/reaper at namespace PID 1 and the actual CLI at PID 2 or later.
With the default private `/proc` mount, the CLI cannot see AgentShell's ancestors; both modes keep
those ancestors outside the CLI's direct signal boundary. Use
`LinuxPidNamespaceIsolation(mount_proc=False)` in a restricted container where the private proc
mount is denied; that mode inherits outer `/proc` visibility while retaining the PID boundary,
reaper, and descendant cleanup. The environment value `linux-pid-namespace` always selects the
strict default (`mount_proc=True`). It requires Linux, `unshare`, and kernel support for
unprivileged user/PID namespaces. An unavailable requested policy raises
`IsolationUnavailableError` before the CLI starts; AgentShell never silently falls back.

This policy is **not a sandbox**: filesystem, credentials, network, agent tools, and resource use
remain available. Background descendants cannot outlive the isolated namespace. It applies to
`execute()`, `stream()`, and `health_check()`; `list_models()` and MCP configuration are local
management operations.

### Experimental Execution Hosts

`NativeExecutionHost` remains the backwards-compatible default. Three visible execution hosts
are shipped as **experimental, opt-in APIs**:

- `HerdrExecutionHost()` creates and owns a one-shot Herdr pane/workspace.
- `TmuxExecutionHost()` creates an owned tmux session by default; `TmuxPlacement` can instead
  select a named or current session and own only the newly-created window.
- `TerminalWindowExecutionHost()` opens a headless, machine-controlled run in a graphical
  terminal window through an injectable launcher.

Their constructors, placement options, platform support, and lifecycle behaviour may change in a
later minor release. They require optional external executables, support only `NoIsolation` in
their first version, and fail closed rather than silently falling back to native execution. Use
the stable default when visible placement is not required. See the execution-host section in
[`api-reference.md`](api-reference.md) before selecting an experimental host.

### Discover Available Model Strings

Use `list_models()` before selecting a model dynamically. It returns exact strings that the
same shell accepts through `execute(model=...)` and `stream(model=...)`.

```python
shell = AgentShell(agent_type=AgentType.CLAUDE_CODE)

models = await shell.list_models(cwd="/path/to/project")
selected_model = models[0]

response = await shell.execute(
    cwd="/path/to/project",
    prompt="Review this project",
    model=selected_model,
)
```

Discovery reads CLI metadata. It sends no inference prompt and incurs no model-token cost.
"Available" means the CLI advertises the selector for the current account/workspace; it does
not prove quota or entitlement. Use `health_check(model=selected_model)` for that stronger
inference check, which may incur cost. Preserve the returned string unchanged, including
such as `auto` or `default`.

### Execute: Run and Collect

Use when you want the final answer and don't need intermediate output.

```python
from agent_shell.shell import AgentShell
from agent_shell.models.agent import AgentType

shell = AgentShell(agent_type=AgentType.CLAUDE_CODE)

response = await shell.execute(
    cwd="/path/to/project",
    prompt="Analyse the authentication module and list all public functions",
    allowed_tools=["Read", "Glob", "Grep"],
    model="sonnet",
)

print(response.response)                       # Full text output
print(f"Cost: ${response.cost:.4f}")           # 0.0 if the agent doesn't report cost
print(f"Output tokens: {response.output_tokens}")
print(f"Session: {response.session_id}")
```

### Stream: Real-Time Events

Use when you need progress feedback, want to display output incrementally, or need to react
to specific event types (tool use, thinking, errors).

```python
async for event in shell.stream(
    cwd="/path/to/project",
    prompt="Refactor the auth module to use dependency injection",
    allowed_tools=["Read", "Edit", "Bash"],
    model="sonnet",
    effort="high",
    include_thinking=True,
):
    if event.type == "system":
        print(f"Session: {event.session_id}")
    elif event.type == "thinking":
        print(f"[thinking] {event.content}")
    elif event.type == "tool_use":
        print(f"[tool] {event.content}")
    elif event.type == "text":
        print(event.content)
    elif event.type == "error":
        print(f"[error] {event.content}")
        print(event.returncode, event.signal)  # populated for process-level failures
    elif event.type == "result":
        print(f"Done ({event.content}). Cost: ${event.cost:.4f}, {event.output_tokens} tok")
```

### Session Resumption

Pass `session_id` from a previous response to continue the conversation. This enables
multi-turn workflows where each step builds on the last.

```python
analysis = await shell.execute(
    cwd="/path/to/project",
    prompt="Analyse this codebase and identify areas that need refactoring",
    allowed_tools=["Read", "Glob", "Grep"],
    model="sonnet",
)

refactor = await shell.execute(
    cwd="/path/to/project",
    prompt="Now refactor the top priority item you identified",
    allowed_tools=["Read", "Edit", "Bash"],
    model="sonnet",
    session_id=analysis.session_id,   # same conversation
)
```

## Parameters

Both `execute()` and `stream()` take the same parameters.

| Parameter | Type | Default | Purpose |
|-----------|------|---------|---------|
| `cwd` | `str` | required | Working directory (must exist, else `ValueError`) |
| `prompt` | `str` | required | Task or question for the agent |
| `allowed_tools` | `list[str] \| None` | `None` | Whitelist of tools (agent-native names). `None` = all tools. Honoured by Claude Code, Copilot CLI, Pi, Grok; Antigravity takes agy rules such as `command(git status)` and pre-approves rather than restricts; ignored by OpenCode, Codex and Cursor. **Only actually enforced when `auto_approve=False`** on some agents (see Tool Restriction). |
| `disallowed_tools` | `list[str] \| None` | `None` | Denylist using a canonical vocabulary (see Tool Restriction). Deny takes precedence over allow **and** over `auto_approve`, but covers only built-in tools. Enforcement varies per agent; unenforceable denies emit a `UserWarning`. |
| `model` | `str \| None` | `None` | Model alias or name, passed to the CLI verbatim (e.g. `"sonnet"`, `"opencode/big-pickle"`) |
| `effort` | `str \| None` | `None` | Reasoning effort: `"low"`, `"medium"`, `"high"`, etc. Claude Code, Copilot, Codex, Pi, Grok, Antigravity (dropped with a warning when agy's catalog shows the model has no levels). **Ignored by OpenCode** (silently) **and Cursor** (warns). |
| `include_thinking` | `bool` | `False` | Yield `thinking` events in `stream()`. Claude Code, Copilot, Pi, Cursor, Grok; Antigravity warns. **Dropped by `execute()`** (which keeps only text). |
| `auto_approve` | `bool` | `True` | Skip tool permission prompts. Mapped on every adapter (Pi *requires* a trust decision — the default avoids a hang). **On Claude Code the default `True` sends `--dangerously-skip-permissions`, which bypasses `allowed_tools`.** |
| `session_id` | `str \| None` | `None` | Resume a previous session |

> **`allowed_tools=[]` is a footgun.** An empty list is falsy in Python, so it is treated
> like `None` and the agent gets **full tool access**. To restrict tools, pass a non-empty
> `allowed_tools` *or* use `disallowed_tools`. There is no way to disable all tools via
> `allowed_tools`.

## Supported Agents

```python
from agent_shell.models.agent import AgentType

AgentType.CLAUDE_CODE   # Claude Code CLI
AgentType.OPENCODE      # OpenCode CLI
AgentType.COPILOT_CLI   # GitHub Copilot CLI
AgentType.CODEX         # OpenAI Codex CLI
AgentType.PI            # Pi coding agent
AgentType.CURSOR        # Cursor CLI (cursor-agent)
AgentType.GROK          # xAI Grok Build CLI (grok)
AgentType.ANTIGRAVITY   # Google Antigravity CLI (agy)
```

Capabilities differ by agent. `output_tokens` is populated on all of them; the rest varies:

| Agent | `allowed_tools` | `disallowed_tools` | `effort` | `cost` | `duration` | MCP mgmt |
|-------|:---:|---|:---:|---|:---:|:---:|
| Claude Code | ✅ | ✅ all canonical | ✅ | ✅ real | ✅ | ✅ |
| OpenCode | ❌ | ✅ all canonical | ❌ | ⚠️ often `0.0` | ❌ `0.0` | ✅ |
| Copilot CLI | ✅ | ⚠️ `bash`, `edit` only | ✅ | ❌ `0.0` | ✅ real | ✅ |
| Codex | ❌ | ⚠️ `web_search` only | ✅ | ❌ `0.0` | ❌ `0.0` | ✅ |
| Pi | ✅ | ⚠️ `bash`, `edit`, `read` | ✅ | ⚠️ paid providers only | ❌ `0.0` | ❌ raises |
| Cursor | ❌ warns | ❌ none — warns | ❌ warns | ❌ `0.0` | ✅ real | ✅ user-scope |
| Grok | ✅ | ✅ all canonical | ✅ | ⚠️ may be `0.0` | ✅ real | ✅ user-scope |
| Antigravity | ✅ agy rules, pre-approve | ⚠️ all but `web_search` | ✅ | ❌ `0.0` | ✅ real | ✅ |

A `✅` for `allowed_tools` means the flag is passed — but it only *enforces* with
`auto_approve=False`; `disallowed_tools` covers only built-in tools. See Tool Restriction.
Antigravity is different again: its `allowed_tools` never restricts (see below).

## Tool Restriction (Safety)

Two independent controls with **different enforcement** — this trips people up, so read carefully.

- **`allowed_tools`** — a whitelist of the agent's *native* tool names (Claude Code's `"Read"`,
  `"Edit"`, `"Bash"`, …). Honoured only by Claude Code, Copilot CLI, and Pi. **It is only
  actually enforced when `auto_approve=False`.** With the default `auto_approve=True`, Claude
  Code runs under `--dangerously-skip-permissions`, which auto-approves *every* tool and
  silently defeats the whitelist (verified: an "allow Read/Glob/Grep" agent still wrote a file).
- **`disallowed_tools`** — a denylist in a small **canonical, cross-agent vocabulary**:
  `"bash"`, `"edit"`, `"read"`, `"web_search"`, `"web_fetch"`. Each adapter maps these to its
  native deny mechanism; **deny beats allow and beats `auto_approve`**, so it works under the
  default. `"edit"` covers the whole file-write family. Names outside the set pass through
  verbatim. But it **only covers the agent's built-in tools** — an MCP-provided or
  differently-named write/exec tool bypasses it (verified: with `["edit","bash"]` denied,
  Claude Code still wrote a file via an inherited MCP `create_text_file` tool).

- **Antigravity** — `allowed_tools` takes agy permission rules (`"command(git status)"`,
  `"read_file(src/)"`) and only **pre-approves** them; it is not a whitelist. Tools that need no
  approval (workspace reads and writes) stay available. With `auto_approve=False` the adapter
  pins agy's review mode (overriding a permissive user setting), so an unlisted tool that needs
  approval is auto-denied, which can end the turn with no answer
  (`AgentExecutionError`). Verbatim `disallowed_tools` names must also be agy rules, such as
  `"mcp(server/*)"`; other names warn and are ignored. Canonical `web_search` cannot be denied.

**To actually restrict an agent:**

```python
# Enforced restriction on Claude Code / Copilot / Pi — whitelist + NO auto-approve.
# Everything not listed (Write, Edit, Bash, MCP tools) is denied.
response = await shell.execute(
    cwd=project_path,
    prompt="Review this code for security issues (the diff is below):\n" + diff_text,
    allowed_tools=["Read", "Glob", "Grep"],
    auto_approve=False,
)

# OpenCode ignores allowed_tools, but its denylist IS enforced — use that instead. (Codex and
# Cursor ignore BOTH controls: Codex can deny only web_search, Cursor nothing at all, so for
# those two in-library scoping buys you nothing — restrict them outside the library.)
# Keep auto_approve at its default True: on OpenCode, auto_approve=False makes `opencode run`
# auto-reject prompts and can silently abort the turn. (auto_approve=False is only for the
# whitelist path above, on Claude Code / Copilot / Pi.)
response = await shell.execute(
    cwd=project_path,
    prompt="Review this code for security issues",
    disallowed_tools=["edit", "bash"],   # enforced even under auto_approve
)
```

> **What is and isn't a guarantee.** `disallowed_tools=["edit"]` alone is *not* read-only — the
> model just writes via `bash` (`echo ... > file`). Denying both `edit` and `bash` removes the
> built-in write paths, but MCP-provided tools can still bypass it, and `allowed_tools` is inert
> under the default `auto_approve=True`. In-library tool scoping is defence-in-depth, not a
> sandbox. If a delegated agent must be *incapable* of writing (untrusted model, or reviewing
> hostile input that could prompt-inject it), enforce it **outside** the library: a read-only
> bind mount, a container, or a throwaway user. Always check for a `UserWarning` — an
> unenforceable deny (e.g. `["read"]` on Codex) is warned, not applied. To see the MCP bypass
> surface an agent would inherit, call `await shell.list_mcp_servers()` first.

## Error Handling

AgentShell raises exceptions for its own preconditions **and** for a failed agent run:

```python
# cwd validation - raises ValueError if directory doesn't exist
# Unsupported agent - an AgentType with no registered adapter raises ValueError
# KeyboardInterrupt - AgentShell cancels the subprocess cleanly, then re-raises
```

A run counts as failed when any of: an `error` event was emitted; the terminal `result` event
has `content == "error"`; or no terminal `result` event arrived at all (a killed, truncated, or
aborted run — OpenCode in particular can drop the tail and still exit 0). `execute()` raises
`AgentExecutionError` for all three; `str(e)` is the bare reason (e.g. `"500 model
name=qwen3.6-27b-8Q failed to load"`), and the exception also carries whatever partial data the
run produced before failing:

```python
from agent_shell.models.agent import AgentExecutionError

try:
    response = await shell.execute(cwd=project_path, prompt="do something")
except AgentExecutionError as e:
    print(f"failed: {e}")               # str(e) == e.reason, the bare cause
    print(e.response)                   # text produced before the failure, if any
    print(e.cost, e.session_id, e.duration, e.output_tokens)
    print(e.returncode, e.signal)       # -15 and 15 for SIGTERM; None if not process-derived
else:
    print(response.response)
```

`stream()` has no exception equivalent — it yields the raw events and leaves the verdict to the
caller. Apply the same rule as a **positive** signal, the way the library's own `health_check`
does: success is the LAST `result` event carrying `content == "ok"` **and** no `error` event —
the loop below already does this, since each `result` overwrites the verdict. (An agent that
retries a transient fault emits a failing `result` and then a good one.) Never infer
success from "got some text and no error event." Neither `execute()` nor `stream()` has a
timeout, so wrap the call in `asyncio.wait_for` to guard against a hang.

```python
saw_ok = False
error = None
async for event in shell.stream(cwd=project_path, prompt="do something"):
    if event.type == "error":
        error = event.content
    elif event.type == "result":
        saw_ok = event.content == "ok"       # content=="error" (or never arriving) => failure
    elif event.type == "text":
        print(event.content)

succeeded = saw_ok and error is None         # absent result => succeeded stays False
```

## Cost & Usage

- `output_tokens` — the portable "how much did it generate" signal; populated on the `result`
  event of every adapter. It reads `0` when the `result` event never arrives (a truncated turn),
  so it is not a standalone liveness check — pair it with the success check above.
- `cost` — real for Claude Code, Grok (usually), and paid Pi providers; frequently `0.0` for
  OpenCode, Copilot, Codex, and always `0.0` for Cursor and Antigravity (they don't report it). Grok may also
  report `0.0` on some OAuth/pool paths. Don't treat `cost == 0` as "the call failed".
- `duration` — real for Claude Code, Copilot CLI, Cursor, Grok, and Antigravity; `0.0` elsewhere.

## Other Capabilities

- **Model discovery** — `await shell.list_models(cwd)` returns exact selectable strings.
  A genuine empty catalog returns `[]`; discovery failures are raised.
- **Health check** — `await shell.health_check(cwd, model=...)` returns a `HealthCheckResult`.
  It sends its *own* trivial no-tool prompt to confirm the agent/model completes a turn — it does
  **not** run your prompt, so use the stream-based check above when you care about a specific
  call's outcome.
- **MCP server management** — `add_mcp_server`, `remove_mcp_server`, `list_mcp_servers` manage
  user-scope MCP configuration. Pi raises `NotImplementedError`; Cursor is managed directly
  through `~/.cursor/mcp.json` because `cursor-agent mcp` has no add/remove subcommands.

See [api-reference.md](api-reference.md) for their full signatures and the `MCPServerSpec` model.

## Logging

```python
import logging
logging.getLogger("agent_shell").setLevel(logging.DEBUG)
logging.getLogger("agent_shell").addHandler(logging.StreamHandler())
```

`INFO` captures tool calls, session IDs, costs, errors. `DEBUG` adds raw JSON events.

## Quick Reference

| Want to... | Do this |
|------------|---------|
| Get a complete answer | `await shell.execute(cwd, prompt)` |
| Stream events live | `async for event in shell.stream(cwd, prompt)` |
| Continue a conversation | Pass `session_id=response.session_id` |
| Whitelist tools (Claude/Copilot/Pi/Grok) | `allowed_tools=["Read", "Glob"]` |
| Deny tools (Claude/OpenCode/Copilot/Pi/Grok/Antigravity) | `disallowed_tools=["edit", "bash"]` |
| Track usage | Read `response.output_tokens` (portable) or `response.cost` |
| Discover selectable models | `await shell.list_models(cwd)` |
| Use a specific model | Pass one returned string as `model=...` |
| Increase reasoning depth | `effort="high"` (not OpenCode or Cursor) |
| See agent thinking | `include_thinking=True` in `stream()` |
| Check an agent/model works | `await shell.health_check(cwd, model=...)` |
| Cancel a running agent | `KeyboardInterrupt` (handled automatically) |
| Protect the owner from broad process kills | `isolation_policy=LinuxPidNamespaceIsolation()` |

## Common Mistakes

| Mistake | Fix |
|---------|-----|
| Passing a non-existent `cwd` | Validate the path exists first (else `ValueError`) |
| Hard-coding a public model catalog | Use `await shell.list_models(cwd)` |
| Altering a discovered model string | Pass it back unchanged as `model=...` |
| Forgetting `await` | Both `execute()` and the `stream()` iterator are async |
| `allowed_tools=[]` to disable tools | Empty list is falsy → full access. Use a non-empty list or `disallowed_tools` |
| `allowed_tools` with the default `auto_approve=True` as a safety boundary | `--dangerously-skip-permissions` bypasses it. Set `auto_approve=False`, or use `disallowed_tools` |
| Relying on `allowed_tools` with OpenCode/Codex/Cursor | Ignored; only OpenCode's deny works |
| Trusting a `prompt` instruction ("don't edit files") as a guarantee | Enforce it (`disallowed_tools`, or whitelist + `auto_approve=False`) |
| Assuming `disallowed_tools` sandboxes the agent | It covers only built-in tools; MCP/other-named tools bypass it. OS-sandbox for a hard guarantee |
| Treating `cost == 0` as failure | Many agents don't report cost; use `output_tokens` |
| Expecting `execute()` to expose thinking | Use `stream()` with `include_thinking=True` |
| Not catching `AgentExecutionError` | `execute()` raises on a failed run — catch it |
| Ignoring `UserWarning` on a deny | An unenforceable deny is warned, not applied — the tool is NOT blocked |
| Ignoring `session_id` for multi-step work | Without it, each call starts fresh |
| Treating PID isolation as a sandbox | It only blocks direct signalling of ancestors; separately restrict files, network, credentials, tools, and resources |
| Assuming isolation silently degrades | Requested isolation raises `IsolationUnavailableError` when unavailable; catch it or fail the operation |

## API Reference

For model definitions, event types, per-agent behaviour, and the adapter protocol: see
[api-reference.md](api-reference.md).
