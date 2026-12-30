"""Optional display cue for an existing vision alert. No monitoring or control writes."""


def pose_hint(sm, ss, now: float, language: str) -> tuple[str, str]:
  original = ss.alertText1, ss.alertText2
  if ss.alertType == "driverDistracted1/permanent" and original == ("Pay Attention", ""):
    level = "one"
  elif ss.alertType == "driverDistracted2/permanent" and original == ("Pay Attention", "Driver Distracted"):
    level = "two"
  else:
    return original

  # The banner can persist after a judgement changes. Require fresh, matching
  # state from both sources before offering a more specific instruction.
  for service in ("selfdriveState", "driverMonitoringState"):
    if not (sm.alive.get(service) and sm.valid.get(service) and 0 <= now - sm.recv_time[service] < 0.25):
      return original

  dm = sm["driverMonitoringState"]
  if dm.activePolicy != "vision" or dm.alertLevel != level or dm.lockout:
    return original

  vision = dm.visionPolicyState
  flags = vision.distractedTypes
  if not (vision.faceDetected and vision.isDistracted and flags.pose) or flags.eye or flags.phone or flags.sleep:
    return original

  # A pose flag covers pitch and yaw. It does not establish lighting or gaze.
  if language == "ko":
    return ("전방 주시 - 고개 방향 확인", "") if level == "one" else ("전방을 주시하세요", "고개 방향 확인")
  return ("Pay Attention - Check Head Pose", "") if level == "one" else ("Pay Attention", "Check Head Pose")
