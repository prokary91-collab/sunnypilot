"""Offline comparison only, no messaging, parameter writes, or on-road hooks.

Input CSV: pose_deg,learned_deg,label
label may be forward, down, or unknown. Labels must come from independent
observation, never from the driver monitor being tested. A row is a calibrated
pitch sample, not a complete driver attention decision or a duration.
"""
import argparse
import csv
import math
from collections import Counter

# Derive the uncertainty band from both endpoints of the pinned policy.
MINIMUM = math.degrees(-0.0881)
MAXIMUM = math.degrees(0.124)
STRICT = math.degrees(0.3133)
SLACK = math.degrees(0.3237)


def checked(row):
  pitch, learned, label = float(row["pose_deg"]), float(row["learned_deg"]), row["label"]
  if not all(math.isfinite(x) and abs(x) <= 90 for x in (pitch, learned)) or label not in ("forward", "down", "unknown"):
    raise ValueError("Invalid sample")
  return pitch, learned, label, min(MAXIMUM, max(MINIMUM, learned))


def fit_and_check(training, held_out):
  """Can one constant pitch bias explain independently labelled records?

  Find the smallest nonnegative correction that avoids flagging forward poses
  at either threshold. Reject unless down poses still cross both thresholds.
  Never use labels inferred from DM. This experiment does not modify a device.
  """
  result = {}
  for stage, rows in (("fit", training), ("check", held_out)):
    errors = {"forward": [], "down": []}
    for row in rows:
      pitch, _, label, origin = checked(row)
      if label == "unknown":
        return {"status": "unlabelled data"}
      errors[label].append(origin - pitch)
    if not all(errors.values()):
      return {"status": f"missing controls in {stage}"}
    if stage == "fit":
      correction = max(0., max(errors["forward"]) - STRICT)
    missed = sum(x <= SLACK + correction for x in errors["down"])
    false = sum(x > STRICT + correction + 1e-9 for x in errors["forward"])
    if missed or false:
      return {"status": f"rejected in {stage}", "down_not_guaranteed": missed, "forward_at_risk": false}
    result[stage] = {k: len(v) for k, v in errors.items()}
  return {**result, "status": "offline fit only", "correction_deg": correction}


def compare(samples):
  """Measure the sensitivity of pitch flags to a change of reference.

  This does not reclassify face, blink, sleep, phone, yaw or timeout events.
  Flag potential losses on downward and unlabelled samples for review.
  """
  counts = {label: Counter() for label in ("forward", "down", "unknown")}
  for row in samples:
    pitch, learned, label, baseline = checked(row)
    summary = counts[label]
    summary["n"] += 1
    for name, origin in (("stock", baseline), ("reference_only", learned)):
      error = origin - pitch
      summary[name + "_definite"] += int(error > SLACK)
      summary[name + "_possible"] += int(error > STRICT)
    if baseline > learned and baseline - pitch > STRICT and learned - pitch <= SLACK:
      summary["at_risk"] += 1
  reasons = []
  if not counts["down"]["n"] or not counts["forward"]["n"]:
    reasons.append("missing independent forward/down controls")
  if counts["down"]["at_risk"] or counts["unknown"]["at_risk"]:
    reasons.append("a downward or unlabelled detection could be lost")
  return counts, reasons


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("samples")
  parser.add_argument("--held-out", help="Separate independently labelled test capture")
  args = parser.parse_args()
  if args.held_out:
    import os
    if os.path.samefile(args.samples, args.held_out):
      parser.error("Use a separate test capture")
    with open(args.samples, newline="", encoding="utf-8-sig") as train, open(args.held_out, newline="", encoding="utf-8-sig") as test:
      print("OFFLINE ONLY", fit_and_check(csv.DictReader(train), csv.DictReader(test)))
    return
  with open(args.samples, newline="", encoding="utf-8-sig") as f:
    counts, reasons = compare(csv.DictReader(f))
  for label, data in counts.items():
    print(label, dict(data))
  print("OFFLINE ONLY", reasons or ["independent safety validation still required"])


if __name__ == "__main__":
  main()
