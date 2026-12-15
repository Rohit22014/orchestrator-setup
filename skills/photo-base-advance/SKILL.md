---
name: photo-base-advance
description: Review a stale draft against a newer lane. Use when refreshing a published ticket, resolving lane conflicts or preserving acceptance through a base advance.
---

# Base advance

## Workflow

1. Verify the last published head, target head, ticket scope, original evidence and worktree identity supplied by the scheduler. Stop on unexpected state. Never stage, merge, abort, push or edit remote state.
2. Identify conflicts, generated files and changed contracts on both sides. Preserve previously accepted behavior and retain the original evidence byte for byte. Record subsequent corrections in the new receipt.
3. For an ADR collision preserve the lane decision, allocate the next free number to the ticket and update links. Require exact-path architect review for a new numbered ADR and matching index entry outside the lane diff.
4. Regenerate affected contracts and integrity manifests using pinned repository tools. Check the affected tests, full verification, audit and web build as applicable.
5. Record both parent SHAs, current attempt, conflict decisions, generated paths, observed commands and results. Never claim hosted success before new CI.

Return the receipt and remaining blockers. Python commissions independent reviewers on the frozen candidate and rechecks the tree before publication. Fresh CI and published acceptance are required.
