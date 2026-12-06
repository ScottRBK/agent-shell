# Architecture checks implementation plan

## Scope and agreed seams

Replace the handwritten import parser with Import Linter contracts. Preserve public imports and
runtime behaviour. No provider-name scanning, SonarQube changes, or general architecture rewrite.
The user approved the boundary-checking approach and the small contract/implementation separation.

Test seams:
- The real `lint-imports` command: exit status, broken contract, and offending dependency paths.
- Existing public imports: old paths resolve to the same contract objects as the new ports.
- Existing functional unit/integration tests for runtime compatibility.

## Dependency map

Dependencies point inward. The module names below are relative to `agent_shell`.

- **Models:** `models/`. No dependency on the rest of AgentShell.
- **Ports:** `ports/agent.py`, `ports/execution.py`, `ports/interactive.py`. Contracts and their
  transfer objects; may use models and each other, not implementations or workflows.
  `PreparedLaunch` retains its existing descriptor ownership methods; ports are not a promise of
  zero standard-library I/O. No new lifecycle abstraction is introduced.
- **Shared application behaviour:** `interactive.py`, and `adapters/{health,response,outcome,
  process_failure,stderr_format,tool_denial}.py`. May use ports, models, and shared behaviour;
  must not reach concrete integrations, including through helpers or public facades.
- **Agent integrations:** the seven `adapters/*_adapter.py` modules. May use shared behaviour,
  models, ports, and execution infrastructure; may not import another concrete agent adapter.
  Direct adapter constructors retain their existing native-host defaults.
- **Local discovery infrastructure:** `adapters/model_discovery.py`. Intentionally runs local
  processes, even when execution uses a remote/terminal host. It is not a pure application helper.
- **Execution infrastructure:** `execution.py`, `herdr.py`, `terminal_window.py`, `tmux.py`,
  `interactive_terminal.py`, `process_cleanup.py`, `process_guardian.py`, `tmux_ownership.py`,
  `herdr_protocol.py`, `terminal_protocol.py`, `tmux_protocol.py`, `herdr_worker.py`,
  `terminal_worker.py`, `tmux_bridge.py`, `interactive_worker.py`, `interactive_event_writer.py`.
  These may collaborate and depend inward. Worker modules are process entry points; the terminal
  worker constructs a native host. No infrastructure imports concrete agent adapters or shell.
- **Composition:** `shell.py` chooses adapters and default hosts/policies, then delegates.
- **Compatibility/public facades:** package `__init__.py`, `execution.py` optional host exports,
  and `adapters/agent_adapter_protocol.py`. Preserve public names, but prevent inward code from
  bypassing rules through those paths. `interactive.py` retains its old port exports too.
- **Other package initializers:** empty namespace files. `_version.py` is generated metadata,
  not a workflow or integration; exempt only from exhaustive module classification.

Use exhaustive layer classification plus focused contracts where directory layout crosses roles.
Keep intentional infrastructure collaboration legal rather than enforcing an incorrect single
ordering between all adapters and application ports.

## Vertical slices

1. [x] Audit Import Linter and new transitive development dependencies before installation.
2. [x] Test public compatibility, separate ports, and keep existing imports working.
3. [x] Add contracts one at a time, with missing-rule, rejection, and allowed-path evidence.
4. [x] Replace parser tests with disposable-copy contract regression tests (fresh graphs).
5. [x] Add required checks to CI and release builds; update architecture guidance.
6. [x] Run full local checks and independent review. Report hosted CI as unverified until pushed.

## Coverage limits

Static dependency graphs do not detect copied provider-specific logic, arbitrary dynamic imports,
source snippets executed as separate programs, or runtime file/network/process operations.
Package initialization side effects and workers' bare script-local imports need separate review.
Keep the AGENTS.md behavioural guidance and functional tests. No blanket rule suppressions.

## Evidence

- Public port compatibility: three tests failed for absent ports before the split, then passed.
- Before each contract was added, deliberate violations were accepted by the real CLI. After
  adding it, the intended contract rejected them with the offending module/path in its report.
- Four contracts pass against the real repository. The 67 CLI regression cases cover direct and
  indirect paths, aliases, relative/local/TYPE_CHECKING imports, facades, all seven concrete
  agents, allowed dependencies, and exhaustive classification. No fixture mutations remain.
- Full local unit/integration suite: 1,246 passed after review corrections. The old parser-specific
  unit tests were replaced by CLI regression cases; existing functional coverage was retained.
- Wheel built offline with the existing backend. It includes ports, has no runtime Requires-Dist,
  and its compatibility imports work in a subprocess without site-packages.
- Both changed workflows parse as YAML and contain a non-optional architecture step. Existing
  action versions/pins were retained; no unrelated action upgrades were introduced. Open PR
  branch pushes can still trigger both push and PR checks, with separate concurrency groups.
- Lockfile check and diff whitespace checks pass. Dependency audit and native advisory assessment
  are recorded in [the audit](../development/import_linter_audit.md). Existing Python dependency versions stayed
  unchanged; only the six audited development packages were added.
- Opus 5.5 review could not run: provider returned HTTP 402 (insufficient funds). An independent
  Codex review found one P2, addressed below; follow-up review approved with no remaining findings.
  Nothing committed or pushed. Hosted CI is unverified for these uncommitted changes.

## Review follow-up

Codex found one P2 mismatch: package layering rejected `interactive -> adapters.outcome`, although
both modules are shared behaviour. The original allowed-path tests covered helper-to-helper and
application-to-port reuse, but missed session-to-helper reuse across the directory boundary.

- Reproduced with six failing cases, one per shared helper (reverse-direction cases already passed).
- Kept exhaustive package classification, grouping mixed-role modules at that coarse level.
  The focused forbidden contract now includes `interactive`, preserving the application/integration
  boundary without blocking shared reuse. No source behaviour changed or import exceptions added.
- Added both reuse directions for all six shared helpers and direct/indirect session dependencies
  on native execution and local model discovery. The latter failed under the focused contract
  before its source set was extended, then passed as rejection tests.
- All four contracts and 70 focused architecture/port-export tests pass after the correction.
  Full-suite rerun: 1,246 passed. Independent follow-up review approved the correction, confirmed
  all four contracts and 70 focused tests, and rejected five extra bypass probes covering helper
  chains, discovery, composition, public exports, and package initializers.
