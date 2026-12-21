"""Check the archive lock and demo documents shipped with the repository."""

import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ReleaseTests(unittest.TestCase):
    def test_v1_sources_match_the_archive_lock(self):
        for line in (ROOT / "evaluation/v1-checksums.sha256").read_text().splitlines():
            digest, name = line.split(maxsplit=1)
            self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), digest)

    def test_demo_and_trace_assets_are_present(self):
        report = (ROOT / "docs/case-preview.html").read_text(encoding="utf-8")
        self.assertIn("Synthetic Office Supplier", report)
        self.assertIn("S$28,000.00", report)
        self.assertTrue((ROOT / "docs/case-preview.png").is_file())
        with (ROOT / "evaluation/results/agent_scripted_manifest.json").open() as manifest:
            self.assertTrue(all(case["required"] and case["facts"] for case in json.load(manifest)))
