"""Standalone CN7 checks. Synthetic signals only, no vehicle or GUI dependencies."""
import ast
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from openpilot.sunnypilot.modeld_v2 import cn7_status
from openpilot.sunnypilot.modeld_v2.cn7_conflicts import ConflictReview

ROOT = Path(__file__).resolve().parents[1]
TARGET = "HYUNDAI_ELANTRA_HEV_2024"


def definitions(path, names, env):
  # Source-level unit tests. Use the full MADS suite in a complete checkout.
  source = ast.parse((ROOT / path).read_text())
  source.body = [n for n in source.body if getattr(n, "name", "") in names or
                 (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in names)]
  exec(compile("from __future__ import annotations\n" + ast.unparse(source), path, "exec"), env)


class Signals(list):
  has = list.__contains__
  add = list.append


class TestBrake(unittest.TestCase):
  def setUp(self):
    self.env = dict(EventName=NS(pcmEnable=1, buttonEnable=2),
                    EventNameSP=NS(lkasEnable=3, silentLkasEnable=4, lkasDisable=5,
                                   silentLkasDisable=6, pedalPressedAlertOnly=7),
                    ALTERNATIVE_EXPERIENCE=NS(ENABLE_MADS=1, MADS_DISENGAGE_LATERAL_ON_BRAKE=2,
                                               MADS_PAUSE_LATERAL_ON_BRAKE=4))
    definitions("sunnypilot/mads/helpers.py",
                {"CN7_HEV_PLATFORM", "cn7_brake_disengage", "MadsSteeringModeOnBrake", "get_mads_limited_brands",
                 "read_steering_mode_param", "set_alternative_experience"}, self.env)
    definitions("sunnypilot/mads/mads.py", {"ModularAssistiveDrivingSystem"}, self.env)

  def test_policy_and_no_writes(self):
    for enabled in (True, False):
      for saved in (0, 1, 2):
        for brand, platform in (("hyundai", TARGET), ("hyundai", TARGET + "_OTHER"), ("other", TARGET)):
          cp = NS(brand=brand, carFingerprint=platform, alternativeExperience=0)
          prefs = NS(get_bool=lambda key: enabled, get=lambda key, **kw: saved)
          mode = 2 if brand == "hyundai" and platform == TARGET else saved
          self.assertEqual(self.env["read_steering_mode_param"](cp, NS(), prefs), mode)
          self.env["set_alternative_experience"](cp, NS(), prefs)
          self.assertEqual(cp.alternativeExperience, [1, 5, 3][mode] if enabled else 0)

  def test_veto_keeps_faults_and_disengagement(self):
    for active in (False, True):
      sd = NS(enabled=active, events=Signals([1, 1, 2, 100]), events_sp=Signals([3, 4, 3, 200]))
      if active:
        sd.events_sp.add(6)
      self.env["ModularAssistiveDrivingSystem"]._cn7_brake_priority(sd)
      self.assertEqual(sd.events, [100])
      self.assertEqual(sd.events_sp, [200, 5 if active else 7])


def prediction(side=1):
  xs = [0., 15., 20., 25.]
  def line(values):
    return NS(x=xs, y=[v*side for v in values], yStd=[.1]*4)
  l, r = line([-2.4, -2., -1.6, -1.1]), line([1., 1.4, 1.8, 2.3])
  return NS(laneLines=[None, l if side > 0 else r, r if side > 0 else l, None],
            laneLineProbs=[0., .95, .95, 0.], position=line([0., 1., 1.5, 1.95]))


def sample(i, side=1, **changes):
  values = dict(number=i, timestamp_ns=(i+1)*50_000_000, base=.004*side,
                blinker=False, lane_change=False, turn=False, speed=20., valid=True, lat=True)
  values.update(changes)
  return NS(**values)


class TestParkedReview(unittest.TestCase):
  def test_both_directions_and_passive(self):
    for side, key in [(1, "right"), (-1, "left")]:
      for assisted in (False, True):
        trial, counts = ConflictReview(), Counter()
        for i in range(35):
          trial.observe(sample(i, side, lat=assisted), prediction(side), counts)
        self.assertEqual(counts["conflict_" + key], 1)
        self.assertEqual(counts["conflict_assisted"], int(assisted))

  def test_reject_manoeuvres_and_bad_data(self):
    for field, value in [('turn', True), ('blinker', True), ('lane_change', True), ('speed', 8.),
                         ('speed', float('nan')), ('base', float('nan')), ('valid', False)]:
      trial, counts = ConflictReview(), Counter()
      for i in range(6):
        trial.observe(sample(i, **{field: value}), prediction(), counts)
      self.assertEqual(counts["conflict_right"], 0)

  def test_no_duplicates_or_missing_history(self):
    review, counts = ConflictReview(), Counter()
    for i in [0, 0, 0, 1, 2, 3, 6, 7, 8]:
      review.observe(sample(i), prediction(), counts)
    self.assertEqual(counts["conflict_right"], 0)

  def test_missing_or_weak_lines(self):
    for mutation in ('deviation', 'weak', 'nan', 'short', 'width', 'centered'):
      trial, counts, m = ConflictReview(), Counter(), prediction()
      if mutation == 'deviation':
        m.laneLines[2].yStd = []
      elif mutation == 'weak':
        m.laneLineProbs[2] = .3
      elif mutation == 'nan':
        m.laneLines[1].y[0] = float("nan")
      elif mutation == 'short':
        m.position.x = [0., 2., 3., 4.]
      elif mutation == 'width':
        m.laneLines[2].y[0] = 7.
      else:
        m.position.y = [0., -.3, .1, .6]
      for i in range(5):
        trial.observe(sample(i), m, counts)
      self.assertEqual(counts["conflict_right"], 0)

  def test_status_separates_stale_or_empty_results(self):
    with tempfile.TemporaryDirectory() as td, patch.object(cn7_status, "STATUS", Path(td) / "status"):
      cn7_status.write_status("sample", "complete", {"computed": 10})
      self.assertEqual(cn7_status.read_status("sample", conflicts=True), "평가 자료 없음")
      cn7_status.write_status("sample", "partial", {"computed": 0, "conflict_screened": 5, "conflict_right": 1})
      self.assertEqual(cn7_status.read_status("sample", conflicts=True), "일부 · 좌 0  우 1  보조 중 0")
      self.assertEqual(cn7_status.read_status("different", conflicts=True), "대기 중")
      self.assertNotIn("sample", cn7_status.STATUS.read_text())


if __name__ == "__main__":
  unittest.main()
