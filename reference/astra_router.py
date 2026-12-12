#!/usr/bin/env python3
"""Three-stage difficulty router & anti-confounder attribution engine for coding agents.

Zero third-party dependencies (Python 3.10+ stdlib only).

Core model:
  1. Static deductions   - Keep mechanical CI/build/cleanup/single-step verification
                           suborders on the standard model to protect strong-model quota.
  2. Cross-stack & arch  - Promote core architecture, fullstack write paths, full E2E
                           masters, and 2/3+ domain cross-stack tasks to the strong model.
  3. Dynamic escalation  - Automatically promote stuck standard-model tasks once they hit
                           reopens, repeated review bounces, worker replacements, or long
                           multi-turn struggles (>=8 / >=14 turns).
  4. Anti-confounder stats - Separate model capability rework from infra flakes, same-host
                           baseline failures, proxy build/verify suborders, workflow
                           reopens, undispatched/cancelled tickets, and child-suborder
                           sample inflation.

Universal JSONL interfaces:
  - Routing log:  {"at": ISO8601, "task_id": "...", "model": "...", "score": 85, ...}
  - TaskEvent:    {"at": ISO8601, "task_id": "...", "event": "worker_set|note|result|review|reopened|state", "detail": "...", "actor": "..."}
  - Ledger mode:  compatible with reliable-agent-dispatch `reference/ledger.py` (`items/*.json`).
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys
from typing import Any

DEFAULT_RULES_FILE = Path(__file__).with_name("router_rules.example.json")

EMBEDDED_SHA_RE = re.compile(r"(?:^|-)([0-9a-f]{7,12})(?:-|$)", re.I)

DEFAULT_RULES: dict[str, Any] = {
    "enabled": True,
    "threshold": 80,
    "base_score": 20,
    "models": {
        "strong": "gpt-6.3-astra",
        "standard": "gpt-6.2-sol",
        "strong_effort": "high",
        "standard_effort": "high",
    },
    "deductions": [
        {
            "name": "ops_cleanup",
            "label": "ops/cleanup task",
            "pattern": r"^(?:ops-|cleanup-|disk-|storage-|gc-|leftovers-)",
            "points": -40,
            "suborder": True,
        },
        {
            "name": "mechanical_suborder",
            "label": "mechanical build/runner suborder",
            "pattern": (
                r"(?:^|[-_])(?:ci-build|win-build|mac-build|linux-build|managed-build|"
                r"runner-seat|isolated-seat|stage-build|artifact-build|env-setup)(?:[-_]|$)"
            ),
            "points": -40,
            "suborder": True,
        },
        {
            "name": "verify_suborder",
            "label": "single-step verification suborder",
            "pattern": r"(?:^verify-|-(?:verify|retest|smoke|canary|healthcheck|final-check)(?:-[a-f0-9]+)?$)",
            "points": -20,
            "suborder": True,
            "exclusive_group": "helper",
        },
        {
            "name": "helper_suborder",
            "label": "derived helper/fixture suborder",
            "pattern": (
                r"(?:-(?:managed|verify|supply|fixture|seat|build|check|helper)-[0-9a-z]+$|"
                r"-(?:fixture-supply|managed-verify)$)"
            ),
            "points": -25,
            "suborder": True,
            "exclusive_group": "helper",
        },
        {
            "name": "single_review",
            "label": "single-pass review suborder",
            "pattern": r"(?:^|[-_])(?:canonical-review|code-review|overdefense-review|lint-audit)(?:[-_]|$)",
            "points": -15,
            "suborder": True,
        },
    ],
    "master_archetypes": [
        {
            "name": "fullstack_writes",
            "label": "fullstack write-path master",
            "pattern": r"(?:^|[-_])(?:fullstack-[a-z0-9-]+-writes|backend-[a-z0-9-]+-writes|tx-pipeline|core-writes)(?:[-_]|$)",
            "points": 45,
        },
        {
            "name": "full_e2e_master",
            "label": "full E2E master",
            "pattern": r"(?:^|[-_])(?:e2e|end-to-end)(?:[-_]|$)",
            "points": 40,
        },
        {
            "name": "core_architecture",
            "label": "core engine/architecture master",
            "pattern": r"(?:^|[-_])(?:arch|bridge|engine|compiler|scheduler|runtime|protocol|migration)(?:[-_]|$)",
            "points": 30,
        },
    ],
    "hard_keywords": {
        "label": "high-complexity keywords",
        "pattern": (
            r"full\s*e2e|goal[- ]driven|cross[- ]stack|architecture|refactor|concurrency|"
            r"deadlock|race condition|distributed|state machine|serialization|round[- ]?trip|"
            r"dual[- ]baseline|全量\s*e2e|目标驱动|跨栈|架构|重构|并发|死锁|状态机|持久化|保存重开|双基线"
        ),
        "points": 15,
    },
    "domains": {
        "backend": r"\b(?:backend|rust|golang|python|java|api|rpc|grpc|service|worker|runtime|cargo)\b|\.rs\b|后端|服务|内核",
        "frontend": r"\b(?:frontend|webview|html|typescript|react|vue|svelte|vite|ui|css|dom)\b|前端|界面|弹窗|页面",
        "db": r"\b(?:db|database|sql|postgres|sqlite|mysql|redis|schema|migration|transaction|auth)\b|数据库|事务|权限|登录",
        "infra": r"\b(?:infra|docker|k8s|ci|cd|deploy|packaging|installer|signing|terraform|pipeline|runner)\b|打包|签名|安装包|流水线|冷启|回读",
        "e2e": r"\b(?:e2e|end-to-end|integration|playwright|cypress|round[- ]?trip|regression)\b|端到端|集成测试|回归",
    },
    "cross_stack_bonus": {"two_domains": 10, "three_plus_domains": 20},
    "priority_bonus": {"label": "P0 / user-escalated", "id_pattern": r"(?:^|[-_])p0(?:[-_]|$)", "points": 15},
    "dynamic_escalation": {
        "reopen_points": 25,
        "reopen_cap": 50,
        "review_bounce_min": 2,
        "review_bounce_points": 15,
        "review_bounce_cap": 40,
        "worker_replace_2_points": 15,
        "worker_replace_3plus_points": 25,
        "turns_medium_min": 8,
        "turns_medium_points": 15,
        "turns_long_min": 14,
        "turns_long_points": 25,
    },
    "attribution": {
        "review_bounce_pattern": (
            r"(?:review|audit)\s*(?:rejected|blocked|bounced|failed)|changes\s+requested|"
            r"unresolved\s+findings?|(?:独审|审查|复审|误拦)(?:打回|未过|退回|阻断)|"
            r"审回(?![执单件])|未处理发现|打回|复审未过"
        ),
        "formal_review_bounce_pattern": (
            r"(?:formal\s+)?(?:review|audit)\s*(?:rejected|blocked|bounced)|changes\s+requested|"
            r"unresolved\s+findings?|audit\s+findings?:\s*[1-9]\d*|"
            r"(?:独审|审查|复审|误拦)(?:打回|未过|退回|阻断)|审回(?![执单件])|未处理发现|"
            r"复审未过|(?:审查|误拦审查)[:：]\s*[1-9]\d*\s*条"
        ),
        "capability_rework_pattern": (
            r"(?:review|audit)\s*(?:rejected|blocked|bounced|failed)|changes\s+requested|"
            r"unresolved\s+findings?|assertion\s+failed|"
            r"(?<!if\s)(?<!when\s)(?<!no\s)(?<!not\s)(?:still\s+reproduces?|regression\s+fail(?:ed|ure)?)|"
            r"(?:独审|审查|复审|误拦)(?:打回|未过|退回|阻断)|审回(?![执单件])|未处理发现|打回|复审未过|"
            r"断言失败|(?<![若如倘假未无])仍复现|(?<![未无])回归失败"
        ),
        "infra_flake_pattern": (
            r"\b(?:ssh|429|502|503|eof|ssl|oom|timeout|timed out|rate limit|"
            r"runner unavailable|disk full|connection reset|ci outage)\b|"
            r"超时|磁盘|机位|未分配|断连|限流|等机|等证据"
        ),
        "baseline_same_fail_pattern": (
            r"baseline\s+(?:also\s+)?(?:fails|failed|reproduces?)|same\s+failure\s+on\s+baseline|"
            r"pre-existing\s+baseline\s+failure|基线(?:复跑)?重现|同机固定基线|基线同错|既有基线失败|同机基线可复现"
        ),
        "workflow_reopen_pattern": (
            r"false\s+close|auto-closed|workflow\s+(?:mismatch|error)|internal\s+supply\s+request|"
            r"误关|自动裁决|暂不代跑|流程误判|收到内部供件请求"
        ),
        "proxy_verifier_pattern": (
            r"(?:-readback-|-(?:combined-)?managed(?:-[0-9a-f]{6,12})?(?:-(?:build|check|runtime|verify))?$|"
            r"-[0-9a-f]{7,12}-(?:status-)?build(?:-\d{4})?$)"
        ),
        "parent_family_strip_pattern": (
            r"(?:-(?:managed|review|verify|followup|supply|fixture|seat|build|check|runtime|"
            r"combined|win|mac|linux|helper)(?:-[0-9a-z]+)*)+$"
        ),
        "reviewer_actors": ["code_reviewer", "audit_reviewer", "overdefense_reviewer"],
    },
    "diagnostics": {
        "degradation_min_buckets": 2,
        "degradation_min_routed": 3,
        "degradation_rework_rate": 0.40,
        "rule_gap_min_rework_items": 3,
        "rule_gap_rework_rate": 0.30,
        "demotion_min_strong_families": 5,
        "demotion_min_standard_families": 3,
    },
    "quota_guard": {
        "min_threshold": 60,
        "max_threshold": 95,
        "step_up": 5,
        "step_down": 5,
        "warn_burn_ratio": 1.15,
        "critical_burn_ratio": 1.35,
        "cool_burn_ratio": 0.85,
    },
}


@dataclass(frozen=True)
class TaskEvent:
    """Normalized task lifecycle event (compatible with JSONL streams and ledger history)."""

    event: str
    detail: str = ""
    at: str = ""
    actor: str = ""
    task_id: str = ""
    state: str = ""
    result_type: str = ""
    worker: str = ""
    parent: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any], default_task_id: str = "") -> "TaskEvent":
        return cls(
            event=str(raw.get("event") or ""),
            detail=str(raw.get("detail") or ""),
            at=str(raw.get("at") or ""),
            actor=str(raw.get("actor") or ""),
            task_id=str(raw.get("task_id") or raw.get("item") or raw.get("id") or default_task_id),
            state=str(raw.get("state") or ""),
            result_type=str(raw.get("result_type") or ""),
            worker=str(raw.get("worker") or ""),
            parent=str(raw.get("parent") or ""),
        )


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        elif v is not None:
            merged[k] = v
    return merged


def load_rules(rules_path: str | Path | None = None) -> dict[str, Any]:
    """Load rules JSON merged over built-in defaults."""
    rules = json.loads(json.dumps(DEFAULT_RULES))
    path = Path(rules_path) if rules_path is not None else None
    if path is not None and path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                rules = _deep_merge(rules, raw)
        except (OSError, ValueError):
            pass
    return rules


def _compile(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.I)


def _parse_iso(ts: str, fallback_tz: timezone | Any) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=fallback_tz)
    return dt


def _iter_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def score_task(
    task: dict[str, Any] | None,
    *,
    rules: dict[str, Any] | None = None,
    message: str = "",
    review: bool = False,
) -> dict[str, Any]:
    """Score a task 0..100 across static deductions, cross-stack complexity, and dynamic escalation."""
    cfg = rules if rules is not None else load_rules()
    task = task or {}
    tid = str(task.get("id") or task.get("task_id") or "")
    title = str(task.get("title") or "")
    body = f"{tid}\n{title}\n{message or ''}"
    raw_hist = task.get("history") or task.get("events") or []
    hist = [
        ev if isinstance(ev, TaskEvent) else TaskEvent.from_dict(ev, default_task_id=tid)
        for ev in raw_hist
        if isinstance(ev, (TaskEvent, dict))
    ]

    strong_model = str(cfg["models"]["strong"])
    explicit_model = task.get("model") or task.get("preferred_model")
    if isinstance(explicit_model, str) and explicit_model.strip():
        chosen = explicit_model.strip()
        is_strong = chosen.lower() == strong_model.lower() or "astra" in chosen.lower()
        return {
            "score": 100 if is_strong else 0,
            "reasons": [f"explicit model: {chosen}"],
            "explicit_model": chosen,
        }

    raw_override = task.get("difficulty_score")
    if isinstance(raw_override, (int, float)) and not isinstance(raw_override, bool):
        clamped = max(0, min(100, int(round(raw_override))))
        return {"score": clamped, "reasons": [f"manual difficulty_score: {clamped}"], "explicit_model": None}

    score = int(cfg.get("base_score", 20))
    reasons: list[str] = []

    # Stage 1: Mechanical / helper / single-step verification deductions
    is_suborder = False
    matched_groups: set[str] = set()
    for rule in cfg.get("deductions", []):
        group = rule.get("exclusive_group")
        if group and group in matched_groups:
            continue
        pat = rule.get("pattern")
        if pat and _compile(pat).search(tid):
            pts = int(rule["points"])
            score += pts
            if rule.get("suborder", True):
                is_suborder = True
            if group:
                matched_groups.add(str(group))
            reasons.append(f"{rule.get('label', rule['name'])}({pts:+d})")

    if review:
        review_rule = next((r for r in cfg.get("deductions", []) if r.get("name") == "single_review"), None)
        already_review = review_rule and _compile(review_rule["pattern"]).search(tid)
        if not already_review:
            pts = int(review_rule["points"]) if review_rule else -15
            score += pts
            is_suborder = True
            reasons.append(f"single-pass review({pts:+d})")

    # Stage 2: Structural complexity & cross-stack bonuses
    # Derived build/verify/review suborders never inherit parent master archetype bonuses.
    if not is_suborder:
        for arch in cfg.get("master_archetypes", []):
            pat = arch.get("pattern")
            if pat and _compile(pat).search(tid):
                pts = int(arch["points"])
                score += pts
                reasons.append(f"{arch.get('label', arch['name'])}({pts:+d})")
                break

    hk = cfg.get("hard_keywords") or {}
    if hk.get("pattern") and _compile(hk["pattern"]).search(f"{title}\n{message or ''}"):
        pts = int(hk.get("points", 15))
        score += pts
        reasons.append(f"{hk.get('label', 'hard keywords')}({pts:+d})")

    domains = [
        name for name, pat in (cfg.get("domains") or {}).items()
        if pat and _compile(pat).search(body)
    ]
    cs_cfg = cfg.get("cross_stack_bonus") or {}
    if len(domains) >= 3:
        pts = int(cs_cfg.get("three_plus_domains", 20))
        score += pts
        reasons.append(f"cross-{len(domains)}-stack({','.join(domains[:3])})({pts:+d})")
    elif len(domains) == 2:
        pts = int(cs_cfg.get("two_domains", 10))
        score += pts
        reasons.append(f"cross-2-stack({','.join(domains)})({pts:+d})")

    prio = cfg.get("priority_bonus") or {}
    prio_pat = prio.get("id_pattern")
    is_p0 = (
        bool(task.get("user_named"))
        or bool(task.get("release_p0"))
        or str(task.get("priority") or "").lower() == "p0"
        or (bool(prio_pat) and bool(_compile(prio_pat).search(tid)))
    )
    if is_p0:
        pts = int(prio.get("points", 15))
        score += pts
        reasons.append(f"{prio.get('label', 'P0')}({pts:+d})")

    # Stage 3: Dynamic rework / escalation signals (auto-promote stuck standard-model tasks)
    dyn = cfg.get("dynamic_escalation") or {}
    review_bounce_re = _compile(cfg["attribution"]["review_bounce_pattern"])

    reopens = sum(1 for ev in hist if ev.event == "reopened")
    if reopens:
        pts = min(int(dyn.get("reopen_cap", 50)), reopens * int(dyn.get("reopen_points", 25)))
        score += pts
        reasons.append(f"reopened x{reopens}({pts:+d})")

    bounces = sum(
        1 for ev in hist
        if ev.event in ("note", "result", "review") and review_bounce_re.search(ev.detail)
    )
    if bounces >= int(dyn.get("review_bounce_min", 2)):
        pts = min(int(dyn.get("review_bounce_cap", 40)), bounces * int(dyn.get("review_bounce_points", 15)))
        score += pts
        reasons.append(f"review bounces x{bounces}({pts:+d})")

    worker_sets = sum(1 for ev in hist if ev.event == "worker_set")
    if worker_sets >= 3:
        pts = int(dyn.get("worker_replace_3plus_points", 25))
        score += pts
        reasons.append(f"worker replaced x{worker_sets}({pts:+d})")
    elif worker_sets == 2:
        pts = int(dyn.get("worker_replace_2_points", 15))
        score += pts
        reasons.append(f"worker replaced x2({pts:+d})")

    turns = sum(1 for ev in hist if ev.event in ("note", "result"))
    if turns >= int(dyn.get("turns_long_min", 14)):
        pts = int(dyn.get("turns_long_points", 25))
        score += pts
        reasons.append(f"long struggle {turns} turns({pts:+d})")
    elif turns >= int(dyn.get("turns_medium_min", 8)):
        pts = int(dyn.get("turns_medium_points", 15))
        score += pts
        reasons.append(f"multi-turn rework {turns} turns({pts:+d})")

    score = max(0, min(100, score))
    return {"score": score, "reasons": reasons or [f"baseline({cfg.get('base_score', 20)})"], "explicit_model": None}


def route_task(
    task: dict[str, Any] | None,
    *,
    rules: dict[str, Any] | None = None,
    message: str = "",
    review: bool = False,
    threshold_override: int | None = None,
    host: str | None = None,
    log_path: str | Path | None = None,
) -> dict[str, Any]:
    """Choose strong vs standard model + reasoning effort for a task."""
    cfg = rules if rules is not None else load_rules()
    scored = score_task(task, rules=cfg, message=message, review=review)
    models = cfg["models"]
    strong_model = str(models["strong"])
    standard_model = str(models["standard"])
    threshold = int(threshold_override if threshold_override is not None else cfg["threshold"])

    if scored["explicit_model"]:
        model = scored["explicit_model"]
        is_strong = model.lower() == strong_model.lower() or "astra" in model.lower()
        effort = str(models["strong_effort"] if is_strong else models["standard_effort"])
    elif cfg.get("enabled", True) and scored["score"] >= threshold:
        model = strong_model
        effort = str(models["strong_effort"])
    else:
        model = standard_model
        effort = str(models["standard_effort"])

    decision = {
        "task_id": str((task or {}).get("id") or (task or {}).get("task_id") or ""),
        "model": model,
        "effort": effort,
        "score": scored["score"],
        "threshold": threshold,
        "reasons": scored["reasons"],
    }
    if log_path is not None:
        p = Path(log_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "host": host,
            **decision,
        }
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return decision


def recommend_threshold(
    current_threshold: int,
    burn_ratio: float,
    *,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fast-loop quota circuit breaker: reversibly adjust threshold only, never mutate weights.

    burn_ratio = actual_quota_burn_rate / target_quota_burn_rate (1.0 = on budget).
    """
    cfg = (rules if rules is not None else load_rules()).get("quota_guard") or {}
    min_t = int(cfg.get("min_threshold", 60))
    max_t = int(cfg.get("max_threshold", 95))
    step_up = int(cfg.get("step_up", 5))
    step_down = int(cfg.get("step_down", 5))
    warn_r = float(cfg.get("warn_burn_ratio", 1.15))
    crit_r = float(cfg.get("critical_burn_ratio", 1.35))
    cool_r = float(cfg.get("cool_burn_ratio", 0.85))

    cur = max(min_t, min(max_t, int(current_threshold)))
    if burn_ratio >= crit_r:
        nxt = min(max_t, cur + step_up * 2)
        action = "raise_critical"
    elif burn_ratio >= warn_r:
        nxt = min(max_t, cur + step_up)
        action = "raise_warn"
    elif burn_ratio <= cool_r:
        nxt = max(min_t, cur - step_down)
        action = "relax"
    else:
        nxt = cur
        action = "hold"
    return {
        "current_threshold": cur,
        "recommended_threshold": nxt,
        "burn_ratio": round(burn_ratio, 3),
        "action": action,
        "weights_mutated": False,
    }


def _classify_archetype(tid: str, cfg: dict[str, Any]) -> str:
    deductions = {r["name"]: _compile(r["pattern"]) for r in cfg.get("deductions", []) if r.get("pattern")}
    if any(deductions[k].search(tid) for k in ("ops_cleanup", "mechanical_suborder") if k in deductions):
        return "mechanical_suborder"
    proxy_pat = (cfg.get("attribution") or {}).get("proxy_verifier_pattern")
    if any(deductions[k].search(tid) for k in ("verify_suborder", "helper_suborder") if k in deductions) or (
        proxy_pat and _compile(proxy_pat).search(tid)
    ):
        return "helper_or_verify_suborder"
    for arch in cfg.get("master_archetypes", []):
        if arch.get("pattern") and _compile(arch["pattern"]).search(tid):
            return str(arch["name"])
    if tid.lower().startswith(("bug-", "issue-", "ticket-")):
        return "user_bug"
    return "other"


def _root_parent_family(
    tid: str,
    task_map: dict[str, dict[str, Any]],
    strip_re: re.Pattern[str],
) -> str:
    cur_id = tid
    seen: set[str] = set()
    for _ in range(6):
        if cur_id in seen:
            break
        seen.add(cur_id)
        item = task_map.get(cur_id) or {}
        pid = item.get("parent") if isinstance(item.get("parent"), str) else ""
        if not pid:
            for src in item.get("sources") or []:
                if isinstance(src, dict) and isinstance(src.get("parent"), str) and src["parent"]:
                    pid = src["parent"]
                    break
        if not pid or pid == cur_id:
            break
        cur_id = pid
    return strip_re.sub("", cur_id) or cur_id


def _load_task_map(
    *,
    items_dir: Path | None = None,
    events_path: Path | None = None,
    tasks_path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    task_map: dict[str, dict[str, Any]] = {}

    if items_dir is not None and items_dir.is_dir():
        for p in sorted(items_dir.glob("*.json")):
            try:
                it = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(it, dict):
                tid = str(it.get("id") or p.stem)
                task_map[tid] = it

    if tasks_path is not None and tasks_path.is_file():
        for row in _iter_jsonl(tasks_path):
            tid = str(row.get("id") or row.get("task_id") or "")
            if not tid:
                continue
            existing = task_map.setdefault(tid, {"id": tid, "history": []})
            for k, v in row.items():
                if k == "history" and isinstance(v, list):
                    existing.setdefault("history", []).extend(v)
                elif k not in ("history",):
                    existing[k] = v

    if events_path is not None and events_path.is_file():
        for row in _iter_jsonl(events_path):
            ev = TaskEvent.from_dict(row)
            if not ev.task_id:
                continue
            item = task_map.setdefault(ev.task_id, {"id": ev.task_id, "state": "working", "worker": "", "history": []})
            item.setdefault("history", []).append(row)
            if ev.worker:
                item["worker"] = ev.worker
            if ev.parent and not item.get("parent"):
                item["parent"] = ev.parent
            if ev.state:
                item["state"] = ev.state
            elif ev.event in ("settled", "done", "awaiting_release"):
                item["state"] = "awaiting_release" if ev.event == "awaiting_release" else "done"
            elif ev.event == "cancelled":
                item["state"] = "done"
                item["result"] = {"type": "not_doing"}
            if ev.result_type:
                item["result"] = {"type": ev.result_type}

    return task_map


def compute_stats(
    routing_log: str | Path,
    *,
    items_dir: str | Path | None = None,
    events_path: str | Path | None = None,
    tasks_path: str | Path | None = None,
    rules: dict[str, Any] | None = None,
    hours: int = 24,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute anti-confounder rolling outcome statistics across strong vs standard models."""
    cfg = rules if rules is not None else load_rules()
    now = now or datetime.now(timezone.utc).astimezone()
    cutoff = now - timedelta(hours=hours)

    strong_model = str(cfg["models"]["strong"])
    standard_model = str(cfg["models"]["standard"])
    attr = cfg["attribution"]
    diag = cfg["diagnostics"]

    formal_re = _compile(attr["formal_review_bounce_pattern"])
    cap_re = _compile(attr["capability_rework_pattern"])
    infra_re = _compile(attr["infra_flake_pattern"])
    baseline_re = _compile(attr["baseline_same_fail_pattern"])
    wf_reopen_re = _compile(attr["workflow_reopen_pattern"])
    proxy_re = _compile(attr["proxy_verifier_pattern"])
    strip_re = _compile(attr["parent_family_strip_pattern"])
    reviewer_actors = {str(a).lower() for a in attr.get("reviewer_actors") or []}
    suborder_res = [
        _compile(r["pattern"])
        for r in cfg.get("deductions", [])
        if r.get("name") in ("mechanical_suborder", "helper_suborder") and r.get("pattern")
    ]

    first_route_by_task: dict[str, tuple[datetime, dict[str, Any]]] = {}
    total_events = 0
    for row in _iter_jsonl(Path(routing_log)):
        tid = str(row.get("task_id") or row.get("item") or "")
        at = _parse_iso(str(row.get("at") or ""), now.tzinfo)
        if not tid or at is None or at < cutoff:
            continue
        total_events += 1
        # Evaluate the outcome of the first routing decision within the rolling window.
        first_route_by_task.setdefault(tid, (at, row))

    task_map = _load_task_map(
        items_dir=Path(items_dir) if items_dir is not None else None,
        events_path=Path(events_path) if events_path is not None else None,
        tasks_path=Path(tasks_path) if tasks_path is not None else None,
    )

    by_model: dict[str, dict[str, Any]] = {}
    by_bucket_model: dict[str, dict[str, Any]] = {}

    for tid, (routed_at, row) in first_route_by_task.items():
        item = task_map.get(tid)
        if not item:
            continue
        model = str(row.get("model") or standard_model)
        bucket = _classify_archetype(tid, cfg)
        history = item.get("history") or []
        has_worker_set = any(ev.get("event") == "worker_set" for ev in history if isinstance(ev, dict))
        dispatched = bool(item.get("worker") or has_worker_set)

        post_notes = 0
        formal_reworks = 0
        note_reworks = 0
        infra_flakes = 0
        baseline_confirmed = False

        is_proxy_verifier = bool(proxy_re.search(tid) or any(r.search(tid) for r in suborder_res))
        embedded_shas = {
            m.group(1).lower()
            for m in EMBEDDED_SHA_RE.finditer(tid)
            if any(ch.isdigit() for ch in m.group(1)) and any(ch.isalpha() for ch in m.group(1))
        }

        for raw_ev in history:
            if not isinstance(raw_ev, dict):
                continue
            ev_at = _parse_iso(str(raw_ev.get("at") or ""), now.tzinfo)
            if ev_at is None or ev_at < routed_at:
                continue
            kind = str(raw_ev.get("event") or "")
            detail = str(raw_ev.get("detail") or "")
            detail_low = detail.lower()

            if baseline_re.search(detail):
                baseline_confirmed = True

            if kind == "reopened":
                preexisting_sha_review = (
                    is_proxy_verifier
                    and bool(embedded_shas)
                    and any(tok in detail_low for tok in ("audit", "review", "overdefense", "误拦发现", "审查"))
                    and any(sha in detail_low for sha in embedded_shas)
                )
                if not wf_reopen_re.search(detail) and not preexisting_sha_review:
                    formal_reworks += 1
            elif kind in ("note", "result", "review"):
                post_notes += 1
                is_formal = bool(formal_re.search(detail))
                is_cap = (not is_proxy_verifier) and bool(cap_re.search(detail))
                is_infra = bool(infra_re.search(detail))
                preexisting_sha_note = (
                    is_proxy_verifier
                    and bool(embedded_shas)
                    and any(sha in detail_low for sha in embedded_shas)
                )
                if is_formal and not is_proxy_verifier and not preexisting_sha_note:
                    formal_reworks += 1
                elif is_cap:
                    note_reworks += 1
                elif is_infra:
                    infra_flakes += 1

        if baseline_confirmed and note_reworks > 0:
            # Same-host confirmed baseline failure cancels test-note reworks,
            # while preserving independent formal review rejections.
            infra_flakes += note_reworks
            note_reworks = 0

        cap_reworks = formal_reworks + note_reworks
        res_type = str((item.get("result") or {}).get("type") or "").lower()
        is_cancelled = item.get("state") == "done" and res_type in ("not_doing", "cancelled")
        settled = dispatched and item.get("state") in ("awaiting_release", "done") and not is_cancelled
        one_shot = settled and cap_reworks == 0
        parent_family = _root_parent_family(tid, task_map, strip_re)

        for table, key in ((by_model, model), (by_bucket_model, f"{bucket}|{model}")):
            acc = table.setdefault(
                key,
                {
                    "routed": 0,
                    "dispatched": 0,
                    "settled": 0,
                    "cancelled": 0,
                    "one_shot": 0,
                    "cap_rework_items": 0,
                    "infra_flake_items": 0,
                    "post_notes_sum": 0,
                    "settled_families": set(),
                },
            )
            acc["routed"] += 1
            acc["dispatched"] += int(dispatched)
            acc["settled"] += int(settled)
            if settled:
                acc["settled_families"].add(parent_family)
            acc["cancelled"] += int(is_cancelled)
            acc["one_shot"] += int(one_shot)
            acc["cap_rework_items"] += int(dispatched and cap_reworks > 0)
            acc["infra_flake_items"] += int(infra_flakes > 0 and cap_reworks == 0)
            acc["post_notes_sum"] += post_notes

    def _finalize(table: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for k, v in sorted(table.items()):
            s = v["settled"]
            r = v["routed"]
            d_cnt = v["dispatched"]
            effective_r = max(0, d_cnt - v["cancelled"])
            out[k] = {
                "routed": r,
                "dispatched": d_cnt,
                "settled": s,
                "settled_families": len(v["settled_families"]),
                "cancelled": v["cancelled"],
                "one_shot_rate": round(v["one_shot"] / s, 3) if s else None,
                "cap_rework_rate": round(v["cap_rework_items"] / effective_r, 3) if effective_r else None,
                "cap_rework_items": v["cap_rework_items"],
                "infra_flake_only_items": v["infra_flake_items"],
                "avg_post_notes": round(v["post_notes_sum"] / r, 2) if r else 0.0,
            }
        return out

    # Explicitly track formal review bounces inside the window on legacy/unlogged tasks
    # instead of silently dropping them to inflate one-shot rates.
    unattributed_tasks: set[str] = set()
    unattributed_events = 0
    for tid, item in task_map.items():
        if tid in first_route_by_task:
            continue
        for raw_ev in item.get("history") or []:
            if not isinstance(raw_ev, dict):
                continue
            actor = str(raw_ev.get("actor") or "").strip().lower()
            actor_name = actor.rsplit("/", 1)[-1]
            if raw_ev.get("event") != "reopened" or actor_name not in reviewer_actors:
                continue
            ev_at = _parse_iso(str(raw_ev.get("at") or ""), now.tzinfo)
            if ev_at is not None and ev_at >= cutoff:
                unattributed_tasks.add(tid)
                unattributed_events += 1

    model_stats = _finalize(by_model)
    bucket_stats = _finalize(by_bucket_model)

    min_deg_buckets = int(diag.get("degradation_min_buckets", 2))
    min_deg_routed = int(diag.get("degradation_min_routed", 3))
    deg_rate = float(diag.get("degradation_rework_rate", 0.40))
    gap_min_items = int(diag.get("rule_gap_min_rework_items", 3))
    gap_rate = float(diag.get("rule_gap_rework_rate", 0.30))
    dem_strong = int(diag.get("demotion_min_strong_families", 5))
    dem_std = int(diag.get("demotion_min_standard_families", 3))

    high_rework_standard_buckets = [
        k.split("|", 1)[0]
        for k, v in bucket_stats.items()
        if k.endswith(f"|{standard_model}") and v["routed"] >= min_deg_routed and (v["cap_rework_rate"] or 0) > deg_rate
    ]
    standard_degradation_suspected = len(high_rework_standard_buckets) >= min_deg_buckets
    rule_gap_candidates = (
        []
        if standard_degradation_suspected
        else [
            k.split("|", 1)[0]
            for k, v in bucket_stats.items()
            if k.endswith(f"|{standard_model}")
            and v["cap_rework_items"] >= gap_min_items
            and (v["cap_rework_rate"] or 0) >= gap_rate
        ]
    )
    strong_demotion_candidates: list[str] = []
    for k, v in bucket_stats.items():
        if not k.endswith(f"|{strong_model}") or v["settled_families"] < dem_strong:
            continue
        bucket = k.split("|", 1)[0]
        std_v = bucket_stats.get(f"{bucket}|{standard_model}")
        if std_v and std_v["settled_families"] >= dem_std and (v["one_shot_rate"] or 0) <= (std_v["one_shot_rate"] or 0):
            strong_demotion_candidates.append(bucket)

    return {
        "window_hours": hours,
        "total_routed_events": total_events,
        "unique_tasks": len(first_route_by_task),
        "threshold": cfg["threshold"],
        "models": cfg["models"],
        "by_model": model_stats,
        "by_bucket_model": bucket_stats,
        "standard_degradation_suspected": standard_degradation_suspected,
        "high_rework_standard_buckets": high_rework_standard_buckets,
        "rule_gap_candidates": rule_gap_candidates,
        "strong_demotion_candidates": strong_demotion_candidates,
        "unattributed_review_bounces": {
            "tasks": len(unattributed_tasks),
            "events": unattributed_events,
        },
    }


def _load_single_task(args: argparse.Namespace) -> dict[str, Any]:
    task: dict[str, Any] = {}
    if getattr(args, "task_json", None):
        task = json.loads(Path(args.task_json).read_text(encoding="utf-8"))
    if getattr(args, "id", None):
        task["id"] = args.id
    if getattr(args, "title", None):
        task["title"] = args.title
    if getattr(args, "priority", None):
        task["priority"] = args.priority
    if getattr(args, "model", None):
        task["model"] = args.model
    if getattr(args, "events", None):
        tid = str(task.get("id") or "")
        rows = _iter_jsonl(Path(args.events))
        task["history"] = [r for r in rows if not tid or str(r.get("task_id") or r.get("item") or tid) == tid]
    return task


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Three-stage difficulty router & anti-confounder stats CLI.")
    ap.add_argument("--rules", type=Path, default=None, help="Path to router_rules JSON file.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    for name, help_text in (
        ("score", "Score a task (0-100) and explain every rule hit"),
        ("route", "Route a task to strong vs standard model (optionally append JSONL log)"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--task-json", type=Path, help="Path to a task JSON file")
        p.add_argument("--id", help="Task ID")
        p.add_argument("--title", default="", help="Task title")
        p.add_argument("--message", default="", help="Extra prompt/description text")
        p.add_argument("--priority", default="", help="Priority tag (e.g. p0)")
        p.add_argument("--model", default="", help="Explicit model override")
        p.add_argument("--events", type=Path, help="Optional TaskEvent JSONL file for dynamic escalation")
        p.add_argument("--review", action="store_true", help="Mark as single-pass review suborder")
        if name == "route":
            p.add_argument("--threshold", type=int, default=None, help="Override routing threshold")
            p.add_argument("--host", default=None, help="Optional runner host label")
            p.add_argument("--log", type=Path, default=None, help="Append routing decision to JSONL log")

    st = sub.add_parser("stats", help="Compute anti-confounder rolling outcome statistics")
    st.add_argument("--log", type=Path, required=True, help="Routing decision JSONL log")
    st.add_argument("--events", type=Path, default=None, help="Universal TaskEvent JSONL file")
    st.add_argument("--tasks", type=Path, default=None, help="Optional Task metadata JSONL file")
    st.add_argument("--items-dir", type=Path, default=None, help="Optional ledger items/*.json directory")
    st.add_argument("--hours", type=int, default=24, help="Rolling window in hours (default: 24)")

    qg = sub.add_parser("quota-guard", help="Fast-loop reversible threshold guard based on quota burn ratio")
    qg.add_argument("--current-threshold", type=int, required=True)
    qg.add_argument("--burn-ratio", type=float, required=True, help="actual_burn_rate / target_burn_rate")

    args = ap.parse_args(argv)
    rules = load_rules(args.rules)

    if args.cmd == "score":
        task = _load_single_task(args)
        print(json.dumps(score_task(task, rules=rules, message=args.message, review=args.review), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "route":
        task = _load_single_task(args)
        decision = route_task(
            task,
            rules=rules,
            message=args.message,
            review=args.review,
            threshold_override=args.threshold,
            host=args.host,
            log_path=args.log,
        )
        print(json.dumps(decision, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "stats":
        report = compute_stats(
            args.log,
            items_dir=args.items_dir,
            events_path=args.events,
            tasks_path=args.tasks,
            rules=rules,
            hours=args.hours,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "quota-guard":
        res = recommend_threshold(args.current_threshold, args.burn_ratio, rules=rules)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
