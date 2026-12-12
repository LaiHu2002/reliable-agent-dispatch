#!/usr/bin/env python3
"""Unit tests for astra_router.py, router_rules.example.json, and astra_patrol.example.py."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra_router as ar  # noqa: E402


class AstraRouterScoringTest(unittest.TestCase):
    def setUp(self):
        self.rules = ar.load_rules(ar.DEFAULT_RULES_FILE)

    def test_fullstack_and_cross_stack_e2e_master_routes_to_strong_model(self):
        task = {
            "id": "fullstack-billing-writes-e2e-2026",
            "title": "Billing write pipeline Rust API + React UI + Postgres transaction full E2E",
            "priority": "p0",
            "history": [],
        }
        d = ar.route_task(task, rules=self.rules)
        self.assertEqual(d["model"], "gpt-6.3-astra")
        self.assertEqual(d["effort"], "high")
        self.assertGreaterEqual(d["score"], d["threshold"])

    def test_mechanical_cleanup_and_verify_suborders_stay_on_standard_model(self):
        cases = [
            {"id": "fullstack-billing-writes-ci-build", "title": "CI build artifact"},
            {"id": "fullstack-billing-writes-runner-seat", "title": "Provision runner seat"},
            {"id": "verify-billing-e2e-1d95bcac-smoke", "title": "Single-step smoke check"},
            {"id": "ops-cleanup-1212", "title": "Clean up stale workspace artifacts"},
            {"id": "bug-ui-typo-104", "title": "Fix typo in button label"},
        ]
        for task in cases:
            d = ar.route_task(task, rules=self.rules)
            self.assertEqual(d["model"], "gpt-6.2-sol", f"expected standard model for {task['id']}, got {d}")
            self.assertEqual(d["effort"], "high")

    def test_suborder_does_not_inherit_parent_master_bonus(self):
        parent = {"id": "core-e2e-scheduler-migration", "title": "Scheduler migration E2E"}
        child = {"id": "core-e2e-scheduler-migration-win-build", "title": "Scheduler migration E2E build"}
        s_parent = ar.score_task(parent, rules=self.rules)["score"]
        s_child = ar.score_task(child, rules=self.rules)["score"]
        self.assertGreater(s_parent, s_child + 40)
        self.assertEqual(ar.route_task(child, rules=self.rules)["model"], "gpt-6.2-sol")

    def test_dynamic_escalation_promotes_stuck_standard_bug_to_strong_model(self):
        task = {
            "id": "bug-session-210",
            "title": "Session state lost after round-trip restart",
            "history": [
                {"event": "worker_set", "detail": "worker-1"},
                {"event": "note", "detail": "code review rejected: unresolved findings in serializer"},
                {"event": "reopened", "detail": "QA still reproduces after deploy"},
                {"event": "worker_set", "detail": "worker-2"},
                {"event": "review", "detail": "audit blocked: changes requested"},
                {"event": "reopened", "detail": "reopened second time"},
            ],
        }
        d = ar.route_task(task, rules=self.rules)
        self.assertEqual(d["model"], "gpt-6.3-astra")
        self.assertGreaterEqual(d["score"], 80)

    def test_long_multi_turn_struggle_adds_dynamic_bonus(self):
        hist = [{"event": "note", "detail": f"turn {i} progress"} for i in range(14)]
        hist += [{"event": "worker_set", "detail": f"w{i}"} for i in range(3)]
        task = {"id": "bug-race-99", "title": "Intermittent deadlock in worker queue", "history": hist}
        d = ar.route_task(task, rules=self.rules)
        self.assertEqual(d["model"], "gpt-6.3-astra")
        self.assertTrue(any("long struggle" in r for r in d["reasons"]))

    def test_explicit_override_manual_score_disabled_and_logging(self):
        with tempfile.TemporaryDirectory() as td:
            log_path = Path(td) / "router.jsonl"
            # Explicit model wins over low-complexity deduction
            d1 = ar.route_task({"id": "ops-cleanup-1", "model": "gpt-6.3-astra"}, rules=self.rules)
            self.assertEqual(d1["model"], "gpt-6.3-astra")
            self.assertEqual(d1["score"], 100)

            # Manual difficulty_score respected
            d_manual = ar.score_task({"id": "bug-1", "difficulty_score": 88}, rules=self.rules)
            self.assertEqual(d_manual["score"], 88)

            # Runtime threshold override + JSONL logging
            d2 = ar.route_task(
                {"id": "arch-engine-refactor", "title": "Simple tweak"},
                rules=self.rules,
                threshold_override=95,
                host="runner-a",
                log_path=log_path,
            )
            self.assertEqual(d2["model"], "gpt-6.2-sol")
            self.assertEqual(d2["threshold"], 95)
            rows = log_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(rows), 1)
            logged = json.loads(rows[0])
            self.assertEqual(logged["task_id"], "arch-engine-refactor")
            self.assertEqual(logged["host"], "runner-a")

            # Disabled router falls back cleanly to standard model
            disabled = dict(self.rules, enabled=False)
            d3 = ar.route_task({"id": "fullstack-orders-writes", "priority": "p0"}, rules=disabled)
            self.assertEqual(d3["model"], "gpt-6.2-sol")

    def test_fast_loop_quota_guard_only_adjusts_threshold_reversibly(self):
        r_crit = ar.recommend_threshold(80, 1.40, rules=self.rules)
        self.assertEqual(r_crit["recommended_threshold"], 90)
        self.assertEqual(r_crit["action"], "raise_critical")
        self.assertFalse(r_crit["weights_mutated"])

        r_warn = ar.recommend_threshold(80, 1.20, rules=self.rules)
        self.assertEqual(r_warn["recommended_threshold"], 85)
        self.assertEqual(r_warn["action"], "raise_warn")

        r_hold = ar.recommend_threshold(80, 1.00, rules=self.rules)
        self.assertEqual(r_hold["recommended_threshold"], 80)
        self.assertEqual(r_hold["action"], "hold")

        r_cool = ar.recommend_threshold(80, 0.70, rules=self.rules)
        self.assertEqual(r_cool["recommended_threshold"], 75)
        self.assertEqual(r_cool["action"], "relax")


class AstraRouterAntiConfounderStatsTest(unittest.TestCase):
    def setUp(self):
        self.rules = ar.load_rules(ar.DEFAULT_RULES_FILE)
        self.now = datetime(2026, 12, 12, 8, 0, tzinfo=timezone.utc)

    def test_jsonl_events_stats_separates_infra_flakes_degradation_and_rule_gap(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            log_path = root / "router.jsonl"
            events_path = root / "events.jsonl"
            log_rows: list[str] = []
            ev_rows: list[str] = []

            def add_case(tid, model, state, details, result_type="", worker="w-1"):
                t0 = self.now - timedelta(hours=2)
                log_rows.append(json.dumps({"at": t0.isoformat(), "task_id": tid, "model": model, "score": 50}))
                if worker:
                    ev_rows.append(json.dumps({
                        "at": (t0 + timedelta(minutes=1)).isoformat(),
                        "task_id": tid, "event": "worker_set", "worker": worker, "detail": worker,
                    }))
                for idx, (kind, detail) in enumerate(details):
                    ev_rows.append(json.dumps({
                        "at": (t0 + timedelta(minutes=10 * (idx + 1))).isoformat(),
                        "task_id": tid, "event": kind, "detail": detail,
                    }))
                ev_rows.append(json.dumps({
                    "at": (t0 + timedelta(minutes=50)).isoformat(),
                    "task_id": tid, "event": "state", "state": state, "result_type": result_type,
                }))

            # 3 user_bug tasks on standard model with capability rework -> rule_gap_candidates
            for k in range(3):
                add_case(f"bug-checkout-{k}", "gpt-6.2-sol", "working", [
                    ("review", "review rejected: unresolved findings"),
                    ("reopened", "still reproduces in staging"),
                ])

            # 3 mechanical suborders on standard model with ONLY infra flakes -> 0 capability rework
            for k in range(3):
                add_case(f"svc-foo-ci-build-{k}", "gpt-6.2-sol", "done", [
                    ("note", "SSH timed out with 503 rate limit, retried"),
                    ("note", "runner unavailable and disk full; succeeded after retry"),
                ])

            # 1 hard fullstack master on strong model passing one-shot
            add_case("fullstack-billing-writes-01", "gpt-6.3-astra", "awaiting_release", [
                ("note", "Full E2E passed on first attempt, verified audit receipt"),
            ])

            # 1 cancelled task -> excluded from settled and one_shot_rate
            add_case("verify-old-sha-smoke", "gpt-6.2-sol", "done", [], result_type="not_doing")

            log_path.write_text("\n".join(log_rows) + "\n", encoding="utf-8")
            events_path.write_text("\n".join(ev_rows) + "\n", encoding="utf-8")

            st = ar.compute_stats(log_path, events_path=events_path, rules=self.rules, hours=24, now=self.now)
            self.assertFalse(st["standard_degradation_suspected"])
            self.assertEqual(st["rule_gap_candidates"], ["user_bug"])

            mech = st["by_bucket_model"]["mechanical_suborder|gpt-6.2-sol"]
            self.assertEqual(mech["cap_rework_items"], 0)
            self.assertEqual(mech["infra_flake_only_items"], 3)
            self.assertEqual(mech["one_shot_rate"], 1.0)

            cancelled = st["by_bucket_model"]["helper_or_verify_suborder|gpt-6.2-sol"]
            self.assertEqual(cancelled["settled"], 0)
            self.assertEqual(cancelled["cancelled"], 1)
            self.assertIsNone(cancelled["one_shot_rate"])

            strong = st["by_model"]["gpt-6.3-astra"]
            self.assertEqual(strong["cap_rework_items"], 0)
            self.assertEqual(strong["one_shot_rate"], 1.0)

            # Add 3 capability failures in a second standard-model bucket -> cross-bucket degradation!
            for k in range(3):
                add_case(f"arch-bridge-test-{k}", "gpt-6.2-sol", "working", [
                    ("note", "audit blocked: regression failed"),
                ])
            log_path.write_text("\n".join(log_rows) + "\n", encoding="utf-8")
            events_path.write_text("\n".join(ev_rows) + "\n", encoding="utf-8")

            st2 = ar.compute_stats(log_path, events_path=events_path, rules=self.rules, hours=24, now=self.now)
            self.assertTrue(st2["standard_degradation_suspected"])
            self.assertEqual(st2["rule_gap_candidates"], [])

    def test_ledger_mode_anti_confounders_baseline_proxy_family_dedup_and_unattributed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            items_dir = root / "items"
            items_dir.mkdir()
            log_path = root / "router.jsonl"
            t0 = (self.now - timedelta(hours=1)).isoformat()
            t1 = (self.now - timedelta(minutes=20)).isoformat()
            log_rows: list[str] = []

            def add_item(tid, model, state, events, *, worker="w-test", sources=None, log=True):
                if log:
                    log_rows.append(json.dumps({"at": t0, "task_id": tid, "model": model, "score": 85}))
                payload = {
                    "id": tid,
                    "state": state,
                    "worker": worker,
                    "history": [{"at": t1, **ev} for ev in events],
                }
                if sources:
                    payload["sources"] = sources
                (items_dir / f"{tid}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

            # 1. Internal supply / workflow reopen does NOT count as strong capability rework
            add_item("arch-auth-closeout", "gpt-6.3-astra", "done", [
                {"event": "reopened", "detail": "internal supply request: attach sanitized proof"},
            ])

            # 2. Proxy managed verifier reporting regression failure is NOT standard capability rework
            add_item("release-epoch-combined-managed", "gpt-6.2-sol", "done", [
                {"event": "note", "detail": "managed verify saw 2 regression failed items"},
            ])

            # 3. Proxy build suborder for embedded pre-existing SHA review bounce NOT blamed on builder
            add_item("svc-d063bba7-status-build-1212", "gpt-6.2-sol", "working", [
                {"event": "reopened", "detail": "review findings on commit d063bba7b292 in upstream PR"},
            ])

            # 4. Baseline same-fail cancels test note rework, while preserving formal review bounce
            add_item("arch-bridge-real-bounce", "gpt-6.2-sol", "working", [
                {"event": "note", "detail": "same failure on baseline: assertion failed"},
                {"event": "note", "detail": "formal review rejected: 2 unresolved findings"},
            ])

            # 5. Conditional phrasing (EN & ZH) NOT misclassified as capability rework
            add_item("bug-conditional-en", "gpt-6.2-sol", "done", [
                {"event": "note", "detail": "19/20 passed; if still reproduces, fix in follow-up; no regression failure"},
            ])
            add_item("bug-conditional-zh", "gpt-6.2-sol", "done", [
                {"event": "note", "detail": "复测通过，若仍复现则在原会话修复，无回归失败"},
            ])

            # 6. Five standard suborders under ONE parent -> settled_families=1 -> must NOT trigger demotion
            for i in range(5):
                add_item(
                    f"arch-conn-sub-{i}", "gpt-6.2-sol", "done", [],
                    sources=[{"parent": "arch-conn-master"}],
                )
            for i in range(5):
                add_item(f"arch-indep-{i}", "gpt-6.3-astra", "done", [])

            # 7. Undispatched empty ticket excluded from settled / one-shot denominator
            add_item("undispatched-empty", "gpt-6.2-sol", "done", [], worker="")

            # 8. In-working formal review note IS counted as capability rework
            add_item("fullstack-audit-note-1", "gpt-6.3-astra", "done", [
                {"event": "note", "actor": "audit_reviewer", "detail": "audit findings: 1 missing error alert"},
            ])

            # 9. Legacy unlogged review bounce explicitly reported under unattributed_review_bounces
            add_item(
                "legacy-pre-router-1", "gpt-6.2-sol", "working",
                [{"event": "reopened", "actor": "code_reviewer", "detail": "changes requested"}],
                log=False,
            )

            log_path.write_text("\n".join(log_rows) + "\n", encoding="utf-8")
            st = ar.compute_stats(log_path, items_dir=items_dir, rules=self.rules, hours=24, now=self.now)

            self.assertEqual(st["by_model"]["gpt-6.3-astra"]["cap_rework_items"], 1)  # only fullstack-audit-note-1
            self.assertEqual(st["by_model"]["gpt-6.2-sol"]["cap_rework_items"], 1)    # only arch-bridge-real-bounce
            self.assertEqual(st["by_bucket_model"]["core_architecture|gpt-6.2-sol"]["settled_families"], 1)
            self.assertEqual(st["strong_demotion_candidates"], [])
            self.assertEqual(st["unattributed_review_bounces"], {"tasks": 1, "events": 1})

            # Verify undispatched item did not inflate dispatched/settled counts
            other_sol = st["by_bucket_model"]["other|gpt-6.2-sol"]
            self.assertEqual(other_sol["routed"], 1)
            self.assertEqual(other_sol["dispatched"], 0)
            self.assertEqual(other_sol["settled"], 0)
            self.assertIsNone(other_sol["one_shot_rate"])

    def test_strong_demotion_triggers_only_with_enough_independent_families(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            log_path = root / "router.jsonl"
            events_path = root / "events.jsonl"
            t0 = (self.now - timedelta(hours=1)).isoformat()
            t1 = (self.now - timedelta(minutes=10)).isoformat()
            logs, evs = [], []

            for i in range(5):
                tid = f"arch-strong-fam-{i}"
                logs.append(json.dumps({"at": t0, "task_id": tid, "model": "gpt-6.3-astra", "score": 85}))
                evs.append(json.dumps({"at": t1, "task_id": tid, "event": "worker_set", "worker": f"w-a{i}"}))
                if i == 0:
                    evs.append(json.dumps({"at": t1, "task_id": tid, "event": "review", "detail": "review rejected"}))
                evs.append(json.dumps({"at": t1, "task_id": tid, "event": "state", "state": "done"}))

            for i in range(3):
                tid = f"arch-std-fam-{i}"
                logs.append(json.dumps({"at": t0, "task_id": tid, "model": "gpt-6.2-sol", "score": 60}))
                evs.append(json.dumps({"at": t1, "task_id": tid, "event": "worker_set", "worker": f"w-s{i}"}))
                evs.append(json.dumps({"at": t1, "task_id": tid, "event": "state", "state": "done"}))

            log_path.write_text("\n".join(logs) + "\n", encoding="utf-8")
            events_path.write_text("\n".join(evs) + "\n", encoding="utf-8")
            st = ar.compute_stats(log_path, events_path=events_path, rules=self.rules, hours=24, now=self.now)
            self.assertEqual(st["strong_demotion_candidates"], ["core_architecture"])


class AstraRouterCliAndPatrolTest(unittest.TestCase):
    def test_cli_score_route_stats_and_quota_guard(self):
        script = Path(__file__).with_name("astra_router.py")
        rules = Path(__file__).with_name("router_rules.example.json")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            log_path = root / "router.jsonl"
            events_path = root / "events.jsonl"

            p_score = subprocess.run(
                [sys.executable, str(script), "--rules", str(rules), "score",
                 "--id", "fullstack-orders-writes", "--title", "Rust + React + SQL full E2E", "--priority", "p0"],
                capture_output=True, text=True, check=True,
            )
            scored = json.loads(p_score.stdout)
            self.assertGreaterEqual(scored["score"], 80)

            p_route = subprocess.run(
                [sys.executable, str(script), "--rules", str(rules), "route",
                 "--id", "fullstack-orders-writes", "--title", "Rust + React + SQL full E2E",
                 "--priority", "p0", "--host", "ci-node-1", "--log", str(log_path)],
                capture_output=True, text=True, check=True,
            )
            routed = json.loads(p_route.stdout)
            self.assertEqual(routed["model"], "gpt-6.3-astra")

            now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
            events_path.write_text(
                json.dumps({"at": now_iso, "task_id": "fullstack-orders-writes", "event": "worker_set", "worker": "w-1"}) + "\n"
                + json.dumps({"at": now_iso, "task_id": "fullstack-orders-writes", "event": "state", "state": "done"}) + "\n",
                encoding="utf-8",
            )
            p_stats = subprocess.run(
                [sys.executable, str(script), "--rules", str(rules), "stats",
                 "--log", str(log_path), "--events", str(events_path), "--hours", "24"],
                capture_output=True, text=True, check=True,
            )
            stats_out = json.loads(p_stats.stdout)
            self.assertEqual(stats_out["by_model"]["gpt-6.3-astra"]["one_shot_rate"], 1.0)

            p_qg = subprocess.run(
                [sys.executable, str(script), "--rules", str(rules), "quota-guard",
                 "--current-threshold", "80", "--burn-ratio", "1.4"],
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(json.loads(p_qg.stdout)["recommended_threshold"], 90)

    def test_patrol_dry_run_template(self):
        patrol = Path(__file__).with_name("astra_patrol.example.py")
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            proc = subprocess.run(
                [sys.executable, str(patrol), "--workdir", td, "--state-dir", str(state_dir), "--dry-run"],
                capture_output=True, text=True, check=True,
            )
            out = json.loads(proc.stdout)
            self.assertTrue(out["dry_run"])
            self.assertEqual(out["model"], "gpt-6.3-astra")
            self.assertGreater(out["prompt_chars"], 500)


if __name__ == "__main__":
    unittest.main()
