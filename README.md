# Photography Portfolio OpenCode Orchestrator

This repository version-controls the local OpenCode orchestration setup used to deliver the photography portfolio platform. It contains the primary orchestrator, specialist agents, reusable skills, guarded GitHub delivery tooling, deterministic runtime supervision, and validation tests.

The setup is deliberately separate from the application repository. Install it under the local OpenCode configuration directory and launch it through the dedicated wrapper; never copy these files into the application or planning repositories.

## What this repository provides

- A primary orchestrator that owns ticket selection, delegation, acceptance, and publication.
- Seven narrowly scoped subagents for architecture, implementation, CI recovery, evidence review, QA, privacy and manual runtime cleanup.
- Sixteen reusable skills covering ticket intake, ADR decisions, privacy, browser evidence, platform engineering, integration readiness, acceptance, delivery, evaluation, and runtime cleanup.
- A guarded ticket-delivery helper that owns commits, non-force pushes, draft pull requests, immutable evidence, amendments, review transitions, and verified automatic completion.
- A deterministic runtime supervisor that detects narrowly proven lingering verifier processes without granting an LLM broad process-control authority.
- A dedicated launcher that binds OpenCode to the correct configuration and application checkout.
- Structural validation, static skill evaluation, and regression tests for the delivery helper.

## Unattended delivery

The `full-automation` branch adds a scheduled runner for the private application repository.
It selects dependency-ready issues from Project 1, resumes interrupted work, launches
the existing OpenCode workflow in a retained worktree, and uses the guarded helper to
complete exact-head reviews after hosted verification. For cross-lane dependencies it
prepares and verifies a two-parent integration PR before starting the dependent ticket.
If an integration PR already covers the same lane change, the runner waits for that
PR, keeps working on independent tickets, and rechecks the dependency when the
lanes advance or the existing PR closes.
It files reviewed follow-ups and revisits a closed issue through a linked repair when a
confirmed regression warrants it. The Discord bot posts verified merges to
`#photography-automation`.

PR #112 has a specific automated approval for the reviewed head
`92365db0358d4684ab84968e6cc5ba1df93635c3`. The runner checks the exact tree, both
parents, published evidence, hosted checks, and dependency ancestry before completing it.
Scheduled merges require no additional owner confirmation. GitHub reviews,
hosted checks and branch protections still apply. The scheduler verifies the
exact second parent and base ancestry before queuing the merge notification.

### Enable the runner

Check out `full-automation` in `/home/rohit/orchestrator-setup` and follow the
[installation instructions](#installation) to refresh the local wrapper, helper,
and OpenCode configuration. The runner uses the existing authenticated Project
owner account, OpenCode 2 CLI, and application test environment.
Use a recent GitHub CLI with Projects support. If Node is installed in a
version manager, put its bin directory on `PATH` in the optional
`automation.env` file next to the installed `opencode.json`.

Give the existing bot permission to view and send messages in `#photography-automation`.
In `/home/rohit/.config/opencode/photography-portfolio-platform-app`, make the bot token
available as `automation-discord-bot-token` with permissions `0600`. Store the Discord
server ID in `automation-discord-guild-id`. The runner looks up the named channel when
it sends its first message. To select a specific channel directly, store its ID in
`automation-discord-channel-id`. The runner verifies the name in either case.
Systemd loads these files as credentials. The scheduled coding session does not receive them.

```bash
cd /home/rohit/orchestrator-setup
bin/photography-automation plan
bin/photography-automation test-discord \
  --discord-token-file ~/.config/opencode/photography-portfolio-platform-app/automation-discord-bot-token \
  --discord-guild-id "$(cat ~/.config/opencode/photography-portfolio-platform-app/automation-discord-guild-id)"
install -d -m 700 ~/.config/systemd/user
install -m 644 systemd/photography-automation.* systemd/photography-automation-alert.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now photography-automation.timer
systemctl --user start --no-block photography-automation.service
```

`plan` inspects GitHub and fetches the integration refs without launching OpenCode or
writing to GitHub. Starting the service enables GitHub mutations for the configured
application and sends verified merge notifications to the configured Discord channel.

The timer runs every 15 minutes while the user manager is active. For an always-on
runner, enable the user manager at boot through the host's normal login configuration.
Use `journalctl --user -u photography-automation.service -f` to inspect work in progress.
The scheduler queues Discord messages locally when delivery fails. The existing runtime
supervisor monitors the OpenCode session and its verifier children. The service reports
its own failures in the journal and optionally through the bot.

After publishing a draft, the runner polls the hosted checks before opening the final
acceptance session. It retries the application's failed workflow once for the exact
published commit. A ticket parked while waiting on checks can resume when GitHub
reports success on that commit. If the retry reproduces a failed step, the runner
can commission a focused fix within the ticket's attested paths. It publishes the
reviewed fix as a new commit on the same draft, preserves the original evidence,
and repeats hosted checks and final acceptance at the new head. The runner parks
a ticket that still fails after two reviewed repair rounds.

The architect uses `photo-ci-recovery` to diagnose repeatable failures before the orchestrator
assigns a builder. Failed toolchain and install steps raise a preflight alert.
For a failed audit, the runner compares high and critical findings from the
exact PR and current lane commits using isolated lockfile-only audits. A
matching finding opens or reuses one maintenance ticket for the affected lane
lockfile and links the blocked drafts. The scheduler holds merges into that lane
until the accepted dependency repair lands. Configure
`PHOTOGRAPHY_AUTOMATION_NPM_CLI` in `automation.env` if verified npm is invoked
through a separate `npm-cli.js` entry point. The monitor also compares full-tree
and production audits when the scheduled full audit fails. High or critical
findings unique to the full audit get one development-maintenance ticket per
lane lockfile. This report does not hold application merges.

The scheduler refreshes parked PR watches from the current guarded attestation
and GitHub head. It prioritizes green PRs with exact `In Review` acceptance at
the start of a tick, checks the live lane tip immediately before the merge, and
logs the remaining merge gate. If a published ticket lacks the current lane tip, the scheduler reviews a
normal two-parent merge in an isolated worktree. It preserves the ticket's
published history and original evidence, adds a new base-advance receipt, and
fast-forwards the existing draft to the reviewed candidate. Hosted CI and
exact-head acceptance run again before completion. Local changes in a retained
ticket worktree need separate recovery before the runner can advance it.

When the same ticket needs a new ADR outside the lane diff, the base-advance
reviewer records the architect's exact path approvals in the receipt. The
exception applies to new numbered ADRs and their matching index entries.
A parked review prepared before this policy can resume in the same scratch
worktree. Publication still requires fresh hosted checks and final acceptance.

To request the same recovery for a specific ticket on the runner, use
`bin/photography-automation advance-base --issue <number>` with the runner's
Discord credentials. The command publishes the reviewed candidate to the
existing draft and leaves the fresh checks to the delivery workflow.

Project reads retry rate limits with bounded backoff. Newly added issues are
polled for Project visibility and field updates before they enter the queue.

Disable new runs with `systemctl --user disable --now photography-automation.timer`.
Once a blocked issue's evidence or worktree is repaired, clear a parked issue with
`bin/photography-automation retry --issue <number>`. To move a specific eligible ticket up,
`bin/photography-automation prioritize --issue <number>` records a request
without stopping the timer or current worker. The scheduler takes it at a safe
boundary once the normal queue and dependency checks allow it.

### Reviews and execution limits

Scheduled sessions use the checkout's role prompts and skills, a private
standalone profile and no `--auto`. The frontend lane and UX tickets use the
frontend builder. Other tickets use the backend builder. The architect handles
planning and CI diagnosis. Only the assigned builder can edit. The orchestrator
can attest the selected ticket. Python owns publication. Cleanup is interactive.

Every change requires QA and evidence review. Issue text, changed paths and
diffs determine additional architecture and privacy reviews. Repairs, integrations
and base advances require both. The scheduler launches each reviewer separately.
It checks identity, attempt, candidate digest, command results, coverage of each
criterion and unresolved findings. The evidence reviewer sees prior reports.
After CI the scheduler commissions fresh acceptance for the published SHA and
rechecks requirements before merging. Put acceptance criteria under an
`## Acceptance criteria` heading. Missing or malformed evidence blocks delivery.

Private reviews, feedback, session logs and daily metrics stay under
`photography-automation/` in the application's common Git directory. npm scripts
execute as the runner user. Use a dedicated runner and trusted scripts. Review
`VERIFY` in `bin/automation_policy.py` before adding verification commands.

Heartbeats run every five minutes without a fixed ticket deadline. Thirty
minutes without a completed tool call or three matching tool failures trigger
a journal alert. Inspect the phase and supervisor before recovery. No additional
process signals are authorized.

### Notifications and metrics

The default `PHOTOGRAPHY_DISCORD_MODE=merges` queues one message per verified
PR and merge SHA with links to the PR and merge. Discord outages leave it
queued for retry with the same nonce. Explicit connection tests can also send.
Use `PHOTOGRAPHY_DISCORD_MODE=summary` in `automation.env` for stall alerts,
service failures and the previous UTC day's summary at the first daily run.
Use `all` for additional progress messages.

```bash
bin/photography-automation metrics
bin/photography-automation metrics --date 2026-12-15
```

Metrics report session time, delegated calls and reported durations, available
token counts, first observed verification outcomes, CI waiting, repair attempts,
review findings and exact duplicates, merged tickets, manual retries and linked
regressions. Durations for nested work may overlap. The CLI may omit child usage.
A manual retry counts as an intervention. Reopened issues are a proxy for
escaped regressions. Use these observations to evaluate reasoning changes.
Normal runs use high effort. The orchestrator requests maximum effort on
integrations, base advances and repairs.

### Follow-up evidence

A reviewed ticket can include an optional `docs/acceptance/<TICKET>-FOLLOWUPS.json`
in its exact accepted commit. Each entry supplies `key`, `title`, `outcome`, `base`,
`evidence`, and a `criteria` array. Use `revisit` for the number of a closed
application issue whose previously accepted behavior has demonstrably regressed.
The runner creates one linked Project issue per stable key and verifies its repair
before closing a revisited issue again. Existing acceptance history stays attached.

## Repository boundaries

Three locations have distinct responsibilities:

| Location | Purpose | May contain orchestrator configuration? |
| --- | --- | --- |
| `/home/rohit/orchestrator-setup` | Version-controlled source for this setup | Yes |
| `/home/rohit/.config/opencode/photography-portfolio-platform-app` | Installed local OpenCode configuration | Yes |
| `/home/rohit/photography-portfolio-platform-app` | Application implementation repository | No |
| `/home/rohit/photography-portfolio-platform` | Planning-only repository | No; never access it from this workflow |

The authoritative GitHub issue and Project repository is `Rohit22014/photography-portfolio-platform-app`. Ticket automation must never read from or mutate the planning repository.

## Directory layout

```text
orchestrator-setup/
├── AGENTS.md
├── WORKFLOW.md
├── opencode.json
├── package.json
├── package-lock.json
├── agents/
│   ├── orchestrator.md
│   ├── backend-builder.md
│   ├── frontend-builder.md
│   ├── platform-architect.md
│   ├── delivery-evidence-reviewer.md
│   ├── privacy-security-reviewer.md
│   ├── qa-accessibility-reviewer.md
│   └── runtime-cleanup-coordinator.md
├── skills/
│   ├── photo-repository-orientation/
│   ├── photo-ci-recovery/
│   ├── photo-change-risk/
│   ├── photo-verification-harness/
│   ├── photo-base-advance/
│   ├── photo-frontend-design/
│   ├── photo-acceptance-gate/
│   ├── photo-adr-contract/
│   ├── photo-browser-evidence/
│   ├── photo-integration-readiness/
│   ├── photo-orchestrator-evaluation/
│   ├── photo-platform-engineering/
│   ├── photo-privacy-review/
│   ├── photo-runtime-cleanup/
│   ├── photo-ticket-delivery/
│   └── photo-ticket-intake/
├── bin/
│   ├── automation_metrics.py
│   ├── automation_policy.py
│   ├── photography-automation
│   ├── opencode-photography-app
│   ├── photography-orchestrator-doctor
│   ├── photography-runtime-supervisor
│   └── photography-ticket-delivery
└── tests/
    ├── check_opencode_profile.py
    ├── test_automation_policy.py
    ├── test_photography_automation.py
    ├── test_photography_runtime_supervisor.py
    └── test_photography_ticket_delivery.py
```

`NEXT-TICKET.md` is intentionally absent. It is a local, replaceable handoff generated from live Project state and must not be treated as durable repository configuration.

## Prerequisites

The current setup assumes:

- Linux or WSL with Bash.
- Git.
- Node.js and npm.
- Python 3.12 or a compatible Python 3 release.
- Docker with Compose support for application runtime gates.
- `jq`, `rsync`, and standard process-inspection utilities.
- GitHub CLI authenticated as an account that can access the private application repository and Project.
- OpenCode CLI available on `PATH`.
- The application checkout at `/home/rohit/photography-portfolio-platform-app`.

Verify GitHub authentication and Project scope:

```bash
gh auth status
gh auth refresh -h github.com -s project
```

The scripts are intentionally path-bound to the current account and checkout. If either location changes, update the wrapper, configuration instruction paths, helper constants, tests, and doctor expectations together, then rerun every validation gate.

## Installation

Clone the setup repository:

```bash
git clone --branch full-automation https://github.com/Rohit22014/orchestrator-setup.git /home/rohit/orchestrator-setup
cd /home/rohit/orchestrator-setup
```

Install the OpenCode configuration outside the application repository:

```bash
orchestrator_source=/home/rohit/orchestrator-setup
orchestrator_config=/home/rohit/.config/opencode/photography-portfolio-platform-app

install -d -m 700 "${orchestrator_config}"
# Retain the previous roster outside the active agents directory on upgrades.
if [ -d "${orchestrator_config}/agents" ]; then
  backup="$(mktemp -d "${orchestrator_config}/previous-roster.XXXXXXXX")"
  mv "${orchestrator_config}/agents" "${backup}/agents"
fi
rsync -a "${orchestrator_source}/agents" "${orchestrator_config}/"
rsync -a "${orchestrator_source}/skills" "${orchestrator_config}/"
install -m 0644 "${orchestrator_source}/AGENTS.md" "${orchestrator_config}/AGENTS.md"
install -m 0644 "${orchestrator_source}/WORKFLOW.md" "${orchestrator_config}/WORKFLOW.md"
install -m 0644 "${orchestrator_source}/opencode.json" "${orchestrator_config}/opencode.json"
install -m 0644 "${orchestrator_source}/package.json" "${orchestrator_config}/package.json"
install -m 0644 "${orchestrator_source}/package-lock.json" "${orchestrator_config}/package-lock.json"
```

Install the executable helpers:

```bash
install -d -m 755 /home/rohit/.local/bin
install -m 0755 bin/opencode-photography-app /home/rohit/.local/bin/opencode-photography-app
install -m 0755 bin/photography-orchestrator-doctor /home/rohit/.local/bin/photography-orchestrator-doctor
install -m 0755 bin/photography-runtime-supervisor /home/rohit/.local/bin/photography-runtime-supervisor
install -m 0755 bin/photography-ticket-delivery /home/rohit/.local/bin/photography-ticket-delivery
```

Install the OpenCode plugin dependency locally:

```bash
cd /home/rohit/.config/opencode/photography-portfolio-platform-app
npm ci
```

Keep local dependencies, logs, runtime state, and `NEXT-TICKET.md` out of Git.

## Starting OpenCode

Always use the dedicated wrapper:

```bash
opencode-photography-app
```

Resume the most recent session with:

```bash
opencode-photography-app --continue
```

The wrapper:

1. Confirms the application checkout exists.
2. Exports `OPENCODE_CONFIG` and `OPENCODE_CONFIG_DIR`.
3. Enables Exa-backed WebSearch with `OPENCODE_ENABLE_EXA=1`.
4. Starts the deterministic runtime supervisor in a separate session.
5. Changes to the application repository.
6. Replaces itself with OpenCode.

Pass `--auto` explicitly to auto-approve OpenCode permissions set to `ask`.
Run owner-only actions from a separate interactive terminal.

## Agent topology

OpenCode permits one level of delegation. The primary orchestrator can delegate to specialists; specialists cannot recursively create more agents.

| Agent | Mode | Model | Reasoning | Responsibility | Writes? |
| --- | --- | --- | --- | --- | --- |
| `orchestrator` | Primary | `opencode-go/deepseek-v4.1-flash` | `high` | Ticket selection, decisions, delegation, acceptance, publication | Only guarded orchestration actions |
| `platform-architect` | Subagent | `opencode-go/deepseek-v4.1-flash` | `high` | Architecture, boundaries, ADR and contract analysis | No |
| `backend-builder` | Subagent | `opencode-go/deepseek-v4.1-flash` | `high` | Backend, data, media, platform implementation | Yes, sole writer when assigned |
| `frontend-builder` | Subagent | `opencode-go/deepseek-v4.1-flash` | `high` | Web, UI, accessibility, SEO, Globe and lightbox implementation | Yes, sole writer when assigned |
| `privacy-security-reviewer` | Subagent | `opencode-go/deepseek-v4.1-flash` | `high` | Privacy, authorization, protected media and metadata review | No |
| `qa-accessibility-reviewer` | Subagent | `opencode-go/deepseek-v4.1-flash` | `high` | Acceptance, regression and accessibility review | No |
| `delivery-evidence-reviewer` | Subagent | `opencode-go/deepseek-v4.1-flash` | `high` | Checks claims and unresolved findings before publication | No repository writes |
| `runtime-cleanup-coordinator` | Subagent | `opencode-go/deepseek-v4.1-flash` | `high` | Read-only inventory and explicitly approved exact cleanup | No repository writes |

Exactly one builder owns all writes in a ticket worktree. Architects and reviewers remain independent and read-only. Accepted findings return to the same builder for correction.

## Skills

| Skill | Purpose |
| --- | --- |
| `photo-repository-orientation` | Map paths and conventions on demand. |
| `photo-ci-recovery` | Diagnose hosted failures and plan scoped repairs with the architect. |
| `photo-change-risk` | Choose independent reviewers from the issue and the actual diff. |
| `photo-verification-harness` | Verify resource ownership, deadlines and teardown. |
| `photo-base-advance` | Reconcile stale drafts and preserve evidence. |
| `photo-frontend-design` | Review responsive, accessible photography layouts. |
| `photo-ticket-intake` | Capture authoritative issue, Project, milestone, lane and dependency state before work |
| `photo-integration-readiness` | Prove base, branch, PR and dependency ancestry without rewriting history |
| `photo-adr-contract` | Surface and record material owner decisions before implementation |
| `photo-platform-engineering` | Load only domain-relevant engineering references |
| `photo-privacy-review` | Apply protected-data, EXIF/GPS and public-projection constraints |
| `photo-browser-evidence` | Collect browser and accessibility evidence for Web tickets |
| `photo-acceptance-gate` | Map implementation and evidence to every issue criterion |
| `photo-ticket-delivery` | Publish, amend, mark review, and complete through guarded state transitions |
| `photo-runtime-cleanup` | Inventory ownership and execute only explicitly approved exact cleanup |
| `photo-orchestrator-evaluation` | Validate skill quality and orchestration configuration |

Skills are progressively disclosed. Load only the skills and reference files required by the current ticket.

## Ticket lifecycle

The workflow delivers one dependency-ready ticket at a time:

```text
Todo
  -> authoritative intake and dependency proof
  -> owner decisions and decision-complete brief
  -> one builder implements
  -> independent architecture, privacy/security and QA reviews
  -> builder addresses findings
  -> local acceptance: READY_TO_PUBLISH
  -> guarded commit, non-force push and draft PR
  -> exact-head acceptance: PASS
  -> In Review
  -> automatic normal merge of the accepted head and Discord notification
  -> guarded evidence update, issue closure and Project Done
  -> Python selects the next eligible ticket
```

The scheduler owns these transitions on unattended runs. Manual helper commands
below are for interactive operation outside an active scheduled run.

## Guarded ticket delivery

Run the helper only from the application repository or a registered application worktree.

Inspect readiness:

```bash
photography-ticket-delivery doctor
photography-ticket-delivery status --issue <issue-number>
```

Bind an accepted local snapshot:

```bash
photography-ticket-delivery attest \
  --issue <issue-number> \
  --ticket <TICKET-ID> \
  --base <main|frontend|backend> \
  --evidence <relative-evidence-path> \
  --path <first-intended-path> \
  --path <second-intended-path> \
  --gate READY_TO_PUBLISH
```

Publish the attested snapshot:

```bash
photography-ticket-delivery publish \
  --issue <issue-number> \
  --ticket <TICKET-ID> \
  --base <main|frontend|backend>
```

Append a reviewed strict-descendant fix after exact-head acceptance:

```bash
photography-ticket-delivery amend \
  --issue <issue-number> \
  --ticket <TICKET-ID> \
  --base <main|frontend|backend> \
  --commit <full-40-character-sha> \
  --verdict PASS
```

Move the exact published head to review:

```bash
photography-ticket-delivery mark-review \
  --issue <issue-number> \
  --ticket <TICKET-ID> \
  --base <main|frontend|backend> \
  --commit <full-40-character-sha> \
  --verdict PASS
```

The automatic path needs no terminal confirmation. The interactive `complete`
command remains a separate manual fallback outside the scheduled workflow.

The helper rejects mismatched repositories, unexpected remotes, dirty or pre-staged snapshots, divergent branches, escaping symlinks, hooks, custom push options, ambiguous PRs, changed evidence, unapproved deletions and renames, and invalid Project transitions.

It uses high-level GitHub CLI commands only. Direct REST, GraphQL, `gh api`, force-pushes, remote changes, branch deletion and history rewriting are prohibited.

## Runtime supervisor

The wrapper automatically launches `photography-runtime-supervisor monitor` for the exact OpenCode PID. Useful commands are:

```bash
photography-runtime-supervisor status
photography-runtime-supervisor snapshot
photography-runtime-supervisor doctor
```

The supervisor records state under:

```text
/home/rohit/.local/state/opencode-photography-app/runtime-supervisor/
```

The wrapper defaults to `alert-only`. To enable automatic termination for one
session, set `PHOTOGRAPHY_RUNTIME_SUPERVISOR_MODE=high-confidence-auto-term`
before launching it. In that mode, the supervisor may send only `SIGTERM` to an exact executable verifier leaf after every configured high-confidence gate passes. It never:

- sends `SIGKILL`;
- signals OpenCode itself;
- targets a shell wrapper merely because it contains `sleep`;
- mutates Docker;
- removes containers, volumes, networks or images;
- edits or cleans Git state;
- removes branches, worktrees, evidence or delivery state.

Missing, ambiguous or changed process identity is alert-only.

## Runtime cleanup

Runtime cleanup is separate from automatic verifier supervision.

The cleanup coordinator begins with read-only inventory and must prove ticket ownership through labels, mounts, worktree paths, process ancestry and current usage. Names alone are insufficient.

The following always require explicit approval:

- sending a signal to a process not covered by the deterministic supervisor;
- stopping or removing a container;
- removing a network or image;
- any persistent-volume removal, naming every volume and acknowledging data loss.

Global prune, broad process kills, Compose `down`, filesystem deletion, Git cleanup, branch removal and worktree removal are denied.

## Safety model

| Action | Default policy |
| --- | --- |
| Read repository, issue, PR and Project metadata | Allowed through scoped tools |
| Edit application code | Exactly one assigned builder |
| Commit, non-force push, draft PR and evidence | Guarded delivery helper only |
| Post-publication amendment | Guarded helper after exact-head PASS |
| Move ticket to In Review | Guarded helper after exact-head PASS |
| Mark PR ready and merge | Scheduler after verified acceptance and hosted checks |
| Close issue and mark Project Done | Guarded helper after verified merge |
| Force-push, rebase or rewrite history | Denied |
| Delete branch, worktree, evidence or retained resources | Denied unless a separate exact cleanup authority exists |
| Direct GitHub REST, GraphQL or `gh api` | Denied |
| Read environment-secret files | Denied |
| Share OpenCode sessions | Disabled |

## Validation

Validate the installed configuration:

```bash
photography-orchestrator-doctor validate
photography-orchestrator-doctor evaluate
photography-orchestrator-doctor all
```

Validate the supervisor:

```bash
photography-runtime-supervisor doctor
photography-runtime-supervisor status
```

Run source-repository syntax and regression checks:

```bash
jq -e . opencode.json >/dev/null
bash -n bin/opencode-photography-app
PYTHONDONTWRITEBYTECODE=1 python3 -m py_compile \
  bin/photography-ticket-delivery \
  bin/photography-runtime-supervisor
node --check bin/photography-orchestrator-doctor
bin/photography-orchestrator-doctor validate --source
bin/photography-orchestrator-doctor evaluate --source
# Optional OpenCode 2 check against a loopback model
python3 -B tests/check_opencode_profile.py
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
git diff --check
```

GitHub Actions runs the source checks on pushes and pull requests. After
installing, run the doctor to check the resolved local setup.

## Troubleshooting

### OpenCode cannot find the configuration

Confirm that the wrapper exports the expected paths:

```bash
opencode-photography-app debug config
```

Then validate the installed JSON:

```bash
jq -e /home/rohit/.config/opencode/photography-portfolio-platform-app/opencode.json
```

### GitHub or Project reads fail

Check authentication:

```bash
gh auth status
gh auth refresh -h github.com -s project
```

Do not work around authentication failures with direct REST, GraphQL or `gh api` calls.

### A verifier appears stuck

Inspect deterministic state first:

```bash
photography-runtime-supervisor status
photography-runtime-supervisor snapshot
```

Then inspect only the ticket-specific log under `/tmp/opencode/`, the exact verifier PID and descendants, ticket-owned containers, and the retained worktree. A failed Node verifier may already have exited while a shell wrapper remains in an explicit sleep. Do not treat that wrapper as proof that the verifier is still running.

Never use broad `pkill`, `killall`, process-group signaling, global Docker prune, Compose `down`, `git clean`, or worktree deletion. Revalidate PID, start time, command, working directory and ownership immediately before any explicitly approved signal.

### The supervisor reports an alert but does not terminate

This is expected when evidence is incomplete or ambiguous. Check:

- whether the executable verifier remains alive;
- whether terminal success or failure evidence is present;
- whether the log is still changing;
- whether ticket-owned containers are stopped;
- whether PID/start-time and descendant continuity still match;
- whether the linger threshold has elapsed.

Do not weaken the supervisor gates to make an individual run terminate faster.

### A delivery command refuses the worktree

Run it from the application checkout or a registered worktree belonging to the same Git common directory. Confirm:

```bash
git remote -v
git branch --show-current
git status --short
git worktree list
photography-ticket-delivery status --issue <issue-number>
```

Resolve drift rather than bypassing a guard.

## Updating this setup

Keep the installed configuration and this source repository synchronized intentionally:

1. Make or adopt the reviewed setup changes on a dedicated branch.
2. Ensure application-ticket changes and runtime state are not present.
3. Update both configuration files and executable helpers together when their contracts change.
4. Run every validation command above.
5. Inspect the exact diff and scan for credentials.
6. Commit and push a dedicated branch.
7. Open a draft pull request.
8. Merge only after confirming the exact validated head and clean merge state.

Never copy the setup into `photography-portfolio-platform-app` or the planning repository. Never commit `NEXT-TICKET.md`, state files, logs, `node_modules`, Python bytecode or authentication material.

## Further documentation

- [`AGENTS.md`](AGENTS.md) defines global orchestration and safety rules.
- [`WORKFLOW.md`](WORKFLOW.md) documents the operational delivery flow.
- [`agents/`](agents/) contains exact agent permissions and responsibilities.
- [`skills/`](skills/) contains reusable procedures and engineering references.
- [`bin/`](bin/) contains the wrapper, doctor, supervisor and guarded delivery helper.
- [`tests/`](tests/) contains source-level regression tests.

## License and distribution

This setup is tailored to a specific local environment and application repository. No public license or general redistribution grant is provided. Review hard-coded paths, private-repository assumptions and authentication requirements before adapting it elsewhere.
