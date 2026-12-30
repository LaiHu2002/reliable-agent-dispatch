#!/usr/bin/env python3
"""NAT-friendly Ephemeral JIT GitHub Actions Runner dispatcher for HashiCorp Nomad.

Zero third-party dependencies (Python 3.10+ stdlib only).

Architecture (official GitHub JIT + official Nomad parameterized batch jobs):
1. Poll GitHub Actions workflow runs (queued & in_progress) using ETag conditional
   requests (If-None-Match -> 304 Not Modified consumes 0 API rate-limit quota).
   Works behind home/office NAT with zero public webhooks.
2. Inspect queued jobs inside active runs and compare required labels against
   online idle runners plus in-flight Nomad ephemeral dispatches.
3. When a queued job has no matching idle runner and no in-flight Nomad dispatch,
   call POST /repos/{repo}/actions/runners/generate-jitconfig to mint a single-use
   encrypted JIT config, then POST /v1/job/{nomad_job}/dispatch with the JIT
   config as the Nomad dispatch payload.
4. If Nomad dispatch fails after minting the JIT config, delete the orphan runner
   registration on GitHub immediately.
"""

from __future__ import annotations

import argparse
from base64 import b64encode
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_NOMAD_ADDR = "http://127.0.0.1:4646"
GITHUB_API_BASE = "https://api.github.com"
RUNNER_GROUP_ID = 1


@dataclass(frozen=True)
class DispatchRoute:
    """Declarative routing rule from GitHub Actions runner labels to a Nomad job."""

    nomad_job: str
    kernel: str
    match_any_labels: tuple[str, ...]
    base_jit_labels: tuple[str, ...]
    platform_key: str
    target_node_regex: str = ".*"
    datacenters: tuple[str, ...] = ()
    exclude_nodes: tuple[str, ...] = ()


DEFAULT_ROUTES: tuple[DispatchRoute, ...] = (
    DispatchRoute(
        nomad_job="gha-ephemeral-mac",
        kernel="darwin",
        match_any_labels=("macos", "mac-runner"),
        base_jit_labels=("self-hosted", "macOS", "ARM64", "nomad-ephemeral"),
        platform_key="mac",
        exclude_nodes=("primary-workstation",),
    ),
    DispatchRoute(
        nomad_job="gha-ephemeral-win",
        kernel="windows",
        match_any_labels=("windows", "win-runner"),
        base_jit_labels=("self-hosted", "Windows", "X64", "nomad-ephemeral"),
        platform_key="win",
    ),
    DispatchRoute(
        nomad_job="gha-ephemeral-linux",
        kernel="linux",
        match_any_labels=("linux", "linux-runner", "spot-linux"),
        base_jit_labels=("self-hosted", "Linux", "X64", "nomad-ephemeral"),
        platform_key="linux",
    ),
)


class GitHubAPIError(RuntimeError):
    def __init__(self, status: int, detail: str, *, path: str = ""):
        self.status = status
        self.detail = detail
        self.path = path
        super().__init__(f"GitHub API {status} ({path}): {detail}")


class NomadAPIError(RuntimeError):
    def __init__(self, status: int, detail: str, *, path: str = ""):
        self.status = status
        self.detail = detail
        self.path = path
        super().__init__(f"Nomad API {status} ({path}): {detail}")


def load_routes(path: Path | None) -> tuple[DispatchRoute, ...]:
    """Load routing table from JSON, falling back to built-in generic routes."""
    if path is None:
        return DEFAULT_ROUTES
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw.get("routes") if isinstance(raw, dict) else raw
    if not isinstance(rows, list) or not rows:
        raise ValueError("Routes file must contain a non-empty list of routes")
    routes: list[DispatchRoute] = []
    for row in rows:
        routes.append(
            DispatchRoute(
                nomad_job=str(row["nomad_job"]),
                kernel=str(row["kernel"]).lower(),
                match_any_labels=tuple(str(x).strip().lower() for x in row["match_any_labels"] if str(x).strip()),
                base_jit_labels=tuple(str(x).strip() for x in row.get("base_jit_labels") or ("self-hosted",)),
                platform_key=str(row.get("platform_key") or row["kernel"]).lower(),
                target_node_regex=str(row.get("target_node_regex") or ".*"),
                datacenters=tuple(str(x) for x in row.get("datacenters") or ()),
                exclude_nodes=tuple(str(x) for x in row.get("exclude_nodes") or ()),
            )
        )
    return tuple(routes)


class GitHubETagClient:
    """Minimal GitHub REST client with in-memory ETag caching (304 = 0 quota)."""

    def __init__(self, token: str | None = None, *, base_url: str = GITHUB_API_BASE, timeout: int = 15):
        self._token = token
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._etag_cache: dict[str, tuple[str, Any]] = {}
        self.rate_remaining: int | None = None

    def _get_token(self) -> str:
        if self._token:
            return self._token
        env_tok = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if env_tok:
            self._token = env_tok.strip()
            return self._token
        out = subprocess.check_output(["gh", "auth", "token"], text=True, timeout=10).strip()
        if not out:
            raise RuntimeError("Unable to obtain GitHub token via GH_TOKEN/GITHUB_TOKEN or `gh auth token`")
        self._token = out
        return self._token

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        use_etag: bool = True,
    ) -> Any:
        url = self.base_url + path
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._get_token()}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "reliable-agent-dispatch-nomad-gha/1.0",
        }
        cache_key = f"{method}:{path}"
        if method == "GET" and use_etag and cache_key in self._etag_cache:
            headers["If-None-Match"] = self._etag_cache[cache_key][0]
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                rem = resp.headers.get("X-RateLimit-Remaining")
                if rem and rem.isdigit():
                    self.rate_remaining = int(rem)
                raw = resp.read()
                parsed = json.loads(raw.decode("utf-8")) if raw else {}
                etag = resp.headers.get("ETag")
                if method == "GET" and use_etag and etag:
                    self._etag_cache[cache_key] = (etag, parsed)
                return parsed
        except urllib.error.HTTPError as exc:
            if exc.code == 304 and cache_key in self._etag_cache:
                exc.close()
                return self._etag_cache[cache_key][1]
            detail = exc.read().decode("utf-8", "replace").strip()
            exc.close()
            raise GitHubAPIError(exc.code, detail or str(exc), path=path) from exc

    def list_active_runs(self, repo: str) -> list[dict[str, Any]]:
        runs: list[dict[str, Any]] = []
        seen: set[int] = set()
        for status in ("queued", "in_progress"):
            data = self.request("GET", f"/repos/{repo}/actions/runs?status={status}&per_page=30")
            for run in data.get("workflow_runs") or []:
                rid = run.get("id")
                if rid and rid not in seen:
                    seen.add(rid)
                    runs.append(run)
        return runs

    def list_queued_jobs(self, repo: str, run_id: int) -> list[dict[str, Any]]:
        data = self.request("GET", f"/repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=100")
        return [job for job in (data.get("jobs") or []) if job.get("status") == "queued"]

    def list_runners(self, repo: str) -> list[dict[str, Any]]:
        data = self.request("GET", f"/repos/{repo}/actions/runners?per_page=100")
        return list(data.get("runners") or [])

    def generate_jitconfig(
        self,
        repo: str,
        *,
        name: str,
        labels: list[str],
        work_folder: str = "_work",
        runner_group_id: int = RUNNER_GROUP_ID,
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/repos/{repo}/actions/runners/generate-jitconfig",
            payload={
                "name": name,
                "runner_group_id": int(runner_group_id),
                "labels": list(dict.fromkeys(labels)),
                "work_folder": work_folder,
            },
            use_etag=False,
        )

    def delete_runner(self, repo: str, runner_id: int) -> None:
        self.request("DELETE", f"/repos/{repo}/actions/runners/{int(runner_id)}", use_etag=False)


class NomadClient:
    def __init__(self, addr: str | None = None, *, timeout: int = 15):
        self.addr = (addr or os.environ.get("NOMAD_ADDR") or DEFAULT_NOMAD_ADDR).rstrip("/")
        self.timeout = timeout

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        url = self.addr + path
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                return json.loads(raw.decode("utf-8")) if raw else None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace").strip()
            raise NomadAPIError(exc.code, detail or str(exc), path=path) from exc

    def ready_nodes(self) -> list[dict[str, Any]]:
        nodes = self.request("GET", "/v1/nodes") or []
        out: list[dict[str, Any]] = []
        for item in nodes:
            if item.get("Status") != "ready" or item.get("SchedulingEligibility") != "eligible":
                continue
            nid = item.get("ID")
            if not nid:
                continue
            detail = self.request("GET", f"/v1/node/{urllib.parse.quote(nid)}") or {}
            attrs = detail.get("Attributes") or {}
            meta = detail.get("Meta") or {}
            out.append(
                {
                    "id": nid,
                    "name": detail.get("Name") or item.get("Name") or "",
                    "machine": meta.get("machine_name") or detail.get("Name") or "",
                    "datacenter": detail.get("Datacenter") or item.get("Datacenter") or "",
                    "kernel": (attrs.get("kernel.name") or "").lower(),
                    "meta": meta,
                }
            )
        return out

    def active_dispatched_gha_job_ids(self, prefix: str = "gha-ephemeral-") -> set[str]:
        """Return GHA job IDs already dispatched as pending/running Nomad jobs."""
        rows = self.request("GET", f"/v1/jobs?prefix={urllib.parse.quote(prefix)}") or []
        active_ids: set[str] = set()
        for row in rows:
            jid = row.get("ID") or ""
            if "/dispatch-" not in jid:
                continue
            if row.get("Status") not in ("pending", "running"):
                continue
            detail = self.request("GET", f"/v1/job/{urllib.parse.quote(jid)}") or {}
            gha_job_id = (detail.get("Meta") or {}).get("gha_job_id")
            if gha_job_id:
                active_ids.add(str(gha_job_id))
        return active_ids

    def dispatch_parameterized(
        self,
        nomad_job_id: str,
        *,
        encoded_jit_config: str,
        meta: dict[str, str],
    ) -> dict[str, Any]:
        payload_b64 = b64encode(encoded_jit_config.encode("utf-8")).decode("ascii")
        return self.request(
            "POST",
            f"/v1/job/{urllib.parse.quote(nomad_job_id)}/dispatch",
            payload={
                "Payload": payload_b64,
                "Meta": {k: str(v) for k, v in meta.items() if v is not None},
            },
        )


def resolve_route(
    labels: list[str],
    routes: tuple[DispatchRoute, ...] = DEFAULT_ROUTES,
) -> tuple[DispatchRoute, tuple[str, ...]] | None:
    """Match a queued GHA job's requested labels against the first matching route."""
    cleaned = tuple(str(lbl).strip() for lbl in labels if str(lbl).strip())
    lower = {lbl.lower() for lbl in cleaned}
    if not lower or "self-hosted" not in lower:
        return None
    for route in routes:
        if lower & set(route.match_any_labels):
            jit_labels = tuple(dict.fromkeys((*route.base_jit_labels, *cleaned)))
            return route, jit_labels
    return None


def _runner_satisfies(runner: dict[str, Any], required_labels: list[str]) -> bool:
    if runner.get("status") != "online" or runner.get("busy"):
        return False
    have = {str(lbl.get("name", "")).strip().lower() for lbl in (runner.get("labels") or [])}
    need = {str(lbl).strip().lower() for lbl in required_labels if str(lbl).strip()}
    return bool(need) and need.issubset(have)


def _has_matching_nomad_node(route: DispatchRoute, nodes: list[dict[str, Any]]) -> bool:
    pat = re.compile(route.target_node_regex)
    excluded = set(route.exclude_nodes)
    for node in nodes:
        if node.get("kernel") != route.kernel:
            continue
        if route.datacenters and node.get("datacenter") not in route.datacenters:
            continue
        machine = node.get("machine") or node.get("name") or ""
        if machine in excluded:
            continue
        if pat.search(machine):
            return True
    return False


def reconcile_once(
    gh: GitHubETagClient,
    nomad: NomadClient,
    repos: list[str] | tuple[str, ...],
    *,
    routes: tuple[DispatchRoute, ...] = DEFAULT_ROUTES,
    dry_run: bool = False,
    label_filter: str | None = None,
    job_prefix: str = "gha-ephemeral-",
) -> dict[str, Any]:
    """Run one reconciliation pass across repos and dispatch needed ephemeral runners."""
    summary: dict[str, Any] = {
        "dispatched": [],
        "skipped": [],
        "rate_remaining": gh.rate_remaining,
    }
    nodes_cache: list[dict[str, Any]] | None = None
    active_nomad_gha_ids: set[str] | None = None

    for repo in repos:
        active_runs = gh.list_active_runs(repo)
        queued_jobs: list[dict[str, Any]] = []
        for run in active_runs:
            queued_jobs.extend(gh.list_queued_jobs(repo, int(run["id"])))

        if not queued_jobs:
            continue

        available_runners = list(gh.list_runners(repo))
        if nodes_cache is None:
            nodes_cache = nomad.ready_nodes()
        if active_nomad_gha_ids is None:
            active_nomad_gha_ids = nomad.active_dispatched_gha_job_ids(prefix=job_prefix)

        for job in queued_jobs:
            gha_job_id = str(job.get("id") or "")
            labels = list(job.get("labels") or [])
            if label_filter and label_filter.lower() not in {lbl.lower() for lbl in labels}:
                summary["skipped"].append({"repo": repo, "gha_job_id": gha_job_id, "reason": "label_filter_mismatch"})
                continue

            matched = resolve_route(labels, routes)
            if matched is None:
                summary["skipped"].append(
                    {"repo": repo, "gha_job_id": gha_job_id, "reason": "unmatched_labels", "labels": labels}
                )
                continue
            route, jit_labels = matched

            if gha_job_id in active_nomad_gha_ids:
                summary["skipped"].append({"repo": repo, "gha_job_id": gha_job_id, "reason": "already_dispatched"})
                continue

            idle_idx = next(
                (i for i, runner in enumerate(available_runners) if _runner_satisfies(runner, labels)),
                None,
            )
            if idle_idx is not None:
                runner_name = available_runners.pop(idle_idx).get("name")
                summary["skipped"].append(
                    {
                        "repo": repo,
                        "gha_job_id": gha_job_id,
                        "reason": "idle_runner_available",
                        "runner": runner_name,
                    }
                )
                continue

            if not _has_matching_nomad_node(route, nodes_cache):
                summary["skipped"].append(
                    {
                        "repo": repo,
                        "gha_job_id": gha_job_id,
                        "reason": "no_ready_nomad_node",
                        "nomad_job": route.nomad_job,
                    }
                )
                continue

            runner_name = f"nomad-{route.platform_key}-{gha_job_id}-{secrets.token_hex(3)}"
            meta = {
                "runner_name": runner_name,
                "gha_job_id": gha_job_id,
                "repo": repo,
            }
            entry: dict[str, Any] = {
                "repo": repo,
                "gha_job_id": gha_job_id,
                "nomad_job": route.nomad_job,
                "runner_name": runner_name,
                "target_node_regex": route.target_node_regex,
                "labels": list(jit_labels),
                "dry_run": dry_run,
            }
            if not dry_run:
                jit = gh.generate_jitconfig(repo, name=runner_name, labels=list(jit_labels))
                encoded = jit.get("encoded_jit_config") or ""
                runner_id = (jit.get("runner") or {}).get("id")
                if not encoded:
                    if runner_id:
                        try:
                            gh.delete_runner(repo, runner_id)
                        except Exception:
                            pass
                    raise RuntimeError(f"GitHub generate-jitconfig returned empty config for {runner_name}")
                try:
                    dispatch_resp = nomad.dispatch_parameterized(
                        route.nomad_job,
                        encoded_jit_config=encoded,
                        meta=meta,
                    )
                except Exception:
                    if runner_id:
                        try:
                            gh.delete_runner(repo, runner_id)
                        except Exception:
                            pass
                    raise
                entry["dispatched_job_id"] = dispatch_resp.get("DispatchedJobID")
                entry["eval_id"] = dispatch_resp.get("EvalID")
                entry["github_runner_id"] = runner_id
                active_nomad_gha_ids.add(gha_job_id)

            summary["dispatched"].append(entry)

    summary["rate_remaining"] = gh.rate_remaining
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos", nargs="+", required=True, help="GitHub repos (owner/name)")
    parser.add_argument("--routes", type=Path, default=None, help="Path to JSON route config")
    parser.add_argument("--nomad-addr", default=None, help="Nomad HTTP address (default: NOMAD_ADDR or 127.0.0.1:4646)")
    parser.add_argument("--interval", type=float, default=20.0, help="Polling interval in seconds (default: 20)")
    parser.add_argument("--once", action="store_true", help="Run one reconciliation pass and exit")
    parser.add_argument("--dry-run", action="store_true", help="Do not mint JIT tokens or dispatch Nomad jobs")
    parser.add_argument("--label-filter", default=None, help="Only dispatch jobs containing this label (canary mode)")
    args = parser.parse_args(argv)

    routes = load_routes(args.routes)
    gh = GitHubETagClient()
    nomad = NomadClient(args.nomad_addr)

    if args.once:
        result = reconcile_once(gh, nomad, args.repos, routes=routes, dry_run=args.dry_run, label_filter=args.label_filter)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    while True:
        try:
            result = reconcile_once(gh, nomad, args.repos, routes=routes, dry_run=args.dry_run, label_filter=args.label_filter)
            if result["dispatched"]:
                print(json.dumps(result, ensure_ascii=False), flush=True)
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr, flush=True)
        time.sleep(max(5.0, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
