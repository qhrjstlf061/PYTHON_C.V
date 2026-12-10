"""웹 버전이 쓰는 설정 파일 만들기.  python web/export.py

config.py 값과 MuJoCo 모델을 웹 폴더로 내보냅니다. config.py를 고치면 다시 실행하세요.
  web/robot.xml    : 시뮬레이션과 똑같은 MuJoCo 모델 (config.py GAME 장면: hoop이면 골대, stack이면 탑 자리)
  web/config.json  : 치수, 서보, 손 조종 설정, 자동 쌓기 경로(가짜 손 시험용, 쌓기 모드에서만 씀)
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from common import config as C  # noqa: E402
from common.teleop import HOME_TARGET  # noqa: E402
from sim import auto_stack, model_builder  # noqa: E402


def main():
    game = C.GAME
    xml, close_max = model_builder.build_xml(game)
    with open(os.path.join(HERE, "robot.xml"), "w", encoding="utf-8") as f:
        f.write(xml)

    keys = ("H0 L1 L2 L3 SHOULDER_OFFSET BLOCK PAD_HEIGHT TOWER_R TRAY_R N_BLOCKS GRIP_ABOVE_CENTER "
            "MIN_GRIP_Z MAX_RADIUS US_MIN US_MAX CONTROL_HZ SHAPER_MAX_VEL_US SHAPER_MAX_ACC_US "
            "SHAPER_SNAP_US SIM_LATENCY_TICKS SIM_BACKLASH_DEG "
            "CV_U_RANGE CV_YAW_RANGE_DEG CV_V_RANGE CV_Z_RANGE CV_R_MID CV_R_GAIN CV_R_RANGE "
            "CV_CALIB_FRAMES CV_PINCH_CLOSE_M CV_PINCH_OPEN_M CV_FILTER_UV CV_FILTER_SIZE CV_RATE "
            "CV_LOST_RESET_S CV_RECALIB_LOST_S CV_GRIP_MODE CV_FIST_CLOSE CV_FIST_OPEN CV_GRIP_HOLD_S "
            "CV_GRIP_HOLD_MAX_S CV_SIZE_ANCHOR_TAU_S CV_PREDICT_S CV_PREDICT_VEL_HZ CV_PREDICT_MAX "
            "CV_PREDICT_GAP_S CV_PREDICT_AHEAD_MAX_S CV_PREDICT_MIN_SPEED CV_PREDICT_PEAK_TAU_S CV_PREDICT_DECEL_POW "
            "CV_STILL_DEADBAND_M CV_ASSIST CV_ASSIST_LOCK_M CV_ASSIST_R_M CV_ASSIST_FAST TRAY_YAWS_DEG TOWER_YAW_DEG "
            "TILT_FROM_Z TILT_DEG_PER_CM TILT_MAX_DEG CV_Z_KNEE CV_GRIP_OPEN_CONFIRM_S CV_EASE_S CV_EASE_FREE CV_SPEED "
            "GAME HOOP_R HOOP_YAW_DEG HOOP_RIM_Z HOOP_RIM_D HOOP_TUBE HOOP_BLOCK_YAWS_DEG").split()
    cfg = {k: getattr(C, k) for k in keys}
    cfg["TOWER_XY"] = list(C.TOWER_XY)
    cfg["HOOP_XY"] = list(C.HOOP_XY)
    cfg["JOINT_NAMES"] = list(C.JOINT_NAMES)
    cfg["SERVOS"] = C.SERVOS
    cfg["HOME_TARGET"] = list(HOME_TARGET)
    cfg["CLOSE_MAX"] = close_max
    cfg["BLOCK_START"] = [list(model_builder.block_start(i, game)[0]) + [model_builder.block_start(i, game)[1]]
                          for i in range(C.N_BLOCKS)]
    # 가짜 손 시험용 자동 쌓기 경로 (sim/auto_stack.py와 같은 것)
    cfg["PLANS"] = {n: [[k, list(v) if isinstance(v, tuple) else v] for k, v in auto_stack.plan(n)]
                    for n in range(1, 6)}
    with open(os.path.join(HERE, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    if game == "hoop":
        print(f"robot.xml, config.json 저장 (골대 모드: 림 중심 {C.HOOP_R * 100:.0f}cm, 방향 {C.HOOP_YAW_DEG}도, "
              f"림 높이 {C.HOOP_RIM_Z * 100:.0f}cm)")
    else:
        print(f"robot.xml, config.json 저장 (쌓기 모드: 블록 {C.N_BLOCKS}개, 탑 거리 {C.TOWER_R * 100:.0f}cm, "
              f"탑 방향 {math.degrees(math.atan2(C.TOWER_XY[1], C.TOWER_XY[0])):.0f}도)")


if __name__ == "__main__":
    main()
