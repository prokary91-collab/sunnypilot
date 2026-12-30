import unittest
from types import SimpleNamespace

from openpilot.selfdrive.ui.onroad.parked_pose import ParkedPose, valid_face


def window(check, shift=0., angle=-17., right=False):
  for i in range(141):
    check.add(shift + i / 20, i, right, angle)


class TestParkedPose(unittest.TestCase):
  def test_stable(self):
    check = ParkedPose()
    window(check)
    self.assertEqual(check.result, (-17., -17., -17.))
    self.assertFalse(check.samples)
    self.assertIn("-17.0", check.caption(8, True, -23.6))
    self.assertIn("-17.0", check.caption(8, False, -23.6))

  def test_pitch_floor(self):
    check = ParkedPose()
    window(check, angle=-29.5)
    self.assertIn("아래", check.caption(8, True, -23.6))
    self.assertIn("downward", check.caption(8, False, -23.6))
    check.reset()
    window(check, angle=-23.6)
    self.assertNotIn("downward", check.caption(8, False, -23.6))

  def test_interruption(self):
    for when, frame, right, angle in [(10, 81, False, -15), (4.1, 81, True, -15), (4.1, 2, False, -15),
                                       (4.1, 81, False, float("nan")), (4.1, 81, False, None)]:
      check = ParkedPose()
      for i in range(81):
        check.add(i / 20, i, False, -17.)
      self.assertTrue(check.samples)
      check.add(when, frame, right, angle)
      self.assertFalse(check.samples)
      self.assertIsNone(check.result)

  def test_stale_frames(self):
    check = ParkedPose()
    for i in range(301):
      check.add(i / 20, 10, False, -15.)
    self.assertIsNone(check.result)

  def test_settle_freeze_and_reopen(self):
    check = ParkedPose()
    for i in range(200):
      check.add(i / 20, i, False, -14. if 60 <= i < 140 else -44.)
    self.assertEqual(check.result, (-14., -14., -14.))
    check.reset()
    window(check, 20, -34., True)
    self.assertEqual(check.result, (-34., -34., -34.))

  def test_reject_corrupt_messages(self):
    good = dict(facePosition=[0., 0.], faceOrientation=[0., 0., 0.], faceOrientationStd=[.1, .1, .1], faceProb=.91)
    self.assertTrue(valid_face(SimpleNamespace(**good)))
    for bad in [dict(faceProb=1.01), dict(facePosition=[]), dict(faceOrientationStd=[.1]), dict(faceOrientation=[0., 0.]),
                dict(faceOrientationStd=[-.1, .1]), dict(facePosition=[float("nan"), 0.]), dict(faceProb=float("inf"))]:
      self.assertFalse(valid_face(SimpleNamespace(**(good | bad))))


if __name__ == "__main__":
  unittest.main()
