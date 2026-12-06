# 동작 따라하기 로봇팔 - 블록 쌓기 부스

로보콘 보급형 6자유도 로봇팔 + Arduino Uno + 센서 쉴드 V5.0.
체험자가 손을 움직이면 로봇팔이 따라 움직여서, 제한 시간 안에 4cm 블록 탑을 높이 쌓는 게임입니다.

현재 단계: **1단계 시뮬레이션 (키보드 조종)**

## 설치 (VS Code)

Python 3.10 ~ 3.12를 권장합니다 (다음 단계에서 쓸 MediaPipe 호환 버전).

```bash
cd robot_arm
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

## 실행

모든 명령은 `robot_arm` 폴더에서 실행합니다.

| 명령 | 내용 |
|---|---|
| `python sim/run_keyboard.py` | 키보드로 로봇팔 조종 (3D 화면 + 조종 패널) |
| `python sim/auto_stack.py --layers 4` | 자동으로 블록 4층 쌓기 시연 |
| `python sim/auto_stack.py --headless --layers 4` | 화면 없이 결과만 출력 |
| `python sim/workspace_check.py` | 손이 닿는 영역 지도, 최대 층수 계산 |
| `python sim/workspace_check.py --compare` | 서보 혼 조립 각도별 비교 |

macOS에서는 3D 화면이 뜨는 명령을 `python` 대신 `mjpython`으로 실행하세요.

### 키보드 조종 (`run_keyboard.py`)

키 입력은 **조종 패널(control) 창을 클릭한 상태**에서 하세요.

| 키 | 위치 모드 | 관절 모드 |
|---|---|---|
| W / S | 앞 / 뒤 | 선택한 관절 + / - 2도 |
| A / D | 왼쪽 / 오른쪽 | - |
| R / F | 위 / 아래 | - |
| 1 ~ 6 | - | 관절 선택 |
| Space | 집기 / 놓기 | 집기 / 놓기 |
| V | 그리퍼 수평 / 아래 | - |
| Tab | 관절 모드로 | 위치 모드로 |
| [ / ] | 이동 간격 줄이기 / 늘리기 | |
| H / B / Q | 대기 자세 / 블록 다시 놓기 / 종료 | |

## 폴더 구조

```
robot_arm/
├─ common/              시뮬레이션과 실제 로봇이 같이 쓰는 코드
│  ├─ config.py         치수, 서보, 게임판 배치 (측정값을 바꾸면 여기만 수정)
│  ├─ kinematics.py     정기구학 / 역기구학
│  ├─ servo_map.py      관절 각도 <-> 서보 펄스(us) 변환
│  ├─ motion.py         동작 다듬기 (아두이노 펌웨어에 그대로 옮길 로직)
│  └─ teleop.py         조종기: 목표 위치 -> 서보 6개 펄스 (키보드/웹캠 공통)
└─ sim/                 시뮬레이션
   ├─ model_builder.py  config.py 치수로 MuJoCo 로봇 모델 생성
   ├─ sim_arm.py        가상 아두이노 + 서보 (지연, 데드밴드, 속도, 기어 유격 흉내)
   ├─ run_keyboard.py   1단계: 키보드 조종
   ├─ auto_stack.py     자동 쌓기 테스트
   └─ workspace_check.py 작업 범위 / 최대 층수 분석
```

나중에 웹캠 손 추적을 붙일 때는 키보드 대신 `Teleop.set_target()`에 손 위치를 넣고,
실제 로봇에서는 `SimArm.send_us()` 대신 시리얼로 같은 6개 펄스를 보내면 됩니다.

## 시뮬레이션으로 알아낸 것

측정값: 어깨 높이 7.5cm, 어깨-팔꿈치 10.5cm, 팔꿈치-손목 5cm, 손목-그리퍼 끝 16cm.

1. **서보 혼을 기본(모든 관절 ±90도)으로 끼우면 테이블 위 블록에 손이 닿지 않습니다.**
   팔꿈치를 많이 접고 손목을 뒤로 젖혀야 하기 때문입니다. 추천 조립 범위:
   - 어깨 -60 ~ 120도, 팔꿈치 -15 ~ 165도, 손목 상하 -150 ~ 30도
   - (0도 = 팔을 똑바로 세운 자세, + = 앞으로 굽힘)
   - **실제 기구가 이 각도까지 접히는지 손으로 꼭 확인하세요.** 결과에 따라 `config.py`의 `limit_deg`를 고칩니다.
2. **최대 4층.** 탑은 베이스 축에서 약 24cm, 블록 트레이는 약 25cm 거리에 두어야 합니다.
   더 가까우면 손목이 로봇 바닥판에 부딪히고, 더 멀면 높이 올라가지 못합니다.
3. **블록을 놓은 뒤에는 충분히 들어 올린 다음 옆으로 이동해야** 탑이 무너지지 않습니다.
   4층은 팔이 거의 끝까지 닿는 높이라 여유가 1~2cm뿐입니다.

로봇 형상(서보 몸체 위치, 그리퍼 두께)은 사진을 보고 추정한 값이라, 실제 로봇에서 다시 확인해야 합니다.
