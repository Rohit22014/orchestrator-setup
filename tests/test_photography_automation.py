from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import tempfile
import unittest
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
                progress = automation.Progress(root, "https://discord.com/api/webhooks/123/abc")
                progress.event("test", "Finished @everyone")
                request = opener.open.call_args.args[0]
                self.assertEqual(json.loads(request.data)["allowed_mentions"], {"parse": []})
                self.assertEqual(progress.data["pending"], {"test": "Finished @everyone"})
            with patch.object(automation.urllib.request, "build_opener") as build:
                response = build.return_value.open.return_value.__enter__.return_value
                response.status = 200
                progress = automation.Progress(root, "https://discord.com/api/webhooks/123/abc")
                progress.send()
                progress.event("test", "Finished @everyone")
                build.return_value.open.assert_called_once()
                self.assertEqual(progress.data, {"sent": ["test"], "pending": {}})


if __name__ == "__main__":
    unittest.main()
