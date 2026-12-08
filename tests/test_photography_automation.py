from __future__ import annotations

import importlib.machinery
import importlib.util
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


if __name__ == "__main__":
    unittest.main()
