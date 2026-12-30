"""Additional takeover prompts for assisted steering. No actuator or state-machine writes."""
from math import isfinite


class LaneWatch:
  # Thresholds are review candidates, not tire clearance or line colour estimates.
  MIN_SPEED = 2.8  # m/s
  CLOSE = 1.20  # m from model origin to either inner line
  MIN_OFFSET = 0.20  # m away from the midpoint
  POST_TURN = 3.0  # seconds after the indicator clears
  MAX_GAP = 0.20
  CONFIRM = 0.10  # seconds, also require three distinct model frames

  def __init__(self):
    self.reset()

  def reset(self):
    self.last_t = None
    self.frame = None
    self.indicated = 0
    self.turn = 0
    self.expires = 0.
    self.reason = ""
    self.since = 0.
    self.count = 0
    self.warning = ""

  def update(self, now, model, cs, *, active, changing):
    """Called once per fresh model message. Ignore malformed or discontinuous input."""
    if not active or changing or not isfinite(now) or not isfinite(cs.vEgo) or cs.vEgo < self.MIN_SPEED:
      self.reset()
      return ""
    if self.last_t is not None and (not 0 < now - self.last_t <= self.MAX_GAP or model.frameId <= self.frame):
      self.reset()

    lines, probs = model.laneLines, model.laneLineProbs
    if len(lines) < 3 or len(probs) < 3 or not len(lines[1].y) or not len(lines[2].y):
      self.reset()
      return ""
    left, right = -lines[1].y[0], lines[2].y[0]
    lp, rp = probs[1], probs[2]
    curvature = model.action.desiredCurvature
    if not (all(map(isfinite, (left, right, cs.steeringAngleDeg, curvature))) and 0 <= lp <= 1 and 0 <= rp <= 1):
      self.reset()
      return ""

    self.last_t, self.frame = now, model.frameId
    reason = ""
    if cs.leftBlinker or cs.rightBlinker:
      direction = int(cs.leftBlinker) - int(cs.rightBlinker)
      self.turn = 0
      if direction != self.indicated:
        self.indicated = 0
      if direction * cs.steeringAngleDeg >= 45.:
        self.indicated = direction
    else:
      if self.indicated:
        self.turn, self.expires = self.indicated, now + self.POST_TURN
        self.indicated = 0
      # Positive steering wheel angle is left. Model curvature is negative left.
      if self.turn and (now > self.expires or self.turn * cs.steeringAngleDeg < -10.):
        self.turn = 0
      if self.turn and max(lp, rp) < 0.5 and self.turn * curvature < -0.005:
        reason = "turn"
      elif (min(lp, rp) >= 0.7 and 2.5 <= left + right <= 4.5 and min(left, right) >= 0. and
            min(left, right) <= self.CLOSE and abs(right - left) >= 2 * self.MIN_OFFSET):
        reason = "left" if left < right else "right"

    # Confirm the same side continuously. Never accumulate evidence across a gap.
    if not reason or reason != self.reason:
      self.reason, self.since, self.count = reason, now, 0
    self.count += 1
    self.warning = reason if self.count >= 3 and now - self.since >= self.CONFIRM - 1e-6 else ""
    return self.warning
