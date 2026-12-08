"""로봇팔 치수, 서보, 게임판 배치 설정.

실제 로봇을 다시 재거나 부품을 바꾸면 이 파일만 고치면 됩니다.
단위: 길이 m, 각도 rad (주석의 deg 표기는 이해를 돕기 위한 값)

좌표계 (시뮬레이션과 실제 로봇 공통)
  - 원점: 베이스 회전축이 테이블과 만나는 점
  - +x: 로봇 정면 (바닥판의 짧은 쪽, 축에서 9cm 쪽)
  - +y: 로봇 기준 왼쪽
  - +z: 위
관절 0도 기준: 팔을 똑바로 위로 세운 자세 (서보 중앙 1500us)
"""
import math

# ---------------------------------------------------------------------------
# 링크 길이 (직접 측정값)
# ---------------------------------------------------------------------------
H0 = 0.075            # 테이블 면 -> 어깨 축 높이
L1 = 0.105            # 어깨 축 -> 팔꿈치 축
L2 = 0.100            # 팔꿈치 축 -> 손목 상하 축 (서보 혼 중심끼리, 재측정값)
WRIST_TO_TIP = 0.160  # 손목 상하 축 -> 그리퍼 끝
GRIP_FROM_TIP = 0.020 # 그리퍼 끝에서 블록 중심을 잡는 지점까지
L3 = WRIST_TO_TIP - GRIP_FROM_TIP   # 손목 상하 축 -> 잡는 지점 (= 0.14)
WRIST_TO_ROLL = 0.040 # 손목 상하 축 -> 손목 회전 서보 (모델 형상용 추정값)
SHOULDER_OFFSET = 0.0 # 베이스 회전축 -> 어깨 축 수평 거리 (거의 0으로 가정)

# ---------------------------------------------------------------------------
# 바닥판 (27.5 x 15.5cm, 베이스 축이 뒤쪽 끝에서 18.5cm)
# ---------------------------------------------------------------------------
PLATE_LEN = 0.275
PLATE_WIDTH = 0.155
PLATE_BACK = 0.185      # 베이스 축 -> 바닥판 뒤쪽 끝
PLATE_THICK = 0.006

# ---------------------------------------------------------------------------
# 블록과 게임판
# ---------------------------------------------------------------------------
BLOCK = 0.040           # 블록 한 변
BLOCK_MASS = 0.040      # 블록 무게 (가정값 40g)
PAD_HEIGHT = 0.0        # 트레이와 탑 자리 받침대 높이 (0이면 테이블 위)

# 탑 자리와 블록 트레이 (작업 범위 분석 결과: sim/workspace_check.py)
#   그리퍼를 수평으로 유지하고, 팔이 바닥판에 부딪히지 않는 조건으로 계산하면
#   탑은 베이스 축에서 약 24~28cm, 트레이는 약 24~32cm 안에 두면 5층까지 쌓을 수 있습니다.
#   트레이도 같은 거리에 호 모양으로 한 줄 배치 (블록 사이 간격 약 7cm, 손가락이 들어갈 자리)
TOWER_R = 0.26
TOWER_YAW_DEG = -60          # 오른쪽 앞
TRAY_R = 0.28
TRAY_YAWS_DEG = (90, 74, 58, 42, 26, 10, -6)
N_BLOCKS = len(TRAY_YAWS_DEG)
TOWER_XY = (TOWER_R * math.cos(math.radians(TOWER_YAW_DEG)),
            TOWER_R * math.sin(math.radians(TOWER_YAW_DEG)))

# ---------------------------------------------------------------------------
# 서보 설정
#   speed      : 무부하 속도 (rad/s), 5V 기준 대략값
#                (MG996R 0.19s/60도 = 5.5, DS3225 0.15s/60도 = 7.0)
#   torque     : 최대 토크 (N*m), 5V 기준 대략값 (kg*cm x 0.098)
#   travel_deg : 500~2500us 동안 회전하는 각도 (180도 버전)
#                DS3225: 실제 확인 결과 180도 버전 (500 -> 2500us 반 바퀴)
#   direction  : 펄스가 커질 때 관절 각도가 +이면 1, 반대면 -1
#   center_us  : 관절 0도일 때 펄스 (캘리브레이션으로 서보마다 조정)
#   limit_deg  : 소프트웨어 각도 제한 (기구에 부딪히지 않는 범위)
# ---------------------------------------------------------------------------
JOINT_NAMES = ("base_yaw", "shoulder", "elbow", "wrist_pitch", "wrist_roll", "gripper")

# 손목 조립 방향 (시뮬레이션에서는 auto_stack.py --wrist / --gripper 로 바꿔 볼 수 있음)
#   WRIST_FLIPPED    : 손목을 아래팔 축 기준으로 180도 뒤집어 달았는지
#                      False = 지금 조립 그대로: 뒤로 25도 / 앞으로 90도 (그리퍼를 수평으로 못 낮춤)
#                      True  = 뒤집어 단 뒤    : 뒤로 90도 / 앞으로 25도
#   GRIPPER_SERVO_UP : 그리퍼를 수평으로 했을 때 그리퍼 서보 몸통이 손가락 판 위쪽에 있는지
#                      지금 조립은 위쪽(True). 손목만 뒤집으면 그리퍼도 같이 뒤집혀 아래쪽(False)이 됨
#                      -> 그리퍼를 손목 회전 서보의 혼 판에서 180도 돌려 다시 달면 다시 위쪽(True)
WRIST_FLIPPED = True
GRIPPER_SERVO_UP = True
WRIST_RANGE = {False: (-25, 90), True: (-90, 25)}

# 서보 혼 조립 규칙 (firmware/servo_center 로 모든 서보를 1500us에 맞춘 뒤 혼을 끼움)
#   1500us(서보 가운데)일 때 관절이 "가동 범위의 가운데" 자세가 되도록 혼을 끼웁니다.
#   이렇게 하면 서보가 어느 방향으로 돌든 양쪽으로 90도씩 쓸 수 있어서,
#   조립할 때 서보 회전 방향을 몰라도 됩니다. 방향은 조립 후 direction 으로 맞춥니다.
#     베이스   : 팔이 정면(+x)을 봄
#     어깨     : 위팔이 수직
#     팔꿈치   : 아래팔이 위팔 연장선에서 앞으로 30도 굽음        (범위 -60 ~ 120도의 가운데)
#     손목 상하: 그리퍼가 아래팔 연장선에서 뒤(바깥)로 30도 젖혀짐 (범위 -90 ~ 25도의 가운데)
#     손목 회전: 손가락이 좌우로 벌어짐 (그리퍼를 수평으로 했을 때 블록 옆면을 잡는 방향)
#     그리퍼   : 반쯤 벌어짐
#   180도 서보는 500~2500us 동안 180도 (1us = 0.09deg).
#   center_us = 관절 0도(팔을 똑바로 세운 자세)일 때의 펄스 = 1500 - direction * (범위 가운데) / 0.09 + trim_us
#   trim_us  : 혼 톱니 한 칸(약 14도) 때문에 생기는 어긋남을 캘리브레이션으로 보정하는 값
#
# 실제 측정 (전원 끄고 손으로 접어 본 값):
#   어깨 180도, 팔꿈치 180도, 손목은 뒤로 10~30도 / 앞으로 90도 (서보 몸체가 브라켓에 걸림)
# 손목 부분을 아래팔 축 기준으로 180도 뒤집어 달면 뒤로 90도 / 앞으로 20~30도가 되어 5층 가능:
#   어깨   -90 ~ 90도   (실제 사용 약 10~80도)
#   팔꿈치 -60 ~ 120도  (앞으로 110도까지 필요)
#   손목   -90 ~ 25도   (뒤집어 단 뒤, 실제 사용 약 -80 ~ 15도)
# 실제 로봇 캘리브레이션 (firmware/servo_center 로 잰 값)
#   zero_us : 관절 0도일 때 펄스. 있으면 위의 조립 규칙 대신 이 값을 씀
#             팔꿈치: 아래팔이 위팔과 일직선 / 손목 상하: 그리퍼가 아래팔과 일직선
#   팔꿈치는 펄스가 커지면 뒤로 젖혀짐 (direction -1). 일직선 1900, 앞으로 120도까지 굽힘
#   그리퍼: 500 가장 벌어짐, 1250 다 닫힘. 블록은 950에서 잡힘 -> 열림 700, 잡기 1000
SERVOS = {
    "base_yaw":    dict(model="MG996R", speed=5.5, torque=0.92, deadband_us=5,
                        travel_deg=180, direction=1, trim_us=0, limit_deg=(-90, 90)),
    "shoulder":    dict(model="DS3225", speed=7.0, torque=2.10, deadband_us=3,
                        travel_deg=180, direction=1, trim_us=0, limit_deg=(-90, 90)),
    "elbow":       dict(model="DS3225", speed=7.0, torque=2.10, deadband_us=3,
                        travel_deg=180, direction=-1, trim_us=0, limit_deg=(-60, 120),
                        zero_us=1900),   # 혼을 앞으로 3칸 옮긴 뒤 잰 값
    "wrist_pitch": dict(model="MG996R", speed=5.5, torque=0.92, deadband_us=5,
                        travel_deg=180, direction=1, trim_us=0, limit_deg=WRIST_RANGE[WRIST_FLIPPED],
                        zero_us=1460),
    "wrist_roll":  dict(model="MG996R", speed=5.5, torque=0.92, deadband_us=5,
                        travel_deg=180, direction=1, trim_us=0, limit_deg=(-90, 90)),
    # 그리퍼는 각도 대신 "열림(open_us) ~ 닫힘(close_us)" 두 값으로 다룸
    "gripper":     dict(model="MG996R", speed=6.2, torque=0.92, deadband_us=5,
                        travel_deg=180, direction=1, center_us=1500,
                        open_us=700, close_us=1000),
}


def _update_centers():
    for s in SERVOS.values():
        if "limit_deg" not in s:
            continue
        us_per_deg = 2000 / s["travel_deg"]
        if "zero_us" in s:
            # 실제 로봇에서 잰 값: 관절 0도일 때 펄스를 그대로 씀
            s["center_us"] = s["zero_us"]
            # 서보가 실제로 갈 수 있는 펄스(US_MIN ~ US_MAX) 안으로 각도 제한을 줄임
            # (안 줄이면 역기구학은 갈 수 있다고 계산하는데 펄스가 잘려서 자세가 어긋남)
            a = s["direction"] * (US_MIN - s["zero_us"]) / us_per_deg
            b = s["direction"] * (US_MAX - s["zero_us"]) / us_per_deg
            lo, hi = s.get("limit_deg_design", s["limit_deg"])
            s["limit_deg_design"] = (lo, hi)
            s["limit_deg"] = (max(lo, min(a, b)), min(hi, max(a, b)))
        else:
            mid = sum(s["limit_deg"]) / 2
            s["center_us"] = round(1500 - s["direction"] * mid * us_per_deg + s["trim_us"])


def set_wrist(flipped, gripper_servo_up):
    """손목 조립 방향을 바꿈 (시뮬레이션 비교용). SimArm을 만들기 전에 호출해야 함."""
    global WRIST_FLIPPED, GRIPPER_SERVO_UP
    WRIST_FLIPPED, GRIPPER_SERVO_UP = flipped, gripper_servo_up
    SERVOS["wrist_pitch"]["limit_deg"] = WRIST_RANGE[flipped]
    SERVOS["wrist_pitch"].pop("limit_deg_design", None)
    _update_centers()


US_MIN, US_MAX = 500, 2500

_update_centers()

# ---------------------------------------------------------------------------
# 제어 주기와 동작 다듬기 (아두이노 펌웨어에도 같은 값을 사용)
# ---------------------------------------------------------------------------
CONTROL_HZ = 50                 # PC -> 아두이노 전송 주기, 서보 갱신 주기
SHAPER_MAX_VEL_US = 2200.0      # 최대 속도 (us/s)  약 200deg/s
SHAPER_MAX_ACC_US = 16000.0     # 최대 가속도 (us/s^2)
SHAPER_SNAP_US = 1.0            # 목표와 이만큼 가까우면 바로 맞춤

# ---------------------------------------------------------------------------
# 실제 로봇 (아두이노 펌웨어 firmware/robot_arm). 여기를 고치면
#   python firmware/export_config.py
# 를 실행해서 config.h를 다시 만들고 아두이노에 다시 업로드해야 함
# ---------------------------------------------------------------------------
SERVO_PINS = (3, 5, 6, 9, 10, 11)  # 센서 쉴드 칸 번호 (JOINT_NAMES 순서)
SERIAL_BAUD = 115200
LINK_TIMEOUT_S = 0.5            # 이 시간 동안 PC 신호가 없으면 그 자세 그대로 멈춤 (힘은 안 뺌)
ATTACH_GAP_S = 0.3              # 처음 켤 때 서보를 하나씩 이 간격으로 켬 (전류가 한꺼번에 몰리지 않게)

# 시뮬레이션에서 흉내 내는 현실 특성
SIM_LATENCY_TICKS = 1           # 통신/처리 지연 (1틱 = 20ms)
SIM_BACKLASH_DEG = 0.5          # 기어 유격

# ---------------------------------------------------------------------------
# 조종 안전 제한
# ---------------------------------------------------------------------------
# 블록을 중심보다 조금 위에서 잡음: 바닥에 놓인 블록을 집을 때 손목 서보가 테이블에 닿지 않게
# (그리퍼가 수평이면 손목 서보가 잡는 지점과 같은 높이에 있고, 위아래로 약 2cm 두께라서)
GRIP_ABOVE_CENTER = 0.004
# 잡는 지점이 이보다 아래로 못 내려감 (바닥 보호). 바닥 블록을 집을 때는 끝까지 내리면 알맞은 높이가 됨
MIN_GRIP_Z = PAD_HEIGHT + BLOCK / 2 + GRIP_ABOVE_CENTER
MAX_RADIUS = L1 + L2 + L3        # 이론상 최대 거리

# ---------------------------------------------------------------------------
# 웹캠 손 추적 -> 로봇 목표 (cv/hand_mapping.py)
#   이 로봇은 베이스가 돌고, 팔을 뻗고, 올리는 구조라서 원통 좌표로 바꿉니다.
#     손 좌우 (화면 가로 u)   -> 베이스 회전 각도
#     손 위아래 (화면 세로 v) -> 잡는 지점 높이
#     손 앞뒤 (손바닥 크기)   -> 베이스 축에서 잡는 지점까지 거리
#     엄지 끝-검지 끝 거리   -> 그리퍼 (가까우면 닫기)
# ---------------------------------------------------------------------------
CV_CAMERA_INDEX = 0
CV_FRAME_SIZE = (640, 480)
CV_MIRROR = True                      # 거울처럼 보이게 (내 오른쪽 = 화면 오른쪽)
CV_U_RANGE = (0.15, 0.85)             # 화면 가로 이 범위를
CV_YAW_RANGE_DEG = (90.0, -90.0)      #   베이스 회전 +90(왼쪽) ~ -90도(오른쪽)로
CV_V_RANGE = (0.10, 0.75)             # 화면 세로 이 범위를 (블록을 잡는 낮은 높이에서도 손이 화면 아래로 잘리지 않게 위쪽으로)
CV_Z_RANGE = (0.22, MIN_GRIP_Z)       #   높이 22cm(수평 그리퍼로 닿는 최고 높이) ~ 바닥으로
CV_R_MID = TOWER_R                    # 기준 손 크기일 때 거리 (탑 거리)
CV_R_GAIN = 0.25                      # 손이 10% 크게 보이면 2.5cm 더 뻗음
CV_R_RANGE = (0.16, 0.34)
CV_CALIB_FRAMES = 15                  # 처음 손이 보이면 이만큼의 프레임으로 기준 손 크기를 정함
CV_PINCH_CLOSE_M = 0.030              # 엄지-검지 끝이 3cm보다 가까우면 닫기
CV_PINCH_OPEN_M = 0.050               # 5cm보다 멀어지면 열기 (사이 값은 이전 상태 유지)
CV_GRIP_MODE = "fist"                 # 그리퍼 조종: "fist" 주먹 쥐면 닫기 / "pinch" 엄지-검지 붙이면 닫기 (G 키로 바꿈)
CV_FIST_CLOSE = 1.10                  # 손 펴짐(손가락 끝~손목 거리 / 손바닥 길이)이 이보다 작으면 닫기 (주먹 약 0.8)
CV_FIST_OPEN = 1.40                   # 이보다 크면 열기 (편 손 약 1.75, 사이 값은 이전 상태 유지)
CV_GRIP_HOLD_S = 0.15                 # 잡기/놓기가 바뀐 뒤 이만큼 목표를 멈춰 둠 (손 모양이 바뀌는 동안 로봇이 움찔하지 않게)
CV_GRIP_HOLD_MAX_S = 0.6              # 손을 반쯤 쥔 채로 있어도 이보다 오래 멈추지는 않음
CV_SIZE_ANCHOR_TAU_S = 20.0           # 손 모양이 바뀔 때 맞춘 손 크기 보정이 서서히 사라지는 시간
# 떨림 필터 (One Euro). beta가 클수록 움직일 때 덜 늦음 (sim 조작감 측정으로 맞춤: 가만히 있을 때 떨림은 그대로, 지연 약 30ms 줄임)
CV_FILTER_UV = dict(min_cutoff=1.0, beta=15.0)
CV_FILTER_SIZE = dict(min_cutoff=0.6, beta=4.0)
CV_RATE = dict(yaw=math.radians(240), r=0.40, z=0.50)   # 목표가 움직이는 최대 속도 (/s)
# 로봇이 손을 따라가는 속도 배율 (1.0 = 위 CV_RATE 그대로, 가장 빠름). 실행 중 [ / ] 키로 바꿈
#   실제 로봇이 너무 빨라서 0.35로 낮춤 (회전 84도/s, 뻗기 14cm/s, 높이 17.5cm/s)
CV_SPEED = 0.35
CV_SPEED_STEPS = (0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.7, 1.0)
CV_WINDOW_SCALE = 1.5                 # 카메라 창 크기 (1.0 = 640x480). F 키로 전체 화면
# 늦음 보정 (예측): 카메라, 손 인식, 떨림 필터, 통신, 서보가 합쳐서 0.2~0.3초 늦게 따라오므로
#   손이 움직이는 속도를 보고 그만큼 앞을 목표로 줌. 손 인식 프레임 사이에도 계속 움직여서 서보가 덜 끊김
#   많이 내다볼수록 덜 늦지만, 손을 멈출 때 로봇이 목표를 지나쳤다 돌아옴 (0.03초: 지나침 평균 2mm 정도)
CV_PREDICT_S = 0.03                   # 이만큼 더 앞을 내다봄 (0이면 끔. 프레임 사이에 이어 가는 것은 따로)
CV_PREDICT_VEL_HZ = 5.0               # 손 속도를 다듬는 정도 (낮을수록 부드럽지만 멈출 때 지나침)
CV_PREDICT_MAX = dict(yaw=math.radians(15), r=0.03, z=0.03)   # 앞을 보는 거리의 최대값
CV_PREDICT_GAP_S = 0.15               # 손 인식 결과가 이보다 오래 안 오면 앞을 보는 것을 줄임
CV_PREDICT_AHEAD_MAX_S = 0.06         # 프레임 사이에 이어 가는 것까지 합쳐 이보다 더 앞은 안 봄 (손 인식이 느릴 때 지나치지 않게)
CV_PREDICT_MIN_SPEED = 0.10           # 손 목표가 이보다 느리면 (m/s) 앞을 보지 않음 (가만히 있을 때 떨림이 커지지 않게), 2배에서 다 봄
CV_PREDICT_PEAK_TAU_S = 0.4           # 손이 멈추는 중인지 알려고 최근 최고 속도를 기억하는 시간
CV_PREDICT_DECEL_POW = 4              # 멈추는 중(최고 속도보다 느려짐)이면 (지금/최고)^이 값 만큼만 앞을 봄
# 멈춤 구간: 목표가 이보다 조금 움직이는 것은 무시 (손을 멈췄을 때 로봇이 미세하게 떨지 않고, 서보가 웅웅거리지 않게)
CV_STILL_DEADBAND_M = 0.002
# 맞추기 보조 (게임의 조준 보조처럼): 블록 자리와 탑 자리는 판 위에 고정이라 로봇도 알고 있음.
#   손이 가리키는 곳이 자리에서 CV_ASSIST_LOCK_M 안이면 그리퍼를 자리 한가운데에 딱 맞춤 (손이 조금 흔들려도 그대로),
#   CV_ASSIST_R_M까지는 점점 손이 가리키는 곳으로 돌아감. 가로(회전, 거리)만, 높이는 손 그대로.
#   손을 옆으로 빨리 움직이면(CV_ASSIST_FAST 사이에서 점점) 보조를 끔: 지나가는 길에 걸리지 않게 (위아래 속도는 안 봄)
CV_ASSIST = True
CV_ASSIST_LOCK_M = 0.015
CV_ASSIST_R_M = 0.035
CV_ASSIST_FAST = (0.08, 0.20)        # m/s
CV_LOST_RESET_S = 0.5                 # 손이 이만큼 안 보였다가 다시 보이면 필터를 새로 시작
CV_RECALIB_LOST_S = 3.0               # 손이 이만큼 안 보였다가 나타나면 (다음 사람) 기준 손 크기를 다시 잼


def deg(x):
    return math.radians(x)
