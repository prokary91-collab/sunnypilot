# CN7 HEV 0.4 · 브레이크 조향 해제 시험판

**공도 사용 금지.** 새 브랜치로 선택하는 소스 시험판입니다. 기기 빌드, 조향 하드웨어, 제어권 인계와 실제 차선 유지 성능을 검증하지 않았습니다. 주행 중 업데이트하거나 공도에서 문제 상황을 재현하지 마십시오.

## 동작 변경

- 대상은 현대 HYUNDAI_ELANTRA_HEV_2024와 MADS 조합입니다. 이 브랜치에서는 기존 설정에 관계없이 내장 제동 해제 모드가 적용됩니다. 저장된 옵션은 변경하지 않습니다. 다른 브랜치로 전환하면 이전 설정이 다시 적용될 수 있습니다.
- 브레이크 또는 차량에서 전달한 재생 제동 신호가 들어오면 MADS 조향 보조가 해제됩니다. 운전자가 직접 조향해야 합니다. 제동과 같은 시점에 들어온 작동 요청과 제동 중 대기 상태의 자동 복귀를 차단합니다. 제동을 풀기만 해서는 재개하지 않습니다. 새 크루즈·메인·조향 버튼 입력 등 다시 켜는 조건은 사용자 설정에 따라 남습니다.
- 조향 토크, 속도 제어, 운전자 감시, 안전 펌웨어 및 AI 목표 경로 로직은 그대로입니다. 브레이크를 밟지 않은 커브, 핸들만을 이용한 보정, 갓길 쪽으로 향하는 모델 오류를 해결하지 않습니다.
- 정차 후 소프트웨어 화면에서 커브 분석 결과를 볼 수 있습니다. 좌·우는 예상 경로가 선에 가까워진 구간 수이고 보조 중은 해당 구간 중 조향 보조 활성과 겹친 개수입니다. 수동 주행 기록도 평가합니다. 예측과 차선의 상대 위치만 비교하므로 타이어 위치·물리적 이탈 횟수나 안전 판정으로 읽지 마십시오.
- 이 분석은 주행이 끝난 뒤 기기에 남아 있는 일반 모델 원본 기록만 사용합니다. 15·20·25m 앞 좌표를 대조하고, 방향지시등·회전·차로 변경과 그 직후를 제외합니다. 연속 3프레임 이상 지속된 경우를 묶어 셉니다. 요약은 기기에만 남습니다. 업로드와 반복 주행 경보를 추가하지 않았습니다.

## 검토 방법

설정에서 브레이크를 밟을 때 조향 보조 해제 표시를 확인하십시오. 소프트웨어의 현재 버전에서 브랜치와 커밋을 대조하십시오. 확인 시 차량을 정차하고 써니파일럿 사용을 꺼 두십시오.

Standalone checks from the checkout root with Python 3.12 and NumPy

```sh
python -m unittest -v openpilot.tools.test_cn7_04
```

The tests use synthetic data and isolated Python methods. Before any vehicle qualification, run the complete MADS and safety suites, check MADS and Panda agreement, verify held and released pedal transitions and alerts with hardware, and use independent closed-loop evaluation. The parked counter feeds no value back into driving.
