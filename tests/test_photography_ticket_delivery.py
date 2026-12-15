#!/usr/bin/env python3

from __future__ import annotations

import argparse
from contextlib import ExitStack, nullcontext
import importlib.machinery
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


HELPER = Path(__file__).parents[1] / "bin" / "photography-ticket-delivery"


def load_helper():
    loader = importlib.machinery.SourceFileLoader("photography_ticket_delivery", str(HELPER))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    if spec is None:
        raise RuntimeError("cannot load photography-ticket-delivery")
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


delivery = load_helper()


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return result.stdout.strip()


class AmendmentHistoryTests(unittest.TestCase):
    def test_legacy_state_without_amendments_remains_valid(self) -> None:
        state = {"publication_commit": "a" * 40}
        self.assertEqual(delivery.validate_amendment_chain(state), [])

    def test_valid_append_only_chain_ends_at_current_publication(self) -> None:
        first = "a" * 40
        second = "b" * 40
        third = "c" * 40
        state = {
            "initial_publication_commit": first,
            "publication_commit": third,
            "amendments": [
                {
                    "previous_publication_commit": first,
                    "publication_commit": second,
                },
                {
                    "previous_publication_commit": second,
                    "publication_commit": third,
                },
            ],
        }
        self.assertEqual(len(delivery.validate_amendment_chain(state)), 2)

    def test_broken_chain_is_rejected(self) -> None:
        state = {
            "initial_publication_commit": "a" * 40,
            "publication_commit": "c" * 40,
            "amendments": [
                {
                    "previous_publication_commit": "b" * 40,
                    "publication_commit": "c" * 40,
                }
            ],
        }
        with self.assertRaisesRegex(delivery.DeliveryError, "append-only commit chain"):
            delivery.validate_amendment_chain(state)

    def test_comment_renders_original_and_amended_immutable_evidence(self) -> None:
        first = "a" * 40
        second = "b" * 40
        state = {
            "issue": 17,
            "ticket": "MEDIA-03",
            "evidence": "docs/acceptance/MEDIA-03-ACCEPTANCE-EVIDENCE.md",
            "published_at": "2026-08-13T10:54:08+00:00",
            "initial_publication_commit": first,
            "publication_commit": second,
            "amendments": [
                {
                    "previous_publication_commit": first,
                    "publication_commit": second,
                    "amended_at": "2026-08-13T15:00:00+00:00",
                }
            ],
        }
        body = delivery.evidence_comment_body(
            state, second, {"url": "https://github.com/example/pull/62"}
        )
        self.assertIn(delivery.immutable_commit_url(first), body)
        self.assertIn(delivery.immutable_commit_url(second), body)
        self.assertIn(delivery.immutable_evidence_url(first, state["evidence"]), body)
        self.assertIn(delivery.immutable_evidence_url(second, state["evidence"]), body)
        self.assertIn("### Publication history", body)


class AmendmentDeltaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        git(self.root, "init", "-q")
        git(self.root, "config", "user.name", "Delivery Test")
        git(self.root, "config", "user.email", "delivery-test@example.invalid")
        (self.root / "allowed.txt").write_text("one\n")
        (self.root / "outside.txt").write_text("one\n")
        (self.root / "evidence.md").write_text("evidence\n")
        git(self.root, "add", "allowed.txt", "outside.txt", "evidence.md")
        git(self.root, "commit", "-q", "-m", "base")
        self.base = git(self.root, "rev-parse", "HEAD")
        self.previous_app_repo = delivery.APP_REPO
        delivery.APP_REPO = self.root

    def tearDown(self) -> None:
        delivery.APP_REPO = self.previous_app_repo
        self.temporary.cleanup()

    def commit_change(self, path: str, content: str, message: str) -> str:
        (self.root / path).write_text(content)
        git(self.root, "add", path)
        git(self.root, "commit", "-q", "-m", message)
        return git(self.root, "rev-parse", "HEAD")

    def test_modified_attested_path_is_allowed_and_evidence_oid_is_stable(self) -> None:
        amended = self.commit_change("allowed.txt", "two\n", "modify allowed")
        self.assertEqual(
            delivery.amendment_delta(self.base, amended, ["allowed.txt", "evidence.md"]),
            [{"path": "allowed.txt", "status": "M"}],
        )
        self.assertEqual(
            delivery.commit_blob_oid(self.base, "evidence.md"),
            delivery.commit_blob_oid(amended, "evidence.md"),
        )

    def test_same_commit_is_not_a_strict_descendant(self) -> None:
        with self.assertRaisesRegex(delivery.DeliveryError, "strictly descend"):
            delivery.amendment_delta(self.base, self.base, ["allowed.txt"])

    def test_new_path_is_rejected(self) -> None:
        amended = self.commit_change("new.txt", "new\n", "add path")
        with self.assertRaisesRegex(delivery.DeliveryError, "may only modify"):
            delivery.amendment_delta(self.base, amended, ["allowed.txt"])

    def test_deleted_path_is_rejected(self) -> None:
        (self.root / "allowed.txt").unlink()
        git(self.root, "add", "allowed.txt")
        git(self.root, "commit", "-q", "-m", "delete path")
        amended = git(self.root, "rev-parse", "HEAD")
        with self.assertRaisesRegex(delivery.DeliveryError, "may only modify"):
            delivery.amendment_delta(self.base, amended, ["allowed.txt"])

    def test_non_descendant_commit_is_rejected(self) -> None:
        first = self.commit_change("allowed.txt", "two\n", "first child")
        git(self.root, "switch", "-q", "-c", "sibling", self.base)
        sibling = self.commit_change("allowed.txt", "three\n", "sibling child")
        with self.assertRaisesRegex(delivery.DeliveryError, "does not descend"):
            delivery.amendment_delta(first, sibling, ["allowed.txt"])

    def test_modified_path_outside_original_manifest_is_rejected(self) -> None:
        amended = self.commit_change("outside.txt", "two\n", "modify outside")
        with self.assertRaisesRegex(delivery.DeliveryError, "outside the original"):
            delivery.amendment_delta(self.base, amended, ["allowed.txt"])

    def test_changed_evidence_blob_is_detectable(self) -> None:
        amended = self.commit_change("evidence.md", "different\n", "change evidence")
        self.assertNotEqual(
            delivery.commit_blob_oid(self.base, "evidence.md"),
            delivery.commit_blob_oid(amended, "evidence.md"),
        )


class DeliveryTransitionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sha = "a" * 40
        self.branch = "MEDIA-03/example"
        self.state = {
            "pull_request_number": 2,
            "pull_request_url": "https://example.test/pull/2",
            "base": "backend",
            "branch": self.branch,
        }
        self.args = argparse.Namespace(
            pr=2, commit=self.sha, issue=17, ticket="MEDIA-03", base="backend"
        )
        self.draft = {
            "number": 2,
            "url": self.state["pull_request_url"],
            "baseRefName": "backend",
            "headRefName": self.branch,
            "headRefOid": self.sha,
            "state": "OPEN",
            "isDraft": True,
            "mergeStateStatus": "DRAFT",
        }

    def test_scheduled_merge_notification_precedes_bookkeeping_and_never_prompts(self):
        merge = "c" * 40
        state = dict(self.state, phase="IN_REVIEW", publication_commit=self.sha)
        self.enterContext(patch.dict(delivery.os.environ, {"PHOTOGRAPHY_OPENCODE_SESSION": ""}))
        for name, result in {
            "delivery_lock": nullcontext(), "ensure_app_repo": None, "ensure_origin": None,
            "ensure_project_scope": None, "ensure_private_repositories": None,
            "reject_in_progress_git_operation": None, "require_clean_worktree": None,
            "load_state": state, "validate_amendment_chain": [], "verify_state_identity": None,
            "validate_branch": self.branch, "validate_ticket": ({"state": "OPEN"}, {"status": "In Review"}),
            "remote_branch_sha": self.sha, "merge_accepted_pull_request": None,
            "exact_merged_pull_request": {"mergeCommit": {"oid": merge}},
            "fetch_base": merge, "is_ancestor": True,
        }.items():
            self.enterContext(patch.object(delivery, name, return_value=result))
        owner = self.enterContext(patch.object(delivery, "require_owner_confirmation"))
        self.enterContext(patch.object(delivery, "complete_evidence_comment", side_effect=InterruptedError))
        for parent in ["b"*40, self.sha]:
            with (self.subTest(parent=parent),
                  patch.object(delivery, "output", side_effect=[self.sha, f"{'d'*40} {parent}"]),
                  patch.object(delivery.sys.stdin, "isatty", return_value=False)):
                sent = []
                gates = []
                with self.assertRaises(InterruptedError if parent == self.sha else delivery.DeliveryError):
                    delivery.command_complete(self.args, authorize_automatic=gates.append, on_verified_merge=sent.append)
                self.assertEqual(gates, [self.args])
                self.assertEqual(sent, [merge] if parent == self.sha else [])
                owner.assert_not_called()

    def test_owner_confirmation_rejects_an_opencode_session(self) -> None:
        with patch.dict(delivery.os.environ, {"PHOTOGRAPHY_OPENCODE_SESSION": "1"}):
            with self.assertRaisesRegex(delivery.DeliveryError, "interactive terminal"):
                delivery.require_owner_confirmation(self.args)

    def test_owner_confirmation_rejects_a_mismatched_sha(self) -> None:
        wrong = f"MERGE AND COMPLETE MEDIA-03 #17 PR #2 {'b' * 40}"
        with (
            patch.dict(delivery.os.environ, {"PHOTOGRAPHY_OPENCODE_SESSION": ""}),
            patch.object(delivery.sys.stdin, "isatty", return_value=True),
            patch("builtins.input", return_value=wrong),
            patch("builtins.print"),
        ):
            with self.assertRaisesRegex(delivery.DeliveryError, "did not match"):
                delivery.require_owner_confirmation(self.args)

    def test_merge_requires_same_head_after_marking_ready(self) -> None:
        changed = dict(self.draft, headRefOid="b" * 40, isDraft=False, mergeStateStatus="CLEAN")
        with (
            patch.object(delivery, "json_output", side_effect=[self.draft, changed]),
            patch.object(delivery, "exact_evidence_comment"),
            patch.object(delivery, "run") as run,
        ):
            with self.assertRaisesRegex(delivery.DeliveryError, "merge status changed"):
                delivery.merge_accepted_pull_request(self.state, self.args)
        run.assert_called_once_with(["gh", "pr", "ready", "2", "--repo", delivery.APP_SLUG])

    def test_merge_command_requires_accepted_sha_on_server(self) -> None:
        ready = dict(self.draft, isDraft=False, mergeStateStatus="CLEAN")
        with (
            patch.object(delivery, "json_output", side_effect=[self.draft, ready]),
            patch.object(delivery, "exact_evidence_comment"),
            patch.object(delivery, "run") as run,
        ):
            delivery.merge_accepted_pull_request(self.state, self.args)
        self.assertEqual(
            run.call_args.args[0],
            ["gh", "pr", "merge", "2", "--repo", delivery.APP_SLUG,
             "--merge", "--match-head-commit", self.sha],
        )

    def test_interrupted_push_reuses_the_published_sha(self) -> None:
        with (
            patch.object(delivery, "ensure_origin"),
            patch.object(delivery, "remote_branch_sha", side_effect=[None, self.sha]),
            patch.object(delivery, "is_ancestor", return_value=True),
            patch.object(delivery, "run", side_effect=delivery.DeliveryError("transport lost")) as run,
        ):
            with self.assertRaisesRegex(delivery.DeliveryError, "transport lost"):
                delivery.push_branch(self.branch, self.sha)
            delivery.push_branch(self.branch, self.sha)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][-1], f"{self.sha}:refs/heads/{self.branch}")

    def test_push_uses_accepted_sha_even_if_head_moves(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            worktree = root / "work"
            remote = root / "remote.git"
            git(root, "init", "--bare", str(remote))
            git(root, "init", "-b", self.branch, str(worktree))
            git(worktree, "config", "user.name", "Delivery test")
            git(worktree, "config", "user.email", "delivery@example.test")
            git(worktree, "remote", "add", "origin", str(remote))
            git(worktree, "commit", "--allow-empty", "-m", "Accepted")
            accepted = git(worktree, "rev-parse", "HEAD")
            git(worktree, "commit", "--allow-empty", "-m", "Unaccepted")

            with patch.object(delivery, "APP_REPO", worktree), patch.object(delivery, "ensure_origin"):
                delivery.push_branch(self.branch, accepted)

            self.assertEqual(git(remote, "rev-parse", f"refs/heads/{self.branch}"), accepted)
            self.assertEqual(git(worktree, "rev-parse", "--abbrev-ref", "@{upstream}"),
                             f"origin/{self.branch}")


class ParserTests(unittest.TestCase):
    def test_amend_command_requires_exact_identity_and_verdict_inputs(self) -> None:
        args = delivery.build_parser().parse_args(
            [
                "amend",
                "--issue",
                "17",
                "--ticket",
                "MEDIA-03",
                "--base",
                "backend",
                "--commit",
                "c" * 40,
                "--verdict",
                "PASS",
            ]
        )
        self.assertIs(args.handler, delivery.command_amend)



class CIRepairTests(unittest.TestCase):
    def make_repository(self, root):
        git(root, "init", "-b", "EVENT-02/event-editor")
        git(root, "config", "user.name", "Integration Test")
        git(root, "config", "user.email", "integration@example.test")
        (root / "editor.ts").write_text("baseline\n")
        evidence = "docs/acceptance/EVENT-02.md"
        (root / evidence).parent.mkdir(parents=True)
        (root / evidence).write_text("original acceptance\n")
        git(root, "add", ".")
        git(root, "commit", "-m", "event-02: record original acceptance")
        return git(root, "rev-parse", "HEAD"), evidence

    def test_interrupted_push_resumes_exact_repair_and_keeps_original_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous, evidence = self.make_repository(root)
            receipt = delivery.ci_repair_receipt("EVENT-02", previous)
            workflow = f"https://github.com/{delivery.APP_SLUG}/actions/runs/400"
            (root / "editor.ts").write_text("verified repair\n")
            (root / receipt).write_text(f"{previous}\n{workflow}\nCI_REPAIR_READY\n")
            state = {
                "ticket": "EVENT-02", "issue": 23, "base": "frontend",
                "phase": "PUBLISHED_AWAITING_FINAL_GATE", "publication_commit": previous,
                "branch": "EVENT-02/event-editor", "base_commit_at_attest": previous,
                "paths": ["editor.ts", evidence], "evidence": evidence,
            }
            args = argparse.Namespace(ticket="EVENT-02", issue=23, base="frontend")
            remote = {"head": previous}
            push_attempts = []

            def interrupted_then_recovered(branch, head):
                push_attempts.append(head)
                remote["head"] = head
                if len(push_attempts) == 1:
                    raise delivery.DeliveryError("Remote push result was interrupted")

            with ExitStack() as stack:
                stack.enter_context(patch.object(delivery, "APP_REPO", root))
                for name in (
                    "ensure_app_repo", "ensure_origin", "ensure_private_repositories",
                    "ensure_project_scope", "exact_pull_request", "exact_evidence_comment",
                    "validate_ticket", "save_state",
                ):
                    stack.enter_context(patch.object(delivery, name))
                stack.enter_context(patch.object(delivery, "load_state", return_value=state))
                stack.enter_context(patch.object(delivery, "fetch_base", return_value=previous))
                stack.enter_context(patch.object(delivery, "remote_branch_sha", side_effect=lambda _: remote["head"]))
                stack.enter_context(patch.object(delivery, "push_branch", side_effect=interrupted_then_recovered))
                amend = stack.enter_context(patch.object(delivery, "command_amend"))

                with self.assertRaisesRegex(delivery.DeliveryError, "push result was interrupted"):
                    delivery.publish_ci_repair(args, previous, workflow)
                repair_head = git(root, "rev-parse", "HEAD")
                self.assertEqual(state["pending_ci_repair"]["commit"], repair_head)
                delivery.publish_ci_repair(args, previous, workflow)
                amend.assert_called_once_with(args, automated_ci_repair=True)
                self.assertEqual(args.commit, repair_head)
                self.assertEqual(args.verdict, "PASS")
                with self.assertRaisesRegex(delivery.DeliveryError, "may only modify"):
                    delivery.amendment_delta(previous, repair_head, state["paths"])
                delta = delivery.amendment_delta(
                    previous, repair_head, state["paths"], ci_repair_evidence=receipt,
                )
                self.assertEqual({(item["path"], item["status"]) for item in delta}, {
                    (receipt, "A"), ("editor.ts", "M"),
                })
            self.assertEqual(push_attempts, [repair_head, repair_head])
            self.assertEqual(git(root, "show", "-s", "--format=%P", repair_head), previous)
            self.assertEqual(git(root, "show", f"{repair_head}:{evidence}"), "original acceptance")

    def test_repair_keeps_original_receipt_and_requires_an_eligible_source_fix(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            previous, evidence = self.make_repository(root)
            receipt = delivery.ci_repair_receipt("EVENT-02", previous)
            workflow = f"https://github.com/{delivery.APP_SLUG}/actions/runs/400"
            (root / receipt).write_text(f"{previous}\n{workflow}\nCI_REPAIR_READY\n")
            (root / evidence).write_text("rewritten acceptance\n")
            state = {"publication_commit": previous, "paths": ["editor.ts", evidence], "evidence": evidence}
            with patch.object(delivery, "APP_REPO", root):
                with self.assertRaisesRegex(delivery.DeliveryError, "only modify existing attested"):
                    delivery.ci_repair_snapshot(state, receipt, workflow)



class BaseAdvanceTests(unittest.TestCase):
    def make_repository(self, root):
        git(root, "init", "-b", "frontend")
        git(root, "config", "user.name", "Integration Test")
        git(root, "config", "user.email", "integration@example.test")
        (root / "base.txt").write_text("baseline\n")
        git(root, "add", ".")
        git(root, "commit", "-m", "record baseline")
        base = git(root, "rev-parse", "HEAD")
        git(root, "switch", "-c", "SEO-01/metadata")
        evidence = "docs/acceptance/SEO-01.md"
        (root / evidence).parent.mkdir(parents=True)
        (root / evidence).write_text("original acceptance\n")
        git(root, "add", ".")
        git(root, "commit", "-m", "seo-01: publish acceptance")
        previous = git(root, "rev-parse", "HEAD")
        git(root, "switch", "frontend")
        (root / "base.txt").write_text("new baseline\n")
        git(root, "commit", "-am", "frontend: advance base")
        target = git(root, "rev-parse", "HEAD")
        git(root, "switch", "SEO-01/metadata")
        return base, previous, target, evidence

    def test_published_base_advance_recovers_after_interrupted_push(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base, previous, target, evidence = self.make_repository(root)
            state = {
                "ticket": "SEO-01", "issue": 36, "base": "frontend", "phase": "IN_REVIEW",
                "publication_commit": previous, "base_commit_at_attest": base, "evidence": evidence,
                "branch": "SEO-01/metadata", "pull_request_number": 117,
            }
            args = argparse.Namespace(ticket="SEO-01", issue=36, base="frontend")
            remote = {"head": previous}
            lane = {"head": target}
            pushes = []

            def interrupted_then_recovered(branch, head):
                pushes.append(head)
                remote["head"] = head
                if len(pushes) == 1:
                    raise delivery.DeliveryError("Remote response interrupted")

            with ExitStack() as stack:
                stack.enter_context(patch.object(delivery, "APP_REPO", root))
                for name in (
                    "ensure_app_repo", "ensure_origin", "ensure_private_repositories",
                    "ensure_project_scope", "exact_pull_request", "exact_evidence_comment",
                    "validate_ticket", "save_state",
                ):
                    stack.enter_context(patch.object(delivery, name))
                stack.enter_context(patch.object(delivery, "load_state", return_value=state))
                stack.enter_context(patch.object(delivery, "fetch_base", side_effect=lambda _: lane["head"]))
                stack.enter_context(patch.object(delivery, "remote_branch_sha", side_effect=lambda _: remote["head"]))
                stack.enter_context(patch.object(delivery, "push_branch", side_effect=interrupted_then_recovered))
                stack.enter_context(patch.object(delivery, "create_or_update_evidence_comment", return_value={
                    "id": 1, "html_url": "https://github.com/example/comment",
                }))
                operation = delivery.begin_base_advance(args, target)
                self.assertEqual(operation["previous"], previous)
                git(root, "switch", "-c", "BASE-ADVANCE/seo-01")
                git(root, "merge", "--no-ff", "--no-commit", target)
                receipt = operation["evidence"]
                (root / receipt).write_text(f"{previous}\n{target}\nAUTOMATION_INTEGRATION_READY\n")
                git(root, "add", "--", receipt)
                git(root, "commit", "-m", "seo-01: advance the frontend integration base")
                candidate = git(root, "rev-parse", "HEAD")
                tree = git(root, "show", "-s", "--format=%T", candidate)
                git(root, "switch", "SEO-01/metadata")
                delivery.save_base_advance_review(args, operation, {"accepted_tree": tree})
                with self.assertRaisesRegex(delivery.DeliveryError, "Remote response interrupted"):
                    delivery.publish_base_advance(args, candidate)
                self.assertEqual(state["pending_base_advance"]["candidate"], candidate)
                self.assertEqual(state["publication_commit"], previous)
                self.assertEqual(git(root, "rev-parse", "HEAD"), previous)
                lane["head"] = "d" * 40
                self.assertEqual(delivery.begin_base_advance(args, lane["head"])["target"], target)
                delivery.publish_base_advance(args, candidate)
                self.assertNotIn("pending_base_advance", state)
                self.assertEqual(state["phase"], "PUBLISHED_AWAITING_FINAL_GATE")
                self.assertEqual(state["publication_commit"], candidate)
                self.assertEqual(state["base_commit_at_attest"], target)
                self.assertEqual(state["initial_publication_commit"], previous)
                self.assertEqual(state["amendments"][0]["base_advance_evidence"], receipt)
                self.assertIn(candidate, "\n".join(delivery.publication_history_lines(state)))
            self.assertEqual(pushes, [candidate])
            self.assertEqual(git(root, "rev-parse", "HEAD"), candidate)
            self.assertEqual(git(root, "show", "-s", "--format=%P", candidate).split(), [previous, target])
            self.assertEqual(git(root, "show", f"{candidate}:{evidence}"), "original acceptance")

    def test_project_read_retries_only_temporary_rate_limits(self):
        with (
            patch.object(delivery, "json_output", side_effect=[
                delivery.DeliveryError("GraphQL: API rate limit exceeded"), {"items": []},
            ]) as read,
            patch.object(delivery.time, "sleep") as pause,
        ):
            self.assertEqual(delivery.project_read(["gh", "project", "item-list"]), {"items": []})
            self.assertEqual(read.call_count, 2)
            pause.assert_called_once_with(1)
        with (
            patch.object(delivery, "json_output", side_effect=delivery.DeliveryError("Forbidden")),
            patch.object(delivery.time, "sleep") as pause,
        ):
            with self.assertRaisesRegex(delivery.DeliveryError, "Forbidden"):
                delivery.project_read(["gh", "project", "item-list"])
            pause.assert_not_called()



class DeliveryPreflightTests(unittest.TestCase):
    def test_followup_manifest_rejects_bad_schema_before_attesting(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "docs/acceptance/DEMO-01-FOLLOWUPS.json"
            path.parent.mkdir(parents=True)
            path.write_text('[{"key":"CI-WIRING"}]')
            args = argparse.Namespace(ticket="DEMO-01", issue=110, base="backend",
                                      gate="READY_TO_PUBLISH", evidence="docs/acceptance/evidence.md")
            with ExitStack() as stack:
                stack.enter_context(patch.object(delivery, "APP_REPO", root))
                for name in (
                    "ensure_app_repo", "ensure_origin", "reject_in_progress_git_operation",
                    "reject_pre_staged_changes", "worktree_snapshot", "save_state",
                ):
                    stack.enter_context(patch.object(delivery, name))
                stack.enter_context(patch.object(delivery, "validate_ticket", return_value=({}, {})))
                stack.enter_context(patch.object(delivery, "validate_branch", return_value="DEMO-01/demo"))
                stack.enter_context(patch.object(delivery, "validate_evidence_path", return_value=args.evidence))
                stack.enter_context(patch.object(delivery, "delivery_lock", side_effect=nullcontext))
                with self.assertRaisesRegex(delivery.DeliveryError, "DEMO-01-FOLLOWUPS.json.*lowercase"):
                    delivery.command_attest(args)
                delivery.worktree_snapshot.assert_not_called()
                delivery.save_state.assert_not_called()

    def test_published_draft_retries_known_old_head_after_exact_ref_update(self):
        previous, candidate = "a" * 40, "b" * 40
        state = {"branch": "SEO-01/metadata", "base": "frontend",
                 "pull_request_number": 117, "pull_request_url": "https://github.com/app/pull/117"}
        original = {"number": 117, "state": "OPEN", "isDraft": True, "baseRefName": "frontend",
                    "headRefName": state["branch"], "headRefOid": previous, "url": state["pull_request_url"]}
        advanced = {**original, "headRefOid": candidate}
        with (
            patch.object(delivery, "prs_for_branch", side_effect=[[original], [advanced]]),
            patch.object(delivery, "remote_branch_sha", return_value=candidate),
            patch.object(delivery.time, "sleep") as pause,
        ):
            self.assertEqual(delivery.exact_pull_request(state, candidate, previous_commit=previous), advanced)
            pause.assert_called_once_with(1)
        with (
            patch.object(delivery, "prs_for_branch", return_value=[{**original, "headRefOid": "c" * 40}]),
            patch.object(delivery, "remote_branch_sha", return_value=candidate),
            patch.object(delivery.time, "sleep") as pause,
        ):
            with self.assertRaisesRegex(delivery.DeliveryError, "attested head"):
                delivery.exact_pull_request(state, candidate, previous_commit=previous)
            pause.assert_not_called()


if __name__ == "__main__":
    unittest.main()
