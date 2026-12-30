#!/usr/bin/env python3
"""Unit tests for merge_ordering.py."""

from __future__ import annotations

import unittest

import merge_ordering as mo


class TestMergeOrdering(unittest.TestCase):
    def test_excludes_lockfiles_docs_images_and_tests(self):
        numstat = "\n".join(
            [
                "1200\t800\tCargo.lock",
                "500\t10\tpackage-lock.json",
                "300\t20\tdocs/architecture.md",
                "-\t-\tassets/preview.png",
                "250\t40\tcore/src/tests/big_fixture.rs",
                "90\t10\tcore/src/planner_test.rs",
                "120\t30\tcore/src/planner.rs",
                "40\t10\text/shared_core/src/layout.rs",
            ]
        )
        self.assertEqual(mo.parse_numstat_product_lines(numstat), 200)

    def test_orders_user_named_then_priority_then_large_change_then_time(self):
        candidates = [
            mo.CandidateBranch("small-fix", "aaa", priority="normal", state_since="2026-12-10T01:00:00Z", effective_lines=15),
            mo.CandidateBranch("big-feature", "bbb", priority="normal", state_since="2026-12-10T08:00:00Z", effective_lines=680),
            mo.CandidateBranch("p0-hotfix", "ccc", priority="p0", state_since="2026-12-10T09:00:00Z", effective_lines=8),
            mo.CandidateBranch("user-named-feature", "ddd", user_named=True, priority="normal", state_since="2026-12-10T10:00:00Z", effective_lines=220),
            mo.CandidateBranch("p1-mid", "eee", priority="p1", state_since="2026-12-10T07:00:00Z", effective_lines=90),
            mo.CandidateBranch("small-fix-older", "fff", priority="normal", state_since="2026-12-10T00:30:00Z", effective_lines=15),
        ]

        ordered = mo.order_ready_branches(candidates)
        names = [cand.branch for cand, _ in ordered]
        self.assertEqual(
            names,
            [
                "user-named-feature",
                "p0-hotfix",
                "p1-mid",
                "big-feature",
                "small-fix-older",
                "small-fix",
            ],
        )


if __name__ == "__main__":
    unittest.main()
