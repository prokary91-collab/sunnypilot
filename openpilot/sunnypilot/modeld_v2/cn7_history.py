"""Bounded local history for the parked CN7 reviewer. No route names, GPS, or raw messages."""
import json
import os
import re
import tempfile
import time
from pathlib import Path

from openpilot.sunnypilot.modeld_v2.cn7_status import _tag

HISTORY = Path("/data/cn7-diagnostic-history.json")
MAX_ROUTES = 100
MAX_EVENTS = 48
MAX_BYTES = 4 * 1024 * 1024

# Accept only diagnostic counters, never arbitrary strings or nested message fields.
_COUNTER = re.compile(
  r"segments|computed|frames|errors|missing_inputs|missing_segments|blendful_detected|avoidance|sum_(?:abs_)?delta|"
  r"(?:conflict|skip|b06|c07|review|scene)_[a-z0-9_]{1,40}|"
  r"(?:(?:straight|bend_left|bend_right)_)?(?:left|right)_(?:zero|toward|away)"
)
_FLAGS = ("assisted", "steering_pressed", "blinker", "weak_lines")


def _number(value, low=0, high=10_000_000_000):
  return type(value) in (int, float) and low <= value < high


def _event(item):
  if (not isinstance(item, dict) or item.get("kind") not in ("entry", "turn")
      or item.get("side") not in ("left", "right", "both", "unknown")):
    return None
  if (type(item.get("segment")) is not int or not 0 <= item["segment"] < 1_000_000
      or any(type(item.get(key)) is not bool for key in _FLAGS)
      or any(not _number(item.get(key)) for key in ("offset_s", "duration_s", "speed_kph"))
      or any(item.get(key) is not None and not _number(item[key]) for key in ("time_utc", "min_gap_m"))):
    return None
  keys = ("kind", "side", "segment", "offset_s", "time_utc", "duration_s", "min_gap_m", "speed_kph", *_FLAGS)
  event = {key: item.get(key) for key in keys}
  if "heading_deg" in item and (item["heading_deg"] is None or _number(item["heading_deg"])):
    event["heading_deg"] = item["heading_deg"]
  if type(item.get("driver_input")) is bool:
    event["driver_input"] = item["driver_input"]
  return event


def _entry(row):
  if not isinstance(row, dict) or row.get("state") not in ("complete", "partial"):
    return None
  tag, counts, events = row.get("tag"), row.get("counts"), row.get("events")
  if (not isinstance(tag, str) or not re.fullmatch("[0-9a-f]{16}", tag) or not _number(row.get("reviewed_at"))
      or (row.get("started_at") is not None and not _number(row["started_at"]))
      or not isinstance(counts, dict) or not isinstance(events, list)):
    return None
  counters = {k: v for k, v in counts.items() if isinstance(k, str) and _COUNTER.fullmatch(k)}
  if not counters or len(counters) > 160:
    return None
  for key, value in counters.items():
    if key in ("sum_abs_delta", "sum_delta") or key.startswith(("review_", "scene_")):
      if not _number(value, -10_000_000_000 if key == "sum_delta" else 0):
        return None
    elif type(value) is not int or not 0 <= value < 100_000_000:
      return None
  return {"tag": tag, "state": row["state"], "counts": counters,
          "events": [event for item in events[-MAX_EVENTS:] if (event := _event(item)) is not None],
          "reviewed_at": row["reviewed_at"], "started_at": row.get("started_at")}


def _load() -> dict:
  try:
    with HISTORY.open("rb") as f:
      data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
      return {}
    doc = json.loads(data)
  except (FileNotFoundError, ValueError, RecursionError):
    return {}
  if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("routes"), list):
    return {}
  routes = {}
  for item in doc["routes"][-MAX_ROUTES:]:
    row = _entry(item)
    if row and (row["state"] == "complete" or routes.get(row["tag"], {}).get("state") != "complete"):
      routes[row["tag"]] = row
  return routes


def read_history() -> list[dict]:
  """Return unique drives in recording order. A read error must not stop the settings UI."""
  try:
    return list(_load().values())
  except OSError:
    return []


def save_history(route: str, state: str, counts: dict, events: list[dict], *, started_at: float | None = None) -> int:
  """One parked writer. Replaying the same drive replaces its totals instead of adding them."""
  if state not in ("complete", "partial"):
    return 0
  tag = _tag(route)
  row = _entry({"tag": tag, "state": state, "counts": counts, "events": events,
                "reviewed_at": int(time.time()), "started_at": started_at})
  if row is None:
    raise ValueError("invalid CN7 history entry")
  routes = _load()  # Propagate I/O errors here to avoid overwriting inaccessible history.
  if state == "partial" and routes.get(tag, {}).get("state") == "complete":
    return len(routes)
  routes[tag] = row
  doc = {"version": 1, "routes": list(routes.values())[-MAX_ROUTES:]}
  data = json.dumps(doc, allow_nan=False, separators=(",", ":")).encode()
  if len(data) > MAX_BYTES:
    raise ValueError("oversized CN7 history")
  with tempfile.NamedTemporaryFile(dir=HISTORY.parent, delete=False) as f:
    try:
      f.write(data)
      f.flush()
      os.fsync(f.fileno())
      os.replace(f.name, HISTORY)
    finally:
      Path(f.name).unlink(missing_ok=True)
  return len(doc["routes"])
