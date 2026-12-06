---
name: delegating-code-review
description: >-
  Delegate an independent, read-only code review of uncommitted changes, a commit, or a
  diff range to another CLI agent via AgentShell before committing or finishing work.
---

# Delegating Code Review via AgentShell

Use AgentShell to run an **independent** CLI agent as a **read-only** reviewer.
Read [invoking-cli-agents](../invoking-cli-agents/SKILL.md) for setup and [harnesses-and-tools.md](../invoking-cli-agents/harnesses-and-tools.md) before changing harness-specific tool controls or `auto_approve`.

## Step 1: Pick an Independent Harness and Read-Only Tier

Choose a different agent or model from the one that wrote the code, then enforce read-only access at the tier matching your risk level and harness (prompt instructions alone are advisory):

| Tier | When to use | Harness configuration |
|---|---|---|
| **1 — Read + `git diff` (defence-in-depth)** | Trusted repo; reviewer runs `git diff` itself (shell can still write) | **Claude Code**: `allowed_tools=["Read", "Glob", "Grep", "Bash"], auto_approve=False, resources=SessionResources(mcp_servers=[])`<br>**OpenCode / Copilot CLI / Grok / Antigravity**: `disallowed_tools=["edit"]` (keep `auto_approve=True`)<br>**Pi**: `allowed_tools=["read", "bash", "grep", "find", "ls"], auto_approve=False, resources=SessionResources(mcp_servers=[], inherit_personal_resources=False, inherit_project_resources=False)` (or `disallowed_tools=["edit"]`) |
| **2 — No-shell built-in read-only** | Trusted repo; you capture `git diff` and inline it in the prompt | **Claude Code**: `disallowed_tools=["edit", "bash"]` (or `allowed_tools=["Read", "Glob", "Grep"], auto_approve=False`), plus `resources=SessionResources(mcp_servers=[])`<br>**OpenCode / Copilot CLI / Grok / Antigravity**: `disallowed_tools=["edit", "bash"]`<br>**Pi**: `disallowed_tools=["edit", "bash"], resources=SessionResources(mcp_servers=[])` |
| **3 — External OS sandbox** | **Required for Codex and Cursor** (neither can deny `edit`/`bash` via AgentShell — both warn and keep write access), or **any** harness reviewing untrusted/prompt-injection-prone input | Inline `git diff` in the prompt and run under a read-only mount, container, or restricted OS user (or choose a Tier 1/2 harness above) |

> On harnesses without `SessionResources(mcp_servers=[])`, call `await reviewer.list_mcp_servers()` if inherited MCP write tools are a concern and deny them verbatim or use Tier 3.

*Step check*: reviewer harness/model is independent of the author, and the chosen tier actually enforces read-only on that harness (no dropped-deny `UserWarning`).

## Step 2: Run the Review and Catch Failures Loudly

Point the reviewer at the target scope (uncommitted changes, a specific commit, or `main..HEAD`), ask for severity-tagged findings (`CRITICAL`, `WARNING`, `SUGGESTION`), and catch `AgentExecutionError` so a failed or truncated run never looks like "no issues found":

```python
import asyncio
from agent_shell.models.agent import AgentExecutionError, AgentType
from agent_shell.models.resources import SessionResources
from agent_shell.shell import AgentShell

reviewer = AgentShell(agent_type=AgentType.CLAUDE_CODE)
review_resources = SessionResources(mcp_servers=[])

try:
    review = await asyncio.wait_for(
        reviewer.execute(
            cwd="/path/to/project",
            prompt=(
                "Review the uncommitted changes in this repository (run git diff). "
                "Focus on correctness, security, and design. "
                "Classify findings as CRITICAL, WARNING, or SUGGESTION."
            ),
            allowed_tools=["Read", "Glob", "Grep", "Bash"],
            auto_approve=False,
            resources=review_resources,
            model="sonnet",
        ),
        timeout=300,
    )
except AgentExecutionError as e:
    print(f"Review failed: {e}")
    raise
```

Cross-agent variant (OpenCode, Grok, Antigravity, Copilot CLI, or Pi — using canonical `disallowed_tools` under default `auto_approve=True`):

```python
reviewer = AgentShell(agent_type=AgentType.OPENCODE)
review = await asyncio.wait_for(
    reviewer.execute(
        cwd="/path/to/project",
        prompt="Review changes in main..HEAD. Classify findings as CRITICAL, WARNING, or SUGGESTION.",
        disallowed_tools=["edit"],  # add "bash" + inline git diff for Tier 2
        model="github-copilot/gpt-5.4",
    ),
    timeout=300,
)
```

*Step check*: `execute()` returned a completed response with no `AgentExecutionError` and no unexpected dropped-deny `UserWarning`.

## Step 3: Triage Findings and Follow Up

1. Resume with `session_id=review.session_id` to clarify ambiguous findings or verify fixes — repeat the exact same `resources` (required by resume digest validation) and read-only controls:
   ```python
   clarification = await reviewer.execute(
       cwd="/path/to/project",
       prompt="Explain the CRITICAL finding and suggest a concrete fix.",
       allowed_tools=["Read", "Glob", "Grep", "Bash"],
       auto_approve=False,
       resources=review_resources,
       model="sonnet",
       session_id=review.session_id,
   )
   ```
2. Address every `CRITICAL` finding (fix the code or document why it is rejected), and review `WARNING`/`SUGGESTION` items before committing.

## Completion Criterion

The delegated review is done only when all of the following hold:
- An independent reviewer completed cleanly (no `AgentExecutionError`, no silent truncation, no unenforced-deny surprise).
- Every `CRITICAL` finding is resolved or explicitly rejected with rationale.
- Any substantive fix triggered by a `CRITICAL` finding has been re-checked (via resumed `session_id` or a fresh review run).
