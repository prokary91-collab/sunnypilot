"""Parked-only replay of the latest compatible CN7 route. No messaging or control output."""
import math
import os
import re
import time
from dataclasses import dataclass, field, replace
from bisect import bisect_right
from collections import Counter
from copy import deepcopy
from pathlib import Path

from openpilot.sunnypilot.modeld_v2.cn7_status import write_status
from openpilot.sunnypilot.modeld_v2.cn7_history import save_history
from openpilot.sunnypilot.modeld_v2.cn7_logtime import SegmentInfo
from openpilot.sunnypilot.modeld_v2.cn7_scenes import SceneReview
from openpilot.sunnypilot.modeld_v2.cn7_conflicts import ConflictReview
from openpilot.sunnypilot.modeld_v2.cn7_parked06 import ParkedComparison

MAX_BYTES = 96 * 1024 * 1024
ROUTE = re.compile(r"[a-f0-9]{8}--[a-f0-9]{10}")


def _latest(samples, t, age):
  i = bisect_right(samples, t, key=lambda x: x[0]) - 1
  if i >= 0 and 0 <= t - samples[i][0] <= age:
    return samples[i][1]
  return None


def _inputs(model):
  import numpy as np
  from openpilot.sunnypilot.modeld_v2.cn7_diagnostic import X_IDXS

  n = len(X_IDXS)
  if (model.big or len(model.laneLines) != 4 or len(model.laneLineProbs) != 4
      or len(model.position.x) != n or len(model.position.y) != n):
    return None
  lines = np.zeros((1, 4, n, 1), dtype=np.float32)
  stds = np.zeros_like(lines)
  for i in (1, 2):
    lane = model.laneLines[i]
    if len(lane.yStd) != n or len(lane.y) != n:
      return None
    lines[0, i, :, 0] = list(lane.y)
    stds[0, i, :, 0] = list(lane.yStd)
  # Blendful only reads the odd probability indices, inner lane y and plan x/y.
  probs = np.repeat(np.asarray(list(model.laneLineProbs), dtype=np.float32), 2)[None, :]
  plan = np.array([list(model.position.x), list(model.position.y)], dtype=np.float32).T[None, :, :]
  return {"lane_lines": lines, "lane_lines_stds": stds, "lane_lines_prob": probs, "plan": plan}


def _events(path, active):
  import zstandard as zstd
  from openpilot.cereal import log
  from openpilot.sunnypilot.modeld_v2.cn7_diagnostic import PLATFORM

  with path.open("rb") as f, zstd.ZstdDecompressor(max_window_size=8 * 1024 * 1024).stream_reader(f) as stream:
    data = stream.read(MAX_BYTES + 1)
  if not data or len(data) > MAX_BYTES:
    raise ValueError("segment size")
  samples = {k: [] for k in ("modelV2", "modelDataV2SP", "carState", "carControl", "controlsState")}
  end = ""
  info = SegmentInfo()
  for i, event in enumerate(log.Event.read_multiple_bytes(data)):
    if i % 1024 == 0 and not active():
      return None
    kind = event.which()
    if kind in samples:
      samples[kind].append((event.logMonoTime, event))
    elif kind == "carParams" and event.carParams.carFingerprint != PLATFORM:
      raise ValueError("unexpected platform")
    elif kind in ("sentinel", "initData", "clocks"):
      info.observe(kind, event)
      if kind == "sentinel":
        end = str(event.sentinel.type)
  if end not in ("endOfSegment", "endOfRoute"):
    raise ValueError("incomplete segment")
  for entries in samples.values():
    entries.sort(key=lambda x: x[0])
  return samples, end, info


@dataclass
class Previous:
  state_ts: int = -1
  turn: bool = False
  lane_change: bool = False
  conflicts: ConflictReview = field(default_factory=ConflictReview)
  comparison: ParkedComparison = field(default_factory=ParkedComparison)
  scenes: SceneReview = field(default_factory=lambda: SceneReview([]))
  distance_sample: tuple[int, float] | None = None

  def distance(self, frame, counts):
    if not frame.valid or not 0 <= frame.speed <= 70 or frame.timestamp_ns <= 0:
      self.distance_sample = None
      return
    if self.distance_sample is not None:
      last, speed = self.distance_sample
      elapsed = (frame.timestamp_ns - last) * 1e-9
      if 0. < elapsed <= .1:
        counts["review_km"] += (speed + frame.speed) * .5 * elapsed / 1000.
    self.distance_sample = frame.timestamp_ns, frame.speed


def _review(samples, trial, active, previous=None, *, segment=0, info=None):
  from openpilot.sunnypilot.modeld_v2.cn7_diagnostic import Frame

  counts = Counter()
  if previous is None:
    previous = Previous()
  if info is None:
    info = SegmentInfo()
  if not info.origin and samples["modelV2"]:
    info.origin = samples["modelV2"][0][0]
  for i, (ts, event) in enumerate(samples["modelV2"]):
    if i % 16 == 0 and not active():
      return None
    counts["frames"] += 1
    model = event.modelV2
    out = _inputs(model)
    if out is None:
      counts["missing_inputs"] += 1
    # Estimate the input snapshot at inference start. Do not pair by list index.
    runtime = model.modelExecutionTime
    t = ts - round(runtime * 1e9) if 0 < runtime <= .2 else ts
    state = _latest(samples["carState"], t, 100_000_000)
    control = _latest(samples["carControl"], t, 100_000_000)
    # modelDataV2SP is created immediately after modelV2, before either send.
    sp = _latest(samples["modelDataV2SP"], ts + 10_000_000, 10_000_000)
    # Use the recorded model signal, never the current parked toggle. It can
    # be computed even with lateral control disengaged.
    delta_recorded = getattr(sp.modelDataV2SP, "blendfulCurvature", 0.) if sp else 0.
    trust_recorded = getattr(sp.modelDataV2SP, "blendfulTrust", 0.) if sp else 0.
    signals = (event.valid and 0 < ts - t <= 200_000_000 and state is not None and state.valid
               and state.carState.canValid and control is not None and control.valid)
    valid = (out is not None and signals and sp is not None and sp.valid
             and math.isfinite(delta_recorded) and 0. <= trust_recorded <= 1. and math.isfinite(model.action.desiredCurvature))
    state_ts = state.logMonoTime if state is not None else -1
    scene_valid = signals and not model.big and state_ts > previous.state_ts
    valid = valid and state_ts > previous.state_ts
    turn = sp is not None and str(sp.modelDataV2SP.laneTurnDirection) != "none"
    lane_change = str(model.meta.laneChangeState) != "off"
    cs = state.carState if valid else None
    frame = Frame(number=model.frameId, timestamp_ns=model.timestampEof, speed=cs.vEgo if valid else 0.,
                  base=model.action.desiredCurvature, valid=valid, lat=valid and control.carControl.latActive,
                  manual=valid and cs.steeringPressed, blinker=valid and (cs.leftBlinker or cs.rightBlinker),
                  turn=turn or previous.turn, lane_change=lane_change or previous.lane_change)
    previous.state_ts, previous.turn, previous.lane_change = state_ts, turn, lane_change
    # Evaluate the recorded prediction even in passive mode. Blendful's
    # counterfactual remains restricted to its original eligibility checks.
    previous.conflicts.observe(frame, model, counts)
    # Recorded curvature labels only. Discard missing samples and separate manual driving.
    measured = _latest(samples.get("controlsState", ()), t, 100_000_000)
    curvature = measured.controlsState.curvature if measured is not None and measured.valid else None
    previous.comparison.observe(frame, model, curvature, counts)
    # The separate scene scan does not need the lane uncertainty arrays used
    # by Blendful. Never relax the input checks of the original comparisons.
    scene = frame
    if scene_valid and not valid:
      cs = state.carState
      scene = replace(frame, valid=True, speed=cs.vEgo, lat=control.carControl.latActive,
                      manual=cs.steeringPressed, blinker=cs.leftBlinker or cs.rightBlinker)
    previous.distance(scene, counts)
    previous.scenes.observe(scene, model, curvature, counts, segment=segment,
                            offset_s=(ts - info.origin) * 1e-9, time_utc=info.utc(ts))
    # A logged correction is already reflected in the path that was driven.
    # Don't run a second Blendful on that frame or carry simulated history across it.
    recorded = valid and (delta_recorded != 0. or trust_recorded > 0.)
    if recorded:
      counts["blendful_detected"] += 1
    result = trial.observe(frame, out or {}, enabled=not recorded)
    if result.reason != "observed":
      counts["skip_" + result.reason] += 1
      continue
    counts["computed"] += 1
    # Signed curvature in 1/m. Direction vs current offset is not a trajectory prediction.
    delta = result.delta
    counts["sum_abs_delta"] += abs(delta)
    counts["sum_delta"] += delta
    counts["avoidance"] += int(result.avoiding)
    offset = float(out["lane_lines"][0, 1:3, 0, 0].mean())
    if abs(offset) >= 0.15:
      side = "left" if offset > 0 else "right"
      direction = "zero" if abs(delta) < 1e-7 else ("toward" if offset * delta > 0 else "away")
      counts[side + "_" + direction] += 1
      # Stratify by model request, not inferred road geometry.
      accel = frame.base * frame.speed ** 2
      group = "straight" if abs(accel) < 0.18 else ("bend_left" if accel < 0 else "bend_right")
      counts[group + "_" + side + "_" + direction] += 1
  return counts


def review(route, roots, active):
  from openpilot.sunnypilot.modeld_v2.cn7_diagnostic import Trial

  if not ROUTE.fullmatch(route):
    raise ValueError("route format")
  paths = {}
  for root in roots:
    for folder in Path(root).glob(route + "--*"):
      suffix = folder.name.split("--")[-1]
      if folder.name == route + "--" + suffix and suffix.isdecimal() and len(suffix) <= 6 and not folder.is_symlink():
        paths.setdefault(int(suffix), folder)
  counts = Counter(segments=0, computed=0, frames=0, errors=0, conflict_screened=0, b06_manual=0, b06_assist=0,
                   c07_left=0, c07_right=0, c07_exit=0, blendful_detected=0)
  events = []
  started_at = None
  trial, previous = Trial(), Previous(scenes=SceneReview(events))
  expected = 0
  end = ""
  for index, folder in sorted(paths.items()):
    if not active():
      return
    if index != expected:
      counts["missing_segments"] += index - expected
      previous.scenes.finish(counts)
      trial, previous = Trial(), Previous(scenes=SceneReview(events))
    expected = index + 1
    path = folder / "rlog.zst"
    saved_scenes = deepcopy(previous.scenes)
    try:
      lock = folder / "rlog.lock"
      if index == max(paths):
        for _ in range(10):
          if not lock.exists():
            break
          if not active():
            return
          time.sleep(0.5)
      if lock.exists() or path.is_symlink():
        raise ValueError("unavailable segment")
      try:
        block = _events(path, active)
      except (OSError, ValueError):
        # The last lock may disappear just before the final sentinel is readable.
        if index != max(paths) or not active():
          raise
        time.sleep(.5)
        if not active():
          return
        if lock.exists() or path.is_symlink():
          raise ValueError("unavailable segment") from None
        block = _events(path, active)
      if block is None:
        return
      samples, end, info = block
      del block
      part = _review(samples, trial, active, previous, segment=index, info=info)
      del samples
      if part is None:
        return
      if index == 0:
        started_at = info.utc(info.origin)
      if not counts["segments"]:
        counts["review_model"] = info.model
        counts["review_blend"] = info.blend
      counts.update(part)
      counts["segments"] += 1
    except Exception:
      # Do not expose raw messages, paths or route identifiers in system logs.
      counts["errors"] += 1
      # Retain qualifying episodes from the last good segment, never the failed block.
      saved_scenes.finish(counts)
      events = saved_scenes.events
      trial, previous = Trial(), Previous(scenes=SceneReview(events))
  previous.scenes.finish(counts)
  if not active():
    return
  if not counts["segments"] and counts["errors"]:
    state = "error"
  elif not counts["frames"] or counts["skip_invalid"] == counts["frames"]:
    state = "partial" if counts["scene_frames"] else "missing"
  elif counts["missing_segments"] or counts["errors"] or counts["missing_inputs"] or counts["skip_numeric"] or end != "endOfRoute":
    state = "partial"
  elif counts["b06_skipped"]:
    state = "partial"
  else:
    state = "complete"
  if state in ("complete", "partial"):
    counts["review_km"] = round(float(counts["review_km"]), 3)
    try:
      counts["review_saved"] = save_history(route, state, counts, events, started_at=started_at)
    except (OSError, ValueError, TypeError, OverflowError):
      counts["review_failed"] = 1
  if active():
    write_status(route, state, counts)


def main():
  from openpilot.common.hardware.hw import Paths
  from openpilot.common.params import Params

  os.nice(15)
  params = Params()
  route = params.get("CurrentRoute")

  def active():
    return params.get_bool("IsOffroad") and params.get("CurrentRoute") == route

  if route and active():
    try:
      write_status(route, "running", {})
      time.sleep(3)  # let loggerd finish the final segment
      if active():
        review(route, [Paths.log_root(), Paths.log_root_external()], active)
    except Exception:
      if active():
        try:
          write_status(route, "error", {})
        except OSError:
          pass

  # Remain idle until manager stops this offroad-only process.
  while params.get_bool("IsOffroad"):
    time.sleep(2)


if __name__ == "__main__":
  main()
