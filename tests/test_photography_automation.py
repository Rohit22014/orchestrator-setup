from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def load_automation():
    script = Path(__file__).parents[1] / "bin" / "photography-automation"
    loader = importlib.machinery.SourceFileLoader("photography_automation", str(script))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


automation = load_automation()


class QueueTests(unittest.TestCase):
    def test_dependency_section_excludes_consumers_and_other_sections(self):
        body = (
            "## Outcome\nMentions #90\n## Dependencies\n"
            "- #23 (EVENT-02)\n- #35 (ADMIN-02)\n"
            "- #45 consumes the showcase; it does not block this ticket\n"
            "## Scope\nA reference to #4\n"
        )
        self.assertEqual(automation.dependency_numbers(body), [23, 35])

    def test_missing_dependency_metadata_is_not_treated_as_empty(self):
        with self.assertRaises(automation.Blocked):
            automation.dependency_numbers("No metadata")
        self.assertEqual(automation.dependency_numbers("## Dependencies\nNone.\n"), [])

    def test_pr_link_matches_exact_issue(self):
        issue = {"number": 11}
        prs = [
            {"number": 1, "body": "Refs #111"},
            {"number": 2, "body": f"App issue: {automation.GITHUB}/issues/111"},
            {"number": 3, "body": "Refs #11"},
            {"number": 4, "body": "Closes #11", "isCrossRepository": True},
        ]
        self.assertEqual([pr["number"] for pr in automation.related_prs(issue, prs)], [3])

    def test_dependency_ancestry_selects_integration_for_other_lane(self):
        queue = automation.Queue.__new__(automation.Queue)
        queue.heads = {"frontend": "a" * 40, "backend": "b" * 40}
        queue.items = {
            22: {"status": "Done", "integration branch": "backend"},
            23: {"status": "In Progress", "integration branch": "frontend"},
        }
        queue.issues = {
            22: {"number": 22, "title": "[EVENT-01] Publish events", "state": "CLOSED"},
            23: {
                "number": 23, "title": "[EVENT-02] Event editor", "state": "OPEN",
                "author": {"login": automation.delivery.PROJECT_OWNER}, "labels": [],
                "body": "## Dependencies\n- #22",
            },
        }
        queue.merged = [{
            "number": 50, "baseRefName": "backend", "headRefName": "EVENT-01/publish",
            "body": "Refs #22", "mergeCommit": {"oid": "c" * 40},
        }]
        with patch.object(automation, "commit_ancestor", side_effect=[True, False]):
            job = queue.plan()["next"]
        self.assertEqual((job["issue"], job["source"], job["dependencies"]), (23, "backend", [(22, "backend")]))


class AcceptanceTests(unittest.TestCase):
    def test_merge_requires_live_gates_without_owner_prompt(self):
        args = SimpleNamespace(pr=7, base="frontend", issue=11, commit="c" * 40)
        pr = dict(state="OPEN", headRefOid=args.commit, baseRefName=args.base, baseRefOid="a" * 40,
                  isCrossRepository=False, statusCheckRollup=[dict(__typename="CheckRun", name="verify",
                  status="COMPLETED", conclusion="SUCCESS")])
        with (patch.object(automation, "pr_view", return_value=pr),
              patch.object(automation.delivery, "fetch_base", return_value=pr["baseRefOid"]),
              patch.object(automation, "commit_ancestor", return_value=True),
              patch.object(automation.delivery, "require_owner_confirmation") as ask):
            automation.gate_automatic_merge(args)
            ask.assert_not_called()
            for field, value in [("reviewDecision", "REVIEW_REQUIRED"), ("reviewDecision", "CHANGES_REQUESTED"),
                                 ("headRefOid", "b"*40), ("baseRefOid", "f"*40), ("isCrossRepository", True),
                                 ("state", "CLOSED"), ("statusCheckRollup", [])]:
                with self.subTest(field=field), patch.dict(pr, {field: value}), self.assertRaises(automation.Blocked):
                    automation.gate_automatic_merge(args)

    def test_verify_job_must_succeed_on_same_repository_pr(self):
        pr = {
            "isCrossRepository": False,
            "statusCheckRollup": [{
                "__typename": "CheckRun", "name": "verify",
                "status": "COMPLETED", "conclusion": "SUCCESS",
            }],
        }
        automation.require_green(pr)
        pr["statusCheckRollup"][0]["conclusion"] = "SKIPPED"
        with self.assertRaisesRegex(automation.Blocked, "verify job"):
            automation.require_green(pr)

    def test_legacy_approval_is_invalid_for_a_changed_pr_head(self):
        approval = automation.APPROVED_INTEGRATION
        pr = {
            "number": approval["pr"], "isCrossRepository": False,
            "headRefOid": "0" * 40, "baseRefName": approval["base"],
            "headRefName": approval["branch"],
            "url": f"{automation.GITHUB}/pull/{approval['pr']}",
        }
        with self.assertRaisesRegex(automation.Blocked, "approved head changed"):
            automation.require_pr(pr, approval["pr"], approval["branch"], approval["base"], approval["head"])


REVIEW_ISSUE = {"title": "[TEST-01] Update layout", "body": "## Acceptance criteria\n- Retain the title"}


def passing_review(prompt):
    template = json.loads(prompt.split("placeholders.\n")[1].split("\n")[0])
    template["coverage"] = dict.fromkeys(template["coverage"], "Inspected fixture title")
    template["checks"] = [{"command": "inspect title", "result": "matches"}]
    return json.dumps(template)


class IntegrationTests(unittest.TestCase):
    def test_integration_uses_both_parents_and_recovers_reviewed_staging(self):
        def command(root, *args):
            return subprocess.run(
                ["git", "-C", str(root), *args], check=True,
                capture_output=True, text=True,
            ).stdout.strip()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            command(root, "init", "-b", "frontend")
            command(root, "config", "user.name", "Integration Test")
            command(root, "config", "user.email", "integration@example.test")
            (root / "contract.txt").write_text("baseline\n")
            command(root, "add", "contract.txt")
            command(root, "commit", "-m", "Record baseline")
            command(root, "switch", "-c", "backend")
            (root / "contract.txt").write_text("backend contract\n")
            command(root, "commit", "-am", "Backend work")
            source = command(root, "rev-parse", "HEAD")
            command(root, "switch", "frontend")
            (root / "contract.txt").write_text("frontend contract\n")
            command(root, "commit", "-am", "Frontend work")
            base = command(root, "rev-parse", "HEAD")
            job = {
                "ticket": "EVENT-02", "issue": 23, "base": "frontend",
                "source": "backend", "head": base, "source_head": source,
            }
            spec = automation.integration_identity(job)
            snapshots = []

            def review(path, prompt, job, stage, **options):
                if not options.get("writing"):
                    return passing_review(prompt)
                self.assertIn("one writing builder", prompt)
                (path / "contract.txt").write_text("frontend and backend contract\n")
                evidence = path / spec["evidence"]
                evidence.parent.mkdir(parents=True)
                evidence.write_text(f"{base}\n{source}\nAUTOMATION_INTEGRATION_READY\n")

            def save():
                snapshots.append(dict(spec))
                if spec.get("accepted_tree"):
                    raise InterruptedError("simulate stop after the accepted tree is recorded")

            with (
                patch.object(automation.delivery, "APP_REPO", root),
                patch.object(automation, "local_state", return_value=root / ".git"),
                patch.object(automation.delivery, "issue_data", return_value=REVIEW_ISSUE),
                patch.object(automation.delivery, "project_item", return_value={"integration branch": "frontend"}),
                patch.object(automation, "launch_agent", side_effect=review) as model,
            ):
                with self.assertRaises(InterruptedError):
                    automation.prepare_integration(job, spec, root, save)
                self.assertTrue(snapshots[-1]["accepted_tree"])
                head = automation.prepare_integration(job, spec, root, lambda: None)
                self.assertEqual(model.call_count, 5)  # one writer and four independent reviewers, even on resume
            self.assertEqual(command(root, "show", "-s", "--format=%P", head).split(), [base, source])
            self.assertEqual(command(root, "status", "--short"), "")
            self.assertEqual((root / "contract.txt").read_text(), "frontend and backend contract\n")


class FollowupTests(unittest.TestCase):
    def test_same_finding_keeps_same_identity_across_retries(self):
        ticket, marker = automation.followup_identity(23, "missing-alt-text-error")
        self.assertRegex(ticket, r"^AUTO-\d+$")
        self.assertEqual(automation.followup_identity(23, "missing-alt-text-error"), (ticket, marker))
        self.assertNotEqual(automation.followup_identity(24, "missing-alt-text-error"), (ticket, marker))

    def test_followup_manifest_requires_concrete_evidence_and_unambiguous_revisit(self):
        entry = {
            "key": "missing-alt-text-error", "title": "Show alt-text error",
            "outcome": "Announce a revision conflict", "base": "frontend",
            "evidence": "Reproduced with the stale-revision fixture at the accepted head.",
            "criteria": ["Screen readers announce the revision conflict."], "revisit": 98,
        }
        self.assertEqual(automation.parse_followups(json.dumps([entry])), [entry])
        with self.assertRaises(automation.Blocked):
            automation.parse_followups(json.dumps([entry, entry]))
        with self.assertRaises(automation.Blocked):
            automation.parse_followups(json.dumps([{**entry, "revisit": True}]))


class RecoveryTests(unittest.TestCase):
    def test_queue_does_not_count_pending_hosted_checks_as_failed(self):
        pr = {
            "isCrossRepository": False,
            "statusCheckRollup": [{
                "__typename": "CheckRun", "name": "verify",
                "status": "IN_PROGRESS", "conclusion": None,
            }],
        }
        with self.assertRaises(automation.Waiting):
            automation.require_green(pr)

@patch.dict(os.environ, {"PHOTOGRAPHY_DISCORD_MODE": "all"})
class DiscordBotTests(unittest.TestCase):
    channel = "123456789012345678"
    guild = "123456789012345680"
    token = "example.bot-token.for-test"

    def response(self, message):
        handle = unittest.mock.MagicMock()
        handle.__enter__.return_value = handle
        handle.status = 200
        handle.read.return_value = json.dumps(message).encode()
        return handle

    def channel_data(self, **overrides):
        return {"id": self.channel, "type": 0, "name": "photography-automation",
                "guild_id": self.guild, **overrides}

    def message(self):
        return self.response({"id": "123456789012345679", "channel_id": self.channel})

    def test_post_resolves_the_named_channel_in_the_configured_server(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = automation.DiscordDestination(token=self.token, guild=self.guild)
            progress = automation.Progress(Path(directory), destination)
            with patch.object(automation.urllib.request, "build_opener") as build:
                opener = build.return_value
                opener.open.side_effect = [
                    self.response([self.channel_data(name="general"), self.channel_data()]),
                    self.message(),
                ]
                progress.event("merged:23", "Merged @everyone")
                get, post = [record.args[0] for record in opener.open.call_args_list]
                self.assertEqual(get.get_method(), "GET")
                self.assertEqual(get.full_url, f"https://discord.com/api/v10/guilds/{self.guild}/channels")
                self.assertEqual(post.get_method(), "POST")
                self.assertEqual(post.full_url, f"https://discord.com/api/v10/channels/{self.channel}/messages")
                self.assertEqual(post.get_header("Authorization"), f"Bot {self.token}")
                payload = json.loads(post.data)
                self.assertEqual(payload["allowed_mentions"], {"parse": []})
                self.assertTrue(payload["enforce_nonce"])
                self.assertEqual(len(payload["nonce"]), 24)
                self.assertEqual(payload["nonce"], json.loads(destination.request("merged:23", "retry").data)["nonce"])
                self.assertEqual(progress.data, {"sent": ["merged:23"], "pending": {}})
                self.assertNotIn(self.token, progress.path.read_text())

    def test_channel_id_does_not_send_to_a_renamed_channel(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = automation.DiscordDestination(token=self.token, channel=self.channel)
            progress = automation.Progress(Path(directory), destination)
            with patch.object(automation.urllib.request, "build_opener") as build:
                opener = build.return_value
                opener.open.return_value = self.response(self.channel_data(name="general"))
                progress.event("merged:23", "Merged ticket 23")
                opener.open.assert_called_once()
                self.assertEqual(opener.open.call_args.args[0].get_method(), "GET")
            self.assertEqual(progress.data["pending"], {"merged:23": "Merged ticket 23"})

    def test_similarly_named_channels_and_duplicate_text_channels_do_not_receive_posts(self):
        for channels in (
            [self.channel_data(name="photography-automation-test")],
            [self.channel_data(), self.channel_data(id="123456789012345681")],
        ):
            with self.subTest(channels=channels):
                destination = automation.DiscordDestination(token=self.token, guild=self.guild)
                opener = unittest.mock.Mock()
                opener.open.return_value = self.response(channels)
                with self.assertRaisesRegex(automation.Blocked, "one matching text channel"):
                    destination.resolve(opener)
                opener.open.assert_called_once()

    def test_rate_limit_retains_messages_and_waits_until_retry_after(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = automation.DiscordDestination(token=self.token, channel=self.channel)
            progress = automation.Progress(Path(directory), destination)
            error = automation.urllib.error.HTTPError(
                f"https://discord.com/api/v10/channels/{self.channel}/messages", 429,
                "Rate limited", {"Retry-After": "120"}, None,
            )
            with (
                patch.object(automation.urllib.request, "build_opener") as build,
                patch.object(automation.time, "time", return_value=1000),
            ):
                build.return_value.open.side_effect = [self.response(self.channel_data()), error]
                progress.event("first", "First milestone")
                progress.event("second", "Second milestone")
                self.assertEqual(build.return_value.open.call_count, 2)
            self.assertEqual(progress.data["retry_at"], 1120)
            self.assertEqual(len(progress.data["pending"]), 2)

    def test_lost_response_is_retried_with_the_original_nonce(self):
        with tempfile.TemporaryDirectory() as directory:
            first = automation.DiscordDestination(token=self.token, channel=self.channel)
            root = Path(directory)
            with patch.object(automation.urllib.request, "build_opener") as build:
                opener = build.return_value
                opener.open.side_effect = [
                    self.response(self.channel_data()), automation.urllib.error.URLError("disconnected"),
                ]
                progress = automation.Progress(root, first)
                progress.event("verified", "Verified")
                self.assertEqual(progress.data["pending"], {"verified": "Verified"})
                nonce = json.loads(opener.open.call_args.args[0].data)["nonce"]
            second = automation.DiscordDestination(token=self.token, channel=self.channel)
            with patch.object(automation.urllib.request, "build_opener") as build:
                opener = build.return_value
                opener.open.side_effect = [self.response(self.channel_data()), self.message()]
                progress = automation.Progress(root, second)
                progress.send()
                progress.event("verified", "Verified")
                self.assertEqual(opener.open.call_count, 2)
                self.assertEqual(json.loads(opener.open.call_args.args[0].data)["nonce"], nonce)
                self.assertEqual(progress.data, {"sent": ["verified"], "pending": {}})

    def test_bot_token_is_loaded_from_a_private_credential(self):
        with tempfile.TemporaryDirectory() as directory:
            token = Path(directory) / "discord-bot-token"
            token.write_text(self.token)
            token.chmod(0o600)
            (token.parent / "discord-guild-id").write_text(self.guild + "\n")
            args = SimpleNamespace(discord_token_file=None, discord_channel_id=None, discord_guild_id=None)
            with patch.dict(automation.os.environ, {"CREDENTIALS_DIRECTORY": directory}):
                self.assertEqual(automation.discord_destination(args).guild, self.guild)
                token.chmod(0o644)
                with self.assertRaisesRegex(automation.Blocked, "private readable file"):
                    automation.discord_destination(args)


class HostedRetryTests(unittest.TestCase):
    head = "b" * 40
    url = f"{automation.GITHUB}/actions/runs/400"

    def pr(self):
        return {
            "number": 112, "isCrossRepository": False, "state": "OPEN",
            "url": f"{automation.GITHUB}/pull/112",
            "baseRefName": "frontend", "headRefName": "EVENT-02/event-editor",
            "headRefOid": self.head,
            "statusCheckRollup": [{
                "__typename": "CheckRun", "name": "verify",
                "status": "COMPLETED", "conclusion": "FAILURE",
                "workflowName": automation.VERIFY_WORKFLOW,
                "detailsUrl": f"{self.url}/job/512",
            }],
        }

    def run_info(self, attempt):
        return {
            "attempt": attempt, "databaseId": 400, "event": "pull_request",
            "headBranch": self.pr()["headRefName"], "headSha": self.head, "url": self.url,
            "status": "completed", "conclusion": "failure", "workflowName": automation.VERIFY_WORKFLOW,
        }

    def test_reruns_only_the_first_failure_at_the_verified_oid(self):
        progress = unittest.mock.Mock()
        with (
            patch.object(automation, "github_json", return_value=self.run_info(1)) as lookup,
            patch.object(automation, "pr_view", return_value=self.pr()),
            patch.object(automation, "gh") as gh,
        ):
            with self.assertRaises(automation.Waiting):
                automation.wait_for_verification(self.pr(), progress)
            gh.assert_called_once_with("run", "rerun", "400", "--repo", automation.APP, "--failed")
            self.assertEqual(lookup.call_args.args, ("run", "view", "400"))
        progress.event.assert_called_once()

    def test_exact_run_can_resolve_a_stale_pending_verify_rollup(self):
        pr = self.pr()
        pr["statusCheckRollup"][0].update(status="IN_PROGRESS", conclusion=None)
        with patch.object(automation, "application_workflow", return_value={
            "status": "completed", "conclusion": "success",
        }):
            automation.require_green(pr)
            pr["statusCheckRollup"].append({
                "__typename": "CheckRun", "name": "other required check",
                "status": "IN_PROGRESS", "conclusion": None,
            })
            with self.assertRaises(automation.Waiting):
                automation.require_green(pr)

    def test_repeat_failure_and_mismatched_sha_never_trigger_rerun(self):
        pr = self.pr()
        with (
            patch.object(automation, "github_json", return_value=self.run_info(2)) as lookup,
            patch.object(automation, "gh") as gh,
        ):
            self.assertEqual(automation.wait_for_verification(pr, unittest.mock.Mock())["attempt"], 2)
            lookup.return_value["headSha"] = "0" * 40
            with self.assertRaisesRegex(automation.Blocked, "does not match"):
                automation.wait_for_verification(pr, unittest.mock.Mock())
            gh.assert_not_called()


class ParkedTicketTests(unittest.TestCase):
    def test_completed_hosted_check_can_resume_the_claimed_worktree(self):
        job = {"issue": 23, "ticket": "EVENT-02", "base": "frontend", "head": "b" * 40}
        working = {"job": job, "worktree_claimed": True, "worktree_path": "/app/tmp/EVENT-02",
                   "watch_pr": {"number": 112, "head": "a" * 40}, "attempts": 2}
        issue = {"updatedAt": "same"}
        state = {"active": working, "parked": {}}
        automation.park_issue(state, issue, watch=True)
        self.assertIsNone(state["active"])
        branch = "EVENT-02/event-editor"
        queue = SimpleNamespace(
            issues={23: {**issue, "state": "OPEN", "title": "[EVENT-02] Event editor"}},
            items={23: {"status": "In Review", "integration branch": "frontend"}},
            heads={"frontend": "b" * 40}, merged=[],
            open=[{"number": 112, "headRefOid": "a" * 40, "headRefName": branch,
                   "baseRefName": "frontend", "isCrossRepository": False}],
        )
        attestation = {"issue": 23, "ticket": "EVENT-02", "base": "frontend", "phase": "IN_REVIEW",
                       "pull_request_number": 112, "publication_commit": "a" * 40, "branch": branch}
        with (
            patch.object(automation, "ready_parked_pr", return_value=True),
            patch.object(automation, "commit_ancestor", return_value=True),
            patch.object(automation, "read_attestation", return_value=attestation),
        ):
            automation.wake_parked(state, queue)
        automation.activate_job(state, job)
        self.assertTrue(state["active"]["worktree_claimed"])
        self.assertEqual(state["active"]["worktree_path"], "/app/tmp/EVENT-02")
        self.assertEqual(state["active"]["attempts"], 0)



class LaneHandoffTests(unittest.TestCase):
    def test_external_integration_unblocks_dependent_ticket_without_touching_its_issue(self):
        target, source, merged = "a" * 40, "b" * 40, "c" * 40
        dependency = "d" * 40
        queue = automation.Queue.__new__(automation.Queue)
        queue.heads = {"frontend": target, "backend": source}
        queue.items = {
            23: {"status": "In Progress", "integration branch": "frontend"},
            42: {"status": "Todo", "integration branch": "backend"},
            104: {"status": "Done", "integration branch": "backend"},
        }
        owner = {"login": automation.delivery.PROJECT_OWNER}
        queue.issues = {
            23: {
                "number": 23, "title": "[EVENT-02] Event editor", "state": "OPEN",
                "author": owner, "labels": [], "updatedAt": "unchanged",
                "body": "## Dependencies\n- #104",
            },
            42: {
                "number": 42, "title": "[QA-01] Backend tests", "state": "OPEN",
                "author": owner, "labels": [], "updatedAt": "unchanged",
                "body": "## Dependencies\nNone.",
            },
            104: {"number": 104, "title": "[BUG-02] Backend repair", "state": "CLOSED"},
        }
        queue.merged = [{
            "number": 105, "baseRefName": "backend", "headRefName": "BUG-02/repair",
            "body": "Refs #104", "mergeCommit": {"oid": dependency}, "isCrossRepository": False,
        }]
        queue.open = [{
            "number": 112, "baseRefName": "frontend", "headRefName": "INTEGRATION/backend-into-frontend-for-event-02",
            "headRefOid": "e" * 40, "isCrossRepository": False,
        }]
        executed = []

        def run_ticket(job, scheduler, save, progress):
            executed.append(job)
            queue.issues[job["issue"]]["state"] = "CLOSED"

        with tempfile.TemporaryDirectory() as directory:
            progress = unittest.mock.Mock()
            root = Path(directory)
            with (
                patch.object(automation, "local_state", return_value=root),
                patch.object(automation, "complete_approved_integration"),
                patch.object(automation, "Queue", return_value=queue),
                patch.object(automation, "commit_ancestor", side_effect=lambda commit, ref: (
                    commit == dependency and ref in {source, merged}
                )),
                patch.object(automation, "run_ticket", side_effect=run_ticket),
                patch.object(automation, "integration_pr") as integration_pr,
            ):
                automation.run_next(progress)
                state = automation.read_json(root / "scheduler.json", {})
                self.assertEqual(state["parked"]["23"]["active"]["blocking_integration"]["number"], 112)
                automation.run_next(progress)
                self.assertEqual([job["issue"] for job in executed], [42])
                queue.open.clear()
                queue.heads["frontend"] = merged
                automation.run_next(progress)
                integration_pr.assert_not_called()
            self.assertEqual([job["issue"] for job in executed], [42, 23])
            self.assertEqual(executed[-1]["head"], merged)
            self.assertNotIn("source", executed[-1])
            self.assertEqual(queue.issues[23]["updatedAt"], "unchanged")

    def test_published_integration_with_unrecorded_pr_keeps_its_exact_worktree(self):
        job = {
            "issue": 23, "ticket": "EVENT-02", "base": "frontend", "source": "backend",
            "head": "a" * 40, "source_head": "b" * 40,
        }
        integration = automation.integration_identity(job)
        active = {"job": job, "integration": integration}
        queue = SimpleNamespace(
            heads={"frontend": job["head"], "backend": "c" * 40},
            open=[{"headRefName": integration["branch"], "isCrossRepository": False}],
            merged=[],
        )
        self.assertFalse(automation.integration_input_changed(queue, active))
        queue.open.clear()
        self.assertTrue(automation.integration_input_changed(queue, active))



class MergeReconciliationTests(unittest.TestCase):
    def make_queue(self, head, *, second_head=None):
        queue = automation.Queue.__new__(automation.Queue)
        queue.heads = {"frontend": "a" * 40}
        queue.issues = {}
        queue.items = {}
        queue.open = []
        queue.merged = []
        owner = {"login": automation.delivery.PROJECT_OWNER}
        for issue, pr, ticket, commit in ((23, 113, "EVENT-02", head), (35, 114, "ADMIN-02", second_head)):
            if not commit:
                continue
            queue.issues[issue] = {
                "number": issue, "title": f"[{ticket}] Implementation",
                "state": "OPEN", "updatedAt": "unchanged", "author": owner,
            }
            queue.items[issue] = {"status": "In Review", "integration branch": "frontend"}
            queue.open.append({
                "number": pr, "headRefName": f"{ticket}/automated-delivery",
                "baseRefName": "frontend", "headRefOid": commit, "isCrossRepository": False,
                "url": f"{automation.GITHUB}/pull/{pr}",
            })
        return queue

    def attestation(self, job, pr):
        return {
            "issue": job["issue"], "ticket": job["ticket"], "base": job["base"],
            "phase": "IN_REVIEW", "pull_request_number": pr["number"],
            "publication_commit": pr["headRefOid"], "branch": pr["headRefName"],
        }

    def test_new_attestation_replaces_parked_watch_before_checking_green(self):
        queue = self.make_queue("b" * 40)
        pr = queue.open[0]
        state = {"active": None, "parked": {"23": {
            "updated": "unchanged",
            "watch_pr": {"number": 113, "head": "c" * 40},
            "active": {
                "job": {"issue": 23, "ticket": "EVENT-02", "base": "frontend"},
                "ci_repair": {"head": "c" * 40},
            },
        }}}
        with (
            patch.object(automation, "read_attestation", side_effect=lambda job: self.attestation(job, pr)),
            patch.object(automation, "ready_parked_pr", return_value=True) as ready,
            patch.object(automation, "commit_ancestor", return_value=True),
        ):
            automation.wake_parked(state, queue)
        ready.assert_called_once_with({"number": 113, "head": "b" * 40})
        self.assertNotIn("23", state["parked"])
        self.assertNotIn("ci_repair", state["resume"]["23"])

    def test_green_unattested_pr_does_not_replace_watch(self):
        queue = self.make_queue("b" * 40)
        pr = {**queue.open[0], "headRefOid": "c" * 40}
        entry = {"updated": "unchanged", "watch_pr": {"number": 113, "head": "c" * 40}}
        state = {"active": None, "parked": {"23": entry}}
        with (
            patch.object(automation, "read_attestation", side_effect=lambda job: self.attestation(job, pr)),
            patch.object(automation, "ready_parked_pr") as ready,
        ):
            automation.wake_parked(state, queue)
        ready.assert_not_called()
        self.assertIn("23", state["parked"])

    def test_ready_merge_preempts_suspended_ticket_and_rechecks_sibling_base(self):
        queue = self.make_queue("b" * 40, second_head="c" * 40)
        by_number = {pr["number"]: pr for pr in queue.open}
        active = {"job": {"issue": 36, "ticket": "SEO-01", "base": "frontend", "head": "a" * 40},
                  "attempts": 1, "worktree_claimed": True}
        state = {"active": active, "parked": {}}
        progress = unittest.mock.Mock()
        with (
            patch.object(automation, "read_attestation", side_effect=lambda job: self.attestation(
                job, by_number[{23: 113, 35: 114}[job["issue"]]],
            )),
            patch.object(automation, "pr_view", side_effect=by_number.__getitem__),
            patch.object(automation, "gate_automatic_merge") as gate,
        ):
            first = automation.choose_reviewed_merge(queue, state, progress)
            self.assertEqual(first["issue"], 23)
            queue.items[23]["status"] = "Done"
            queue.issues[23]["state"] = "CLOSED"
            queue.heads["frontend"] = "d" * 40
            gate.side_effect = automation.Blocked("The integration base advanced after acceptance")
            self.assertIsNone(automation.choose_reviewed_merge(queue, state, progress))
        self.assertIn("base advanced", progress.event.call_args.args[1])



class CIRecoveryRoutingTests(unittest.TestCase):
    workflow = {
        "databaseId": 400, "attempt": 2, "url": f"{automation.GITHUB}/actions/runs/400",
        "headSha": "b" * 40,
    }
    job = {"issue": 23, "ticket": "EVENT-02", "base": "frontend", "head": "a" * 40}
    attestation = {"pull_request_number": 113, "publication_commit": "b" * 40}

    def test_routes_shared_advisory_to_one_maintenance_ticket_and_parks_writer(self):
        active, save, progress = {}, unittest.mock.Mock(), unittest.mock.Mock()
        with (
            patch.object(automation, "shared_audit_findings", return_value=("a" * 40, "c" * 40, ["next (42)"])),
            patch.object(automation, "dependency_incident", return_value=140) as incident,
        ):
            with self.assertRaises(automation.DependencyMaintenancePending):
                automation.route_hosted_failure(
                    self.job, self.attestation, self.workflow, ["verify: Audit production dependencies"],
                    active, save, progress,
                )
        incident.assert_called_once()
        save.assert_called_once()
        self.assertEqual(active["dependency_incident"], {"issue": 140, "base": "a" * 40})
        self.assertIn("/issues/140", progress.event.call_args.args[1])
        state = {"parked": {"23": {"active": {**active, "job": self.job}}}}
        self.assertEqual(automation.pending_lane_incident(state, {**self.job, "issue": 35}), active["dependency_incident"])
        self.assertIsNone(automation.pending_lane_incident(state, {**self.job, "issue": 140}))
        self.assertIsNone(automation.pending_lane_incident(state, {**self.job, "issue": 35, "base": "backend"}))

    def test_credential_or_toolchain_failure_never_commissions_a_dependency_change(self):
        progress = unittest.mock.Mock()
        with patch.object(automation, "dependency_incident") as incident:
            with self.assertRaisesRegex(automation.HostedFailure, "credentials"):
                automation.route_hosted_failure(
                    self.job, self.attestation, self.workflow, ["verify: Clean install"],
                    {}, unittest.mock.Mock(), progress,
                )
            incident.assert_not_called()
        self.assertIn("CI preflight", progress.event.call_args.args[1])

    def test_exact_head_and_current_lane_advisory_overlap_is_required(self):
        base, candidate = {"package.json": "a" * 40, "package-lock.json": "c" * 40}, {
            "package.json": "a" * 40, "package-lock.json": "d" * 40,
        }
        engines = {"node": "22.22.0", "npm": "11.12.1"}
        with (
            patch.object(automation.delivery, "fetch_base", return_value="a" * 40),
            patch.object(automation, "audit_input_files", side_effect=[base, candidate]),
            patch.object(automation, "git", return_value=json.dumps({"engines": engines})),
            patch.object(automation, "audit_at_commit", side_effect=[
                {"next (42)", "only-in-head (2)"}, {"next (42)", "only-in-base (3)"},
            ]) as audit,
        ):
            baseline, lock_oid, shared = automation.shared_audit_findings(
                self.job, self.attestation, ["verify: Audit production dependencies"],
            )
        self.assertEqual((baseline, lock_oid, shared), ("a" * 40, "c" * 40, ["next (42)"]))
        self.assertEqual(
            [record.kwargs for record in audit.call_args_list],
            [{"production": True, "engines": engines}] * 2,
        )

    def test_two_draft_failures_reuse_the_same_lane_lockfile_incident(self):
        created = {}
        def create(*args):
            title, body = args[args.index("--title") + 1], args[args.index("--body") + 1]
            created[body.splitlines()[0]] = {"number": 140, "title": title, "state": "OPEN"}

        with (
            patch.object(automation, "issue_by_marker", side_effect=created.get),
            patch.object(automation, "gh", side_effect=create) as gh,
            patch.object(automation, "project_base") as add,
            patch.object(automation, "add_managed_comment") as comment,
        ):
            for issue, pr in ((23, 113), (35, 114)):
                self.assertEqual(automation.dependency_incident(
                    {**self.job, "issue": issue}, {**self.attestation, "pull_request_number": pr},
                    self.workflow, "a" * 40, "c" * 40, ["next (42)"],
                ), 140)
        gh.assert_called_once()
        self.assertEqual(add.call_count, 2)
        self.assertEqual(comment.call_count, 4)

    def test_advisory_normalization_keeps_high_findings_and_rejects_registry_errors(self):
        report = {"vulnerabilities": {
            "next": {"severity": "critical", "via": [
                {"source": 10, "severity": "critical"}, {"source": 11, "severity": "moderate"},
            ]},
            "eslint": {"severity": "moderate", "via": [{"source": 12, "severity": "moderate"}]},
        }}
        self.assertEqual(automation.audit_findings(report), {"next (10)"})
        with self.assertRaises(automation.HostedFailure):
            automation.audit_findings({"error": "registry unavailable"})

    def test_ticket_repair_delegates_to_the_specialist_before_building(self):
        attestation = {"paths": ["apps/web"], "evidence": "docs/acceptance.md"}
        repair = {"head": self.workflow["headSha"], "url": self.workflow["url"], "steps": ["verify: Verify"]}
        self.assertIn("platform-architect using photo-ci-recovery", automation.repair_prompt(self.job, attestation, repair))
        self.assertIn("platform-architect using photo-ci-recovery", automation.job_prompt({**self.job, "ticket": "DEP-140"}, {}))



class BaseAdvanceSchedulingTests(unittest.TestCase):
    def test_stale_parked_draft_wakes_once_when_the_lane_advances(self):
        queue = SimpleNamespace(
            issues={36: {"number": 36, "title": "[SEO-01] Metadata", "state": "OPEN", "updatedAt": "same"}},
            items={36: {"status": "In Review", "integration branch": "frontend"}},
            heads={"frontend": "b" * 40}, merged=[],
            open=[{"number": 117, "headRefOid": "a" * 40, "baseRefName": "frontend",
                   "headRefName": "SEO-01/metadata", "isCrossRepository": False}],
        )
        attestation = {
            "issue": 36, "ticket": "SEO-01", "base": "frontend", "phase": "IN_REVIEW",
            "publication_commit": "a" * 40, "pull_request_number": 117, "branch": "SEO-01/metadata",
        }
        active = {"job": {"issue": 36, "ticket": "SEO-01", "base": "frontend"}}
        original = {"updated": "same", "active": active}
        scheduler = {"active": None, "parked": {"36": original}}
        with (
            patch.object(automation, "read_attestation", return_value=attestation),
            patch.object(automation, "commit_ancestor", return_value=False),
        ):
            automation.wake_parked(scheduler, queue)
            self.assertIn("36", scheduler["resume"])
            self.assertNotIn("36", scheduler["parked"])
            active["attempted_base"] = queue.heads["frontend"]
            scheduler["parked"]["36"] = original
            automation.wake_parked(scheduler, queue)
            self.assertIn("36", scheduler["parked"])

    def test_duplicate_project_auto_add_waits_for_visibility_and_metadata(self):
        project = {"project_id": "project", "status_field_id": "status", "status_options": {"Todo": "todo"}}
        fields = {"fields": [{"name": "Integration branch", "id": "lane", "type": "ProjectV2Field"}]}
        item = {"id": "item", "status": "Todo"}
        visible = {**item, "integration branch": "frontend"}
        with (
            patch.object(automation.delivery, "project_metadata", return_value=project),
            patch.object(automation.delivery, "project_read", return_value=fields),
            patch.object(automation, "project_issues", side_effect=[
                {}, {}, {36: item}, {36: item}, {36: visible}, {36: visible},
            ]),
            patch.object(automation.time, "sleep") as pause,
            patch.object(automation, "gh", side_effect=[
                automation.delivery.DeliveryError("Issue already in the project"), "",
            ]) as gh,
        ):
            automation.project_base(36, "frontend")
        self.assertEqual([call.args[1] for call in gh.call_args_list], ["item-add", "item-edit"])
        self.assertEqual([call.args[0] for call in pause.call_args_list], [1, 1])



class BaseAdvanceADRScopeTests(unittest.TestCase):
    adr = "docs/adr/0051-public-search-metadata-and-removed-content.md"
    index = "docs/adr/README.md"
    receipt = "docs/acceptance/SEO-01-BASE-acceptance.md"

    def spec(self):
        return {"head": "a" * 40, "source_head": "b" * 40, "base_advance": True, "evidence": self.receipt}

    def write_candidate(self, root, spec, *, approved_paths=None, target=None):
        for name, contents in (
            (self.adr, "# 0051. Search metadata\n"),
            (self.index, f"# Decisions\n\n- [{Path(self.adr).name}]({Path(self.adr).name})\n"),
        ):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents)
        receipt = root / self.receipt
        receipt.parent.mkdir(parents=True, exist_ok=True)
        proof = f"{spec['head']}\n{spec['source_head']}\nAUTOMATION_INTEGRATION_READY\n"
        if spec.get("review_attempt"):
            proof += f"AUTOMATION_REVIEW_ATTEMPT: {spec['review_attempt']}\nDELIVERY_EVIDENCE_REVIEW: PASS\n"
        if approved_paths is not None:
            decision = {
                "reviewer": "platform-architect", "decision": "APPROVED",
                "published_head": spec["head"], "target_head": target or spec["source_head"],
                "files": [{"path": name, "reason": "Records the reconciled acceptance criteria."}
                          for name in approved_paths],
            }
            proof += "BASE_ADVANCE_ADR_REVIEW\n~~~json\n" + json.dumps(decision) + "\n~~~\n"
        receipt.write_text(proof)

    def test_exact_review_allows_new_adr_and_index_after_staging_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = self.spec()
            self.write_candidate(root, spec, approved_paths=[self.adr, self.index])
            outputs = [self.index + "\0", self.adr + "\0" + self.receipt + "\0", "", ""]
            with (
                patch.object(automation.delivery, "APP_REPO", root),
                patch.object(automation, "allowed_integration_paths", return_value=set()),
                patch.object(automation, "git", side_effect=outputs + ["", "", "", ""]),
            ):
                paths = automation.integration_overlays(spec)
                self.assertEqual(paths, sorted([self.adr, self.index, self.receipt]))
                self.assertEqual(automation.integration_overlays(spec, reviewed_paths=paths), [])


    def test_retained_merge_can_resume_after_adr_scope_review(self):
        def command(root, *args):
            return subprocess.run(
                ["git", "-C", str(root), *args], check=True,
                capture_output=True, text=True,
            ).stdout.strip()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            command(root, "init", "-b", "frontend")
            command(root, "config", "user.name", "Integration Test")
            command(root, "config", "user.email", "integration@example.test")
            (root / self.index).parent.mkdir(parents=True)
            (root / self.index).write_text("# Decisions\n")
            command(root, "add", ".")
            command(root, "commit", "-m", "Record common base")
            command(root, "switch", "-c", "SEO-01/metadata")
            (root / "ticket.txt").write_text("SEO implementation\n")
            original = "docs/acceptance/SEO-01-ACCEPTANCE-EVIDENCE.md"
            (root / original).parent.mkdir(parents=True)
            (root / original).write_text("Original acceptance\n")
            command(root, "add", ".")
            command(root, "commit", "-m", "seo-01: publish implementation")
            previous = command(root, "rev-parse", "HEAD")
            command(root, "switch", "frontend")
            (root / "upstream.txt").write_text("New frontend base\n")
            command(root, "add", ".")
            command(root, "commit", "-m", "Record new frontend base")
            target = command(root, "rev-parse", "HEAD")
            command(root, "switch", "-c", "BASE-ADVANCE/seo-01", previous)
            spec = {**self.spec(), "head": previous, "source_head": target, "pr": 117, "original_evidence": original}
            job = {"ticket": "SEO-01", "issue": 36, "base": "frontend"}

            def review_without_scope(path, prompt, job, stage, **options):
                if not options.get("writing"):
                    return passing_review(prompt)
                self.assertIn("BASE_ADVANCE_ADR_REVIEW", prompt)
                self.write_candidate(path, spec)

            def review_with_scope(path, prompt, job, stage, **options):
                if not options.get("writing"):
                    return passing_review(prompt)
                self.assertTrue((path / self.adr).is_file())
                self.assertTrue((path / self.receipt).is_file())
                self.write_candidate(path, spec, approved_paths=[self.adr, self.index])

            with (
                patch.object(automation.delivery, "APP_REPO", root),
                patch.object(automation, "local_state", return_value=root / ".git"),
                patch.object(automation.delivery, "issue_data", return_value=REVIEW_ISSUE),
                patch.object(automation.delivery, "project_item", return_value={"integration branch": "frontend"}),
                patch.object(automation, "launch_agent", side_effect=review_without_scope) as model,
            ):
                with self.assertRaisesRegex(automation.Blocked, "explicitly approve"):
                    automation.prepare_integration(job, spec, root, lambda: None)
                self.assertEqual(command(root, "rev-parse", "HEAD"), previous)
                self.assertEqual(command(root, "rev-parse", "MERGE_HEAD"), target)
                self.assertNotIn("accepted_tree", spec)
                model.side_effect = review_with_scope
                candidate = automation.prepare_integration(job, spec, root, lambda: None)
                self.assertEqual(model.call_count, 6)  # two writer attempts plus four independent reviewers
            self.assertEqual(command(root, "show", "-s", "--format=%P", candidate).split(), [previous, target])
            self.assertEqual(command(root, "show", f"{candidate}:{self.adr}"), "# 0051. Search metadata")
            self.assertEqual(command(root, "status", "--short"), "")

    def test_rejects_missing_stale_or_partial_approval_and_unrelated_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = self.spec()
            outside = {self.adr, self.index}
            with patch.object(automation.delivery, "APP_REPO", root):
                self.write_candidate(root, spec)
                with self.assertRaisesRegex(automation.Blocked, "explicitly approve"):
                    automation.validate_base_advance_adr_scope(spec, outside, outside)
                self.write_candidate(root, spec, approved_paths=outside, target="c" * 40)
                with self.assertRaisesRegex(automation.Blocked, "exact published head"):
                    automation.validate_base_advance_adr_scope(spec, outside, outside)
                self.write_candidate(root, spec, approved_paths=[self.adr])
                with self.assertRaisesRegex(automation.Blocked, "missing exact ADR paths"):
                    automation.validate_base_advance_adr_scope(spec, outside, outside)
                with self.assertRaisesRegex(automation.Blocked, "beyond the accepted lane histories"):
                    automation.validate_base_advance_adr_scope(spec, outside, {"apps/web/src/app/page.tsx"})
                with self.assertRaisesRegex(automation.Blocked, "beyond the accepted lane histories"):
                    automation.validate_base_advance_adr_scope({**spec, "base_advance": False}, outside, outside)

    def test_review_cannot_rewrite_an_unrelated_existing_adr(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = self.spec()
            self.write_candidate(root, spec, approved_paths=[self.adr, self.index])
            paths = {self.adr, self.index}
            with (
                patch.object(automation.delivery, "APP_REPO", root),
                patch.object(automation, "git", return_value="existing git tree entry"),
            ):
                with self.assertRaisesRegex(automation.Blocked, "cannot rewrite an existing ADR"):
                    automation.validate_base_advance_adr_scope(spec, paths, paths)

    def test_parked_unstaged_legacy_review_is_reconsidered_once(self):
        target, head = "b" * 40, "a" * 40
        queue = SimpleNamespace(
            issues={36: {"number": 36, "title": "[SEO-01] Metadata", "state": "OPEN", "updatedAt": "same"}},
            items={36: {"status": "In Review", "integration branch": "frontend"}},
            heads={"frontend": target}, merged=[],
            open=[{"number": 117, "headRefOid": head, "baseRefName": "frontend",
                   "headRefName": "SEO-01/metadata", "isCrossRepository": False}],
        )
        attestation = {
            "issue": 36, "ticket": "SEO-01", "base": "frontend", "phase": "IN_REVIEW",
            "publication_commit": head, "pull_request_number": 117, "branch": "SEO-01/metadata",
            "pending_base_advance": {
                "target": target, "previous": head, "review": {"pre_review_index": "recorded"},
            },
        }
        active = {"job": {"issue": 36, "ticket": "SEO-01", "base": "frontend"}, "attempted_base": target}
        entry = {"updated": "same", "active": active}
        scheduler = {"active": None, "parked": {"36": entry}}
        with patch.object(automation, "read_attestation", return_value=attestation):
            automation.wake_parked(scheduler, queue)
            self.assertNotIn("36", scheduler["parked"])
            self.assertIs(scheduler["resume"]["36"], active)
            active["base_advance_adr_policy"] = automation.BASE_ADVANCE_ADR_POLICY
            scheduler["parked"]["36"] = entry
            automation.wake_parked(scheduler, queue)
            self.assertIn("36", scheduler["parked"])



class EvidenceReviewTests(unittest.TestCase):
    def test_retained_ready_marker_from_an_old_attempt_does_not_count(self):
        spec = {"review_attempt": "new-attempt"}
        manifest = "AUTOMATION_REVIEW_ATTEMPT: old-attempt\nDELIVERY_EVIDENCE_REVIEW: PASS\nAUTOMATION_INTEGRATION_READY\n"
        with self.assertRaisesRegex(automation.Blocked, "fresh acceptance"):
            automation.validate_base_advance_artifacts({}, spec, manifest)

    def test_modified_prior_acceptance_is_rejected_before_staging(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "docs" / "old.md"
            path.parent.mkdir()
            path.write_text("changed")
            spec = {"review_attempt": "new-attempt", "head": "a" * 40, "original_evidence": "docs/old.md"}
            manifest = "AUTOMATION_REVIEW_ATTEMPT: new-attempt\nDELIVERY_EVIDENCE_REVIEW: PASS\nAUTOMATION_INTEGRATION_READY\n"
            with (
                patch.object(automation.delivery, "APP_REPO", root),
                patch.object(automation.delivery, "blob_hash", return_value="b" * 40),
                patch.object(automation.delivery, "commit_blob_oid", return_value="c" * 40),
            ):
                with self.assertRaisesRegex(automation.Blocked, "original acceptance evidence"):
                    automation.validate_base_advance_artifacts({}, spec, manifest)


    def test_base_advance_preserves_the_lanes_adr_when_numbers_collide(self):
        spec = {"head": "a" * 40, "source_head": "b" * 40}
        ticket_adr = "docs/adr/0050-search-metadata.md"
        lane_adr = "docs/adr/0050-admin-queues.md"
        with patch.object(automation, "git", side_effect=[ticket_adr, lane_adr]):
            collisions = automation.base_advance_adr_collisions(spec)
        self.assertEqual(collisions, {"0050": [lane_adr]})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / lane_adr).parent.mkdir(parents=True)
            (root / lane_adr).write_text("Accepted lane decision")
            (root / ticket_adr).write_text("Ticket decision")
            with patch.object(automation.delivery, "APP_REPO", root):
                with self.assertRaisesRegex(automation.Blocked, "still collides"):
                    automation.verify_base_adr_collisions(spec, collisions)
                (root / ticket_adr).rename(root / "docs/adr/0051-search-metadata.md")
                with (
                    patch.object(automation.delivery, "blob_hash", return_value="c" * 40),
                    patch.object(automation.delivery, "commit_blob_oid", return_value="c" * 40),
                ):
                    automation.verify_base_adr_collisions(spec, collisions)

    def test_heartbeat_continues_past_previous_runtime_limits(self):
        process = unittest.mock.Mock()
        process.wait.side_effect = [
            subprocess.TimeoutExpired("opencode", 300),
            subprocess.TimeoutExpired("opencode", 300),
            0,
        ]
        process.poll.return_value = None
        report = unittest.mock.Mock()
        with patch.object(automation.time, "monotonic", side_effect=[1000, 1300, 7600]):
            self.assertEqual(automation.wait_for_agent(process, report), 0)
        self.assertEqual(report.call_args_list, [unittest.mock.call(300), unittest.mock.call(6600)])



class ScheduledDevAuditTests(unittest.TestCase):
    def test_scheduled_failure_compares_lane_audits_and_opens_one_separate_ticket(self):
        base, default = "a" * 40, "b" * 40
        run = {"databaseId": 500, "attempt": 1, "status": "completed", "conclusion": "failure",
               "event": "schedule", "workflowName": "Scheduled dependency audit", "headSha": default,
               "url": f"{automation.GITHUB}/actions/runs/500"}
        queue = SimpleNamespace(heads={"frontend": base})
        checkpoint, save, progress = {}, unittest.mock.Mock(), unittest.mock.Mock()
        files = {"package.json": "c" * 40, "package-lock.json": "d" * 40}
        with (
            patch.object(automation, "github_json", return_value=[run]) as lookup,
            patch.object(automation, "failing_steps", return_value=["audit: Audit all dependencies"]),
            patch.object(automation, "audit_input_files", return_value=files) as inputs,
            patch.object(automation, "git", return_value='{"engines":{"node":"22.22.0","npm":"11.12.1"}}'),
            patch.object(automation, "audit_at_commit", side_effect=[{"next (2)", "vitest (3)"}, {"next (2)"}]),
            patch.object(automation.delivery, "fetch_base", return_value=base),
            patch.object(automation, "dev_audit_ticket", return_value=140) as create,
            patch.object(automation.time, "time", side_effect=[1000, 1001, 5000]),
        ):
            automation.monitor_scheduled_audit(queue, checkpoint, save, progress)
            automation.monitor_scheduled_audit(queue, checkpoint, save, progress)
            automation.monitor_scheduled_audit(queue, checkpoint, save, progress)
        inputs.assert_called_once_with(base)
        create.assert_called_once_with(base, files["package-lock.json"], run["url"], {"vitest (3)"})
        self.assertEqual(lookup.call_count, 2)
        self.assertEqual(checkpoint["scheduled_audit"]["handled"], [500, 1])
        self.assertNotIn("parked", checkpoint)



class OwnerPriorityTests(unittest.TestCase):
    def test_priority_request_is_consumed_only_when_the_normal_queue_allows_it(self):
        queue = SimpleNamespace(issues={36: {"state": "OPEN"}, 110: {"state": "OPEN"}}, plan=unittest.mock.Mock())
        queue.plan.side_effect = [
            {"next": None, "in_review": []},
            {"next": {"issue": 36, "ticket": "SEO-01"}, "in_review": []},
        ]
        state = {"active": {"job": {"issue": 110}}, "parked": {}}
        progress = unittest.mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(automation, "local_state", return_value=Path(directory)):
                automation.record_priority(36)
                self.assertIsNone(automation.requested_priority(state, queue, progress))
                self.assertNotIn("handled_priority", state)
                self.assertEqual(automation.requested_priority(state, queue, progress)["issue"], 36)
                self.assertIsNone(automation.requested_priority(state, queue, progress))
        self.assertEqual([call.kwargs["excluded"] for call in queue.plan.call_args_list], [{110}, {110}])
        self.assertEqual(state["active"]["job"]["issue"], 110)


if __name__ == "__main__":
    unittest.main()
