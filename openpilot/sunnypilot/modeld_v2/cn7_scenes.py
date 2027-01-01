"""Find times worth reviewing in finished logs. No location, object or clearance inference.

Distances are lateral differences between model predictions at the same forward
coordinate. Turn angles integrate vehicle-model curvature, not a requested turn.
These thresholds select clips for inspection only. No control or device interfaces.
"""
import math
from collections import deque
from dataclasses import dataclass
from statistics import median

import numpy as np

LOOKAHEAD = (5., 10., 15.)
KEEP_PER_KIND = 24
BAD_SAMPLE = (ArithmeticError, AttributeError, IndexError, TypeError, ValueError)


def _sample(line):
  if not 2 <= len(line.x) <= 128 or len(line.y) != len(line.x):
    return None
  xs, ys = np.asarray(list(line.x), dtype=float), np.asarray(list(line.y), dtype=float)
  if (xs.ndim != 1 or xs.shape != ys.shape or abs(xs[0]) > 1. or abs(ys[0]) > 50.
      or not np.isfinite(xs).all() or not np.isfinite(ys).all()):
    return None
  # At low speed the plan may stop or turn back after the required horizon.
  end = np.flatnonzero(xs >= LOOKAHEAD[-1])
  if not end.size:
    return None
  stop = end[0] + 1
  if not (np.diff(xs[:stop]) > 0.).all():
    return None
  return ys[0], np.interp(LOOKAHEAD, xs[:stop], ys[:stop])


def _profile(model):
  """Widths use both edges. Only a low-uncertainty edge can supply a path gap."""
  try:
    edges = model.roadEdges
    if len(edges) != 2:
      return None, {}
    plan = _sample(model.position)
    stds = getattr(model, "roadEdgeStds", ())
  except BAD_SAMPLE:
    return None, {}
  boundaries, gaps = {}, {}
  for i, (side, sign) in enumerate((("left", -1), ("right", 1))):
    try:
      edge = _sample(edges[i])
      if edge is None or not 0. < sign * edge[0] <= 35. or np.max(np.abs(edge[1])) > 35.:
        continue
      boundaries[side] = edge[1]
      if plan is None or abs(plan[0]) > 1. or len(stds) != 2 or not 0. < stds[i] <= .5:
        continue
      gap = float(median(sign * (edge[1] - plan[1])))
      if math.isfinite(gap) and abs(gap) <= 35.:
        gaps[side] = gap
    except BAD_SAMPLE:
      continue
  if len(boundaries) == 2:
    widths = boundaries["right"] - boundaries["left"]
    if min(widths) >= 2.5 and max(widths) <= 12. and np.ptp(widths) <= 1.:
      return float(median(widths)), gaps
  return None, gaps


def _confidence(model):
  try:
    probs = model.laneLineProbs
    if len(probs) == 4 and all(0. <= probs[i] <= 1. for i in (1, 2)):
      return min(probs[1], probs[2])
  except BAD_SAMPLE:
    pass
  return None


@dataclass
class _Episode:
  event: dict
  start: int
  last: int
  rate: float | None
  angle: float = 0.

  def qualifies(self):
    if self.event["kind"] == "entry":
      return self.last - self.start >= 500_000_000
    return self.angle >= math.radians(40 if self.event["blinker"] else 60)


class SceneReview:
  def __init__(self, events: list[dict]):
    self.events = events
    self.pending: dict[str, _Episode] = {}
    self.widths = deque()
    self.last = None

  def _close(self, kind, counts):
    ep = self.pending.pop(kind, None)
    if ep is None or not ep.qualifies():
      return
    event = ep.event
    event["duration_s"] = round((ep.last - ep.start) * 1e-9, 3)
    key = "scene_" + kind
    counts[key] += 1
    counts[key + "_assisted"] += int(event["assisted"])
    counts[key + "_pressed"] += int(event["steering_pressed"])
    counts[key + "_driver_input"] += int(event["driver_input"])
    if kind == "turn":
      event["heading_deg"] = round(math.degrees(ep.angle), 1)
      counts["scene_" + event["side"]] += 1
    else:
      counts["scene_narrow" if event["side"] == "both" else "scene_close"] += 1
    self.events.append(event)
    self.events.sort(key=lambda e: (e["segment"], e["offset_s"]))
    same = [i for i, e in enumerate(self.events) if e["kind"] == kind]
    if len(same) > KEEP_PER_KIND:
      del self.events[same[0]]

  def finish(self, counts):
    for kind in ("entry", "turn"):
      self._close(kind, counts)
    self.last = None
    self.widths.clear()

  def _narrowing(self, t, width, confidence):
    # Independent of distance-to-edge estimates. Compare consistent geometry
    # across time and require weak lane evidence, not a single noisy reading.
    if width is None or confidence is None:
      self.widths.clear()
      return False
    self.widths.append((t, width, confidence))
    while t - self.widths[0][0] > 2_000_000_000:
      self.widths.popleft()
    if width > 4.6 or t - self.widths[0][0] < 1_500_000_000:
      return False
    baseline = median(w for ts, w, _ in self.widths if t - ts >= 1_000_000_000)
    recent = median(p for ts, _, p in self.widths if t - ts <= 250_000_000)
    return baseline - width >= 1. and recent < .8

  def observe(self, frame, model, curvature, counts, *, segment: int, offset_s: float, time_utc: float | None = None):
    t, v = frame.timestamp_ns, frame.speed
    if (not frame.valid or frame.lane_change or t <= 0 or frame.number < 0 or not 0. <= v <= 130 / 3.6
        or not math.isfinite(offset_s) or offset_s < 0. or not 0 <= segment < 1_000_000):
      self.finish(counts)
      return
    if self.last and (frame.number != self.last[0] + 1 or not 25_000_000 <= t - self.last[1] <= 100_000_000
                      or segment not in (self.last[2], self.last[2] + 1)):
      self.finish(counts)
    self.last = frame.number, t, segment
    counts["scene_frames"] += 1

    confidence = _confidence(model)
    width, gaps = _profile(model) if v >= 10 / 3.6 else (None, {})
    narrow = self._narrowing(t, width, confidence)
    side, gap = "", None
    if gaps and min(gaps.values()) <= 1.30:
      side = min(gaps, key=gaps.__getitem__)
      gap = max(0., gaps[side])  # At or beyond the predicted boundary.
    elif narrow:
      side = "both"
    covered = bool(gaps) or (width is not None and confidence is not None)
    counts["scene_entry_frames"] += int(covered)
    counts["scene_gap_frames"] += int(bool(gaps))
    counts["scene_width_frames"] += int(width is not None and confidence is not None)
    measured = curvature is not None and math.isfinite(curvature) and abs(curvature) <= .35 and 3 / 3.6 <= v <= 60 / 3.6
    counts["scene_turn_frames"] += int(measured)
    rate = abs(curvature) * v if measured else 0.
    turn = ""
    if measured and .05 <= rate <= 1.4 and abs(curvature) >= .012:
      turn = "left" if curvature < 0. else "right"

    for kind, direction, usable in (("entry", side, covered), ("turn", turn, measured)):
      ep = self.pending.get(kind)
      if ep is not None:
        # A short quiet interval can join already confirmed events, but never
        # supplies evidence, and a missing measurement always breaks continuity.
        if kind == "entry":
          usable = width is not None and confidence is not None if ep.event["side"] == "both" else ep.event["side"] in gaps
        if (not usable or (direction and direction != ep.event["side"]) or t - ep.last > 500_000_000
            or (not direction and not ep.qualifies())):
          self._close(kind, counts)
          ep = None
        elif not direction:
          ep.rate = None
      if not direction:
        continue
      if ep is None:
        event = dict(kind=kind, side=direction, segment=segment, offset_s=round(float(offset_s), 3),
                     time_utc=float(time_utc) if time_utc is not None and 0 < time_utc < 10_000_000_000 else None,
                     duration_s=0., speed_kph=round(float(v) * 3.6, 1), min_gap_m=None, heading_deg=None,
                     assisted=False, steering_pressed=False, blinker=False, weak_lines=False, driver_input=False)
        ep = self.pending[kind] = _Episode(event, t, t, rate)
      event = ep.event
      if kind == "turn":
        if ep.rate is not None:
          ep.angle += .5 * (ep.rate + rate) * (t - ep.last) * 1.e-9
        ep.rate = rate
      elif gap is not None and (event["min_gap_m"] is None or gap < event["min_gap_m"]):
        event["min_gap_m"] = round(gap, 3)
      ep.last = t
      event["assisted"] |= bool(frame.lat)
      event["steering_pressed"] |= bool(frame.manual)
      event["driver_input"] |= bool(frame.lat and frame.manual)
      event["blinker"] |= bool(frame.blinker)
      event["weak_lines"] |= bool(confidence is None or confidence < .8)
