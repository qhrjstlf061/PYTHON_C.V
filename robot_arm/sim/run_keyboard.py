"""1단계: 키보드로 시뮬레이션 로봇팔 조종하기.

창이 두 개 뜹니다.
  - MuJoCo 3D 화면: 로봇팔과 블록 (마우스로 시점 회전/확대)
  - 조종 패널 (OpenCV): 키 입력은 이 창을 클릭한 상태에서 하세요

[위치 모드] 그리퍼 끝(잡는 지점)을 움직이면 관절은 역기구학으로 자동 계산
  W / S : 앞 / 뒤 (x)        A / D : 왼쪽 / 오른쪽 (y)
  R / F : 위 / 아래 (z)      Space : 집기 / 놓기
  V     : 그리퍼 방향 수평 <-> 아래
[관절 모드] 관절을 하나씩 직접 돌리기 (서보 테스트용)
  1~6   : 관절 선택         W / S : + / - 2도
공통
  Tab   : 위치 모드 <-> 관절 모드      [ / ] : 이동 간격 줄이기 / 늘리기
  H     : 대기 자세          B : 블록 다시 놓기       Q / Esc : 종료

실제 로봇:  python sim/run_keyboard.py --real   (또는 --real COM5)
  MuJoCo 화면은 "로봇이 지금 하려는 자세"를 보여 줌. 관절 모드로 서보 방향 확인할 때 좋음.
  끌 때는 H로 대기 자세로 보낸 뒤 Q. 프로그램이 꺼져도 로봇은 마지막 자세 그대로 힘을 주고 있음.
macOS에서는 python 대신 mjpython으로 실행해야 합니다.
"""
import argparse
import math
import os
import sys
import time

import cv2
import mujoco
import mujoco.viewer
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import config as C  # noqa: E402
from common import kinematics as K  # noqa: E402
from common import servo_map as S  # noqa: E402
from common.teleop import Teleop  # noqa: E402
from sim.sim_arm import SimArm, DT_CTRL  # noqa: E402

STEPS = [0.002, 0.005, 0.01, 0.02]
JOINT_LABELS = ["1 base", "2 shoulder", "3 elbow", "4 wrist pitch", "5 wrist roll", "6 gripper"]


def draw_panel(state):
    img = np.full((470, 560, 3), 30, np.uint8)
    y = 28

    def line(text, color=(230, 230, 230), scale=0.55, dy=24):
        nonlocal y
        cv2.putText(img, text, (14, y), cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)
        y += dy

    mode = "JOINT" if state["joint_mode"] else "POSITION"
    line(f"MODE: {mode}   step: {state['step'] * 1000:.0f} mm", (120, 220, 255), 0.65, 30)
    st = state["tele"]
    tx, ty, tz = st["target_cm"]
    line(f"target  x {tx:6.1f}  y {ty:6.1f}  z {tz:6.1f} cm   r {math.hypot(tx, ty):5.1f}")
    line(f"gripper: {st['mode']}   grip: {'CLOSED' if st['grip'] > 0.5 else 'open'}")
    if st["ok"]:
        line("reach: OK", (120, 230, 120))
    else:
        line(f"reach: LIMIT ({st['reason']})", (80, 80, 255))
    y += 6
    for i, (lab, us) in enumerate(zip(JOINT_LABELS, state["us"])):
        if i < 5:
            ang = math.degrees(state["q"][i])
            txt = f"{lab:<14} {ang:7.1f} deg   {us:5d} us"
        else:
            txt = f"{lab:<14} {'':>7}       {us:5d} us"
        sel = state["joint_mode"] and state["sel"] == i
        line(("> " if sel else "  ") + txt, (0, 255, 255) if sel else (210, 210, 210))
    y += 6
    if state.get("rim"):
        line("STUCK UNDER THE RIM! lift at the side, then turn", (80, 80, 255), 0.6, 28)
    if state.get("robot") is not None:
        text, ok = state["robot"]
        line(f"ROBOT: {text}", (120, 230, 120) if ok else (80, 80, 255), 0.6, 34)
    else:
        name, n = state["score"]
        line(f"GOALS: {n}" if name == "HOOP" else f"TOWER: {n} layers", (255, 200, 120), 0.75, 34)
    for h in ("W/S A/D R/F move   Space grip   V gripper dir",
              "Tab joint mode   1-6 select   [ ] step",
              "H home   B reset blocks   Q quit"):
        line(h, (150, 150, 150), 0.48, 20)
    return img


def main():
    ap = argparse.ArgumentParser(description="키보드로 로봇팔 조종")
    ap.add_argument("--real", nargs="?", const="auto", default=None, metavar="PORT",
                    help="실제 로봇으로 (포트를 안 쓰면 아두이노를 자동으로 찾음, 예: --real COM5)")
    ap.add_argument("--game", choices=["hoop", "stack"], default=C.GAME,
                    help=f"hoop 골대에 넣기 / stack 탑 쌓기 (기본 {C.GAME})")
    args = ap.parse_args()
    if args.real is None:
        arm = SimArm(game=args.game)
    else:
        from sim.real_arm import RealArm
        arm = RealArm(None if args.real == "auto" else args.real, game=args.game)
    try:
        _run(arm, args.game)
    finally:
        if hasattr(arm, "close"):
            arm.close()


def _run(arm, game="stack"):
    tele = Teleop()
    arm.reset(tele.solve())
    arm.reset_blocks()

    joint_mode = False
    sel = 1
    q_manual = list(tele.q) + [0.0]
    step_i = 1

    cv2.namedWindow("control", cv2.WINDOW_AUTOSIZE)
    with mujoco.viewer.launch_passive(arm.model, arm.data) as v:
        if game == "hoop":
            v.cam.lookat[:] = (0.15, 0.0, 0.14)
            v.cam.distance, v.cam.azimuth, v.cam.elevation = 0.95, 200, -25
        else:
            v.cam.lookat[:] = (0.08, 0.0, 0.08)
            v.cam.distance, v.cam.azimuth, v.cam.elevation = 0.8, 200, -28
        next_t = time.perf_counter()
        while v.is_running():
            key = cv2.waitKey(1) & 0xFF
            if key != 255:
                k = chr(key).lower() if key < 128 else ""
                d = STEPS[step_i]
                if key in (27,) or k == "q":
                    break
                elif key == 9:                      # Tab
                    joint_mode = not joint_mode
                    if joint_mode:
                        q_manual = list(tele.q) + [0.0]
                    else:
                        (x, y, z), _ = K.fk(q_manual)
                        tele.q = q_manual[:4]
                        tele.set_target(x, y, z)
                elif k == "[":
                    step_i = max(0, step_i - 1)
                elif k == "]":
                    step_i = min(len(STEPS) - 1, step_i + 1)
                elif k == " ":
                    tele.grip = 0.0 if tele.grip > 0.5 else 1.0
                elif k == "h":
                    joint_mode = False
                    tele.home()
                elif k == "b":
                    arm.reset_blocks()
                elif joint_mode:
                    if k in "123456":
                        sel = int(k) - 1
                    elif k in ("w", "s"):
                        sgn = 1 if k == "w" else -1
                        if sel == 5:
                            tele.grip = min(1.0, max(0.0, tele.grip + sgn * 0.1))
                        else:
                            name = C.JOINT_NAMES[sel]
                            lo, hi = (math.radians(a) for a in C.SERVOS[name]["limit_deg"])
                            q_manual[sel] = min(hi, max(lo, q_manual[sel] + sgn * math.radians(2)))
                else:
                    moves = {"w": (d, 0, 0), "s": (-d, 0, 0), "a": (0, d, 0), "d": (0, -d, 0),
                             "r": (0, 0, d), "f": (0, 0, -d)}
                    if k in moves:
                        tele.move(*moves[k])
                    elif k == "v":
                        tele.toggle_phi()

            if joint_mode:
                us = S.joints_to_us(q_manual, tele.grip)
                q_show = q_manual
            else:
                us = tele.solve()
                q_show = list(tele.q) + [0.0]

            arm.send_us(us)
            arm.step()
            v.sync()

            cv2.imshow("control", draw_panel(dict(
                joint_mode=joint_mode, step=STEPS[step_i], tele=tele.status(), us=us,
                q=q_show, sel=sel, score=arm.score(), rim=arm.rim_stuck(tele.target),
                robot=arm.status() if hasattr(arm, "status") else None)))

            next_t += DT_CTRL
            sleep = next_t - time.perf_counter()
            if sleep > 0:
                time.sleep(sleep)
            else:
                next_t = time.perf_counter()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
