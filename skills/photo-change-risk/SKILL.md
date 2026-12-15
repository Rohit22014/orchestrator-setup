---
name: photo-change-risk
description: Select independent reviews for the candidate. Use before implementation, after the final diff, and when edits, repairs or lane updates change the candidate.
---

# Change risk

## Workflow

1. Map criteria to packages, public contracts, data flows and state transitions. Include staged, unstaged, untracked and already committed changes on the ticket branch.
2. Require independent QA and final evidence review for every candidate. Review documentation for accurate claims and links. Review rendered UI for accessibility and interaction evidence.
3. Add architecture for package boundaries, APIs, new features, dependencies, ADRs, migrations, infrastructure or workers. Add privacy for authorization, personal data, upload, geography, metadata, logs, caches and public projection.
4. Require both domains for lane integrations and published base advances. Use the architect for CI diagnosis. If uncertain, request the additional review and stop when it is unavailable.
5. Record why each reviewer applies, the exact candidate and expected evidence. Python determines minimum reviewers from issue text, actual changed paths and diff signals. Never waive a required role on the strength of a passing suite.

Return independent findings with severity, affected criterion, reproduction and smallest correction. The same builder resolves defects. A new snapshot requires fresh checks.
