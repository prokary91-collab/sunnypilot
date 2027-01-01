"""Offline regressions using synthetic road geometry and camera timestamps."""
import unittest
from types import SimpleNamespace as NS

from openpilot.selfdrive.controls.lib.cn7_preview import CN7Preview


Q = .004
SPEED = 20.
PERIOD = 50_000_000


def frame(i, *, q=Q, right=1.50, closing=.40, width=3.40):
  # Both lane boundaries share a bend. The path closes by 'closing' metres at 20 m.
  x = [0., 5., 10., 15., 20., 25., 30.]
  path = [.5 * q * d**2 for d in x]

  def line(offset):
    return NS(x=x.copy(), y=[y + offset - closing * (d / 20.)**2 for d, y in zip(x, path)], yStd=[.10] * len(x))

  return NS(frameId=i, timestampEof=2_000_000_000 + i * PERIOD, big=False,
            action=NS(desiredCurvature=q), position=NS(x=x, y=path),
            laneLines=[NS(), line(right - width), line(right), NS()], laneLineProbs=[0., .97, .97, 0.])


def apply(ctrl, model, **overrides):
  args = dict(now_ns=model.timestampEof + 60_000_000, speed=SPEED, roll=0., active=True, manual=False, changing=False, valid=True)
  return ctrl.update(model, **{**args, **overrides})


class TestCN7Preview(unittest.TestCase):
  def tracking(self):
    ctrl = CN7Preview()
    levels = [apply(ctrl, frame(i)) for i in range(5)]
    self.assertEqual(levels[:2], [Q, Q])
    self.assertLess(levels[-1], Q)
    return ctrl

  def test_repeat_cannot_create_evidence(self):
    ctrl = CN7Preview()
    first = frame(0)
    for delay in range(50_000_000, 151_000_000, 10_000_000):
      self.assertEqual(apply(ctrl, first, now_ns=first.timestampEof + delay), Q)
    self.assertEqual(apply(ctrl, frame(1), now_ns=first.timestampEof + 160_000_000), Q)

  def test_no_correction_on_normal_bends_or_straights(self):
    for geom in (dict(right=1.70, closing=0.), dict(q=-Q), dict(q=0.), dict(closing=-.5), dict(closing=.01)):
      ctrl = CN7Preview()
      for i in range(30):
        m = frame(i, **geom)
        self.assertEqual(apply(ctrl, m), m.action.desiredCurvature, geom)

  def test_release_when_centered(self):
    ctrl = self.tracking()
    values = [apply(ctrl, frame(i, right=1.70, closing=0.)) for i in range(5, 45)]
    self.assertEqual(values[-10:], [Q] * 10)
    self.assertEqual(apply(ctrl, frame(45)), Q)

  def test_no_reversal_and_bounded_reduction(self):
    for speed, q in ((12., .001), (20., Q), (29., .002)):
      ctrl = CN7Preview()
      for i in range(12):
        target = apply(ctrl, frame(i, q=q, closing=.80), speed=speed)
        self.assertGreaterEqual(target, .5 * q - 1e-12)
        self.assertLessEqual((q - target) * speed**2, .80 + 1e-9)
        self.assertLessEqual(target, q)
      self.assertLess(target, q)

  def test_early_approach_requires_confirmation(self):
    ctrl = CN7Preview()
    targets = [apply(ctrl, frame(i, right=1.85, closing=.23, width=3.60)) for i in range(4)]
    self.assertEqual(targets[:2], [Q, Q])
    self.assertLess(targets[-1], Q)

  def test_unequal_clearances_do_not_imply_centering(self):
    ctrl = self.tracking()
    for i in range(5, 23):
      apply(ctrl, frame(i, right=1.55, closing=0., width=3.90))
    self.assertTrue(ctrl.tracking)
    for i in range(23, 35):
      apply(ctrl, frame(i, right=1.70, closing=0.))
    self.assertFalse(ctrl.tracking)
    self.assertEqual(ctrl.pending, 0.)

  def test_heading_drift_is_not_steady_centering(self):
    ctrl = self.tracking()
    for i in range(5, 20):
      m = frame(i, right=1.70, closing=0.)
      for line in (m.laneLines[1], m.laneLines[2], m.position):
        line.y = [y + .012 * x for x, y in zip(line.x, line.y)]
      apply(ctrl, m)
    self.assertTrue(ctrl.tracking)
    self.assertNotEqual(ctrl.pending, 0.)
    self.assertEqual(apply(ctrl, frame(20), manual=True), Q)
    self.assertEqual(ctrl.pending, 0.)

  def test_higher_acceleration_bounds(self):
    for speed in (18., 25., 32.):
      ctrl = CN7Preview()
      q = .010
      for i in range(10):
        target = apply(ctrl, frame(i, q=q, closing=.90), speed=speed)
        self.assertLessEqual((q - target) * speed**2, min(.80 + max(0., q * speed**2 - 2.2), 2.) + 1e-9)
        self.assertLessEqual((target - q) * speed**2, .30 + 1e-9)
        self.assertGreaterEqual(target, .5 * q - 1e-12)

  def test_lane_fit_must_predict_held_out_point(self):
    ctrl = self.tracking()
    m = frame(5)
    m.laneLines[2].y[4] += .20
    self.assertEqual(apply(ctrl, m), Q)
    self.assertFalse(ctrl.tracking)

  def test_no_growth_toward_close_boundary(self):
    ctrl = self.tracking()
    for i in range(5, 15):
      m = frame(i, right=max(.70, 1.5 - (i - 4) * .20), closing=-.20)
      q = apply(ctrl, m)
      if i >= 8:
        self.assertLessEqual(q, Q)

  def test_driver_or_maneuver_cancels_and_blocks_reentry(self):
    for flag in ('manual', 'changing'):
      ctrl = self.tracking()
      self.assertEqual(apply(ctrl, frame(5), **{flag: True}), Q)
      for i in range(6, 25):
        self.assertEqual(apply(ctrl, frame(i)), Q)
      self.assertLess([apply(ctrl, frame(i)) for i in range(25, 32)][-1], Q)

  def test_controller_or_input_unavailable(self):
    for kwargs in (dict(active=False), dict(valid=False), dict(speed=0.), dict(speed=40.), dict(speed=float('nan')),
                   dict(roll=1.), dict(roll=float('nan'))):
      ctrl = self.tracking()
      self.assertEqual(apply(ctrl, frame(5), **kwargs), Q, kwargs)
      self.assertEqual(apply(ctrl, frame(6)), Q)

  def test_future_or_stale_frame_cancels_even_on_reuse(self):
    for age in (-1, 200_000_001):
      ctrl = self.tracking()
      m = frame(4)
      self.assertEqual(apply(ctrl, m, now_ns=m.timestampEof + age), Q)
      self.assertEqual(apply(ctrl, frame(5)), Q)

  def test_discontinuities_cancel_evidence(self):
    for fid, dt in ((3, PERIOD), (6, PERIOD), (5, 0), (5, -PERIOD), (5, 150_000_000)):
      ctrl = self.tracking()
      m = frame(fid)
      m.timestampEof = frame(4).timestampEof + dt
      self.assertEqual(apply(ctrl, m), Q, (fid, dt))

  def test_corrupt_or_uncertain_geometry_releases(self):
    for issue in ('big', 'drop', 'confidence', 'nan', 'std', 'short', 'reversed', 'jump', 'width'):
      with self.subTest(issue=issue):
        ctrl = self.tracking()
        m = frame(5)
        if issue == 'big':
          m.big = True
        elif issue == 'drop':
          m.laneLines.pop()
        elif issue == 'confidence':
          m.laneLineProbs[2] = .10
        elif issue == 'nan':
          m.position.y[2] = float('nan')
        elif issue == 'std':
          m.laneLines[2].yStd[4] = .90
        elif issue == 'short':
          m.position.x.pop()
        elif issue == 'reversed':
          m.laneLines[1].x.reverse()
        elif issue == 'jump':
          m = frame(5, right=.70)
        elif issue == 'width':
          m = frame(5, width=5.)
        self.assertEqual(apply(ctrl, m), Q)
        self.assertEqual(apply(ctrl, frame(6)), Q)


if __name__ == '__main__':
  unittest.main()
