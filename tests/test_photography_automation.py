from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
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
    def test_owner_consent_requirement_is_detected(self):
        self.assertTrue(automation.owner_gate({
            "body": "Merge requires separate explicit approval naming the integration PR."
        }))
        self.assertFalse(automation.owner_gate({
            "body": "Document the existing moderation approval process."
        }))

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

    def test_webhook_is_discord_only_and_requires_acknowledgement(self):
        self.assertTrue(automation.webhook_url("https://discord.com/api/webhooks/123/abc").endswith("?wait=true"))
        for value in ("http://discord.com/api/webhooks/123/abc", "https://discord.com.evil/api/webhooks/123/abc"):
            with self.assertRaises(automation.Blocked):
                automation.webhook_url(value)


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

            def review(path, prompt, log_file):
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
                patch.object(automation, "launch_agent", side_effect=review) as model,
            ):
                with self.assertRaises(InterruptedError):
                    automation.prepare_integration(job, spec, root, save)
                self.assertTrue(snapshots[-1]["accepted_tree"])
                head = automation.prepare_integration(job, spec, root, lambda: None)
                model.assert_called_once()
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

    def test_discord_persists_unacknowledged_events_without_mentions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(automation.urllib.request, "build_opener") as build:
                opener = build.return_value
                opener.open.side_effect = automation.urllib.error.URLError("disconnected")
                progress = automation.Progress(
                    root, automation.DiscordDestination(webhook="https://discord.com/api/webhooks/123/abc"),
                )
                progress.event("test", "Finished @everyone")
                request = opener.open.call_args.args[0]
                self.assertEqual(json.loads(request.data)["allowed_mentions"], {"parse": []})
                self.assertEqual(progress.data["pending"], {"test": "Finished @everyone"})
            with patch.object(automation.urllib.request, "build_opener") as build:
                response = build.return_value.open.return_value.__enter__.return_value
                response.status = 200
                response.read.return_value = b'{"id":"123456789012345679"}'
                progress = automation.Progress(
                    root, automation.DiscordDestination(webhook="https://discord.com/api/webhooks/123/abc"),
                )
                progress.send()
                progress.event("test", "Finished @everyone")
                build.return_value.open.assert_called_once()
                self.assertEqual(progress.data, {"sent": ["test"], "pending": {}})


class DiscordBotTests(unittest.TestCase):
    channel = "123456789012345678"
    token = "example.bot-token.for-test"

    def test_post_uses_existing_bot_and_acknowledges_its_configured_channel(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = automation.DiscordDestination(token=self.token, channel=self.channel)
            progress = automation.Progress(Path(directory), destination)
            with patch.object(automation.urllib.request, "build_opener") as build:
                opener = build.return_value
                response = opener.open.return_value.__enter__.return_value
                response.status = 200
                response.read.return_value = json.dumps({
                    "id": "123456789012345679", "channel_id": self.channel,
                }).encode()
                progress.event("merged:23", "Merged @everyone")
                request = opener.open.call_args.args[0]
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.full_url, f"https://discord.com/api/v10/channels/{self.channel}/messages")
                self.assertEqual(request.get_header("Authorization"), f"Bot {self.token}")
                payload = json.loads(request.data)
                self.assertEqual(payload["allowed_mentions"], {"parse": []})
                self.assertTrue(payload["enforce_nonce"])
                self.assertEqual(len(payload["nonce"]), 24)
                self.assertEqual(payload["nonce"], json.loads(destination.request("merged:23", "retry").data)["nonce"])
                self.assertEqual(progress.data, {"sent": ["merged:23"], "pending": {}})
                self.assertNotIn(self.token, progress.path.read_text())

    def test_rate_limit_retains_messages_and_waits_until_retry_after(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = automation.DiscordDestination(token=self.token, channel=self.channel)
            progress = automation.Progress(Path(directory), destination)
            error = automation.urllib.error.HTTPError(
                destination.url, 429, "Rate limited", {"Retry-After": "120"}, None,
            )
            with (
                patch.object(automation.urllib.request, "build_opener") as build,
                patch.object(automation.time, "time", return_value=1000),
            ):
                build.return_value.open.side_effect = error
                progress.event("first", "First milestone")
                progress.event("second", "Second milestone")
                build.return_value.open.assert_called_once()
            self.assertEqual(progress.data["retry_at"], 1120)
            self.assertEqual(len(progress.data["pending"]), 2)

    def test_bot_token_is_loaded_from_a_private_credential(self):
        with tempfile.TemporaryDirectory() as directory:
            token = Path(directory) / "discord-bot-token"
            token.write_text(self.token)
            token.chmod(0o600)
            (token.parent / "discord-channel-id").write_text(self.channel + "\n")
            args = SimpleNamespace(webhook_file=None, discord_token_file=None, discord_channel_id=None)
            with patch.dict(automation.os.environ, {"CREDENTIALS_DIRECTORY": directory}):
                self.assertEqual(automation.discord_destination(args).channel, self.channel)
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
        with patch.object(automation, "ready_parked_pr", return_value=True):
            automation.wake_parked(state, SimpleNamespace(issues={23: issue}))
        automation.activate_job(state, job)
        self.assertTrue(state["active"]["worktree_claimed"])
        self.assertEqual(state["active"]["worktree_path"], "/app/tmp/EVENT-02")
        self.assertEqual(state["active"]["attempts"], 0)


if __name__ == "__main__":
    unittest.main()
