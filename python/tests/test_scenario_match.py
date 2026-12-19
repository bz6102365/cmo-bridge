"""Regression tests for cmo_scenario file selection (no live CMO required)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cmo_mcp


class PickScenarioFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def _make(self, name, title, mtime):
        path = self.dir / name
        path.write_text(
            "<ScenContainer><ScenTitle>%s</ScenTitle></ScenContainer>" % title,
            encoding="utf-8",
        )
        os.utime(path, (mtime, mtime))
        return str(path)

    def test_matches_scen_title_when_filename_lacks_year(self):
        # Regression: the live title was "Delta Force, 2017" while the file was
        # "1. Delta Force.scen"; the old filename-substring match failed and
        # the newest file (Snoopy) silently won as the fallback.
        delta = self._make("1. Delta Force.scen", "Delta Force, 2017", 1000)
        snoopy = self._make("4. Snoopy.scen", "Snoopy, 1969", 2000)
        chosen, kind = cmo_mcp._pick_scenario_file([snoopy, delta], "Delta Force, 2017")
        self.assertEqual(chosen, delta)
        self.assertEqual(kind, "ScenTitle")

    def test_title_match_ignores_case_and_extra_whitespace(self):
        delta = self._make("1. Delta Force.scen", "Delta Force, 2017", 1000)
        chosen, kind = cmo_mcp._pick_scenario_file([delta], "  delta   FORCE, 2017  ")
        self.assertEqual(chosen, delta)
        self.assertEqual(kind, "ScenTitle")

    def test_no_match_raises_instead_of_newest_mtime_fallback(self):
        delta = self._make("1. Delta Force.scen", "Delta Force, 2017", 1000)
        snoopy = self._make("4. Snoopy.scen", "Snoopy, 1969", 2000)
        with self.assertRaisesRegex(RuntimeError, "refusing mtime fallback"):
            cmo_mcp._pick_scenario_file([delta, snoopy], "Unknown Scenario")

    def test_ambiguous_scen_title_raises(self):
        one = self._make("a.scen", "Same Title", 1000)
        two = self._make("b.scen", "same title", 2000)
        with self.assertRaisesRegex(RuntimeError, "ambiguous"):
            cmo_mcp._pick_scenario_file([one, two], "Same Title")

    def test_missing_live_title_needs_a_single_candidate(self):
        delta = self._make("1. Delta Force.scen", "Delta Force, 2017", 1000)
        snoopy = self._make("4. Snoopy.scen", "Snoopy, 1969", 2000)
        with self.assertRaisesRegex(RuntimeError, "cannot determine current scenario title"):
            cmo_mcp._pick_scenario_file([delta, snoopy], "")
        chosen, kind = cmo_mcp._pick_scenario_file([delta], "")
        self.assertEqual(chosen, delta)
        self.assertEqual(kind, "only_candidate")


if __name__ == "__main__":
    unittest.main()
