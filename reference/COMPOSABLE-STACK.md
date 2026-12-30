# Composable Open-Source Stack Reference (v8, Zero-Dependency)

Two standalone, zero-third-party-dependency (Python 3.10+ stdlib only) reference modules extracted from [docs/composable-open-source-factory.md](../docs/composable-open-source-factory.md):

| File | Purpose |
| --- | --- |
| `nomad_gha_jit_dispatcher.py` | NAT-friendly Ephemeral JIT GitHub Actions Runner dispatcher for HashiCorp Nomad (ETag `304` zero-quota polling + official `generate-jitconfig` + Nomad parameterized batch dispatch + automatic orphan runner cleanup on failure). |
| `nomad_gha_routes.example.json` | Declarative JSON routing table mapping GHA runner labels to Nomad parameterized batch jobs (`mac`, `win-signer`, `win`, `linux` / cloud spot). |
| `test_nomad_gha_jit_dispatcher.py` | Full `unittest` suite covering ETag `304` caching, idle runner reuse, Nomad deduplication, canary label filtering, dry-run mode, and failure rollback. |
| `merge_ordering.py` | Large-change-first evergreen merge queue sorter (`user_named -> priority -> effective_product_lines DESC -> state_since ASC`) that strips lockfiles, docs, configs, images, and tests so real feature branches stop starving behind tiny fixes. |
| `test_merge_ordering.py` | Full `unittest` suite for path filtering and ordering invariants. |
| `setup_mergiraf.sh` | One-command setup to register `mergiraf` syntax-aware 3-way Git merge globally and wire `.git/info/attributes` without dirtying tracked files. |

## Quick Start

```bash
cd reference

# Run all v8 unit tests
python3 -m unittest test_nomad_gha_jit_dispatcher.py test_merge_ordering.py -v

# Dry-run one reconciliation pass against your GitHub repos + local Nomad
python3 nomad_gha_jit_dispatcher.py \
  --repos your-org/your-repo \
  --routes nomad_gha_routes.example.json \
  --nomad-addr http://127.0.0.1:4646 \
  --once --dry-run

# Canary mode: only dispatch ephemeral runners for jobs tagged with `nomad-canary`
python3 nomad_gha_jit_dispatcher.py \
  --repos your-org/your-repo \
  --routes nomad_gha_routes.example.json \
  --label-filter nomad-canary \
  --interval 20
```

## Minimal Nomad Parameterized Batch Job Sketch

Pair `nomad_gha_jit_dispatcher.py` with one parameterized batch job per OS/pool in Nomad (`priority = 95` so CI/release jobs preempt background dev builds cleanly):

```hcl
job "gha-ephemeral-linux" {
  datacenters = ["lan", "cloud-spot"]
  type        = "batch"
  priority    = 95

  parameterized {
    payload       = "required"
    meta_required = ["runner_name", "gha_job_id", "repo"]
  }

  group "runner" {
    restart { attempts = 0 }
    task "actions-runner" {
      driver = "raw_exec"
      dispatch_payload { file = "jit.cfg" }
      config {
        command = "/opt/actions-runner/run.sh"
        args    = ["--jitconfig", "${NOMAD_TASK_DIR}/jit.cfg"]
      }
      resources {
        cpu    = 4000
        memory = 6144
      }
    }
  }
}
```

MIT licensed.
