"""Synthetic after-drive scene selection tests. No recorded data, controls or device."""
import json
import unittest
from collections import Counter
from types import SimpleNamespace as NS

from openpilot.sunnypilot.modeld_v2.cn7_scenes import SceneReview


def model(left=-2., right=2., confidence=.9, std=.2):
  def line(y):
    return NS(x=[0., 5., 10., 15.], y=[y] * 4)
  return NS(position=line(0.), roadEdges=[line(left), line(right)], roadEdgeStds=[std, std],
            laneLineProbs=[.1, confidence, .91, .1])


class TestScenes(unittest.TestCase):
  def setUp(self):
    self.events, self.counts = [], Counter()
    self.review = SceneReview(self.events)
    self.i = 0

  def feed(self, n, m=None, curvature=0., segment=0, clock=None, **params):
    for _ in range(n):
      f = dict(number=self.i, timestamp_ns=(self.i+1)*50_000_000, valid=True, speed=5.,
               lat=False, manual=False, lane_change=False, blinker=False)
      f.update(params)
      self.review.observe(NS(**f), m, curvature, self.counts, segment=segment, offset_s=self.i*.05, time_utc=clock)
      self.i += 1

  def finish(self):
    self.review.finish(self.counts)

  def test_both_turn_signs_and_press_during_assist(self):
    self.feed(10, curvature=-.1, blinker=True, lat=True, clock=1800000000.)
    self.feed(22, curvature=-.1, lat=True, manual=True)
    self.feed(23, curvature=.1, lat=True)
    self.feed(23, curvature=.1, manual=True)
    self.finish()
    self.finish()
    left, right = self.events
    self.assertEqual((left["side"], right["side"]), ("left", "right"))
    self.assertEqual(left["time_utc"], 1800000000.)
    self.assertIsNone(right["time_utc"])
    self.assertAlmostEqual(left["heading_deg"], 44.4)
    self.assertEqual(self.counts["scene_left"], 1)
    self.assertEqual(self.counts["scene_right"], 1)
    self.assertEqual(self.counts["scene_turn_pressed"], 2)
    self.assertEqual(self.counts["scene_turn_driver_input"], 1)
    self.assertTrue(left["driver_input"])
    self.assertFalse(right["driver_input"])
    json.dumps(self.events, allow_nan=False)

  def test_turn_needs_sustained_same_direction_and_valid_curvature(self):
    self.feed(32, curvature=-.1)  # 44 degrees, no blinker
    self.feed(80, curvature=.1, speed=19.)
    self.feed(25, curvature=.1, blinker=True)
    self.feed(1, curvature=float('nan'))
    self.feed(25, curvature=.1, blinker=True)
    self.feed(60, curvature=-.1, lane_change=True, blinker=True)
    self.feed(10, curvature=-.1, blinker=True)
    self.feed(10, curvature=.1, blinker=True)
    self.finish()
    self.assertFalse(self.events)

  def test_predicted_edge_delay_interruption_and_gap(self):
    self.feed(6, model(left=-1.15), lat=True)
    self.feed(8, model(left=-1.05), manual=True, segment=1)
    self.feed(6, model(), segment=1)
    self.feed(20, model(left=-1.1), segment=1)
    self.feed(12, model(right=1.2), segment=1, lat=True, manual=True)
    self.finish()
    self.assertEqual(self.counts["scene_close"], 2)
    self.assertEqual(self.counts["scene_entry_assisted"], 2)
    self.assertEqual(self.counts["scene_entry_driver_input"], 1)
    left, right = self.events
    self.assertEqual((left["segment"], right["segment"]), (0, 1))
    self.assertEqual(left["min_gap_m"], 1.05)
    self.assertEqual(right["side"], "right")
    self.assertFalse(left["driver_input"])
    self.assertTrue(right["driver_input"])

  def test_ignore_uncertain_edges_and_single_outlier(self):
    self.feed(50, model(left=-1., std=.7))
    m = model()
    m.position.y[2] = 1.8
    self.feed(50, m)
    m.position.y[1] = float("nan")
    self.feed(45, m)
    self.feed(30, model(left=-1.), speed=float("nan"))
    self.feed(30, model(left=-1.), valid=False)
    self.feed(30, model(left=-1.), lane_change=True)
    self.finish()
    self.assertFalse(self.events)

  def test_narrowing_does_not_require_gap_or_report_clearance(self):
    self.feed(45, model(-3., 3., std=1.))
    m = model(confidence=.4)
    del m.roadEdgeStds
    self.feed(23, m)
    self.finish()
    self.assertEqual(self.counts["scene_narrow"], 1)
    self.assertEqual(self.counts["scene_gap_frames"], 0)
    entry, = self.events
    self.assertEqual(entry["side"], "both")
    self.assertTrue(entry["weak_lines"])
    self.assertIsNone(entry["min_gap_m"])

  def test_steady_narrow_or_high_confidence_is_not_a_trigger(self):
    self.feed(50, model(confidence=.3))
    self.feed(50, model(-3., 3.))
    self.feed(50, model())
    self.finish()
    self.assertFalse(self.events)

  def test_never_join_across_discontinuities(self):
    self.feed(8, model(left=-1.1))
    self.i += 2
    self.feed(8, model(left=-1.1))
    self.feed(9, model(left=-1.1), segment=3)
    self.feed(60, model(-3., 3.), segment=3)
    self.feed(30, model(confidence=.5), segment=6)
    self.finish()
    self.assertFalse(self.events)

  def test_latest_per_kind_without_losing_totals(self):
    for segment in range(26):
      self.feed(48, model(left=-1.05), curvature=.1, segment=segment)
      self.finish()
    self.assertEqual(self.counts["scene_entry"], 26)
    self.assertEqual(self.counts["scene_turn"], 26)
    self.assertEqual(len(self.events), 48)
    self.assertEqual(self.events[0]["segment"], 2)


if __name__ == "__main__":
  unittest.main()
