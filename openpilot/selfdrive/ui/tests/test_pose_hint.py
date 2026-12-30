from types import SimpleNamespace
import unittest

from openpilot.selfdrive.ui.onroad.pose_hint import pose_hint


class TestPoseHint(unittest.TestCase):
  def setUp(self):
    self.ss = SimpleNamespace(alertType="driverDistracted1/permanent", alertText1="Pay Attention", alertText2="")
    self.flags = SimpleNamespace(pose=True, phone=False, sleep=False, eye=False)
    self.vision = SimpleNamespace(faceDetected=True, isDistracted=True, distractedTypes=self.flags)
    self.dm = SimpleNamespace(activePolicy="vision", alertLevel="one", visionPolicyState=self.vision, lockout=False)
    self.sm = State(driverMonitoringState=self.dm, selfdriveState=self.ss)
    self.sm.valid = dict.fromkeys(self.sm, True)
    self.sm.alive = dict.fromkeys(self.sm, True)
    self.sm.recv_time = dict.fromkeys(self.sm, 10.)

  def test_early_and_second_level(self):
    self.assertEqual(pose_hint(self.sm, self.ss, 10.1, "ko"), ("전방 주시 - 고개 방향 확인", ""))
    self.assertEqual(pose_hint(self.sm, self.ss, 10.1, "en"), ("Pay Attention - Check Head Pose", ""))
    self.ss.alertType = "driverDistracted2/permanent"
    self.ss.alertText2 = "Driver Distracted"
    self.fallback()
    self.dm.alertLevel = "two"
    self.assertEqual(pose_hint(self.sm, self.ss, 10.1, "ko"), ("전방을 주시하세요", "고개 방향 확인"))
    self.assertEqual(pose_hint(self.sm, self.ss, 10.1, "en"), ("Pay Attention", "Check Head Pose"))
    self.assertEqual(self.ss.alertText2, "Driver Distracted")

  def fallback(self):
    self.assertEqual(pose_hint(self.sm, self.ss, 10.1, "ko"), (self.ss.alertText1, self.ss.alertText2))

  def test_mixed_and_unreliable(self):
    for obj, key, value in ((self.flags, "pose", False), (self.flags, "phone", True), (self.flags, "sleep", True),
                            (self.flags, "eye", True), (self.vision, "faceDetected", False), (self.vision, "isDistracted", False),
                            (self.dm, "activePolicy", "wheeltouch"), (self.dm, "lockout", True), (self.dm, "alertLevel", "three"),
                            (self.ss, "alertText1", "Custom alert")):
      with self.subTest(key=key):
        previous = getattr(obj, key)
        setattr(obj, key, value)
        self.fallback()
        setattr(obj, key, previous)

  def test_freshness(self):
    for service in self.sm:
      for data, val in ((self.sm.alive, False), (self.sm.valid, False), (self.sm.recv_time, 9.), (self.sm.recv_time, 11.)):
        old = data[service]
        data[service] = val
        self.fallback()
        data[service] = old

  def test_takeover_and_unrelated_alerts_never_request_pose(self):
    for typ in ("driverDistracted3/permanent", "driverUnresponsive1/permanent", "tooDistracted/noEntry", "ldw/permanent", ""):
      self.ss.alertType = typ
      self.assertEqual(pose_hint(None, self.ss, 10., "ko"), ("Pay Attention", ""))


class State(dict):
  pass
