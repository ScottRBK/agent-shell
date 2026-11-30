![AgentShell — run CLI coding agents from Python](docs/assets/agentshell-banner.png?v=rounded)

<h1 align="center">Agent Shell</h1>

Agent Shell is a lightweight abstraction for executing a CLI coding agent headlessly
and returning its output through a unified contract that you can use programmatically.

## Features

| Feature | What it does |
|---|---|
| **One API** | `execute`, `stream`, `health_check`, `list_models` work the same for every agent |
| **Execute or stream** | Get one `AgentResponse`, or iterate `StreamEvent`s (thinking optional) |
| **Session resume** | Pass back a `session_id` to continue a conversation |
| **Cost and tokens** | `cost` and `output_tokens` (reasoning included) reported the same way |
| **Model discovery** | List the model strings each CLI accepts for your account, no inference |
| **Health checks** | Check an agent and model work, judged from the event stream, not exit codes |
| **Tool control** | One deny list for all CLIs: `bash`, `edit`, `read`, `web_search`, `web_fetch` |
| **Isolation** | Native execution by default, or opt into Linux PID namespace isolation |
| **MCP servers** | Add, remove and list MCP servers through one API |
| **Packages** | Add, list and remove harness packages |
| **No dependencies** | Pure `asyncio`, zero runtime dependencies, Python 3.12+ |

## Supported agents

| Agent | `AgentType` | CLI | MCP servers | Packages |
|---|---|---|:-:|:-:|
| Claude Code | `CLAUDE_CODE` | `claude` | ✓ | — |
| OpenCode | `OPENCODE` | `opencode` | ✓ | — |
| Copilot CLI | `COPILOT_CLI` | `copilot` | ✓ | — |
| Codex | `CODEX` | `codex` | ✓ | — |
| Pi | `PI` | `pi` | — | ✓ |
| Cursor | `CURSOR` | `cursor-agent` | ✓ | — |
| Grok | `GROK` | `grok` | ✓ | — |
| Antigravity | `ANTIGRAVITY` | `agy` | ✓ | — |

Pick an agent with `AgentShell(agent_type=AgentType.CODEX)`. Install each CLI separately and put
it on your `PATH`. Tool control and other options differ per CLI; see the
[agent parameter comparison](docs/development/agent_parameter_comparison.md).

## Installation

```bash
uv add agent-shell-py
```

or with pip:

```bash
pip install agent-shell-py
```

## Agent skills

The repository includes reusable skills that teach coding agents how to use AgentShell:

- `invoking-cli-agents` — invoke, stream, resume, and restrict CLI agents.
- `delegating-code-review` — delegate an independent code review through AgentShell.

Install them interactively with the Vercel Skills CLI:

```bash
npx skills add ScottRBK/agent-shell
```

Or install both skills globally for every coding agent supported by AgentShell:

```bash
npx skills add ScottRBK/agent-shell --global \
  --skill '*' \
  --agent claude-code opencode github-copilot codex pi cursor grok \
  --yes
```

Install only the core AgentShell skill with:

```bash
npx skills add ScottRBK/agent-shell --skill invoking-cli-agents
```

The skills provide agent instructions. Install `agent-shell-py` and the chosen coding-agent CLIs
separately.

## Examples

### Execute

```python
from agent_shell.shell import AgentShell
from agent_shell.models.agent import AgentType

shell = AgentShell(agent_type=AgentType.CLAUDE_CODE)

response = await shell.execute(
    cwd="/path/to/project",
    prompt="Can you tell me about this project?",
    allowed_tools=["Read", "Glob", "Grep"],
    model="sonnet",
)

print(response.response)
print(f"Cost: ${response.cost:.4f}")
print(f"Output tokens: {response.output_tokens}")  # billed output, reasoning included
print(f"Session: {response.session_id}")

# Resume the conversation using the session_id
follow_up = await shell.execute(
    cwd="/path/to/project",
    prompt="Now refactor the auth module based on your findings",
    allowed_tools=["Read", "Edit", "Bash"],
    model="sonnet",
    session_id=response.session_id,
)
```

> `output_tokens` is a cost measure: the billed output-token count, which **includes reasoning
> tokens** (they are billed at the output rate). It is reported consistently across all adapters.

See [more examples](docs/examples.md) for isolation and execution hosts, failure handling,
streaming, model discovery, health checks, tool restrictions, MCP servers, packages, and logging.

## Guides

- [Nix](docs/nix.md) — reproducible dev shell, build and checks from `uv.lock`, plus
  `nix-build` / `nix-shell` entry points for Nix without flakes enabled.
