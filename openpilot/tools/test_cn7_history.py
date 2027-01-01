"""Parked history checks use synthetic data and a private temporary directory."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpilot.sunnypilot.modeld_v2 import cn7_history as history
from openpilot.sunnypilot.modeld_v2.cn7_status import _tag


def sample(segment=0):
  return dict(kind="turn", side="left", segment=segment, offset_s=2.5, time_utc=1800000000.5,
              duration_s=4., speed_kph=30., min_gap_m=None, assisted=True, steering_pressed=True,
              blinker=True, weak_lines=False, heading_deg=51., driver_input=True)


class TestHistory(unittest.TestCase):
  def setUp(self):
    self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
    self.path = self.folder / "history.json"
    self.enterContext(patch.object(history, "HISTORY", self.path))

  def test_round_trip_and_privacy(self):
    self.assertEqual(history.read_history(), [])
    route = "12345678--1234567890"
    counts = dict(frames=10, scene_entry=1, scene_turn=2, c07_left=1, b06_assist=2, conflict_assisted=3,
                  skip_low_speed=1, review_km=1.27, review_minutes=4.1, sum_delta=-.123, bend_left_left_toward=2)
    event = dict(sample(), kind="entry", min_gap_m=.2, time_utc=None, heading_deg=None)
    with patch.object(history.time, "time", return_value=1800009000):
      n = history.save_history(route, "complete", dict(counts, latitude=11, longitude=12),
                               [dict(event, route=route, longitude=12), sample(3)], started_at=1800000000)
    self.assertEqual(n, 1)
    self.assertEqual(history.read_history(), [dict(tag=_tag(route), reviewed_at=1800009000, started_at=1800000000,
                                                  state="complete", counts=counts, events=[event, sample(3)])])
    self.assertNotIn(route, self.path.read_text())
    self.assertEqual(self.path.stat().st_mode & 0o077, 0)

  def test_deduplication_and_no_downgrade(self):
    history.save_history("a", "partial", {"frames": 5}, [])
    history.save_history("b", "complete", {"frames": 8}, [])
    for state, n in (("complete", 10), ("complete", 10), ("partial", 1)):
      self.assertEqual(history.save_history("a", state, {"frames": n}, [sample(n)]), 2)
    for state in ("error", "missing", "running"):
      history.save_history("a", state, {}, [])
    a, b = history.read_history()
    self.assertEqual([a["tag"], b["tag"]], [_tag("a"), _tag("b")])
    self.assertEqual(a["state"], "complete")
    self.assertEqual(a["events"], [sample(10)])
    self.assertEqual(a["counts"]["frames"] + b["counts"]["frames"], 18)

  def test_bounds(self):
    for i in range(101):
      events = [sample(j) for j in range(55)] if i == 100 else []
      n = history.save_history(str(i), "complete", {"frames": i + 1}, events)
      self.assertEqual(n, min(100, i + 1))
    rows = history.read_history()
    self.assertEqual(len(rows), 100)
    self.assertEqual(rows[0]["tag"], _tag("1"))
    self.assertEqual(rows[-1]["events"], [sample(j) for j in range(7, 55)])

  def test_corruption(self):
    for raw in (b"broken", b"[]", b'{"version":1,"routes":[null]}', b"x" * (history.MAX_BYTES + 1)):
      self.path.write_bytes(raw)
      self.assertEqual(history.read_history(), [])
      self.assertEqual(history.save_history("a", "complete", {"computed": 4}, [sample()]), 1)
    valid, = history.read_history()
    partial = dict(valid, state="partial", counts={"frames": 1})
    invalid = dict(valid, counts={"frames": True})
    self.path.write_text(json.dumps({"version": 1, "routes": [valid, partial, invalid, None, 123]}))
    self.assertEqual(history.read_history(), [valid])

  def test_invalid_fields(self):
    bad = [None, {}, dict(sample(), time_utc=float("nan")), dict(sample(), kind="private"),
           dict(sample(), segment=True), dict(sample(), blinker="private")]
    history.save_history("a", "complete", {"computed": 1}, bad)
    self.assertEqual(history.read_history()[0]["events"], [])
    with self.assertRaises(ValueError):
      history.save_history("b", "complete", {"review_km": float("inf")}, [])
    self.assertEqual(len(history.read_history()), 1)

  def test_failure_preserves_last_good_file(self):
    history.save_history("a", "complete", {"computed": 2}, [])
    raw = self.path.read_bytes()
    with patch.object(history.os, "replace", side_effect=OSError):
      with self.assertRaises(OSError):
        history.save_history("b", "complete", {"computed": 2}, [])
    self.assertEqual(list(self.folder.iterdir()), [self.path])
    self.assertEqual(self.path.read_bytes(), raw)
    with patch.object(Path, "open", side_effect=PermissionError):
      self.assertEqual(history.read_history(), [])
      with self.assertRaises(PermissionError):
        history.save_history("b", "complete", {"computed": 2}, [])
    self.assertEqual(self.path.read_bytes(), raw)
