"""Parked driver-camera check. No interface to the live monitoring policy or Params."""
import math
from statistics import median


class ParkedPose:
  # One independent capture per opening. Look away from the display while sampling.
  READY = 3.
  STOP = 7.
  GAP = 0.4
  MIN_SAMPLES = 16

  def __init__(self):
    self.reset()

  def reset(self):
    self.start = None
    self.last = None
    self.frame = None
    self.right = None
    self.samples = []
    self.result = None

  def add(self, now: float, frame: int, right: bool, pitch: float | None):
    """Use fresh, contiguous measurements from one seat. Units are degrees."""
    if self.result is not None:
      return
    if pitch is None or not math.isfinite(pitch) or abs(pitch) > 90:
      self.reset()
      return
    if self.last is not None:
      if right != self.right or not 0 <= now - self.last <= self.GAP or frame < self.frame:
        self.reset()
      elif frame == self.frame:
        return
    if self.start is None:
      self.start = now
      self.right = right
    self.last, self.frame = now, frame
    elapsed = now - self.start
    if self.READY <= elapsed < self.STOP:
      self.samples.append(pitch)
    if elapsed >= self.STOP:
      if len(self.samples) < self.MIN_SAMPLES:
        self.reset()
        return
      ordered = sorted(self.samples)
      k = len(ordered) // 10
      self.result = (median(ordered), ordered[k], ordered[-1-k])
      self.samples.clear()

  def caption(self, now: float, korean: bool, pitch_floor: float):
    if self.result is not None:
      mid, low, high = self.result
      if high < pitch_floor:
        if korean:
          return f"추정 {mid:.1f}°   -   {low:.1f}° ~ {high:.1f}°   -   학습 후에도 고개가 아래로 보일 수 있음"
        return f"Pitch {mid:.1f}°   |   {low:.1f}° to {high:.1f}°   |   May flag downward after learning"
      if korean:
        return f"주차 중 자세 추정 {mid:.1f}°   -   10% ~ 90% {low:.1f}° ~ {high:.1f}°"
      return f"Parked pitch {mid:.1f}°   |   Middle 80% {low:.1f}° to {high:.1f}°"
    if self.start is None:
      return "운전자 확인 대기" if korean else "Waiting for a steady face signal"
    seconds = max(0, math.ceil(self.STOP - (now - self.start)))
    if korean:
      return f"주차 중 자세 확인   -   정면을 보세요   -   {seconds}초"
    return f"Parked pose check   |   Hold one gaze target for {seconds} s"


def valid_face(data) -> bool:
  return (len(data.faceOrientation) == 3 and len(data.facePosition) == 2 and len(data.faceOrientationStd) >= 2
          and all(map(math.isfinite, (*data.faceOrientation, *data.facePosition, *data.faceOrientationStd, data.faceProb)))
          and all(abs(x) <= 0.5 for x in data.facePosition)
          and min(data.faceOrientationStd) >= 0 and 0 <= data.faceProb <= 1)
