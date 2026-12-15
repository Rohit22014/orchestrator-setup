# Release readiness

- Map the release candidate, versions, generated contracts, migrations, required approvals for unrelated operational actions and rollback point. A merge never authorizes deploying or deleting data.
- Verify CI for the exact release SHA, container health, startup order, queue drain and retry behavior, storage access, backups and a restore rehearsal using disposable synthetic fixtures.
- Confirm migration compatibility with the last deployed version. Check rollback or forward recovery instructions, monitoring, privacy-safe alerts and incident ownership.
- Smoke-test public metadata, private noindex behavior, clean media, authorization, accessibility and degraded states. Record the observed results, unresolved blockers and rollback triggers. Never claim a production check using local evidence.
