"""One local summary, atomically replaced after each drive. No route names or coordinates."""
import hashlib
import json
import os
import tempfile
from pathlib import Path

STATUS = Path("/data/cn7-blendful-diag.json")
LABELS = {"running": "분석 중", "complete": "완료", "partial": "일부 분석", "missing": "자료 없음", "error": "분석 오류"}


def _tag(route: str) -> str:
  return hashlib.blake2s(route.encode(), digest_size=8).hexdigest()


def write_status(route: str, state: str, counts: dict) -> None:
  data = json.dumps({"tag": _tag(route), "state": state, "counts": counts}, allow_nan=False)
  with tempfile.NamedTemporaryFile(mode="w", dir=STATUS.parent, delete=False) as f:
    try:
      f.write(data)
      f.flush()
      os.replace(f.name, STATUS)
    finally:
      Path(f.name).unlink(missing_ok=True)


def _comparison(data: dict, mode: str) -> str:
  def number(key):
    value = data.get("b06_" + key, 0)
    if type(value) is not int or not 0 <= value < 100_000_000:
      raise ValueError("invalid summary")
    return value

  if "b06_manual" not in data or "b06_assist" not in data:
    return "0.6 자료 없음"
  if mode not in ("manual", "assist", "roads"):
    raise ValueError("unknown summary")
  total = number("manual") + number("assist")
  if not total or (mode != "roads" and not number(mode)):
    return "대상 구간 없음"
  flagged = 0
  for group in ("manual", "assist"):
    if number(group + "_better") + number(group + "_worse") > number(group):
      raise ValueError("invalid counts")
    flagged += number(group + "_worse")
  straight, left, right, mixed = (number("worse_" + k) for k in ("straight", "left", "right", "mixed"))
  if straight + left + right + mixed != flagged or number("far") > total:
    raise ValueError("invalid breakdown")
  if mode == "roads":
    return f"직 {straight}  좌 {left}  우 {right}  혼 {mixed}"
  n, better, worse = number(mode), number(mode + "_better"), number(mode + "_worse")
  return f"총 {n}  개선 {better}  악화 {worse}"


def _curves(data: dict, mode: str) -> str:
  if mode not in ("c07_left", "c07_right", "c07_exit"):
    raise ValueError("invalid curve group")
  if mode not in data:
    return "0.7 자료 없음"
  total, better, worse = (data.get(mode + suffix, 0) for suffix in ("", "_better", "_worse"))
  if any(type(n) is not int or not 0 <= n < 100_000_000 for n in (total, better, worse)) or better + worse > total:
    raise ValueError("invalid curve summary")
  return f"총 {total}  개선 {better}  악화 {worse}" if total else "대상 구간 없음"


def read_snapshot() -> dict:
  """Use one generation of the atomic summary for the entire settings screen."""
  try:
    with STATUS.open("rb") as f:
      data = f.read(8193)
    if len(data) <= 8192:
      obj = json.loads(data)
      if isinstance(obj, dict) and obj:
        return obj
  except FileNotFoundError:
    return {}
  except (OSError, ValueError, RecursionError):
    pass
  return {"state": "invalid"}


def read_status(route: str | None, *, conflicts: bool = False, comparison: str = "", snapshot: dict | None = None) -> str:
  try:
    obj = read_snapshot() if snapshot is None else snapshot
    if not obj:
      return "대기 중"
    if route and obj["tag"] != _tag(route):
      return "대기 중"
    state = obj["state"]
    if not route and state == "running":
      return "이전 분석 중단"
    label = LABELS[state]
    if state in ("complete", "partial"):
      count = obj["counts"]["computed"]
      if type(count) is not int or not 0 <= count < 100_000_000:
        return "결과 확인 불가"
      if comparison:
        data = obj["counts"]
        prefix = "일부 " if state == "partial" else ""
        if comparison.startswith("c07_"):
          label = prefix + _curves(data, comparison)
        else:
          if data.get("b06_far", 0):
            prefix += "※ "
          label = prefix + _comparison(data, comparison)
      elif conflicts:
        fields = ("conflict_screened", "conflict_left", "conflict_right", "conflict_assisted")
        data = obj["counts"]
        seen, left, right, assisted = (data.get(key, 0) for key in fields)
        if (any(type(v) is not int or not 0 <= v < 100_000_000 for v in (seen, left, right, assisted))
            or assisted > left + right or left + right > seen):
          return "결과 확인 불가"
        if not seen:
          return "평가 자료 없음"
        label = ("일부 · " if state == "partial" else "") + f"좌 {left}  우 {right}  보조 중 {assisted}"
      else:
        detected = obj["counts"].get("blendful_detected", 0)
        if type(detected) is not int or not 0 <= detected < 100_000_000:
          return "결과 확인 불가"
        label += f" · 모의 {count:,}  제외 {detected:,}" if detected else f" · {count:,}"
    return label if route else "이전 " + label
  except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
    return "결과 확인 불가"
