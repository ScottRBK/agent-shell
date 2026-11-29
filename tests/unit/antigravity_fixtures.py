"""stream-json fixtures captured from real `agy -p` runs.

Captured against Antigravity CLI (agy) 1.5.20 on 2026-11-29, default model. Only the init
`cwd` and `tools` list were shortened; every other field is as the CLI emitted it.

The wire format is NDJSON with a top-level `event` key (`init`, `step_update`, `result`)
whose payload sits under a key of the same name. Assistant text arrives as `text_delta`
fragments spread over a step's ACTIVE updates and its final DONE update, so the adapter
must join a step's fragments before emitting text: execute() joins text events with
newlines and per-fragment events would explode replies (same class of bug as issue #6).
"""

SESSION_ID = "dcd2ffe8-89ec-435a-b2dd-9589d9855849"


def _step(index: int, state: str, step_type: str, **fields) -> dict:
    return {
        "event": "step_update",
        "step_update": {
            "conversation_id": fields.pop("conversation_id", SESSION_ID),
            "step_index": index,
            "state": state,
            "step_type": step_type,
            **fields,
        },
    }


# --- `agy -p "Reply with exactly AGY_OK ..."`: plain text reply --------------------------
INIT_EVENT = {
    "event": "init",
    "conversation_id": SESSION_ID,
    "init": {
        "cwd": "/tmp/ws",
        "tools": ["list_dir", "run_command", "search_web", "view_file", "write_to_file"],
        "permission_mode": "request-review",
    },
}
USER_INPUT_STEP = _step(0, "DONE", "user_input")
TEXT_ACTIVE_STEP = _step(1, "ACTIVE", "agent_response", text_delta="AGY_OK")
TEXT_DONE_STEP = _step(
    1, "DONE", "agent_response", text_delta="\n", duration_seconds=3.910906237,
    usage={"input_tokens": 10623, "output_tokens": 48, "thinking_tokens": 43,
           "cache_read_tokens": 0, "total_tokens": 10671},
)
RESULT_SUCCESS_EVENT = {
    "event": "result",
    "result": {
        "conversation_id": SESSION_ID,
        "status": "SUCCESS",
        "response": "AGY_OK\n",
        "duration_seconds": 3.9335842789999997,
        "num_turns": 1,
        # thinking_tokens is a SUBSET of output_tokens: input + output == total.
        "usage": {"input_tokens": 10623, "output_tokens": 48, "thinking_tokens": 43,
                  "cache_read_tokens": 0, "total_tokens": 10671},
    },
}
PLAIN_REPLY_RUN = [INIT_EVENT, USER_INPUT_STEP, TEXT_ACTIVE_STEP, TEXT_DONE_STEP,
                   RESULT_SUCCESS_EVENT]


# --- `--settings '{"permissions":{"deny":["command(*)"]}}'`: tool blocked by a rule -----
DENY_SESSION_ID = "a2cc86e6-5ad8-4e25-878f-c723c47092bd"
_DENY_TOOL_INFO = {"name": "run_command", "parameters": {"CommandLine": "echo AGY_TOOL_TEST"}}
DENY_TEXT_FRAGMENTS = [
    "I attempted ", "to run `echo AGY_TOOL_TE", "ST`, but the", " command was",
    " blocked by a permission", " rule:\n\n> `Permission de", "nied for uns",
    "andboxed(echo AGY_TOOL_T", "EST).", " Matches user-configured deny rule.`",
    "\n\nBecause ex", "ecution was denied, no command outpu", "t was produced.\n",
]
DENY_RESPONSE = "".join(DENY_TEXT_FRAGMENTS)
DENIED_TOOL_RUN = [
    {**INIT_EVENT, "conversation_id": DENY_SESSION_ID},
    _step(0, "DONE", "user_input", conversation_id=DENY_SESSION_ID),
    _step(1, "DONE", "agent_response", conversation_id=DENY_SESSION_ID),
    _step(2, "ACTIVE", "tool", conversation_id=DENY_SESSION_ID, tool_name="run_command",
          tool_info=_DENY_TOOL_INFO),
    _step(2, "ERROR", "tool", conversation_id=DENY_SESSION_ID, tool_name="run_command",
          duration_seconds=0.058881878,
          tool_info={**_DENY_TOOL_INFO, "error": {
              "type": "TOOL_ERROR",
              "message": 'permission check failed for unsandboxed "echo AGY_TOOL_TEST": '
                         "Permission denied for unsandboxed(echo AGY_TOOL_TEST). "
                         "Matches user-configured deny rule."}}),
    *[_step(3, "ACTIVE", "agent_response", conversation_id=DENY_SESSION_ID, text_delta=text)
      for text in DENY_TEXT_FRAGMENTS[:-1]],
    _step(3, "DONE", "agent_response", conversation_id=DENY_SESSION_ID,
          text_delta=DENY_TEXT_FRAGMENTS[-1], duration_seconds=7.690984527,
          usage={"input_tokens": 2200, "output_tokens": 223, "thinking_tokens": 162,
                 "cache_read_tokens": 8572, "total_tokens": 2423}),
    {"event": "result", "result": {
        "conversation_id": DENY_SESSION_ID, "status": "SUCCESS", "response": DENY_RESPONSE,
        "duration_seconds": 12.683922237, "num_turns": 1,
        "usage": {"input_tokens": 12829, "output_tokens": 301, "thinking_tokens": 195,
                  "cache_read_tokens": 8572, "total_tokens": 13130}}},
]


# --- no auto-approve, no rules: headless soft-deny ---------------------------------------
# The tool step still reports DONE and the result still says SUCCESS, but the turn ended
# with an EMPTY response. Only `denied_actions` and stderr reveal what happened.
SOFT_DENY_SESSION_ID = "a0e38c72-fd97-41df-b33b-1fd0b1baea10"
SOFT_DENIED_RUN = [
    {**INIT_EVENT, "conversation_id": SOFT_DENY_SESSION_ID},
    _step(0, "DONE", "user_input", conversation_id=SOFT_DENY_SESSION_ID),
    _step(1, "DONE", "agent_response", conversation_id=SOFT_DENY_SESSION_ID),
    _step(2, "ACTIVE", "tool", conversation_id=SOFT_DENY_SESSION_ID,
          tool_name="run_command", tool_info=_DENY_TOOL_INFO),
    _step(2, "DONE", "tool", conversation_id=SOFT_DENY_SESSION_ID,
          tool_name="run_command", duration_seconds=0.044801528, tool_info=_DENY_TOOL_INFO),
    {"event": "result", "result": {
        "conversation_id": SOFT_DENY_SESSION_ID, "status": "SUCCESS", "response": "",
        "duration_seconds": 7.694177829, "num_turns": 1,
        "usage": {"input_tokens": 10625, "output_tokens": 89, "thinking_tokens": 43,
                  "cache_read_tokens": 0, "total_tokens": 10714},
        "denied_actions": [{"action": "command", "display_name": "Bash"}]}},
]
SOFT_DENY_STDERR = (
    "jetski: no output produced — a tool required the \"command\" permission that "
    "headless mode cannot prompt for, so it was auto-denied. Add an allow-rule under "
    "permissions.allow in settings.json (e.g. command(<target>)). Alternatively, re-run "
    "with --dangerously-skip-permissions to auto-approve all tools.\n"
).encode()


# --- `--conversation <never-seen id>`: rejected before any model call, exit 1 -----------
UNKNOWN_SESSION_ID = "00000000-1111-4222-8333-444444444444"
UNKNOWN_CONVERSATION_RUN = [
    {"event": "result", "result": {
        "conversation_id": UNKNOWN_SESSION_ID, "status": "ERROR", "response": "",
        "error": f'conversation "{UNKNOWN_SESSION_ID}" not found',
        "duration_seconds": 0.000029855, "num_turns": 0,
        "usage": {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0,
                  "cache_read_tokens": 0, "total_tokens": 0},
        "finished_reason": "error"}},
]
UNKNOWN_CONVERSATION_STDERR = (
    f'error: conversation "{UNKNOWN_SESSION_ID}" not found\n'.encode()
)


# --- `agy models` (stdout; "Fetching available models..." goes to stderr) -------------
# SHORTENED: real 1.5.20 output lists 27 rows (every leveled model offers medium, and
# gpt-oss-120b offers ONLY medium). Rows were dropped here to keep the fixture small.
MODELS_OUTPUT = (
    "gemini-4-neon-high\tGemini 4 Neon (High)\n"
    "gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)\n"
    "gemini-4-neon-medium\tGemini 4 Neon (Medium)\n"
    "gemini-4-neon-low\tGemini 4 Neon (Low)\n"
    "gemini-4-carbon-medium\tGemini 4 Carbon (Medium)\n"
    "gemini-4-carbon-high\tGemini 4 Carbon (High)\n"
    "gemini-4-carbon-low\tGemini 4 Carbon (Low)\n"
    "gemini-pro-orchestrator-neon\tOrchestrator (Neon)\n"
    "gemini-pro-orchestrator\tOrchestrator (Carbon)\n"
    "gemini-pro-orchestrator-argon\tOrchestrator (Argon)\n"
    "gemini-3.8-flash-high\tGemini 3.8 Flash (High)\n"
    "gemini-3.8-flash-low\tGemini 3.8 Flash (Low)\n"
    "claude-opus-5-5-low\tClaude Opus 5.5 (Low)\n"
    "claude-opus-5-5-high\tClaude Opus 5.5 (High)\n"
    "gpt-oss-120b-medium\tGPT-OSS 120B (Medium)\n"
)
