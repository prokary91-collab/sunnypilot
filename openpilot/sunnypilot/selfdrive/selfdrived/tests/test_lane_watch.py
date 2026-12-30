import unittest
from types import SimpleNamespace as NS

from openpilot.sunnypilot.selfdrive.selfdrived.lane_watch import LaneWatch


class TestLaneWatch(unittest.TestCase):
  def setUp(self):
    self.watch = LaneWatch()
    self.frame = 0

  def step(self, left=1.6, right=1.6, lp=.9, rp=.9, angle=0., turn=0, k=0., v=15., active=True,
           changing=False, empty=False, dt=.05, repeat=False):
    self.frame += int(not repeat)
    lines = [NS(y=[]), NS(y=[-left]), NS(y=[right]), NS(y=[])]
    model = NS(laneLines=[] if empty else lines, laneLineProbs=[0., lp, rp, 0.],
               action=NS(desiredCurvature=k), frameId=self.frame)
    car = NS(vEgo=v, steeringAngleDeg=angle, leftBlinker=turn in (1, 2), rightBlinker=turn in (-1, 2))
    now = (self.watch.last_t or 0.) + dt
    return self.watch.update(now, model, car, active=active, changing=changing)

  def test_straight_and_inside_both_curves(self):
    for left, right, expected, k in [(1.1, 2.1, "left", 0.), (1., 2., "left", -.008), (2., 1., "right", .008)]:
      self.assertFalse(self.step())
      self.assertEqual([self.step(left, right, k=k) for _ in range(3)], ["", "", expected])

  def test_no_accumulation_when_alternating_or_centered(self):
    for _ in range(8):
      self.assertFalse(self.step(1.1, 2.))
      self.assertFalse(self.step(2., 1.1))
    self.assertFalse(any(self.step() for _ in range(10)))

  def test_untrustworthy_or_deliberate_changes(self):
    for kwargs in (dict(lp=.4), dict(rp=.4), dict(lp=float("nan")), dict(k=float("inf")), dict(v=2.),
                   dict(v=float("nan")), dict(turn=1), dict(turn=-1), dict(turn=2), dict(empty=True),
                   dict(active=False), dict(changing=True), dict(dt=.3), dict(repeat=True)):
      self.assertFalse(any(self.step(1., 2., **kwargs) for _ in range(6)), kwargs)
    for pair in ((1., 1.2), (1., 3.8), (-.1, 3.2), (1.19, 1.32)):
      self.assertFalse(any(self.step(*pair) for _ in range(6)))

  def test_after_turn_and_countersteer(self):
    for direction in (1, -1):
      self.assertFalse(self.step(angle=direction*60., turn=direction))
      self.assertEqual([self.step(lp=.2, rp=.1, k=-direction*.015) for _ in range(3)], ["", "", "turn"])
      self.assertFalse(self.step(lp=.1, rp=.1, angle=-direction*30., k=-direction*.015))
      self.assertFalse(any(self.step(lp=.2, rp=.1, k=-direction*.015) for _ in range(4)))

  def test_discontinuity_and_expiry(self):
    for kwargs in (dict(changing=True), dict(active=False), dict(dt=.4), dict(empty=True), dict(turn=2)):
      self.step(angle=80., turn=1)
      self.step(**kwargs)
      self.assertFalse(any(self.step(lp=.1, rp=.1, k=-.02) for _ in range(4)))
    self.step(angle=60., turn=1)
    for _ in range(65):
      self.step()
    self.assertFalse(any(self.step(lp=.1, rp=.1, k=-.02) for _ in range(4)))

  def test_wrong_direction_straight_or_single_good_line(self):
    for kwargs in (dict(k=.01), dict(k=0.), dict(k=-.02, rp=.8)):
      self.step(angle=75., turn=1)
      self.assertFalse(any(self.step(lp=.2, **({"rp": .2} | kwargs)) for _ in range(8)))

  def test_dropouts_do_not_trigger(self):
    self.step(left=1., right=2.)
    self.step(left=1., right=2.)
    self.assertFalse(self.step(left=1., right=2., dt=.21))
    self.assertFalse(self.step(left=1., right=2., repeat=True))
    self.assertFalse(self.step(left=1., right=2.))


if __name__ == "__main__":
  unittest.main()
