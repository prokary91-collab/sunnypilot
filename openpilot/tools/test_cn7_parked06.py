"""Synthetic offline-only checks. No hardware, network, route, or message bus."""
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from openpilot.sunnypilot.modeld_v2 import cn7_offroad, cn7_status
from openpilot.sunnypilot.modeld_v2.cn7_parked06 import ParkedComparison


def sample(i, offset=.55, **kwargs):
  stamp = 2_000_000_000 + i * 50_000_000
  flags = dict(lat=False, manual=True, valid=True, speed=20., blinker=False, turn=False, lane_change=False)
  flags.update(kwargs)
  frame = NS(number=i, timestamp_ns=stamp, **flags)
  t = [10. * (n / 32.) ** 2 for n in range(33)]
  x = [192. * (n / 32.) ** 2 for n in range(33)]

  def lane(value):
    return NS(x=x, y=[value] * 33, yStd=[.1] * 33)

  model = NS(big=False, position=NS(t=t, x=[v * 20 for v in t], y=[0.] * 33),
             laneLines=[lane(-5.), lane(offset - 1.7), lane(offset + 1.7), lane(5.)],
             laneLineProbs=[.2, .98, .98, .2], frameId=i, timestampEof=stamp, modelExecutionTime=.02,
             action=NS(desiredCurvature=0.), meta=NS(laneChangeState="off"))
  return frame, model


def run_case(n=61, offset=.55, **kwargs):
  trial, totals = ParkedComparison(), Counter()
  for i in range(n):
    trial.observe(*sample(i, offset, **kwargs), 0., totals)
  return totals


class TestParked(unittest.TestCase):
  def test_mirror(self):
    self.assertEqual(run_case(offset=.55), run_case(offset=-.55))
    self.assertEqual(run_case()["b06_manual_better"], 1)

  def test_no_credit_at_centre(self):
    c = run_case(122, 0.)
    self.assertEqual((c["b06_manual"], c["b06_manual_better"], c["b06_manual_worse"]), (2, 0, 0))

  def test_separate_modes(self):
    self.assertEqual(run_case(lat=True, manual=False)["b06_assist"], 1)
    self.assertFalse(run_case(lat=True, manual=True))
    trial, c = ParkedComparison(), Counter()
    for i in range(100):
      trial.observe(*sample(i, lat=i >= 50, manual=i < 50), -.002, c)
    self.assertFalse(c)

  def test_skip(self):
    for kw in (dict(turn=True), dict(lane_change=True), dict(blinker=True), dict(valid=False),
               dict(speed=10.), dict(speed=40.), dict(speed=float("nan"))):
      self.assertFalse(run_case(**kw))
    self.assertFalse(run_case(60))

  def test_missing_or_invalid(self):
    for reason in ("missing", "geometry", "prob", "big", "time", "curvature", "sequence"):
      c, trial = Counter(), ParkedComparison()
      for i in range(100):
        f, m = sample(i)
        k = .002
        if i == 50:
          if reason == "missing":
            m.laneLines[1].yStd = []
          elif reason == "geometry":
            m.position.x[3] = float("nan")
          elif reason == "prob":
            m.laneLineProbs[2] = .5
          elif reason == "big":
            m.big = True
          elif reason == "time":
            f.timestamp_ns += 500_000_000
          elif reason == "curvature":
            k = None
          elif reason == "sequence":
            f.number -= 1
        trial.observe(f, m, k, c)
      self.assertEqual(c["b06_manual"], 0)

  def test_summary(self):
    route = "dummy"
    with tempfile.TemporaryDirectory() as folder, patch.object(cn7_status, "STATUS", Path(folder) / "out"):
      base = dict(computed=1, b06_manual=4, b06_assist=0, b06_manual_better=1, b06_manual_worse=2,
                  b06_worse_left=1, b06_worse_straight=1)
      cn7_status.write_status(route, "complete", base)
      self.assertNotIn(route, cn7_status.STATUS.read_text())
      self.assertEqual(cn7_status.read_status(route, comparison="manual"), "총 4  개선 1  악화 2")
      self.assertEqual(cn7_status.read_status(route, comparison="roads"), "직 1  좌 1  우 0  혼 0")
      self.assertEqual(cn7_status.read_status(route, comparison="assist"), "대상 구간 없음")
      self.assertEqual(cn7_status.read_status("different", comparison="manual"), "대기 중")
      cn7_status.write_status(route, "partial", {**base, "b06_far": 1})
      self.assertIn("일부 ※", cn7_status.read_status(route, comparison="manual"))
      cn7_status.write_status(route, "complete", {"computed": 1})
      self.assertEqual(cn7_status.read_status(route, comparison="roads"), "0.6 자료 없음")
      cn7_status.write_status(route, "complete", {**base, "b06_manual_worse": 5})
      self.assertEqual(cn7_status.read_status(route, comparison="manual"), "결과 확인 불가")

  def test_segment_review(self):
    from openpilot.sunnypilot.modeld_v2.cn7_diagnostic import Trial
    previous, base, totals = cn7_offroad.Previous(), Trial(), Counter()
    for first in (0, 40):
      events = {k: [] for k in ("modelV2", "modelDataV2SP", "carState", "carControl", "controlsState")}
      for i in range(first, first + 40):
        f, m = sample(i)
        for name, obj in (("modelV2", m), ("modelDataV2SP", NS(laneTurnDirection="none")),
                          ("carState", NS(canValid=True, vEgo=f.speed, steeringPressed=True, leftBlinker=False, rightBlinker=False)),
                          ("carControl", NS(latActive=False)), ("controlsState", NS(curvature=0.))):
          ts = f.timestamp_ns + (20_000_000 if name.startswith("model") else 0)
          events[name].append((ts, NS(logMonoTime=ts, valid=True, **{name: obj})))
      totals.update(cn7_offroad._review(events, base, lambda: True, previous))
    self.assertEqual(totals["b06_manual_better"], 1)
    self.assertEqual(totals["computed"], 0)
    self.assertLess(len(json.dumps(totals)), 8192)
    self.assertIsNone(cn7_offroad._review(events, base, lambda: False, previous))


if __name__ == "__main__":
  unittest.main()
