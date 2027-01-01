"""Segment metadata for parked diagnostics. Never persist device parameters or GPS."""
import json
from dataclasses import dataclass

from openpilot.sunnypilot.modeld_v2.cn7_chronos import REF


@dataclass
class SegmentInfo:
  origin: int = 0
  clock: int | None = None
  ambiguous: bool = False
  model: int = 0  # 0 unknown, 1 C1.1 selected, 2 other bundle selected
  blend: int = 0  # 0 unknown, 1 off, 2 on

  def _selection(self, init):
    try:
      for entry in init.params.entries:
        if entry.key == "Blendful":
          self.blend = {b"0": 1, b"1": 2}.get(bytes(entry.value), 0)
        elif entry.key == "ModelManager_ActiveBundle" and 0 < len(entry.value) <= 262144:
          bundle = json.loads(bytes(entry.value))
          if isinstance(bundle, dict) and bundle.get("ref"):
            self.model = 1 if bundle["ref"] == REF and bundle.get("internalName") == "C1.1" else 2
    except (AttributeError, TypeError, ValueError, RecursionError):
      pass  # A missing or older settings snapshot must not invalidate a drive.

  def observe(self, kind, event):
    mono = event.logMonoTime
    if kind == "sentinel":
      if str(event.sentinel.type) in ("startOfSegment", "startOfRoute"):
        self.origin = mono
      return
    if kind == "initData":
      # initData is copied from the route start into every segment.
      self._selection(event.initData)
      return  # The logger start clock can predate clock sync by weeks.
    elif kind == "clocks" and event.valid:
      wall = event.clocks.wallTimeNanos
    else:
      return
    if mono <= 0 or not 1577836800 <= wall / 1e9 < 4102444800:
      return
    if self.clock is None:
      self.clock = wall - mono
    elif abs(wall - mono - self.clock) > 2_000_000_000:
      self.ambiguous = True

  def utc(self, timestamp):
    if timestamp > 0 and not self.ambiguous and self.clock is not None:
      return round((timestamp + self.clock) / 1e9, 3)
    return None
