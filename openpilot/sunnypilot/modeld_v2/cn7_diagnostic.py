"""Offline CN7 lane replay. All results are diagnostic only."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from openpilot.sunnypilot.modeld_v2.blendful import Blendful, MIN_SPEED, X_IDXS

PLATFORM = "HYUNDAI_ELANTRA_HEV_2024"
HOLD_NS = 1_000_000_000
MIN_SAMPLES = 21
MAX_INTERVAL_NS = 80_000_000
MIN_PROBABILITY = 0.80
MAX_DIP_NS = 250_000_000


@dataclass(frozen=True, slots=True)
class Frame:
  number: int
  timestamp_ns: int
  speed: float
  base: float
  valid: bool
  lat: bool
  manual: bool
  blinker: bool
  turn: bool
  lane_change: bool


@dataclass(frozen=True, slots=True)
class Diagnostic:
  reason: str
  delta: float = 0.0
  trust: float = 0.0
  avoiding: bool = False


def lane_status(output: dict[str, np.ndarray]) -> str:
  """Read only the tensors used by the pinned version of Blendful."""
  try:
    lines = output["lane_lines"]
    stds = output["lane_lines_stds"]
    probs = output["lane_lines_prob"]
    plan = output["plan"]
    if (lines.ndim != 4 or lines.shape[:3] != (1, 4, len(X_IDXS)) or lines.shape[3] < 1
        or stds.shape != lines.shape or probs.shape != (1, 8)
        or plan.ndim != 3 or plan.shape[:2] != (1, len(X_IDXS)) or plan.shape[2] < 2):
      return "bad_shape"
    y, s, p, xy = lines[0, 1:3, :, 0], stds[0, 1:3, :, 0], probs[0, 3:6:2], plan[0, :, :2]
    if not all(np.issubdtype(a.dtype, np.floating) and np.isfinite(a).all() for a in (y, s, p, xy)):
      return "bad_values"
    if (s <= 0).any() or (p < 0).any() or (p > 1).any() or (np.diff(xy[:, 0]) <= 0).any():
      return "bad_values"
    left, right = y[:, 0]
    if not (left < 0 < right and 2.8 <= float(right - left) <= 4.2):
      return "width"
    if max(p) < 0.30:
      return "lines_lost"
    if min(p) < MIN_PROBABILITY:
      return "weak_lines"
  except (AttributeError, IndexError, KeyError, TypeError, ValueError, ArithmeticError):
    return "bad_input"
  return ""


class Trial:
  """One instance per recorded route. Never feeds results into the next stock action."""
  def __init__(self) -> None:
    self.last_strong = 0
    self.last: tuple[int, int] | None = None
    self.engine: Blendful | None = None
    self.clear_since = 0
    self.samples = 0

  def _block(self, reason: str) -> Diagnostic:
    self.engine = None
    self.last_strong = 0
    self.samples = 0
    self.clear_since = 0
    return Diagnostic(reason)

  def observe(self, frame: Frame, output: dict[str, np.ndarray], *, enabled: bool = True) -> Diagnostic:
    last = self.last
    self.last = (frame.number, frame.timestamp_ns)
    if not enabled:
      return self._block("off")
    if (not frame.valid or frame.timestamp_ns <= 0 or frame.number < 0 or not math.isfinite(frame.speed)
        or not math.isfinite(frame.base) or frame.speed < 0):
      return self._block("invalid")
    if last and (frame.number != last[0] + 1 or not 0 < frame.timestamp_ns - last[1] <= MAX_INTERVAL_NS):
      return self._block("gap")
    if frame.turn:
      return self._block("turn")
    if frame.lane_change:
      return self._block("lane_change")
    if frame.blinker:
      return self._block("signal")
    if frame.manual:
      return self._block("manual")
    if not frame.lat:
      return self._block("inactive")
    if frame.speed < MIN_SPEED:
      return self._block("low_speed")
    # After a fully observed second, leave transient one-line confidence dips to
    # Blendful. Missing lines, geometry failures and all maneuver exclusions reset.
    reason = lane_status(output)
    if reason:
      if reason != "weak_lines" or self.engine is None:
        return self._block(reason)
      probs = output["lane_lines_prob"][0, 3:6:2]
      if max(probs) < MIN_PROBABILITY or frame.timestamp_ns - self.last_strong > MAX_DIP_NS:
        return self._block(reason)
    else:
      self.last_strong = frame.timestamp_ns
    if not self.samples:
      self.clear_since = frame.timestamp_ns
    self.samples += 1
    if self.samples < MIN_SAMPLES or frame.timestamp_ns - self.clear_since < HOLD_NS:
      return Diagnostic("waiting")
    if self.engine is None:
      self.engine = Blendful()
    try:
      with np.errstate(invalid="raise", over="raise", divide="raise"):
        delta = self.engine.update(output, frame.speed, True, frame.base, enabled=True)
      trust = float(self.engine.trust)
      if not math.isfinite(delta) or not math.isfinite(frame.base + delta) or not 0 <= trust <= 1:
        return self._block("numeric")
      return Diagnostic("observed", float(delta), trust, bool(self.engine.going_around))
    except (ArithmeticError, ValueError, TypeError, IndexError, np.linalg.LinAlgError):
      return self._block("numeric")
