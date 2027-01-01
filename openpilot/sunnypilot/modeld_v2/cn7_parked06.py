"""CN7 0.6 B: aggregate a hypothetical lateral-motion comparison on finished logs.

The parked reader is the only consumer. No messaging, device, control or parameter
interfaces. The observed path stays fixed. This cannot predict actual clearance.
"""
import math
from collections import Counter, deque

import numpy as np

from openpilot.sunnypilot.modeld_v2.cn7_parked07 import CurveReview

WINDOW = 61  # non-overlapping groups of approximately 3 s at 20 Hz
MIN_SPEED = 40 / 3.6
MAX_SPEED = 130 / 3.6


def _geometry(model):
  """Get left-positive offsets now and at the model's 0.8 s prediction."""
  if model.big or len(model.laneLines) != 4 or len(model.laneLineProbs) != 4:
    return None
  if not all(.80 <= model.laneLineProbs[j] <= 1. for j in (1, 2)):
    return None

  def vector(values):
    a = np.asarray(list(values), dtype=float)
    if a.shape != (33,) or not np.isfinite(a).all():
      raise ValueError("missing points")
    return a

  t = vector(model.position.t)
  if t[0] > 0. or t[-1] < .8 or (np.diff(t) <= 0.).any():
    return None
  x = float(np.interp(.8, t, vector(model.position.x)))
  y = float(np.interp(.8, t, vector(model.position.y)))
  if not 0. < x < 40.:
    return None

  def boundary(line):
    xs, ys = vector(line.x), vector(line.y)
    std = vector(line.yStd)
    if (std < 0).any() or xs[0] != 0. or xs[-1] < x or (np.diff(xs) <= 0.).any():
      raise ValueError("unsupported lane")
    return float(ys[0]), float(np.interp(x, xs, ys))

  left, far_left = boundary(model.laneLines[1])
  right, far_right = boundary(model.laneLines[2])
  if not left < 0. < right or not 2.7 <= right - left <= 4.2:
    return None
  return .5 * (left + right), x, .5 * (far_left + far_right) - y, far_right - far_left, right - left


class ParkedComparison:
  """Carry relative pose between windows in one uninterrupted recording only."""
  def __init__(self):
    self.previous = None
    self.pending = deque()
    self.history = deque(maxlen=5)
    self.filtered = self.forecast = None
    self.trend = self.last_effect = self.effect = self.aim = 0.
    self.shift = self.heading = 0.
    self.stable = 0
    self.tracking = False
    self.window = []
    self.origin = 0
    self.curves = CurveReview()

  def observe(self, frame, model, curvature, counts):
    if (not frame.valid or frame.blinker or frame.turn or frame.lane_change or (frame.lat and frame.manual)
        or frame.timestamp_ns <= 0 or not MIN_SPEED <= frame.speed <= MAX_SPEED
        or curvature is None or not math.isfinite(curvature)):
      if self.previous is not None:
        self.__init__()
      return
    try:
      geometry = _geometry(model)
      if geometry is None:
        if self.previous is not None:
          self.__init__()
        return
      self._record(frame, geometry, curvature, counts)
    except (ArithmeticError, ValueError, TypeError, IndexError, AttributeError):
      counts["b06_skipped"] += 1
      self.__init__()

  def _record(self, frame, geometry, curvature, counts):
    if self.previous is not None:
      last_id, last_ns, last_mode, _, _, _ = self.previous
      if (frame.number != last_id + 1 or not 25_000_000 <= frame.timestamp_ns - last_ns <= 75_000_000
          or last_mode != frame.lat):
        self.__init__()

    offset, x, forecast, width, near_width = geometry
    if self.previous is None:
      self.origin = frame.timestamp_ns
    else:
      _, last_ns, _, obs, future, usable = self.previous
      dt = (frame.timestamp_ns - last_ns) * 1e-9
      t = (frame.timestamp_ns - self.origin) * 1e-9
      last_t = (last_ns - self.origin) * 1e-9
      while self.pending and self.pending[0][0] <= last_t + 1.e-9:
        _, self.aim = self.pending.popleft()
      self.effect += (self.aim - self.effect) * (1. - math.exp(-dt / .10))
      angle = self.effect * dt / frame.speed
      self.shift += frame.speed * (self.heading + .5 * angle) * dt
      self.heading += angle
      # One frame of observation latency. Neither forecast nor feedback sees future samples.
      old = self.filtered
      if old is None:
        self.filtered = obs
      else:
        self.filtered += (obs - old) * (1. - math.exp(-dt / .13))
        self.trend += ((self.filtered - old) / dt - self.trend) * (1. - math.exp(-dt / .20))
      self.history.append(self.filtered)
      self.stable = self.stable + 1 if abs(self.filtered) < .14 and abs(self.trend) < .06 else 0
      if self.stable >= 6:
        self.tracking = False
      if not usable:
        future = self.filtered
      if self.forecast is None:
        self.forecast = future
      self.forecast += (future - self.forecast) * (1. - math.exp(-dt / .14))
      sustained = len(self.history) == 5 and (min(self.history) > .25 or max(self.history) < -.25)
      if sustained and usable and self.forecast * self.filtered > 0. and abs(self.forecast) > .20:
        self.tracking = True
      error = math.copysign(max(0., abs(self.forecast) - .12), self.forecast)
      effect = max(-.4, min(.4, .75 * error + .35 * self.trend)) if self.tracking else 0.
      self.last_effect += max(-1.5 * dt, min(1.5 * dt, effect - self.last_effect))
      self.pending.append((t + .22, self.last_effect))

    simulated = offset - self.shift
    if not all(map(math.isfinite, (simulated, self.heading, self.last_effect))):
      raise ValueError("invalid estimate")
    self.previous = (frame.number, frame.timestamp_ns, frame.lat, simulated,
                     forecast - self.shift - x * self.heading, 2.7 <= width <= 4.2)
    shape = "straight" if abs(curvature) <= .0015 else ("left" if curvature < 0. else "right")
    self.curves.record((frame.timestamp_ns - self.origin) * 1e-9, frame.speed, offset, near_width,
                       shape, forecast, width, counts)
    self.window.append((shape, abs(simulated) - abs(offset), abs(self.shift)))
    if len(self.window) == WINDOW:
      shape, freq = Counter(row[0] for row in self.window).most_common(1)[0]
      if freq < .8 * WINDOW:
        shape = "mixed"
      change = math.fsum(row[1] for row in self.window) / WINDOW
      key = "b06_assist" if frame.lat else "b06_manual"
      counts[key] += 1
      counts[key + "_better"] += int(change <= -.05)
      counts[key + "_worse"] += int(change >= .05)
      counts["b06_worse_" + shape] += int(change >= .05)
      counts["b06_far"] += int(max(r[2] for r in self.window) > 1.)
      self.window.clear()
