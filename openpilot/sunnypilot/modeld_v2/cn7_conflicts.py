"""Parked CN7 log review only. No outputs to controls, CAN, alerts, or parameters."""
from collections import Counter
import math
from statistics import median

import numpy as np


DISTANCES = (0., 15., 20., 25.)


def _sample(line, check_std: bool) -> tuple[np.ndarray, float]:
  x, y = np.asarray(list(line.x)), np.asarray(list(line.y))
  if (x.size < 2 or x.shape != y.shape or not np.isfinite(x).all() or not np.isfinite(y).all()
      or not (np.diff(x) > 0).all() or x[0] > 1. or x[-1] < DISTANCES[-1]):
    raise ValueError("unsupported geometry")
  sigma = 0.
  if check_std:
    std = np.asarray(list(line.yStd))
    if std.shape != x.shape or not np.isfinite(std).all() or (std < 0).any():
      raise ValueError("missing uncertainty")
    sigma = float(np.interp(20., x, std))
  return np.interp(DISTANCES, x, y), sigma


def _direction(model, curvature: float) -> str:
  # Position is a prediction, not the commanded curvature. Compare it to both
  # inner lines at matched longitudinal distances; do not infer tyre clearance.
  if not math.isfinite(curvature):
    raise ValueError("invalid curvature")
  if abs(curvature) < .001:
    return ""
  left, ls = _sample(model.laneLines[1], True)
  right, rs = _sample(model.laneLines[2], True)
  path, _ = _sample(model.position, False)
  pl, pr = model.laneLineProbs[1], model.laneLineProbs[2]
  if not (0 <= pl <= 1 and 0 <= pr <= 1):
    raise ValueError("invalid confidence")
  width = right - left
  if np.min(width) < 2.55 or np.max(width) > 4.45:
    return ""
  if curvature > 0:
    side, here, gaps, far, prob, other, dev, other_dev = "right", right[0], right - path, path - left, pr, pl, rs, ls
  else:
    side, here, gaps, far, prob, other, dev, other_dev = "left", -left[0], path - left, right - path, pl, pr, ls, rs
  if prob < .70 or other < .40 or dev > .45 or other_dev > .75 or min(far[1:]) <= 1.45:
    return ""
  ahead = median(gaps[1:])
  return side if 0 < here < 1.7 and (ahead <= .75 or (ahead < 1.4 and here - ahead >= .30)) else ""


class ConflictReview:
  """Count sustained episodes, not frames. Manual and assisted traces are both usable."""
  def __init__(self):
    self.last = None
    self.block_until = 0
    self.candidate = ""
    self.start = self.samples = 0
    self.episode = ""
    self.last_hit = 0
    self.assisted = False

  def observe(self, frame, model, counts: Counter) -> None:
    t = frame.timestamp_ns
    if self.last and (frame.number != self.last[0] + 1 or not 0 < t - self.last[1] <= 100_000_000):
      self.candidate = self.episode = ""
      self.block_until = t + 1_000_000_000
    self.last = frame.number, t
    if frame.blinker or frame.turn or frame.lane_change:
      self.block_until = t + 1_000_000_000
      self.episode = ""
    if not frame.valid or not math.isfinite(frame.speed) or t <= 0:
      self.candidate = ""
      counts["conflict_missing"] += 1
      return
    if frame.speed < 40 / 3.6 or t < self.block_until:
      self.candidate = ""
      return
    try:
      side = _direction(model, frame.base)
    except (ValueError, TypeError, IndexError, OverflowError, AttributeError):
      self.candidate = ""
      counts["conflict_missing"] += 1
      return
    counts["conflict_screened"] += 1
    if not side:
      self.candidate = ""
      return
    if side != self.candidate:
      self.start, self.candidate, self.samples = t, side, 0
    self.samples += 1
    if self.samples < 3 or t - self.start < 95_000_000:
      return
    if self.episode != side or t - self.last_hit > 1_000_000_000:
      self.episode, self.assisted = side, False
      counts["conflict_" + side] += 1
    self.last_hit = t
    if frame.lat and not self.assisted:
      counts["conflict_assisted"] += 1
      self.assisted = True
