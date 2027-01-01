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


def read_status(route: str | None, *, conflicts: bool = False) -> str:
  try:
    with STATUS.open("rb") as f:
      obj = json.loads(f.read(8192))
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
      if conflicts:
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
        label += f" · {count:,}"
    return label if route else "이전 " + label
  except FileNotFoundError:
    return "대기 중"
  except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
    return "결과 확인 불가"
