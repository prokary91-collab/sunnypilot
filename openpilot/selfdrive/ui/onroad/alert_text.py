"""Localize alert text at display time, keeping the original event and HUD data intact."""
import re

from openpilot.system.ui.lib.multilang import multilang, tr, tr_noop

_NUMBER = r"([+-]?\d+(?:\.\d+)?)"
_SPEED = r"(\d+ (?:km/h|mph))"

# Match only complete display strings with known numeric fields. Never format a
# string supplied by the vehicle, a service, or an unrecognized event.
_FORMATS = (
  (re.compile(rf"Drive above {_SPEED} to engage"), tr_noop("Drive above {} to engage")),
  (re.compile(rf"Steer Assist Unavailable Below {_SPEED}"), tr_noop("Steer Assist Unavailable Below {}")),
  (re.compile(rf"Calibrating: {_NUMBER}%"), tr_noop("Calibrating: {}%")),
  (re.compile(rf"Recalibrating: {_NUMBER}%"), tr_noop("Recalibrating: {}%")),
  (re.compile(rf"Drive Above {_SPEED}"), tr_noop("Drive Above {}")),
  (re.compile(rf"{_NUMBER} minutes? Left"), tr_noop("{} minutes Left")),
  (re.compile(rf"{_NUMBER}% full"), tr_noop("{}% full")),
  (re.compile(rf"Speed Error: {_NUMBER} m/s"), tr_noop("Speed Error: {} m/s")),
  (re.compile(rf"Remount Device \(Pitch: {_NUMBER}°, Yaw: {_NUMBER}°\)"), tr_noop("Remount Device (Pitch: {}°, Yaw: {}°)")),
  (re.compile(rf"Angle offset too high \(Offset: {_NUMBER}°\)"), tr_noop("Angle offset too high (Offset: {}°)")),
  (re.compile(rf"Steering rack geometry may be off \(Ratio: {_NUMBER}\)"), tr_noop("Steering rack geometry may be off (Ratio: {})")),
  (re.compile(rf"Check tires, pressure, or alignment \(Factor: {_NUMBER}\)"), tr_noop("Check tires, pressure, or alignment (Factor: {})")),
  (re.compile(rf"{_NUMBER}% used"), tr_noop("{}% used")),
  (re.compile(rf"{_NUMBER}% frames dropped"), tr_noop("{}% frames dropped")),
  (re.compile(rf"Gas: {_NUMBER}%, Steer: {_NUMBER}%"), tr_noop("Gas: {}%, Steer: {}%")),
  (re.compile(rf"Adjusting to {_SPEED} speed limit"), tr_noop("Adjusting to {} speed limit")),
  (re.compile(rf"Speed Limit Assist: set to {_SPEED} to engage"), tr_noop("Speed Limit Assist: set to {} to engage")),
)


def translate_alert(text: str) -> str:
  if not text or multilang.language != "ko":
    return text

  translated = tr(text)
  if translated != text:
    return translated

  for pattern, template in _FORMATS:
    if match := pattern.fullmatch(text):
      translated = tr(template)
      if translated == template:
        return text
      try:
        return translated.format(*match.groups())
      except (KeyError, IndexError, ValueError):
        return text
  return text
