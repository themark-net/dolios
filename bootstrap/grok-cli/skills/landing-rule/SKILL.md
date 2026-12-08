---
name: landing-rule
description: >
  Use when fixing a pipeline, sending work to Tester or Reviewer, rebasing a
  passed pin over new main commits, deciding whether to ask the operator, or
  choosing where heavy implementation runs.
argument-hint: "[pipeline | review | rebase | scope]"
---

# Landing rule: workflow rules

Use this when a pipeline is broken, a milestone is ready for review, a passed pin needs a rebase, or you are about to ask the operator a question.

See [PORT.md](PORT.md). Structural check: `make smoke-grok-skills` ([skill-verification.md](../../../../docs/ops/skill-verification.md)).

## Workflow rules (adopted 2026-12-05)

The operator asked for a better workflow on 2026-12-05 after overnight churn on the catalog loop (serial review rounds and rebase races). The five rules below were proposed in reply and adopted by the operator that morning.

1. **Dry run first.** Before fixing a pipeline, do one end-to-end dry run to list every blocker, then batch the fixes.
2. **One review round per milestone.** Run one Tester+Reviewer round per milestone, in parallel. Non-blocking should-fixes go to a follow-up, not a restarted review.
3. **PASS carries over data-only rebases.** A PASS carries over a rebase when `git range-diff` shows every commit identical and main's intervening commits are data-only (catalog loop outputs). No re-sign.
4. **Decide inside approved scope.** Inside approved scope, agents decide and report. Ask the operator only about new spend, new access, or irreversible actions.
5. **Heavy implementation on Build.** Heavy implementation goes to Grok Build on nimo.

## DoD paste line

```
Workflow (2026-12-05): one end-to-end dry run before fixing a pipeline, then batch the fixes. One parallel Tester+Reviewer round per milestone; non-blocking should-fixes go to a follow-up. A PASS carries over a rebase when range-diff is identical and intervening main commits are data-only. Inside approved scope, decide and report; ask the operator only about new spend, new access, or irreversible actions. Heavy implementation goes to Grok Build on nimo.
```
