"""Unit tests for the time-control overshoot fixes (mocks only, no CMO needed)."""
import unittest
from unittest.mock import patch

import cmo_mcp


class TimeControlTests(unittest.TestCase):
    def test_is_running_returns_as_soon_as_clock_advances(self):
        with patch.object(cmo_mcp, "_current_time", side_effect=[100, 100, 110]), \
             patch.object(cmo_mcp.time, "sleep") as sleeper:
            self.assertTrue(cmo_mcp._is_running(wait=60))
            self.assertEqual(sleeper.call_count, 2)

    def test_quick_pause_waits_for_three_stable_samples(self):
        with patch.object(cmo_mcp, "key_press") as key_press, \
             patch.object(cmo_mcp, "_current_time", side_effect=[100, 101, 101, 101, 101]), \
             patch.object(cmo_mcp.time, "sleep"):
            out = cmo_mcp._quick_pause()
        self.assertTrue(out["paused"])
        self.assertEqual(out["time"], 101)
        key_press.assert_called_once_with(0x20)


if __name__ == "__main__":
    unittest.main()
