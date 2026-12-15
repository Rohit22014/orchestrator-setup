---
name: photo-verification-harness
description: Bound verification and protect runtime ownership. Use before changing or running browser, server, integration, worker, Compose, database or container verification.
---

# Verification harness

## Workflow

1. Inspect setup, readiness, assertions, retries, teardown and overall explicit bounded deadlines. Emit live phase markers and progress at least once per minute. Never use spawnSync or execFileSync while the parent owns a dependency needed by its child. Use awaited asynchronous child execution and propagate exit codes, signals, timeouts and errors.
2. Bind real listeners to port zero or retain reservations until handoff. Prevent proxy loops. Add non-throwing resource error listeners before stopping dependencies. Stream redacted output without hiding failures in pipelines.
3. Record ticket-owned listeners, pools, clients, jobs, servers, ports, subprocesses, browser sessions and temporary resources when created. Close them in an idempotent finally path across success, failure, cancellation, timeout and partial startup. Close consumers before producers, then connections, servers and owned fixtures.
4. Test failure and timeout paths, verify bounded exit and check for leaked resources. Inspect photography-runtime-supervisor status after authoritative runs. Fix the assertion and the resource leak before rerunning a terminated verifier.
5. Never start overlapping probes, signal processes, remove Docker resources, prune a host or disturb another worktree. Report stalls with phase and resource identity for explicitly approved manual recovery. A supervisor action gives no new agent permission.

Return actual commands, results, timeout values, cleanup proof and any evidence gaps. A temporary probe cannot certify acceptance.
