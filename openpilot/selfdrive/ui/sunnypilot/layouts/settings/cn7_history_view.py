"""Read-only labels for the parked software page. All times displayed in Korea time."""
from collections import Counter
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def _when(stamp, fmt):
  if stamp is None:
    return "시각 미상"
  return datetime.fromtimestamp(stamp, KST).strftime(fmt)


def _settings(counts):
  model = {1: "C1.1", 2: "다른 모델"}.get(counts.get("review_model"), "모델 미상")
  blend = {1: "꺼짐", 2: "켜짐"}.get(counts.get("review_blend"), "미상")
  return f"{model} · Blendful {blend}"


def options(rows):
  """Indices are local to one snapshot. Identical start times still get distinct entries."""
  items = {"전체 요약": (rows, False)}
  for blend in (1, 2, 0):
    group = [r for r in rows if r["counts"].get("review_model") == 1 and r["counts"].get("review_blend", 0) == blend]
    if group:
      items[f"요약 · {_settings(group[0]['counts'])} · {len(group)}회"] = (group, False)
  for number, row in enumerate(reversed(rows), 1):
    c = row["counts"]
    label = f"{number}. {_when(row['started_at'], '%m/%d %H:%M')} · 경계 {c.get('scene_entry', 0)} · 회전 {c.get('scene_turn', 0)}"
    items[label + (" · 일부" if row["state"] == "partial" else "")] = ([row], True)
  return items


def _event_lines(event):
  side = {"left": "왼쪽", "right": "오른쪽"}.get(event["side"], "")
  if event["kind"] == "turn":
    title = side + " 회전"
    if event.get("heading_deg") is not None:
      title += f" 약 {event['heading_deg']:.0f}°"
  elif event["side"] == "both":
    title = "도로 폭 감소"
  else:
    title = side + " 경계 접근"
    if event.get("min_gap_m") is not None:
      title += f" · 예측 경로 기준 {event['min_gap_m']:.2f}m"
  timestamp = _when(event["time_utc"], "%m/%d %H:%M:%S")
  flags = ["보조 중 핸들 입력" if event.get("driver_input") else ("보조" if event["assisted"] else "수동")]
  if event["blinker"]:
    flags.append("방향지시등")
  if event["weak_lines"]:
    flags.append("차선 불확실")
  return [f"{timestamp} · {title}", f"구간 {event['segment']} +{event['offset_s']:.1f}초 · {event['duration_s']:.1f}초간 "
          f"· {event['speed_kph']:.0f}km/h · " + " · ".join(flags)]


def details(rows, *, single):
  c = Counter()
  for row in rows:
    c.update(row["counts"])
  partial = sum(row["state"] == "partial" for row in rows)
  lines = []
  if single:
    lines.append(_when(rows[0]["started_at"], "%Y/%m/%d %H:%M:%S") + " · 시작 설정 " + _settings(c))
  lines.append(f"기록 {len(rows)}회 · 일부 분석 {partial}회 · 추정 {c['review_km']:.1f}km")
  if not single:
    lines.append("같은 주행은 한 번만 합산합니다. 일부 분석과 서로 다른 설정이 포함될 수 있습니다.")
  lines.append("경계와 회전 후보")
  lines.append(f"경계 접근 {c['scene_close']}회" if c["scene_gap_frames"] else "경계 접근 자료 없음")
  lines.append(f"도로 폭 감소 {c['scene_narrow']}회" if c["scene_width_frames"] else "도로 폭 자료 없음")
  if c["scene_turn_frames"]:
    lines.append(f"좌회전 {c['scene_left']}회 · 우회전 {c['scene_right']}회 · 보조 중 핸들 입력 {c['scene_turn_driver_input']}회")
  else:
    lines.append("회전 자료 없음")
  lines.append(f"Blendful 모의 {c['computed']}프레임 · 제외 {c['blendful_detected']}프레임")
  if c["conflict_screened"]:
    lines.append(f"0.4 차선 접근 · 좌 {c['conflict_left']} · 우 {c['conflict_right']} · 보조 중 {c['conflict_assisted']}")
  else:
    lines.append("0.4 차선 접근 자료 없음")
  lines.append("모의 비교 · 약 3초 단위")
  for label, key in (("좌커브", "c07_left"), ("우커브", "c07_right"), ("커브 후 직진", "c07_exit"),
                     ("0.6 수동", "b06_manual"), ("0.6 보조", "b06_assist")):
    lines.append(f"{label} · 총 {c[key]} · 개선 {c[key + '_better']} · 악화 {c[key + '_worse']}" if c[key] else f"{label} · 대상 구간 없음")
  if c["b06_manual"] + c["b06_assist"]:
    lines.append(f"0.6 악화 · 직선 {c['b06_worse_straight']} · 좌 {c['b06_worse_left']} · 우 {c['b06_worse_right']} · 혼합 {c['b06_worse_mixed']}")
  lines.append("모의 결과는 실제 조향에 적용되지 않습니다. 경계와 경로는 모델 추정값입니다. 분리봉이나 교차로 위치를 판별하지 않습니다.")
  if single:
    events = rows[0]["events"]
    lines.append(f"후보 시각 · 한국 시간 · {len(events)}건 표시")
    if c["scene_entry"] + c["scene_turn"] > len(events):
      lines.append("경계와 회전별 최근 24건까지 표시합니다.")
    for event in events:
      lines.extend(_event_lines(event))
  return "".join(f"<p>{line}</p>" for line in lines)
