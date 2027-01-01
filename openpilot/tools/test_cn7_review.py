"""End-to-end parked replay with synthetic compressed cereal events."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import zstandard as zstd
from openpilot.cereal import log
from openpilot.selfdrive.ui.sunnypilot.layouts.settings import cn7_history_view as view
from openpilot.sunnypilot.modeld_v2 import cn7_chronos, cn7_history, cn7_offroad, cn7_status
from openpilot.sunnypilot.modeld_v2.cn7_logtime import SegmentInfo
from openpilot.tools.test_cn7_parked06 import sample

MONO = 10_000_000_000
WALL = 1_800_000_000_000_000_000
ROUTE = "00000001--0123456789"


def segment(first, stop, *, last, uncertainty=True):
  messages = []

  def add(t, key, **values):
    msg = log.Event.new_message(logMonoTime=t, valid=True)
    data = msg.init(key)
    for field, value in values.items():
      setattr(data, field, value)
    messages.append(msg)
    return data

  init = add(MONO, "initData", wallTimeNanos=WALL)
  params = init.params.init("entries", 2)
  params[0].key, params[0].value = "Blendful", b"0"
  params[1].key = "ModelManager_ActiveBundle"
  params[1].value = json.dumps({"internalName": "C1.1", "ref": cn7_chronos.REF}).encode()
  start = MONO + first * 50_000_000
  add(start, "sentinel", type="startOfSegment" if first else "startOfRoute")
  add(start, "clocks", wallTimeNanos=WALL + start - MONO)
  add(start, "carParams", carFingerprint=cn7_chronos.PLATFORM)
  for i in range(first, stop):
    t = MONO + i * 50_000_000
    add(t, "carState", vEgo=6., canValid=True, steeringPressed=i == 20, leftBlinker=True)
    add(t, "carControl", latActive=True)
    add(t, "controlsState", curvature=-.1)
    _, m = sample(i)
    model = add(t + 20_000_000, "modelV2", frameId=i, timestampEof=t, modelExecutionTime=.02,
                laneLineProbs=m.laneLineProbs, position=vars(m.position), roadEdgeStds=[.1, .1])
    lines = model.init("laneLines", 4)
    for j, line in enumerate(m.laneLines):
      lines[j].x, lines[j].y = line.x, line.y
      if uncertainty:
        lines[j].yStd = line.yStd
    edges = model.init("roadEdges", 2)
    for j, side in enumerate((-1., 2.)):
      edges[j].x, edges[j].y = [0., 5., 10., 15.], [side] * 4
    add(t + 21_000_000, "modelDataV2SP")
  add(MONO + stop * 50_000_000, "sentinel", type="endOfRoute" if last else "endOfSegment")
  return zstd.ZstdCompressor().compress(b"".join(e.to_bytes() for e in messages))


class TestReview(unittest.TestCase):
  def setUp(self):
    self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
    self.enterContext(patch.object(cn7_history, "HISTORY", self.root / "history.json"))
    self.enterContext(patch.object(cn7_status, "STATUS", self.root / "latest.json"))

  def write(self, index, data):
    folder = self.root / f"{ROUTE}--{index}"
    folder.mkdir()
    (folder / "rlog.zst").write_bytes(data)

  def run_review(self):
    cn7_offroad.review(ROUTE, [self.root], lambda: True)
    return cn7_status.read_snapshot()

  def test_turn_across_segments_and_repeat(self):
    self.write(0, segment(0, 16, last=False))
    self.write(1, segment(16, 36, last=True))
    for _ in range(2):
      last = self.run_review()
      self.assertEqual(last["state"], "complete", last)
      rows = cn7_history.read_history()
      self.assertEqual(len(rows), 1)
      self.assertEqual(last["counts"]["review_saved"], 1)
      self.assertEqual(rows[0]["started_at"], WALL / 1e9)
      counts = rows[0]["counts"]
      self.assertAlmostEqual(counts["review_km"], .011, delta=.001)
      self.assertEqual((counts["scene_left"], counts["scene_close"], counts["scene_turn_driver_input"]), (1, 1, 1))
      self.assertEqual(len(rows[0]["events"]), 2)
      self.assertEqual((counts["review_model"], counts["review_blend"]), (1, 1))
      self.assertTrue(any("C1.1 · Blendful 꺼짐" in name for name in view.options(rows)))
      html = view.details(rows, single=True)
      self.assertIn("경계 접근 1회", html)
      self.assertIn("보조 중 핸들 입력", html)
      self.assertIn("구간 0 +0.0초", html)
      self.assertIn("01/15 17:00:00", html)
      self.assertNotIn(ROUTE, html)

  def test_interrupted_and_missing_lane_uncertainty(self):
    self.write(0, segment(0, 41, last=True, uncertainty=False))
    cn7_offroad.review(ROUTE, [self.root], lambda: False)
    self.assertFalse(cn7_history.read_history())
    obj = self.run_review()
    self.assertEqual(obj["state"], "partial", obj)
    self.assertEqual(obj["counts"]["computed"], 0)
    self.assertEqual(obj["counts"]["scene_turn"], 1)
    self.assertEqual(cn7_history.read_history()[0]["state"], "partial")

  def test_bad_segment_does_not_join_two_short_turns(self):
    self.write(0, segment(0, 16, last=False))
    self.write(1, b"not a zstd stream")
    self.write(2, segment(16, 32, last=True))
    obj = self.run_review()
    self.assertEqual(obj["state"], "partial")
    self.assertEqual(obj["counts"].get("scene_turn", 0), 0)

  def test_truncated_tail_keeps_qualified_previous_episode(self):
    self.write(0, segment(0, 36, last=False))
    self.write(1, b"incomplete")
    obj = self.run_review()
    self.assertEqual(obj["state"], "partial")
    self.assertEqual(obj["counts"]["scene_turn"], 1)
    self.assertEqual(len(cn7_history.read_history()[0]["events"]), 2)

  def test_menu_groups_and_fallback_time(self):
    for n, blend in enumerate((1, 1, 2, 0)):
      cn7_history.save_history(str(n), "complete", {"review_model": 1, "review_blend": blend, "review_km": 2.5}, [])
    rows = cn7_history.read_history()
    choices = view.options(rows)
    self.assertEqual(len(choices), 8)
    self.assertIn("요약 · C1.1 · Blendful 꺼짐 · 2회", choices)
    for name, (group, single) in choices.items():
      body = view.details(group, single=single)
      if name == "전체 요약":
        self.assertIn("10.0km", body)
      if single:
        self.assertIn("시각 미상", name)
        self.assertIn("경계 접근 자료 없음", body)
        self.assertNotIn("회전 0회", body)

  def test_io_failure_preserves_latest_results(self):
    self.write(0, segment(0, 35, last=True))
    with patch.object(cn7_offroad, "save_history", side_effect=OSError("no space")):
      obj = self.run_review()
    self.assertEqual(obj["state"], "complete", obj)
    self.assertEqual(obj["counts"]["review_failed"], 1)
    self.assertEqual(obj["counts"]["scene_turn"], 1)
    self.assertFalse(cn7_history.read_history())

  def test_clock_fallback_and_jump(self):
    info = SegmentInfo()
    self.assertIsNone(info.utc(MONO))
    info.observe("initData", NS(logMonoTime=MONO, initData=NS(wallTimeNanos=WALL)))
    self.assertIsNone(info.utc(MONO))
    for jump in (0, 5):
      info.observe("clocks", NS(logMonoTime=MONO, valid=True, clocks=NS(wallTimeNanos=WALL + jump * 1_000_000_000)))
    self.assertIsNone(info.utc(MONO))
    self.assertEqual(view._when(None, "%H"), "시각 미상")


if __name__ == "__main__":
  unittest.main()
