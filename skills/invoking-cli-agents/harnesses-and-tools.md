# Harness Capabilities and Tool-Control Reference

Authoritative reference for what AgentShell can and cannot control on each CLI harness.

## Enforcement Modes

AgentShell's controls behave in one of three ways when a harness cannot honour an option:

- **Fail-closed** — raises before launch (`ValueError`, `NotImplementedError`, `IsolationUnavailableError`): unsupported `SessionResources`, invalid Copilot `effort`, unsupported interactive options (`allowed_tools`/`effort`), missing `cwd`, unavailable isolation/host, Antigravity MCP name/URL starting with `-`.
- **Fail-loud** — emits `UserWarning` and runs **unenforced**: unsupported `disallowed_tools` (warns **every call**), Codex `web_search` deny at `effort="minimal"` (warns **every call**), Codex/Cursor `allowed_tools` (warn-once), Cursor `effort` (warn-once), Codex/Antigravity `include_thinking` (warn-once), Antigravity unparseable permission rules or no-level model effort, Codex MCP HTTP headers. Treat any dropped-deny warning as unenforced.
- **Silent no-op** — neither raises nor warns; the control does nothing: OpenCode `allowed_tools` / `effort` / `include_thinking`, `allowed_tools=[]` on all harnesses, `allowed_tools` under `auto_approve=True` on Claude Code and Copilot CLI, unrecognized verbatim `--deny-tool` names on Copilot CLI, unknown `session_id` on Pi and Cursor (creates a new session), and `auto_approve` on Codex `resume`.

## Cross-Harness Control Matrix

`output_tokens` is billed output (reasoning-inclusive) on all eight harnesses.

| Harness | `allowed_tools` | `disallowed_tools` (canonical) | `auto_approve=False` effect | `effort` | `include_thinking` (`stream`) | Unknown `session_id` | `cost` / `duration` | MCP / Pkgs |
|---|---|---|---|---|---|---|---|---|
| **Claude Code** | `--allowed-tools` (needs `auto_approve=False`) | All 5 | Enforces `allowed_tools`; denies unlisted tools | `--effort` | Filtered from stream | Rejects | Real / Real | MCP ✓ / Pkgs ✗ |
| **OpenCode** | **Silent no-op** | All 5 (`OPENCODE_PERMISSION`) | Auto-rejects prompts; may silently abort | **Silent no-op** | **Silent no-op** | Rejects | Often `0.0` / `0.0` | MCP ✓ / Pkgs ✗ |
| **Copilot CLI** | `--allow-tool` (needs `auto_approve=False`) | `bash`, `edit` only (`read`/`web_*` warn) | Enforces `allowed_tools` | `--effort` (validated, `ValueError`) | `--enable-reasoning-summaries` | Rejects | `0.0` / Real | MCP ✓ / Pkgs ✗ |
| **Codex** | Warns (once) | `web_search` only (broken at `effort="minimal"`) | Keeps `--sandbox workspace-write` (omitted on `resume`) | `-c model_reasoning_effort` | Warns (once) | Rejects | `0.0` / `0.0` | MCP ✓ (no HTTP headers) / Pkgs ✗ |
| **Pi** | `--tools` (restricts directly) | `bash`, `edit`, `read` (`web_*` warn) | `--no-approve` (project trust, not tool approval) | `--thinking` | Full `thinking_end` blocks | Upserts new session | Paid providers / `0.0` | MCP ✗ / Pkgs ✓ |
| **Cursor** | Warns (once) | **None** — all warn | Omits `--force` (tools auto-reject, exits 0; `--trust` stays on) | Warns (once; use model bracket syntax) | `thinking` deltas | Upserts new session | `0.0` / Real | MCP ✓ / Pkgs ✗ |
| **Grok** | `--tools` (restricts directly) | All 5 (`bash`→`run_terminal_cmd`) | Omits `--always-approve` | `--reasoning-effort` | Thinking blocks | Rejects | Usually real / Real | MCP ✓ / Pkgs ✗ |
| **Antigravity** | `--settings` pre-approve only (never restricts; agy rules only) | `bash`, `edit`, `read`, `web_fetch` (`web_search` warns) | Pins review mode; workspace r/w stays on; approval-needing tools auto-deny and can raise `AgentExecutionError` | `--effort` (drops w/ warning if model has no levels) | Warns (once) | Rejects | `0.0` / Real | MCP ✓ / Pkgs ✗ |

## Tool-Control Rules and Boundaries

### `disallowed_tools` (Portable Canonical Denylist)
Canonical vocabulary: `{"bash", "edit", "read", "web_search", "web_fetch"}`.

- `edit` fans out to each harness's full file-modification family.
- Deny beats `allowed_tools` and beats `auto_approve` on every harness that supports it.
- Names outside the canonical set pass through verbatim (for MCP or harness-native tool names) on Claude Code, OpenCode, Copilot CLI, Pi, Grok, and Antigravity (where verbatim entries must be valid `action(target)` rules). Codex has no verbatim passthrough; Cursor ignores all denies.

### `allowed_tools` (Harness-Native Vocabulary)
- Tool names are harness-specific and non-portable (see per-harness notes below).
- Passing `allowed_tools=[]` is falsy and grants **default/full** tool access; supply a non-empty list or use `disallowed_tools`.
- On **Claude Code** and **Copilot CLI**, set `auto_approve=False` when whitelisting; default `auto_approve=True` passes `--dangerously-skip-permissions` / `--allow-all-tools` and silently defeats `allowed_tools`.
- On **Antigravity**, `allowed_tools` only pre-approves matching `action(target)` rules; it never restricts available tools.

### Defence-in-Depth vs. Sandbox
- Built-in tool controls are **defence-in-depth**, not a **sandbox**:
  - Denying `edit` alone allows writes via shell; deny both `["edit", "bash"]` to remove built-in write paths.
  - Denying `read` alone allows reads via search tools (`grep`/`glob`) or `bash`.
  - Built-in denies leave inherited MCP tools callable. Inspect them with `await shell.list_mcp_servers()`, deny specific MCP tools verbatim, or exclude MCP per session via `SessionResources(mcp_servers=[])` on Claude Code or Pi.
- When the delegated agent must be **incapable** of writing (untrusted model, hostile/prompt-injection input, or Codex/Cursor), enforce the boundary outside AgentShell with a read-only bind mount, container, or restricted OS user.

## Per-Harness Notes

### Claude Code (`AgentType.CLAUDE_CODE`, `claude`)
- **Model / effort**: accepts aliases (`"sonnet"`, `"opus"`, `"haiku"`) or full IDs; `effort` → `--effort` (`low|medium|high|max`).
- **Tools**: `allowed_tools` → `--allowed-tools` with native names (`"Read"`, `"Edit"`, `"Write"`, `"Bash"`, `"Glob"`, `"Grep"`, prefix syntax `"Bash(git:*)"`); requires `auto_approve=False` to enforce. `disallowed_tools` → `--disallowed-tools` (`bash`→`Bash`, `edit`→`Edit,Write,NotebookEdit`, `read`→`Read`, `web_search`→`WebSearch`, `web_fetch`→`WebFetch`, plus verbatim e.g. `mcp__server__tool`).
- **Thinking**: `include_thinking` filters thinking blocks already present in the stream (no extra CLI flag).
- **Session / usage / MCP**: `--resume <id>` (rejects unknown IDs); real `cost` and `duration`; MCP via `claude mcp` (`--scope user`), listing reads `~/.claude.json`.

### OpenCode (`AgentType.OPENCODE`, `opencode`)
- **Model**: provider-prefixed (`"anthropic/claude-sonnet-4-5"`, `"github-copilot/gpt-5.4"`, `"opencode/big-pickle"`).
- **Silent no-ops**: `allowed_tools`, `effort`, and `include_thinking` are ignored without warning.
- **Tools & `auto_approve`**: keep `auto_approve=True` (`--dangerously-skip-permissions`) — with `auto_approve=False`, `opencode run` auto-rejects prompts and can silently abort. Restrict tools with `disallowed_tools`, enforced via per-subprocess `OPENCODE_PERMISSION` (`bash`, `edit`, `read`, `websearch`, `webfetch`, plus verbatim). Inherited rules are merged (deny wins; bare `"deny"` is promoted to `{"*": "deny"}`; invalid inherited JSON warns and fails closed to caller denies). `$PWD` is pinned to `cwd`.
- **Session / usage / MCP**: `-s <id>` (rejects unknown IDs); can truncate without a terminal event while exiting 0 (caught by `AgentExecutionError`); `cost` is often `0.0`, `duration` is `0.0`; MCP writes `~/.config/opencode/opencode.json`.

### Copilot CLI (`AgentType.COPILOT_CLI`, `copilot`)
- **Model / effort**: `--model` (supports `"auto"`); `effort` is validated case-insensitively against `none|minimal|low|medium|high|xhigh|max` (other values raise `ValueError`; `None`/`""` omitted).
- **Tools**: `allowed_tools` → repeated `--allow-tool` (native names such as `"shell"`, `"write"`, `"shell(git:*)"`; requires `auto_approve=False`). `disallowed_tools` → repeated `--deny-tool` (`bash`→`shell`, `edit`→`write`; `read`/`web_search`/`web_fetch` warn and are ignored). Verbatim names (e.g. `"view"`, `"fetch"`, MCP `"Server(tool)"`) pass through, but Copilot CLI silently ignores unrecognized deny names.
- **Thinking / session / usage / MCP**: `include_thinking` → `--enable-reasoning-summaries`; `--resume <id>` (rejects unknown IDs); `duration` is real, `cost` is `0.0`; MCP writes `~/.copilot/mcp-config.json`.

### Codex (`AgentType.CODEX`, `codex`)
- **Tools (major limit)**: `allowed_tools` warns once and is ignored. `disallowed_tools` enforces **only** `web_search` via `-c web_search="disabled"` (version-fragile upstream); all other canonical or verbatim names warn every call and are ignored. Under `effort="minimal"`, Codex ignores `web_search="disabled"` (`openai/codex#5002`) — the adapter warns every call that the deny is unenforced.
- **`auto_approve` & resume**: fresh `codex exec` sets `--sandbox workspace-write` and adds `--dangerously-bypass-approvals-and-sandbox` when `auto_approve=True`. Resumed `codex exec resume <id>` omits both flags; `auto_approve` is not forwarded on resume.
- **Events / effort / usage / MCP**: session-start stream event uses `type="session"` (match both `"system"` and `"session"` across agents); `effort` → `-c model_reasoning_effort=...`; `include_thinking` warns once; `cost` and `duration` are `0.0`; `add_mcp_server` warns and ignores HTTP `headers`, and `list_mcp_servers()` omits HTTP headers.

### Pi (`AgentType.PI`, `pi`)
- **Model / effort**: provider-qualified `provider/model`; `effort` → `--thinking` (`off|minimal|low|medium|high|xhigh`).
- **Tools & `auto_approve`**: `allowed_tools` → `--tools` (lowercase native names: `"read"`, `"bash"`, `"edit"`, `"write"`, `"grep"`, `"find"`, `"ls"`) restricts available built-in tools directly. `disallowed_tools` → `--exclude-tools` (`bash`, `edit`→`edit,write`, `read`, plus verbatim extension tools; `web_search`/`web_fetch` warn because Pi ships no web tool). `auto_approve` maps to `--approve` / `--no-approve` — this controls **project trust** (loading `.pi/` files), not tool-permission prompts; one flag is always passed to prevent an interactive hang.
- **Session / failure / usage / MCP / packages**: `--session-id <id>` **upserts** unknown IDs rather than failing; Pi can exit 0 on model errors and emit multiple `agent_end` loops (retries/compaction — last `result` determines outcome); `cost` is real for paid providers (`0.0` local), `duration` is `0.0`; MCP methods raise `NotImplementedError`; only harness implementing `add_package` / `list_packages` / `remove_package`.

### Cursor (`AgentType.CURSOR`, `cursor-agent`)
- **Model / effort**: `--model` (Free plan exposes only `"auto"`); `effort` warns once and is ignored — supply effort via model bracket syntax instead (e.g. `"claude-opus-4-8[context=1m,effort=high]"`).
- **Tools (major limit)**: both `allowed_tools` (warn-once) and `disallowed_tools` (warns every call) are ignored — tool policy lives only in `.cursor/cli.json`. Restrict Cursor outside AgentShell.
- **`auto_approve` / trust**: `--trust` is always passed (untrusted workspace exits 1 with empty stdout); `auto_approve=True` adds `--force`. With `auto_approve=False`, tools auto-reject while the run still exits 0.
- **Thinking / session / usage / MCP**: `include_thinking` streams `thinking` deltas; `--resume=<id>` **upserts** unknown IDs; `duration` is real, `cost` is `0.0`; MCP directly manages `~/.cursor/mcp.json` atomically (`0600`), preserving Cursor-native fields on same-transport updates.

### Grok (`AgentType.GROK`, `grok`)
- **Model / effort**: `-m` / `--model` (e.g. `"grok-4.5"`); `effort` → `--reasoning-effort` (`none|minimal|low|medium|high|xhigh|max`).
- **Tools**: `allowed_tools` → `--tools` (native snake_case names e.g. `"read_file"`, `"list_dir"`, `"search_replace"`, `"write"`, `"run_terminal_cmd"`). `disallowed_tools` → `--disallowed-tools` with all 5 canonical names (`bash`→`run_terminal_cmd`, `edit`→`search_replace,write`, `read`→`read_file`, `web_search`, `web_fetch`, plus verbatim). Pass canonical `"bash"` rather than init's `run_terminal_command` (which is a no-op as a deny on grok 1.0.0).
- **`auto_approve` / thinking / session / usage / MCP**: `auto_approve` → `--always-approve`; `include_thinking` emits thinking blocks; `--resume <id>`; `cost` is usually real (may be `0.0` on some OAuth/pool paths), `duration` is real; MCP uses `grok mcp --scope user` and reads `~/.grok/config.toml`.

### Antigravity (`AgentType.ANTIGRAVITY`, `agy`)
- **Model / effort**: `list_models()` returns base names (`"gemini-4-neon"`); pass `effort` separately (`low|medium|high|xhigh|max`). Suffixed slugs plus `effort` reconcile to base name + `--effort` (warns if they disagree). For an unsuffixed model + `effort`, the adapter runs `agy models` (~1.5 s) and drops `effort` with a warning when the model has no levels (e.g. Orchestrator).
- **Tools & `auto_approve`**: passed as one-run JSON via `--settings` (never saved; merges with user `settings.json`).
  - `allowed_tools` **pre-approves only** — it never restricts workspace reads/writes. Rules must match `(read_file|write_file|read_url|execute_url|command|mcp|unsandboxed)(.+)`, e.g. `"command(git status)"`; invalid strings warn and drop.
  - `disallowed_tools` maps `bash`→`command(*)`, `edit`→`write_file(*)`, `read`→`read_file(*)`, `web_fetch`→`read_url(*),execute_url(*)`; `web_search` warns and is ignored. Verbatim denies must also be valid agy rules (e.g. `"mcp(server/*)"`) or they warn and drop. Deny holds under `--dangerously-skip-permissions`.
  - With `auto_approve=False`, the adapter pins `toolPermission="request-review"` and `agentMode=""`; workspace reads/writes remain allowed while approval-needing tools auto-deny and can terminate the turn with an empty response (`AgentExecutionError`).
- **Thinking / session / usage / MCP / interactive**: `include_thinking` warns once (no thinking text in stream-json); `--conversation <id>` (rejects unknown IDs, scoped to `cwd`); `duration` is real, `cost` is `0.0`; MCP via `agy mcp` (`~/.gemini/config/mcp_config.json`, no scopes; rejects `name`/`url` starting with `-`); `open_interactive()` raises `NotImplementedError`.

## Per-Session Resources (`SessionResources`)

Pass `resources=SessionResources(...)` to `execute()`, `stream()`, or `open_interactive()`. Unsupported options are **fail-closed** (`NotImplementedError` before launch or package installation); missing/malformed paths raise `ValueError`. Local paths resolve against `cwd`. Native bundle formats stay harness-specific.

| Harness | `skills` | `plugins` | `extensions` / `packages` | `mcp_servers` | Exclude personal & project (`inherit_*=False`) | `include_instruction_files=False` | `include_home_system_prompt=False` |
|---|---|---|---|---|---|---|---|
| **Claude Code** | ✗ (bundle in plugin) | Native plugin dirs | ✗ | Exact list or `[]` (`--strict-mcp-config`, keeps login) | ✗ | ✗ | ✗ |
| **OpenCode** | Paths (`OPENCODE_CONFIG_CONTENT`) | JS/TS files | ✗ | ✗ | ✗ | ✗ | ✗ |
| **Copilot CLI** | ✗ (bundle in plugin) | Native plugin dirs | ✗ | ✗ | ✗ | `--no-custom-instructions` | ✗ |
| **Pi** | Paths | ✗ (use extensions/packages) | Local paths + pinned `npm:` / `@ref` Git | `[]` only (`--no-mcp`) | Both flags must match + requires `mcp_servers=[]` (adds `--offline`) | `--no-context-files` | Supported (raises interactively if `.pi/SYSTEM.md` exists) |
| **Cursor** | ✗ (bundle in plugin) | Native plugin dirs | ✗ | ✗ | ✗ | ✗ | ✗ |
| **Codex / Grok / Antigravity** | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |

Key `SessionResources` rules:
- `mcp_servers=None` preserves native discovery; `mcp_servers=[]` explicitly disables native MCP (where supported).
- Remote Pi packages auto-install into `$XDG_CACHE_HOME/agent-shell/pi-packages` (POSIX locks required; personal settings untouched).
- **Resume binding**: AgentShell records a SHA-256 selection digest under `$XDG_STATE_HOME/agent-shell/resources` (default `~/.local/state/agent-shell/resources`) as soon as `session_id` arrives. Resuming requires the same `cwd` and selection; MCP servers match by sorted server names (transport/URL/command/env/headers may change). Unknown sessions cannot attach a new `resources` selection on resume. Set `XDG_STATE_HOME` (and `XDG_CACHE_HOME` for remote Pi packages) when no home directory exists.
- Close abandoned streams explicitly (`contextlib.aclosing`) so temporary resource files clean up promptly.
