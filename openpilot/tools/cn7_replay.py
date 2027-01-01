"""Offline only. From an initialized checkout on an isolated PC, run
python -m openpilot.tools.cn7_replay /local/segment/rlog.zst [next/rlog.zst]

Use one or two consecutive complete local rlogs from the same stock route.
No service connections, CAN, vehicle commands, parameter writes or raw output.
The first usable logged curvature initializes both limiters. Unmatched boundary
ticks are counted. Interior alignment failures invalidate the comparison.

The replay holds model observations, speed, latActive and driver inputs fixed.
It compares limited curvature targets, not torque, motion or lane clearance.
Turn metadata supplies an additional exclusion when a recorded turn is present.
"""
import argparse
import json
import math
from bisect import bisect_right
from pathlib import Path

from openpilot.selfdrive.controls.lib.cn7_preview import CN7Preview, PLATFORM
from openpilot.selfdrive.controls.lib.drive_helpers import clip_curvature

MAX_BYTES = 96 * 1024 * 1024
TOPICS = ("controlsState", "carControl", "carState", "modelV2", "modelDataV2SP", "vehicleParameters", "carParams")
MS = 1_000_000
TOLERANCE = 1.e-7  # 1/m, includes float32 rounding of recorded curvature


class ReplayRejected(ValueError):
  """A fixed, non-identifying rejection reason."""


def _events(paths):
  import zstandard as zstd
  from openpilot.cereal import log

  if not 1 <= len(paths) <= 2:
    raise ReplayRejected("expected one or two segments")
  for path in paths:
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
      raise ReplayRejected("invalid local file")
    with path.open("rb") as source, zstd.ZstdDecompressor(max_window_size=8 * 1024 * 1024).stream_reader(source) as stream:
      data = stream.read(MAX_BYTES + 1)
    if not 0 < len(data) <= MAX_BYTES:
      raise ReplayRejected("invalid segment size")
    end = ""
    for event in log.Event.read_multiple_bytes(data):
      if event.which() == "sentinel":
        end = str(event.sentinel.type)
      elif event.which() in TOPICS or event.which() == "lateralManeuverPlan":
        yield event
    if end not in ("endOfSegment", "endOfRoute"):
      raise ReplayRejected("incomplete segment")


def _latest(entries, ts, age):
  i = bisect_right(entries, ts, key=lambda e: e.logMonoTime) - 1
  return entries[i] if i >= 0 and ts - entries[i].logMonoTime <= age else None


def _paired(entries, ts, tolerance):
  # An ambiguous pair is not a valid correspondence.
  i = bisect_right(entries, ts + tolerance, key=lambda e: e.logMonoTime) - 1
  if i < 0 or entries[i].logMonoTime < ts - tolerance:
    return None
  if i and entries[i - 1].logMonoTime >= ts - tolerance:
    raise ReplayRejected("ambiguous event pairing")
  return entries[i]


def replay(events):
  samples = {k: [] for k in TOPICS}
  for event in events:
    kind = event.which()
    if kind == "lateralManeuverPlan" and event.valid:
      raise ReplayRejected("maneuver plan unsupported")
    if kind in samples:
      samples[kind].append(event)
  for entries in samples.values():
    entries.sort(key=lambda e: e.logMonoTime)
  if not samples["carParams"] or any(e.carParams.carFingerprint != PLATFORM for e in samples["carParams"]):
    raise ReplayRejected("missing or mismatched platform")
  models = {e.logMonoTime: e for e in samples["modelV2"]}
  if len(models) != len(samples["modelV2"]):
    raise ReplayRejected("duplicate model timestamp")

  controls = samples["controlsState"]
  trial = CN7Preview()
  stock = proposed = max_error = max_delta = 0.
  compared = changed = manual_changed = brake_overlap = missing_sigma = turn_ticks = 0
  last_ts = last_cc = None
  skipped = 0
  for i, event in enumerate(controls):
    ts = event.logMonoTime
    state = event.controlsState
    model_event = models.get(state.lateralPlanMonoTime)
    car = _latest(samples["carState"], ts, 50 * MS)
    control = _paired(samples["carControl"], ts, MS)
    params = _latest(samples["vehicleParameters"], ts, 200 * MS)
    sp = _paired(samples["modelDataV2SP"], state.lateralPlanMonoTime, 10 * MS)
    inputs = (event, model_event, car, control, params, sp)
    if any(e is None or not e.valid for e in inputs):
      if last_ts is None or i == len(controls) - 1:
        skipped += 1
        continue
      raise ReplayRejected("missing or invalid input within replay")
    if last_ts is not None and (not 0 < ts - last_ts <= 30 * MS or control.logMonoTime <= last_cc):
      raise ReplayRejected("discontinuous controls or reused command")
    last_cc = control.logMonoTime
    cs = car.carState
    model = model_event.modelV2
    if not cs.canValid or not 0 <= ts - model_event.logMonoTime <= 200 * MS:
      raise ReplayRejected("invalid state or model timing")
    v, roll = cs.vEgo, params.vehicleParameters.roll
    actual, curvature = state.desiredCurvature, state.curvature
    q = model.action.desiredCurvature
    if not all(map(math.isfinite, (v, roll, actual, curvature, q))):
      raise ReplayRejected("nonfinite input")
    if last_ts is None:
      stock = proposed = actual
      last_ts = ts
      continue
    last_ts = ts

    if control.carControl.latActive:
      turning = str(sp.modelDataV2SP.laneTurnDirection) != "none"
      turn_ticks += int(turning)
      changing = turning or cs.leftBlinker or cs.rightBlinker or str(model.meta.laneChangeState) != "off"
      missing_sigma += int(len(model.laneLines) != 4 or any(not len(model.laneLines[j].yStd) for j in (1, 2)))
      target = trial.update(model, now_ns=car.logMonoTime, speed=v, roll=roll, active=True,
                            manual=cs.steeringPressed, changing=changing, valid=True)
    else:
      trial.reset()
      q = target = curvature

    stock, _ = clip_curvature(v, stock, q, roll)
    proposed, _ = clip_curvature(v, proposed, target, roll)
    if not math.isfinite(stock) or not math.isfinite(proposed):
      raise ReplayRejected("nonfinite result")
    max_error = max(max_error, abs(stock - actual))
    if max_error > TOLERANCE:
      raise ReplayRejected("stock curvature mismatch")
    compared += 1
    delta = abs(proposed - stock)
    max_delta = max(max_delta, delta)
    if delta > 1.e-10:
      changed += 1
      manual_changed += int(cs.steeringPressed)
      brake_overlap += int(cs.brakePressed)
  if compared == 0:
    raise ReplayRejected("insufficient aligned ticks")
  return dict(total_ticks=len(controls), skipped_boundary_ticks=skipped, seed_ticks=1, compared_ticks=compared,
              changed_ticks=changed, changed_during_driver_steering=manual_changed, changed_while_brake_pressed=brake_overlap,
              active_turn_ticks=turn_ticks, active_ticks_missing_lane_sigma=missing_sigma,
              max_stock_error_per_m=max_error, max_target_delta_per_m=max_delta)


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("segments", nargs="+", type=Path)
  args = parser.parse_args()
  try:
    result = replay(_events(args.segments))
  except ReplayRejected as exc:
    parser.exit(2, f"Replay rejected ({exc})\n")
  except Exception as exc:
    # Decoder and filesystem exceptions can include file paths or data.
    parser.exit(2, f"Replay failed ({type(exc).__name__})\n")
  print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
  main()
