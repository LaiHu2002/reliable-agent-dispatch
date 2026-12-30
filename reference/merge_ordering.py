#!/usr/bin/env python3
"""Large-change-first merge ordering for evergreen trunk queues.

Zero third-party dependencies (Python 3.10+ stdlib only).

Why not FIFO ("first ready, first merged")?
When dozens of coding agents merge into an evergreen trunk, small fixes land
continuously and shift shared paths/contracts, causing large multi-day branches
to fail rebase/CI repeatedly (starvation). Ordering ready branches by:

    1. user_named (explicitly requested by the human owner)
    2. priority (p0 -> p1 -> normal)
    3. effective product source lines DESC (large real changes merge first)
    4. state_since ASC (older ready branch first on ties)

prevents lockfile/generated-file inflation from masquerading as a large change
while letting heavy feature branches land cleanly before small tweaks rebase on
top of them.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
import subprocess
from typing import Iterable, Sequence


PRIORITY_RANK = {"p0": 0, "p1": 1, "p2": 2, "normal": 2}

DEFAULT_PRODUCT_PREFIXES = ("src/", "core/src/", "app/src/", "frontend/src/", "packages/")
DEFAULT_EXCLUDED_FILENAMES = {
    "cargo.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "poetry.lock",
    "uv.lock",
    "go.sum",
}
DEFAULT_EXCLUDED_SUFFIXES = (
    ".md",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".svg",
    ".gif",
    ".ico",
    ".lock",
)
DEFAULT_TEST_TOKENS = ("test", "tests", "spec", "fixture", "fixtures", "mock", "mocks", "__tests__")


@dataclass(frozen=True)
class CandidateBranch:
    branch: str
    head: str
    user_named: bool = False
    priority: str = "normal"
    state_since: str = ""
    effective_lines: int | None = None


def is_product_source_path(
    path: str,
    *,
    product_prefixes: Sequence[str] = DEFAULT_PRODUCT_PREFIXES,
    extra_src_roots: Sequence[str] = ("ext/", "crates/"),
) -> bool:
    """Return True only for non-test, non-lockfile product source code paths."""
    norm = path.replace("\\", "/").lstrip("./")
    if not norm:
        return False
    lower = norm.lower()
    posix = PurePosixPath(lower)
    if posix.name in DEFAULT_EXCLUDED_FILENAMES:
        return False
    if lower.endswith(DEFAULT_EXCLUDED_SUFFIXES):
        return False
    parts = posix.parts
    if any(part in DEFAULT_TEST_TOKENS for part in parts):
        return False
    stem = posix.stem
    if stem.startswith("test_") or stem.endswith(("_test", "_tests", ".test", ".spec")):
        return False
    if any(norm.startswith(prefix) for prefix in product_prefixes):
        return True
    return any(norm.startswith(root) and "/src/" in norm for root in extra_src_roots)


def parse_numstat_product_lines(
    numstat_output: str,
    *,
    product_prefixes: Sequence[str] = DEFAULT_PRODUCT_PREFIXES,
) -> int:
    """Sum added + deleted lines across product source files from `git diff --numstat`."""
    total = 0
    for line in numstat_output.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        added, deleted, path = parts
        if added == "-" or deleted == "-":
            continue
        if is_product_source_path(path, product_prefixes=product_prefixes):
            try:
                total += int(added) + int(deleted)
            except ValueError:
                continue
    return total


def git_effective_product_lines(
    repo_dir: str,
    base_ref: str,
    head_ref: str,
    *,
    product_prefixes: Sequence[str] = DEFAULT_PRODUCT_PREFIXES,
) -> int:
    """Run `git diff --numstat -w base...head` and count effective product lines."""
    proc = subprocess.run(
        ["git", "--no-replace-objects", "diff", "--numstat", "-w", f"{base_ref}...{head_ref}"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode not in (0, 128):
        return 0
    return parse_numstat_product_lines(proc.stdout, product_prefixes=product_prefixes)


def order_ready_branches(
    candidates: Iterable[CandidateBranch],
    *,
    line_counter=None,
) -> list[tuple[CandidateBranch, int]]:
    """Sort ready branches by: user_named -> priority -> effective_lines DESC -> state_since ASC."""
    scored: list[tuple[tuple[int, int, int, str, str], CandidateBranch, int]] = []
    for cand in candidates:
        lines = cand.effective_lines
        if lines is None:
            lines = int(line_counter(cand)) if line_counter is not None else 0
        prio_rank = PRIORITY_RANK.get((cand.priority or "normal").strip().lower(), 2)
        key = (
            0 if cand.user_named else 1,
            prio_rank,
            -lines,
            cand.state_since or "",
            cand.branch,
        )
        scored.append((key, cand, lines))
    scored.sort(key=lambda row: row[0])
    return [(cand, lines) for _, cand, lines in scored]
