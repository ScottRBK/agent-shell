"""Antigravity CLI (`agy`) adapter.

Flags and wire format were measured against agy 1.5.20; see the Antigravity section of
docs/development/agent_parameter_comparison.md.
"""

import asyncio
import codecs
import json
import logging
import os
import re
import warnings
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

from agent_shell.adapters.health import run_health_probe
from agent_shell.adapters.model_discovery import decode_model_output, run_model_command
from agent_shell.adapters.process_failure import process_failure_event
from agent_shell.adapters.response import collect_response
from agent_shell.adapters.stderr_format import format_stderr
from agent_shell.adapters.tool_denial import resolve_disallowed_tools
from agent_shell.execution import (
    ExecutionHost,
    IsolationPolicy,
    NativeExecutionHost,
    NoIsolation,
)
from agent_shell.models.agent import (
    HealthCheckResult,
    MCPServerSpec,
    MCPServerType,
    PackageSpec,
    StreamEvent,
)
from agent_shell.models.resources import SessionResources
from agent_shell.ports.resources import ResourceLaunch
from agent_shell.process_cleanup import release_process
from agent_shell.resources import require_resource_support

logger = logging.getLogger("agent_shell.antigravity_adapter")

# Bounds the in-run `agy models` lookup (about 1.5 s when healthy) from launch to exit.
_CATALOG_TIMEOUT_SECONDS = 30.0


class _CatalogUnavailable(Exception):
    """The in-run model lookup produced no usable catalog; the run continues without it."""


# Effort levels agy appends to its model slugs, e.g. gemini-4-neon-high.
_EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})


# Canonical deny-name -> agy permission rules (`action(target)`), measured on agy 1.5.20.
# web_search is absent on purpose: no permission action covers agy's search_web tool, and
# read_url/execute_url denies were measured not to stop it.
_DISALLOWED_TOOL_MAP = {
    "bash": ["command(*)"],
    "edit": ["write_file(*)"],
    "read": ["read_file(*)"],
    "web_fetch": ["read_url(*)", "execute_url(*)"],
}

# agy silently ignores a rule it cannot parse, which would leave a deny unenforced.
_PERMISSION_RULE = re.compile(
    r"(read_file|write_file|read_url|execute_url|command|mcp|unsandboxed)\(.+\)"
)


# One `agy models` row: a lowercase slug, a TAB, then a label (measured on 1.5.20). Requiring
# the tab keeps a notice such as "no models available" from becoming a model called "no".
_MODEL_ROW = re.compile(r"([a-z0-9][a-z0-9._-]*)\t+\S.*")


def _parse_catalog(returncode: int | None, stdout: bytes, stderr: bytes) -> list[str]:
    """Every slug `agy models` printed, in its order."""
    if returncode != 0:
        message = format_stderr(stderr) or f"exit code {returncode}"
        raise RuntimeError(f"`agy models` failed: {message}")
    output = decode_model_output(stdout, "`agy models`")
    slugs = []
    for line in output.splitlines():
        if not line.strip():
            continue
        row = _MODEL_ROW.fullmatch(line.strip())
        if row is None:
            raise RuntimeError(f"Unexpected `agy models` output: {line[:80]!r}")
        slugs.append(row.group(1))
    return slugs


def _parseable_rules(rules: list[str], kind: str) -> list[str]:
    usable = [rule for rule in rules if _PERMISSION_RULE.fullmatch(rule)]
    ignored = [rule for rule in rules if rule not in usable]
    if ignored:
        warnings.warn(
            f"agy cannot parse {kind} rules {ignored}; ignoring them. "
            "Use agy permission rules such as command(git status) or write_file(src/)",
            UserWarning,
            stacklevel=4,
        )
    return usable


def _run_settings(
        allowed_tools: list[str] | None, disallowed_tools: list[str] | None,
        auto_approve: bool,
) -> str | None:
    """One `--settings` JSON value for this run: permission mode and rules, if any."""
    deny, unsupported = resolve_disallowed_tools(disallowed_tools, _DISALLOWED_TOOL_MAP)
    if unsupported:
        warnings.warn(
            f"Antigravity cannot deny {unsupported}; ignoring", UserWarning, stacklevel=3,
        )
    permissions = {
        "allow": _parseable_rules(allowed_tools or [], "allow"),
        "deny": _parseable_rules(deny, "deny"),
    }
    permissions = {kind: rules for kind, rules in permissions.items() if rules}
    settings: dict = {}
    if not auto_approve:
        # Measured: a user's toolPermission=always-proceed made agy run commands with no
        # approval. Pin the default review mode (and default agent mode, whose `auto` value
        # runs sandboxed commands) so auto_approve=False means the same on every machine.
        settings.update({"toolPermission": "request-review", "agentMode": ""})
    if permissions:
        settings["permissions"] = permissions
    return json.dumps(settings) if settings else None


def _split_effort(model: str) -> tuple[str, str | None]:
    """`gemini-4-neon-high` -> (`gemini-4-neon`, `high`); other names keep no effort."""
    base, _, suffix = model.rpartition("-")
    if base and suffix in _EFFORTS:
        return base, suffix
    return model, None


@dataclass
class _RunState:
    """Per-run parse state. A stream's text arrives as fragments spread over one step."""

    text_fragments: dict[int, list[str]] = field(default_factory=dict)
    tool_steps: set[int] = field(default_factory=set)


def _denial_reason(denied: list) -> str:
    actions = [action for action in denied if isinstance(action, dict)]
    names = [
        f"{action.get('action') or 'unknown'} ({action['display_name']})"
        if action.get("display_name") else (action.get("action") or "unknown")
        for action in actions
    ]
    example = f"{actions[0].get('action') or 'command'}(<target>)" if actions else (
        "command(<target>)")
    return (
        "agy returned no response because headless mode auto-denied "
        f"{', '.join(names) or 'a tool'}. Pass allowed_tools rules such as {example}, "
        "or auto_approve=True"
    )


def _reject_option_like(value: str, what: str) -> None:
    """agy reads a leading '-' as an option: `agy mcp add ... --help` prints help, adds nothing."""
    if value.startswith("-"):
        raise ValueError(f"MCP server {what} {value!r} cannot start with '-': "
                         "agy would read it as an option")


def _is_string_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _is_string_map(value) -> bool:
    return isinstance(value, dict) and all(
        isinstance(key, str) and isinstance(item, str) for key, item in value.items()
    )


def _server_from_entry(name: str, entry) -> MCPServerSpec | None:
    """One mcp_config.json entry as a spec, or None (with a warning) when it is malformed.

    Field types are checked, not coerced: list("--port") would invent six arguments.
    """
    if not isinstance(entry, dict):
        problem = "expected an object"
    elif entry.get("command"):
        command, args, env = entry["command"], entry.get("args", []), entry.get("env", {})
        if isinstance(command, str) and _is_string_list(args) and _is_string_map(env):
            return MCPServerSpec(name=name, type=MCPServerType.STDIO, command=command,
                                 args=list(args), env=dict(env))
        problem = "command must be a string, args a list of strings, env an object of strings"
    elif entry.get("serverUrl") or entry.get("url"):
        url = entry.get("serverUrl") or entry.get("url")  # docs: `url` is an alias
        headers = entry.get("headers", {})
        if isinstance(url, str) and _is_string_map(headers):
            return MCPServerSpec(name=name, type=MCPServerType.HTTP, url=url,
                                 headers=dict(headers))
        problem = "serverUrl must be a string and headers an object of strings"
    else:
        problem = "no command or url"
    warnings.warn(f"Skipping MCP entry '{name}': {problem}", UserWarning, stacklevel=3)
    return None


class AntigravityAdapter:
    def __init__(
            self,
            execution_host: ExecutionHost | None = None,
            isolation_policy: IsolationPolicy | None = None,
    ):
        self._active_processes = []
        # cancel() bumps this, so a stream cancelled during its model lookup never launches.
        self._cancel_generation = 0
        self._warned_include_thinking = False
        self._execution_host = (
            execution_host if execution_host is not None else NativeExecutionHost()
        )
        self._isolation_policy = (
            isolation_policy if isolation_policy is not None else NoIsolation()
        )

    async def prepare_resources(
        self, resources: SessionResources, cwd: str, directory: Path,
        *, auto_approve: bool | None = None,
    ) -> ResourceLaunch:
        require_resource_support(resources, frozenset(), "Antigravity")
        return ResourceLaunch()

    execute = collect_response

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
            resource_launch: ResourceLaunch | None = None,
    ) -> AsyncIterator[StreamEvent]:
        if include_thinking and not self._warned_include_thinking:
            warnings.warn(
                "agy stream-json reports thinking token counts but no thinking text; "
                "include_thinking has no effect",
                UserWarning,
                stacklevel=2,
            )
            self._warned_include_thinking = True
        settings = _run_settings(allowed_tools, disallowed_tools, auto_approve)
        generation = self._cancel_generation
        model, effort = await self._select_model(cwd, model, effort)
        if generation != self._cancel_generation:
            yield StreamEvent(type="error", content="cancelled before agy started")
            return
        cmd = self._build_command(
            prompt=prompt,
            model=model,
            effort=effort,
            auto_approve=auto_approve,
            session_id=session_id,
            settings=settings,
        )
        if resource_launch is not None:
            cmd.extend(resource_launch.arguments)

        logger.debug("Command: %s", cmd)
        logger.info("Process started (cwd=%s)", os.path.abspath(cwd))

        process = await self._execution_host.launch(
            cmd,
            cwd=os.path.abspath(cwd),
            isolation_policy=self._isolation_policy,
            **({"env": {**os.environ, **resource_launch.env}}
               if resource_launch is not None and resource_launch.env else {}),
        )
        self._active_processes.append(process)

        # Drain stderr concurrently with stdout: a child that fills its stderr pipe while we
        # only read stdout would block forever (see test_adapter_transport.py).
        stderr_task = asyncio.ensure_future(process.stderr.read())
        # Incremental decoder so a multibyte char split across two reads is stitched back.
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        buffer = ""
        state = _RunState()
        child_exited = False
        try:
            while True:
                chunk = await process.stdout.read(65536)
                if not chunk:
                    buffer += decoder.decode(b"", final=True)
                    for event in self._parse_line(buffer, state):
                        yield event
                    # A killed run never sends DONE; keep the text it already produced.
                    for event in self._flush_text(state):
                        yield event
                    break

                buffer += decoder.decode(chunk)
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    for event in self._parse_line(line, state):
                        yield event

            await process.wait()
            child_exited = True

            stderr = await stderr_task
            failure = process_failure_event(process.returncode, stderr)
            if failure is not None:
                logger.warning("Process failed (%d): %s", process.returncode, failure.content)
                yield failure
        finally:
            await release_process(
                process, self._active_processes, stderr_task, child_exited=child_exited,
            )

    async def _select_model(
            self, cwd: str, model: str | None, effort: str | None,
    ) -> tuple[str | None, str | None]:
        """Reconcile a model name and an effort into a pair agy accepts.

        agy encodes effort in its slugs and rejects a slug whose suffix disagrees with
        --effort, and it rejects any --effort for models without levels (Orchestrator).
        Callers should not need to know either rule.
        """
        if not model or not effort:
            return model, effort

        base, suffix = _split_effort(model)
        if suffix is not None:
            if suffix != effort:
                warnings.warn(
                    f"Antigravity model {model!r} already selects effort {suffix!r}; "
                    f"using {base!r} with effort {effort!r}",
                    UserWarning,
                    stacklevel=3,
                )
            return base, effort

        try:
            catalog = await self._model_catalog_via_host(cwd)
        except _CatalogUnavailable as error:
            # This check only drops an effort agy would reject; it must never fail a run.
            # Launch failures (e.g. isolation unavailable) are not caught: the run would fail
            # the same way, so they surface once instead of being retried.
            logger.warning("Could not read the agy model catalog: %s", error)
            return model, effort

        has_levels = any(
            level is not None and name == model
            for name, level in map(_split_effort, catalog)
        )
        if model in catalog and not has_levels:
            warnings.warn(
                f"Antigravity model {model!r} has no effort levels; ignoring effort {effort!r}",
                UserWarning,
                stacklevel=3,
            )
            return model, None
        return model, effort

    def _build_command(
            self,
            prompt: str,
            model: str | None,
            effort: str | None,
            auto_approve: bool,
            session_id: str | None,
            settings: str | None,
    ) -> list[str]:
        cmd = ["agy", "-p", prompt, "--output-format", "stream-json"]
        if auto_approve:
            cmd.append("--dangerously-skip-permissions")
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["--effort", effort])
        if session_id:
            cmd.extend(["--conversation", session_id])
        if settings:
            # Applies to this run only and is never saved. agy merges permission rules with
            # the user's own settings.json rules, so their deny rules still apply.
            cmd.extend(["--settings", settings])
        return cmd

    def _parse_line(self, line: str, state: _RunState) -> list[StreamEvent]:
        if not line.strip():
            return []
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            logger.warning("Skipping malformed JSON: %s", line[:200])
            return []
        logger.debug("Raw event: %s", raw)

        kind = raw.get("event")
        if kind == "init":
            session_id = raw.get("conversation_id") or None
            if session_id:
                logger.info("Session: %s", session_id)
                return [StreamEvent(type="system", content="", session_id=session_id)]
        elif kind == "step_update":
            return self._parse_step(raw.get("step_update") or {}, state)
        elif kind == "result":
            return [*self._flush_text(state), self._result_event(raw.get("result") or {})]
        return []

    def _flush_text(self, state: _RunState) -> list[StreamEvent]:
        """Text of every step that never reached DONE, in arrival order."""
        texts = ["".join(fragments) for fragments in state.text_fragments.values()]
        state.text_fragments.clear()
        return [StreamEvent(type="text", content=text) for text in texts if text.strip()]

    def _parse_step(self, step: dict, state: _RunState) -> list[StreamEvent]:
        index = step.get("step_index")
        if step.get("step_type") == "tool":
            # One tool step sends ACTIVE then DONE/ERROR; report the call once, when it starts.
            if index in state.tool_steps:
                return []
            state.tool_steps.add(index)
            name = step.get("tool_name") or "tool"
            logger.info("Tool call: %s", name)
            return [StreamEvent(type="tool_use", content=name)]
        if step.get("step_type") != "agent_response":
            return []
        fragments = state.text_fragments.setdefault(index, [])
        fragments.append(step.get("text_delta") or "")
        if step.get("state") == "ACTIVE":
            return []
        text = "".join(state.text_fragments.pop(index))
        return [StreamEvent(type="text", content=text)] if text.strip() else []

    def _result_event(self, result: dict) -> StreamEvent:
        usage = result.get("usage") or {}
        status = result.get("status")
        ok = status == "SUCCESS"
        error = None if ok else (result.get("error") or f"agy finished with status {status}")
        denied = result.get("denied_actions") or []
        if ok and denied and not (result.get("response") or "").strip():
            # Headless agy cannot ask for permission, so it denies the tool, ends the turn
            # with an empty answer, and still reports SUCCESS with exit code 0.
            ok = False
            error = _denial_reason(denied)
        logger.info("Result: %s (status=%s)", "ok" if ok else "error", status)
        return StreamEvent(
            type="result",
            content="ok" if ok else "error",
            error=error,
            duration=float(result.get("duration_seconds") or 0.0),
            session_id=result.get("conversation_id") or None,
            # thinking_tokens is already part of output_tokens; adding it double-counts.
            output_tokens=int(usage.get("output_tokens") or 0),
        )

    async def cancel(self) -> None:
        self._cancel_generation += 1
        processes = list(self._active_processes)
        self._active_processes.clear()
        for process in processes:
            await process.cancel()

    async def health_check(
            self,
            cwd: str,
            model: str | None = None,
            timeout: float = 60.0,
            *, effort: str | None = None,
    ) -> HealthCheckResult:
        return await run_health_probe(self, cwd, model=model, timeout=timeout, effort=effort)

    async def list_models(self, cwd: str, timeout: float = 30.0) -> list[str]:
        """Model names without agy's effort suffix; callers choose effort separately."""
        catalog = await self._model_catalog(cwd, timeout)
        return list(dict.fromkeys(_split_effort(slug)[0] for slug in catalog))

    async def _model_catalog(self, cwd: str, timeout: float = 30.0) -> list[str]:
        """`agy models` run locally: model discovery stays local by contract."""
        returncode, stdout, stderr = await run_model_command(["agy", "models"], cwd, timeout)
        return _parse_catalog(returncode, stdout, stderr)

    async def _model_catalog_via_host(self, cwd: str) -> list[str]:
        """`agy models` for a run: stream() launches go through the host and policy."""
        process = await self._execution_host.launch(
            ["agy", "models"],
            cwd=os.path.abspath(cwd),
            isolation_policy=self._isolation_policy,
        )
        # Registered like a run, so cancel() also stops the lookup.
        self._active_processes.append(process)
        stderr_task = asyncio.ensure_future(process.stderr.read())
        exited = False
        try:
            async with asyncio.timeout(_CATALOG_TIMEOUT_SECONDS):
                stdout = await process.stdout.read()
                await process.wait()
                exited = True
                stderr = await stderr_task
            return _parse_catalog(process.returncode, stdout, stderr)
        except (TimeoutError, OSError, RuntimeError) as error:
            raise _CatalogUnavailable(str(error) or "`agy models` timed out") from error
        finally:
            await release_process(
                process, self._active_processes, stderr_task, child_exited=exited,
            )


    async def add_mcp_server(self, mcp_server: MCPServerSpec) -> None:
        # `agy mcp add` is add-or-update in ~/.gemini/config/mcp_config.json and replaces the
        # whole entry (measured). Its flags must precede the name.
        _reject_option_like(mcp_server.name, "name")
        if mcp_server.type == MCPServerType.HTTP:
            _reject_option_like(mcp_server.url, "url")
        cmd = ["agy", "mcp", "add", "--type", mcp_server.type.value]
        if mcp_server.type == MCPServerType.STDIO:
            for key, value in mcp_server.env.items():
                cmd.extend(["--env", f"{key}={value}"])
            # `--` keeps a command or argument that starts with '-' literal.
            cmd.extend([mcp_server.name, "--", mcp_server.command, *mcp_server.args])
        else:
            for key, value in mcp_server.headers.items():
                cmd.extend(["--header", f"{key}: {value}"])
            cmd.extend([mcp_server.name, mcp_server.url])

        returncode, message = await self._run_mcp_command(cmd, "add", mcp_server.name)
        if returncode != 0:
            raise RuntimeError(f"agy mcp add failed (exit {returncode}): {message}")

    async def remove_mcp_server(self, mcp_server_name: str) -> None:
        # `--` keeps any name positional, including one that starts with '-' (measured).
        returncode, message = await self._run_mcp_command(
            ["agy", "mcp", "remove", "--", mcp_server_name], "remove", mcp_server_name,
        )
        if returncode == 0:
            return
        if returncode == 1 and message == f'Error: MCP server "{mcp_server_name}" not found':
            warnings.warn(
                f"Could not remove MCP server '{mcp_server_name}': {message}",
                UserWarning,
                stacklevel=2,
            )
            return
        raise RuntimeError(f"agy mcp remove failed (exit {returncode}): {message}")

    async def list_mcp_servers(self) -> list[MCPServerSpec]:
        # Read the file directly: `agy mcp list` prints a table for people, without env
        # or headers. A fresh install leaves the file empty.
        path = Path.home() / ".gemini" / "config" / "mcp_config.json"
        try:
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            config = json.loads(text) if text.strip() else {}
        except (OSError, ValueError) as error:  # ValueError: bad JSON or bad UTF-8
            warnings.warn(
                f"Could not read Antigravity MCP config: {error}", UserWarning, stacklevel=2,
            )
            return []

        servers = config.get("mcpServers", {}) if isinstance(config, dict) else None
        if not isinstance(servers, dict):
            warnings.warn(
                "Could not read Antigravity MCP config: expected an object of servers "
                "under 'mcpServers'",
                UserWarning,
                stacklevel=2,
            )
            return []
        specs = (_server_from_entry(name, entry) for name, entry in servers.items())
        return [spec for spec in specs if spec is not None]

    async def _run_mcp_command(
            self, cmd: list[str], operation: str, name: str,
    ) -> tuple[int, str]:
        # Never log cmd itself: it carries env values and headers such as API tokens.
        logger.debug("agy mcp %s %s", operation, name)
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
        message = (stderr or stdout or b"").decode("utf-8", "replace").strip()
        return process.returncode, message

    async def add_package(self, package: PackageSpec, *, timeout: float = 120.0) -> None:
        raise NotImplementedError("add_package is not supported for Antigravity")

    async def list_packages(self) -> list[PackageSpec]:
        raise NotImplementedError("list_packages is not supported for Antigravity")

    async def remove_package(self, source: str, *, timeout: float = 120.0) -> None:
        raise NotImplementedError("remove_package is not supported for Antigravity")
