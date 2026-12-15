"""Offline behavior checks for scheduled sessions, evidence, monitoring and handoff."""
import json
import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from test_photography_automation import REVIEW_ISSUE, automation as runner, passing_review

policy, metrics = runner.policy, runner.metrics
JOB = {"issue": 23, "ticket": "UI-01", "base": "frontend", "head": "a" * 40}


class ProfileTests(unittest.TestCase):
    def test_isolated_writers_and_read_only_final_review(self):
        for lane, builder in [("frontend", "frontend-builder"), ("backend", "backend-builder")]:
            job = dict(JOB, base=lane)
            for phase in ["local", "integration", "repair", "advance"]:
                agents = policy.profile(job, policy.LEAD, phase, writing=True)["agent"]
                self.assertEqual(set(agents), {policy.LEAD, policy.ARCH, builder})
                self.assertEqual(agents[policy.LEAD]["permission"]["edit"], "deny")
                self.assertEqual(agents[policy.ARCH]["permission"]["task"], {"*": "deny"})
                rights = agents[builder]["permission"]
                self.assertEqual(rights["edit"]["*"], "allow")
                self.assertEqual(rights["edit"][".git/*"], "deny")
                self.assertEqual(rights["bash"]["npm run verify"], "allow")
                self.assertNotIn('"ask"', json.dumps(agents[builder]["permission"]))
                self.assertEqual(rights["task"], {"*": "deny"})
                for agent in agents.values():
                    p = agent["permission"]
                    for key in ["*", "webfetch", "websearch", "external_directory"]:
                        self.assertEqual(p[key], "deny")
                    self.assertEqual(p["bash"]["*"], "deny")
                    for command in p["bash"]:
                        self.assertFalse(command.startswith(("gh ", "git push", "git switch", "docker rm",
                                                             "kill ", "photography-ticket-delivery publish")))
                self.assertEqual(any(" attest " in cmd for cmd in agents[policy.LEAD]["permission"]["bash"]),
                                 phase == "local")
        for role in [policy.LEAD, policy.ARCH, policy.PRIVACY, policy.QA, policy.EVIDENCE]:
            agents = policy.profile(JOB, role, "final")["agent"]
            self.assertEqual(list(agents), [role])
            p = agents[role]["permission"]
            self.assertEqual(p["edit"], "deny")
            self.assertEqual(p["task"], {"*": "deny"})
            self.assertFalse(any(c.startswith(("npm", "photography-ticket-delivery")) for c in p["bash"]))
        with self.assertRaises(ValueError):
            policy.profile(JOB, "runtime-cleanup-coordinator", "local")

    def test_review_routing_uses_real_changes(self):
        issue = dict(REVIEW_ISSUE, body="## Dependencies\nNone.\n" + REVIEW_ISSUE["body"])
        simple = [policy.QA, policy.EVIDENCE]
        for path in ["docs/help.md", "apps/web/title.tsx"]:
            self.assertEqual(policy.review_target(JOB, "local", {}, [path], issue, "")["roles"], simple)
        cases = [
            ("apps/web/title.tsx", "EXIF GPS", [policy.PRIVACY]),
            ("packages/common/src/foo.ts", "", [policy.ARCH]),
            ("apps/api/uploads.ts", "auth cookies", [policy.ARCH, policy.PRIVACY]),
        ]
        for path, signals, extra in cases:
            self.assertEqual(policy.required_roles([path], signals, "final"), extra + simple + [policy.LEAD])
        for stage in ["repair", "advance", "integration"]:
            self.assertEqual(policy.required_roles(["docs/a.md"], "", stage), [policy.ARCH, policy.PRIVACY, *simple])
        with self.assertRaises(ValueError):
            policy.criteria("No formal evidence")
        self.assertEqual(len(policy.criteria("## Acceptance criteria\n1. A\n2. B\n## Scope\n- C")), 2)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch.object(runner, "local_state", return_value=self.root))
        self.enterContext(patch.object(runner.delivery, "issue_data", return_value=REVIEW_ISSUE))
        self.enterContext(patch.object(runner.delivery, "project_item", return_value={"integration branch": "frontend"}))

    def test_independent_reviews_and_changed_head(self):
        def review(path, prompt, job, stage, role, **kwargs):
            if role in [policy.ARCH, policy.PRIVACY, policy.QA]:
                self.assertIn('"prior": {}', prompt)
            return passing_review(prompt)
        with patch.object(runner, "launch_agent", side_effect=review) as model:
            def check(head):
                return runner.commission(JOB, "final", {"published_head": head}, ["apps/api/photo.ts"], Mock())
            key = check("a"*40)
            self.assertEqual(check("a"*40), key)
            self.assertEqual(model.call_count, 4)
            self.assertNotEqual(check("b"*40), key)
            self.assertEqual(model.call_count, 8)
            with self.assertRaisesRegex(runner.Blocked, "Requirements changed"):
                runner.check_requirements(key, dict(REVIEW_ISSUE, body="updated"))
            record = runner.load_review(key)
            record["reports"][policy.QA]["attempt"] = "stale"
            runner.atomic_json(self.root / "reviews" / (key + ".json"), record)
            with self.assertRaisesRegex(runner.Blocked, "mismatched"):
                check("a"*40)

    def test_missing_coverage_ambiguous_authority_and_markers_are_insufficient(self):
        target = policy.review_target(JOB, "local", {}, ["docs/file.md"], REVIEW_ISSUE, "")
        record = policy.new_review(target)
        role = policy.QA
        report = json.loads(passing_review(policy.review_prompt(record, role, {})))
        for invalid in [{"coverage": {}}, {"checks": []}, {"reviewer": policy.ARCH},
                        {"verdict": "BLOCKED"}, {"candidate": "b"*64}, {"findings": ["broken"]}]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                policy.validate_report(record, role, dict(report, **invalid))
        with patch.object(runner, "launch_agent", return_value="DELIVERY_EVIDENCE_REVIEW: PASS") as model:
            with self.assertRaises(runner.Blocked):
                runner.commission(JOB, "local", {}, ["docs/file.md"], Mock())
            model.assert_called_once()
            self.assertTrue(runner.feedback_path(JOB, "local").exists())
            self.assertEqual(list((self.root / "reviews").iterdir()), [])

    def test_publication_compares_attestation_under_lock(self):
        d = runner.delivery
        for name in ("ensure_app_repo", "ensure_origin", "reject_in_progress_git_operation",
                     "reject_pre_staged_changes", "reject_active_git_hooks", "validate_worktree_followups"):
            self.enterContext(patch.object(d, name))
        with (patch.object(d, "delivery_lock", return_value=nullcontext()),
              patch.object(d, "load_state", return_value={"snapshot_sha256": "b"*64}),
              patch.object(d, "stage_and_commit") as commit,
              self.assertRaisesRegex(d.DeliveryError, "changed during independent")):
            d.command_publish(runner.ticket_identity(JOB), expected_state={"snapshot_sha256": "a"*64})
        commit.assert_not_called()

    def test_failed_checks_during_review_do_not_transition_or_merge(self):
        published = dict(phase="PUBLISHED_AWAITING_FINAL_GATE", publication_commit="b"*40,
                         pull_request_number=9, branch="UI-01/title")
        pr = dict(number=9, state="OPEN", headRefOid="b"*40, isCrossRepository=False, statusCheckRollup=[])
        for name, result in {"prepare_worktree": self.root, "in_worktree": nullcontext(),
                             "base_advance_needed": False, "published_ticket_pr": pr,
                             "measure_ci": None, "final_acceptance_context": {}, "check_final_review": "c"*64,
                             "read_attestation": published}.items():
            self.enterContext(patch.object(runner, name, return_value=result))
        with (patch.object(runner.delivery, "fetch_base", return_value=JOB["head"]),
              patch.object(runner.delivery, "command_mark_review") as mark,
              patch.object(runner.delivery, "command_complete") as complete):
            with self.assertRaises(runner.Waiting):
                runner.run_ticket(JOB, {"active": {"job": JOB}}, Mock(), Mock())
            mark.assert_not_called()
            complete.assert_not_called()

    def test_legacy_advanced_tree_needs_fresh_evidence_and_resumes_once(self):
        spec = dict(head="a"*40, source_head="b"*40, accepted_tree="c"*40,
                    reviewed_overlays={"x": ["100644", "d"*40]}, other_index="e"*64,
                    evidence="x", base_advance=True)
        changed = dict(REVIEW_ISSUE, body=REVIEW_ISSUE["body"] + "\n- Additional requirement")
        save = Mock()
        with (patch.object(runner, "allowed_integration_paths", return_value={"x"}),
              patch.object(runner, "launch_agent", side_effect=lambda path, prompt, *a, **k: passing_review(prompt)) as model):
            runner.check_integration_reviews(JOB, spec, None, save)
            runner.check_integration_reviews(JOB, spec, None, save)
            self.assertEqual(model.call_count, 4)
            self.assertEqual(spec["legacy_review_tree"], spec["accepted_tree"])
            save.assert_called_once()
            with (patch.object(runner.delivery, "issue_data", return_value=changed),
                  self.assertRaisesRegex(runner.Blocked, "no longer matches")):
                runner.check_integration_reviews(JOB, spec, None, save)

    def test_end_to_end_scheduled_handoff_uses_both_gates(self):
        job = dict(JOB)
        state = {"active": {"job": job}, "parked": {}}
        first = dict(phase="READY_TO_PUBLISH", original_head=job["head"], base_commit_at_attest=job["head"],
                     paths=[], snapshot=[], snapshot_sha256=runner.delivery.snapshot_digest([]), evidence="docs/receipt.md")
        head = "b" * 40
        published = dict(first, phase="PUBLISHED_AWAITING_FINAL_GATE", publication_commit=head,
                         pull_request_number=9, branch="UI-01/title")
        accepted = dict(published, phase="IN_REVIEW")
        facts = dict(published_head=head, integration_base=job["head"], pr_url="pr", managed_evidence_url="evidence")
        pr = dict(number=9, state="OPEN", headRefOid=head, baseRefOid=job["head"], baseRefName="frontend")
        order = []

        def review(_, prompt, job, stage, role, **kw):
            order.append((stage, role))
            return passing_review(prompt)

        def publish(args, *, expected_state, validate_review):
            self.assertEqual(expected_state, first)
            validate_review(REVIEW_ISSUE)
            order.append("publish")

        def complete(args, *, authorize_automatic, on_verified_merge):
            authorize_automatic(args)
            self.assertEqual(args.commit, head)
            on_verified_merge("c"*40)
            order.append("complete")

        for name, result in {"prepare_worktree":self.root, "in_worktree":nullcontext(),
                             "base_advance_needed":False, "published_ticket_pr":pr, "pr_view":pr,
                             "measure_ci":None, "final_acceptance_context":facts, "require_green":None,
                             "changed_paths":{"docs/help.md"}, "review_signals":"", "commit_ancestor":True}.items():
            self.enterContext(patch.object(runner, name, return_value=result))
        for name, result in {"require_clean_worktree":None, "fetch_base":job["head"]}.items():
            self.enterContext(patch.object(runner.delivery, name, return_value=result))
        progress = Mock()
        with (patch.object(runner, "read_attestation", side_effect=[first, published, accepted, dict(accepted, phase="COMPLETE")]),
              patch.object(runner, "git", side_effect=[job["head"], head]),
              patch.object(runner, "launch_agent", side_effect=review),
              patch.object(runner.delivery, "worktree_snapshot", return_value=[]),
              patch.object(runner.delivery, "command_publish", side_effect=publish),
              patch.object(runner.delivery, "command_mark_review", side_effect=lambda a: order.append(a.verdict)),
              patch.object(runner.delivery, "command_complete", side_effect=complete),
              patch.object(runner, "published_followups", return_value=[])):
            runner.run_ticket(job, state, Mock(), progress)
        self.assertEqual(order, [("local", policy.QA), ("local", policy.EVIDENCE), "publish",
                                 ("final", policy.QA), ("final", policy.EVIDENCE), ("final", policy.LEAD),
                                 "PASS", "complete"])
        self.assertTrue(progress.event.call_args.args[0].startswith("merged:9:"))


class MonitoringTests(unittest.TestCase):
    def test_notifications_are_queued_at_most_once_per_merge(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"PHOTOGRAPHY_DISCORD_MODE": "merges"}):
            progress = runner.Progress(Path(tmp), Mock())
            with patch.object(progress, "send") as send:
                progress.event("accepted:1", "accepted")
                progress.event("scheduled-audit:1", "other")
                for _ in range(2):
                    runner.notify_merge(progress, 4, "frontend", "a"*40, "b"*40, "UI-01")
                send.assert_called_once()
            queued = runner.Progress(Path(tmp), Mock()).data["pending"]
            self.assertEqual(list(queued), ["merged:4:" + "b"*40])
            self.assertIn("/commit/" + "b"*40, next(iter(queued.values())))

    def test_repeated_failures_stall_and_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "log"
            log.touch()
            notify = Mock()
            session = metrics.Session(log, 0, JOB, policy.QA, "final", notify)
            for _ in range(4):
                session.observe({"type": "tool_use", "part": {"tool": "shell", "state": {
                    "status": "error", "input": "private", "error": "private"}}})
            session.progress -= 1801
            session.heartbeat()
            session.heartbeat()
            self.assertEqual(notify.call_count, 2)
            session.observe({"type": "step_finish", "part": {"tokens": {"input": 12, "output": 8}}})
            session.finish(root, 0)
            date = metrics.day(metrics.time.time())
            summary = metrics.summarize(root, date)["UI-01"]
            self.assertEqual(summary["tokens"]["input"], 12)
            self.assertEqual(summary["tool_failures"], 4)
            self.assertNotIn("private", json.dumps(summary))
            self.assertIn("12 input", metrics.digest(root, date))
