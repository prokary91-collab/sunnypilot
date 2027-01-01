"""CN7 right bend candidate for isolated simulation and parked replay.

Positive curvature and lane y point right. The return value is an input to
the original curvature limiter. No engagement, actuator or parameter writes.
"""
from dataclasses import dataclass
from statistics import median
import numpy as np

PLATFORM = "HYUNDAI_ELANTRA_HEV_2024"
X = (0., 15., 20., 25.)


def _coordinates(line, *, uncertainty=False):
  x = np.asarray(list(line.x), dtype=float)
  y = np.asarray(list(line.y), dtype=float)
  if not (4 <= x.size <= 128 and x.ndim == 1 and x.shape == y.shape and np.isfinite(x).all()
          and np.isfinite(y).all() and (np.diff(x) > 0.).all() and x[0] <= 1. and x[-1] >= X[-1]):
    raise ValueError("path coverage")
  sigma = 0.
  if uncertainty:
    s = np.asarray(list(line.yStd), dtype=float)
    if s.shape != x.shape or not np.isfinite(s).all() or np.min(s) < 0.:
      raise ValueError("lane uncertainty")
    sigma = float(np.interp(20., x, s))
  return np.interp(X, x, y), sigma


@dataclass(frozen=True, slots=True)
class Preview:
  right: float
  left: float
  gap: float
  outer: float
  strong: bool
  forward: tuple[float, ...]
  widths: tuple[float, ...]


def preview(model) -> Preview | None:
  if model.big or len(model.laneLines) != 4 or len(model.laneLineProbs) != 4:
    return None
  lp, rp = model.laneLineProbs[1], model.laneLineProbs[2]
  if not (.40 <= lp <= 1. and .70 <= rp <= 1.):
    return None
  left, ls = _coordinates(model.laneLines[1], uncertainty=True)
  right, rs = _coordinates(model.laneLines[2], uncertainty=True)
  path, _ = _coordinates(model.position)
  width = right - left
  if (np.min(width) < 2.55 or np.max(width) > 4.45 or ls > .75 or rs > .45
      or not left[0] < 0. < right[0]):
    return None
  # Hold out the 20 m point to reject incompatible right-line fits.
  interpolated = right[0] + (right[1] - right[0]) * (2. / 3.) + (right[3] - right[0]) * .4
  if abs(interpolated - right[2]) > .12:
    return None
  return Preview(float(right[0]), float(-left[0]), float(median((right - path)[1:])),
                 float(min((path - left)[1:])), lp >= .70 and rp >= .85 and max(ls, rs) <= .25,
                 tuple(right[1:]), tuple(width[1:]))


class CN7Preview:
  """One instance per simulation. Advance evidence at camera cadence only."""
  def __init__(self):
    self.block_until = 0
    self.reset()

  def reset(self):
    self.last_ns = self.last_id = None
    self.prev_right = None
    self.since = self.samples = 0
    self.tracking = False
    self.delta = 0.
    self.stable = 0
    self.pending = 0.

  def update(self, model, *, now_ns, speed, roll, active, manual, changing, valid):
    q = float(model.action.desiredCurvature)
    stamp = int(model.timestampEof)
    fid = int(model.frameId)
    if changing or manual:
      self.block_until = now_ns + 1_000_000_000
    if (not active or not valid or manual or changing or now_ns < self.block_until or not 0 <= now_ns - stamp <= 200_000_000
        or stamp <= 0 or not 40 / 3.6 <= speed <= 130 / 3.6 or not .001 <= q <= .02 or not -.35 <= roll <= .35):
      self.reset()
      return q
    if self.last_id != fid or self.last_ns != stamp:
      if self.last_id is not None and (fid != self.last_id + 1 or not 20_000_000 <= stamp - self.last_ns <= 100_000_000):
        self.reset()
        return q
      try:
        p = preview(model)
      except (IndexError, AttributeError, TypeError, ValueError, OverflowError):
        p = None
      if p is None or (self.prev_right is not None and abs(p.right - self.prev_right) > .35):
        self.reset()
        return q
      self.last_id, self.last_ns, self.prev_right = fid, stamp, p.right
      self.delta = self._correction(p, speed, stamp, q)
    # Use unchanged production jerk, roll and curvature checks downstream.
    a = q * speed**2
    allowance = max(0., min(.30, 2.2 - a, 1.9 - (a - 9.81 * roll)))
    # Bound adjustments in lateral acceleration units. The extra allowance
    # above 2.2 only subtracts from high action requests in stress tests.
    reduction = min(.50 * a, .80 + max(0., a - 2.2), 2.)
    return q + max(-reduction, min(allowance, self.delta)) / speed**2

  def _correction(self, p, v, stamp, q):
    approach = p.right - p.gap
    if not self.tracking:
      if not (p.strong and p.right < 2.10 and p.outer > 1.45 and
              ((p.gap < 1.83 and approach > .16) or p.gap < .75)):
        self.samples = 0
        return 0.
      if not self.samples:
        self.since = stamp
      self.samples += 1
      if self.samples < 3 or stamp - self.since < 95_000_000:
        return 0.
      self.tracking = True

    # Fit the right line y(x) = right + slope*x + k*x^2/2. The first
    # derivative measures closing speed. The second is independent of
    # translation and small yaw changes in the differential simulation.
    s1, s2 = (p.forward[0] - p.right) / 15., (p.forward[2] - p.right) / 25.
    k = (s2 - s1) / 5.
    rate = (s1 - 7.5 * k) * v
    # A large gap to the path can coexist with a lateral drift. Keep
    # damping until both clearances balance and the slope settles.
    centered = (abs(p.left - p.right) < .40 and p.gap >= 1.45 and min(p.right, p.left, p.outer) >= 1.42
                and abs(approach) <= .08 and abs(rate) < .10)
    self.stable = self.stable + 1 if centered else 0
    if self.stable >= 8 or stamp - self.since > 10_000_000_000:
      self.reset()
      return 0.

    # Approximate pending lateral response at camera cadence. This is
    # a filtered acceleration proxy, not measured actuator feedback.
    # Ignore small offset errors but retain the signed rate term.
    target = min(1.50, .5 * (p.right + p.left), .5 * min(p.widths))
    opening = rate - .25 * self.pending
    error = p.right - target
    error = max(0., error - .18) + min(0., error + .18)
    feedback = max(-.80, min(.80, error + 1.9 * opening))
    correction = (k - q) * v**2 + feedback
    if min(p.right, p.gap) < .90 or (approach > 0. and p.right < 1.10):
      correction = min(0., correction)
    if min(p.outer, p.left) < 1.10:
      correction = max(0., correction)
    delta = 0. if centered else float(correction)
    self.pending = self.pending * .75 + .25 * (min(.30, max(-.8, delta)) - (k - q) * v**2)
    return delta
