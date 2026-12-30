#!/usr/bin/env python3
"""Unit tests for nomad_gha_jit_dispatcher.py."""

from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import urllib.error

import nomad_gha_jit_dispatcher as disp


class FakeGitHub:
    def __init__(self, runs, queued_by_run, runners, *, jit_payload=None):
        self._runs = runs
        self._queued_by_run = queued_by_run
        self._runners = runners
        self._jit_payload = jit_payload or {"encoded_jit_config": "ENCODED_JIT", "runner": {"id": 9001}}
        self.rate_remaining = 4999
        self.generated: list[dict] = []
        self.deleted: list[tuple[str, int]] = []

    def list_active_runs(self, repo: str):
        return list(self._runs.get(repo, []))

    def list_queued_jobs(self, repo: str, run_id: int):
        return list(self._queued_by_run.get(run_id, []))

    def list_runners(self, repo: str):
        return list(self._runners.get(repo, []))

    def generate_jitconfig(self, repo: str, *, name: str, labels: list[str], **_kwargs):
        self.generated.append({"repo": repo, "name": name, "labels": labels})
        return dict(self._jit_payload)

    def delete_runner(self, repo: str, runner_id: int):
        self.deleted.append((repo, runner_id))


class FakeNomad:
    def __init__(self, nodes, active_ids=None, *, fail_dispatch=False):
        self._nodes = nodes
        self._active_ids = set(active_ids or ())
        self._fail_dispatch = fail_dispatch
        self.dispatched: list[dict] = []

    def ready_nodes(self):
        return list(self._nodes)

    def active_dispatched_gha_job_ids(self, prefix: str = "gha-ephemeral-"):
        return set(self._active_ids)

    def dispatch_parameterized(self, nomad_job_id: str, *, encoded_jit_config: str, meta: dict[str, str]):
        if self._fail_dispatch:
            raise disp.NomadAPIError(500, "scheduler unavailable", path=f"/v1/job/{nomad_job_id}/dispatch")
        self.dispatched.append({"job": nomad_job_id, "jit": encoded_jit_config, "meta": meta})
        return {"DispatchedJobID": f"{nomad_job_id}/dispatch-1", "EvalID": "eval-1"}


class TestNomadGhaJitDispatcher(unittest.TestCase):
    def test_etag_304_returns_cached_body_without_error(self):
        client = disp.GitHubETagClient(token="fake-token")

        class FakeResp:
            headers = {"ETag": '"etag-v1"', "X-RateLimit-Remaining": "4998"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"workflow_runs": [{"id": 42}]}).encode("utf-8")

        http_304 = urllib.error.HTTPError(
            url="https://api.github.com/repos/org/app/actions/runs",
            code=304,
            msg="Not Modified",
            hdrs={},
            fp=BytesIO(b""),
        )

        with mock.patch("urllib.request.urlopen", side_effect=[FakeResp(), http_304]) as mocked:
            first = client.request("GET", "/repos/org/app/actions/runs?status=queued")
            second = client.request("GET", "/repos/org/app/actions/runs?status=queued")
            self.assertEqual(first, {"workflow_runs": [{"id": 42}]})
            self.assertEqual(second, first)
            second_req = mocked.call_args_list[1][0][0]
            self.assertEqual(second_req.headers.get("If-none-match"), '"etag-v1"')

    def test_dispatches_ephemeral_runner_and_dedups_second_job_against_idle_runner(self):
        routes = disp.load_routes(Path(__file__).with_name("nomad_gha_routes.example.json"))
        gh = FakeGitHub(
            runs={"org/app": [{"id": 10}]},
            queued_by_run={
                10: [
                    {"id": 101, "status": "queued", "labels": ["self-hosted", "linux-ci"]},
                    {"id": 102, "status": "queued", "labels": ["self-hosted", "linux-ci"]},
                    {"id": 103, "status": "queued", "labels": ["self-hosted", "macos"]},
                ]
            },
            runners={
                "org/app": [
                    {
                        "name": "existing-idle-linux",
                        "status": "online",
                        "busy": False,
                        "labels": [{"name": "self-hosted"}, {"name": "linux-ci"}],
                    }
                ]
            },
        )
        nomad = FakeNomad(
            nodes=[
                {"id": "n1", "name": "spot-1", "machine": "spot-1", "datacenter": "cloud-spot", "kernel": "linux"},
                {"id": "n2", "name": "primary-workstation", "machine": "primary-workstation", "datacenter": "lan", "kernel": "darwin"},
            ]
        )

        result = disp.reconcile_once(gh, nomad, ["org/app"], routes=routes)

        # Job 101 takes the existing idle runner; job 102 dispatches on Nomad; job 103 skips because mac primary workstation is excluded
        self.assertEqual(len(result["dispatched"]), 1)
        self.assertEqual(result["dispatched"][0]["gha_job_id"], "102")
        self.assertEqual(result["dispatched"][0]["nomad_job"], "gha-ephemeral-linux")
        reasons = {row["gha_job_id"]: row["reason"] for row in result["skipped"]}
        self.assertEqual(reasons["101"], "idle_runner_available")
        self.assertEqual(reasons["103"], "no_ready_nomad_node")
        self.assertEqual(len(nomad.dispatched), 1)
        self.assertEqual(len(gh.deleted), 0)

    def test_skips_already_dispatched_and_respects_canary_label_filter(self):
        gh = FakeGitHub(
            runs={"org/app": [{"id": 20}]},
            queued_by_run={
                20: [
                    {"id": 201, "status": "queued", "labels": ["self-hosted", "linux", "canary"]},
                    {"id": 202, "status": "queued", "labels": ["self-hosted", "linux"]},
                ]
            },
            runners={"org/app": []},
        )
        nomad = FakeNomad(
            nodes=[{"id": "n1", "name": "spot-1", "machine": "spot-1", "datacenter": "lan", "kernel": "linux"}],
            active_ids={"201"},
        )

        result = disp.reconcile_once(gh, nomad, ["org/app"], label_filter="canary")
        self.assertEqual(result["dispatched"], [])
        reasons = {row["gha_job_id"]: row["reason"] for row in result["skipped"]}
        self.assertEqual(reasons["201"], "already_dispatched")
        self.assertEqual(reasons["202"], "label_filter_mismatch")

    def test_deletes_orphan_github_runner_when_nomad_dispatch_fails(self):
        gh = FakeGitHub(
            runs={"org/app": [{"id": 30}]},
            queued_by_run={30: [{"id": 301, "status": "queued", "labels": ["self-hosted", "linux"]}]},
            runners={"org/app": []},
            jit_payload={"encoded_jit_config": "SECRET_JIT", "runner": {"id": 7777}},
        )
        nomad = FakeNomad(
            nodes=[{"id": "n1", "name": "spot-1", "machine": "spot-1", "datacenter": "lan", "kernel": "linux"}],
            fail_dispatch=True,
        )

        with self.assertRaises(disp.NomadAPIError):
            disp.reconcile_once(gh, nomad, ["org/app"])
        self.assertEqual(gh.deleted, [("org/app", 7777)])

    def test_dry_run_never_mints_jit_or_dispatches(self):
        gh = FakeGitHub(
            runs={"org/app": [{"id": 40}]},
            queued_by_run={40: [{"id": 401, "status": "queued", "labels": ["self-hosted", "windows"]}]},
            runners={"org/app": []},
        )
        nomad = FakeNomad(
            nodes=[{"id": "w1", "name": "win-1", "machine": "win-1", "datacenter": "lan", "kernel": "windows"}],
        )

        result = disp.reconcile_once(gh, nomad, ["org/app"], dry_run=True)
        self.assertEqual(len(result["dispatched"]), 1)
        self.assertTrue(result["dispatched"][0]["dry_run"])
        self.assertEqual(gh.generated, [])
        self.assertEqual(nomad.dispatched, [])

    def test_load_routes_rejects_empty_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "routes.json"
            bad.write_text('{"routes": []}', encoding="utf-8")
            with self.assertRaises(ValueError):
                disp.load_routes(bad)


if __name__ == "__main__":
    unittest.main()
