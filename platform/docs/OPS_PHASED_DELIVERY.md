# OPS phased delivery (partial terminal)

## Problem

Compound objectives (code + verify + media + publish) used a single fail-closed terminal. A missing commit or unfinished video discarded verified pytest or uncommitted worktree changes.

## Behavior

- `delivery_phases` may be set on the task payload; otherwise phases are inferred from title/objective keywords.
- Each phase is evaluated independently: `passed`, `failed`, `pending`, or `skipped`.
- Terminal resolution:
  - **completed** when all required phases pass.
  - **partial** when at least one phase has verifiable artifacts (committed or **uncommitted** objective files, passing tests, media URLs, publish markers) and the failure is not a binding/admission block.
  - **failed** / **blocked** when nothing is salvageable or policy blocks execution.

## Integration

- `interactive_ops_runner.complete_ops_task` — receipt miss → `partial` when salvageable.
- `interactive_provider_bounded_executor` — headless bounded completion uses phased resolver.
- `ops_owner_terminal_brief` — owner messaging for `partial_success`.

## Evidence

Mongo / Temporal evidence includes `phased_delivery` (per-phase status + artifacts) and `delivery_phases`.