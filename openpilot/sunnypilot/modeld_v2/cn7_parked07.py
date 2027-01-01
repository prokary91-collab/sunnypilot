"""Parked-only 0.7 replay on the same accepted observations as 0.6.

This comparison assumes the original path is an exact, fixed reference.
It cannot observe a new camera view or estimate real obstacle clearance.
Only aggregate counts leave the replay. Never imported by either model runner.
"""
from collections import Counter, deque
import math


class CurveReview:
  def __init__(self):
    self.previous = None
    self.evidence = deque(maxlen=6)
    self.pending = deque()
    self.engaged = 0
    self.shift = self.heading = self.motion = self.applied = self.smoothed = 0.
    self.window = []
    self.bend_seen = False

  def _advance(self, now, speed):
    last, v, offset, width, sign, ahead, far_width = self.previous
    dt = now - last
    valid = 2.7 <= far_width <= 4.2
    inward = (sign * offset > .25 and sign * ahead > .20 and sign * ahead >= .6 * sign * offset)
    self.evidence.append(sign if valid and inward else 0)
    if sign != self.engaged or not valid or sign * offset < .14 or sign * ahead < .12:
      self.engaged = 0
    if sign and len(self.evidence) == 6 and all(k == sign for k in self.evidence):
      self.engaged = sign

    target = 0.
    if self.engaged:
      target = sign * min(.34, .65 * max(0., min(abs(offset), abs(ahead)) - .10),
                          max(0., .5 * min(width, far_width) - 1.25))

    # Reference displacements are known only in this retrospective simulation.
    effect = max(-.4, min(.4, .70 * (target - self.shift) - 1.15 * v * self.heading))
    self.smoothed += max(-1.5 * dt, min(1.5 * dt, effect - self.smoothed))
    self.pending.append((now + .22, self.smoothed))
    while self.pending and self.pending[0][0] <= last + 1.e-9:
      _, self.applied = self.pending.popleft()
    self.motion += (self.applied - self.motion) * (1. - math.exp(-dt / .10))
    increment = self.motion * dt / speed
    self.shift += speed * (self.heading + .5 * increment) * dt
    self.heading += increment

  def record(self, now, speed, offset, width, shape, ahead, far_width, counts):
    if self.previous is not None:
      self._advance(now, speed)
    sign = 1 if shape == "left" else -1 if shape == "right" else 0
    self.previous = now, speed, offset, width, sign, ahead, far_width
    self.window.append((shape, abs(offset - self.shift) - abs(offset)))
    if len(self.window) != 61:
      return

    labels = Counter(item[0] for item in self.window)
    road, n = labels.most_common(1)[0]
    if road == "straight" and n == 61 and self.bend_seen:
      road = "exit"
    if n >= .8 * 61 and road in ("left", "right", "exit"):
      change = math.fsum(item[1] for item in self.window) / 61
      key = "c07_" + road
      counts[key] += 1
      counts[key + "_better"] += int(change <= -.05)
      counts[key + "_worse"] += int(change >= .05)
    self.bend_seen |= len(labels) > 1 or "straight" not in labels
    self.window.clear()
