# CN7 HEV 0.4 · 제동 설정 원복 및 주행 후 커브 분석

**공도 사용 금지.** 새 브랜치로 선택하는 소스 시험판입니다. 기기 빌드, 조향 하드웨어, 제어권 인계와 실제 차선 유지 성능을 검증하지 않았습니다. 주행 중 업데이트하거나 공도에서 문제 상황을 재현하지 마십시오.

## 동작 변경

- 이전 시험판에서 추가한 제동 시 조향 강제 해제와 제동 중 별도 처리 규칙을 제거했습니다. 제동 시 조향 동작과 설정 화면은 c5c16af와 동일합니다. 저장된 설정을 바꾸지 않습니다.
- 갓길 방향으로 치우치는 문제는 해결되지 않았습니다. 커브 분석 결과는 실시간 조향에 반영되지 않습니다.
- 정차 후 소프트웨어 화면에서 커브 분석 결과를 볼 수 있습니다. 좌·우는 예상 경로가 선에 가까워진 구간 수이고 보조 중은 해당 구간 중 조향 보조 활성과 겹친 개수입니다. 수동 주행 기록도 평가합니다. 예측과 차선의 상대 위치만 비교하므로 타이어 위치·물리적 이탈 횟수나 안전 판정으로 읽지 마십시오.
- 이 분석은 주행이 끝난 뒤 기기에 남아 있는 일반 모델 원본 기록만 사용합니다. 15·20·25m 앞 좌표를 대조하고, 방향지시등·회전·차로 변경과 그 직후를 제외합니다. 연속 3프레임 이상 지속된 경우를 묶어 셉니다. 요약은 기기에만 남습니다. 업로드와 반복 주행 경보를 추가하지 않았습니다.

## 검토 방법

기존 MADS 설정에서 브레이크를 밟을 때의 조향 보조 동작을 확인할 수 있습니다. 소프트웨어의 현재 버전에서 브랜치와 커밋을 대조하십시오. 확인 시 차량을 정차하고 써니파일럿 사용을 꺼 두십시오.

Standalone checks from the checkout root with Python 3.12 and NumPy

```sh
python -m unittest -v openpilot.tools.test_cn7_04
```

The tests use synthetic data and isolated Python methods. Before any vehicle qualification, run the complete MADS and safety suites, check MADS and Panda agreement, verify held and released pedal transitions and alerts with hardware, and use independent closed-loop evaluation. The parked counter feeds no value back into driving.
