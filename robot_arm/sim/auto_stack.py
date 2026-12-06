"""자동 쌓기 테스트: 정해진 경로로 블록을 집어 탑을 쌓아 봅니다.

목적
  - 이 로봇팔 치수로 실제로 몇 층까지 쌓을 수 있는지 확인
  - 그리퍼가 블록을 놓치지 않는지, 팔이 테이블/탑에 부딪히지 않는지 확인
사람 조종 없이 Teleop(조종기)에 목표 위치만 넣기 때문에, 사람이 손으로
조종할 때와 똑같은 경로(IK -> 펄스 -> 펌웨어 -> 서보)를 거칩니다.

실행
  python auto_stack.py            # 3D 화면으로 보기
  python auto_stack.py --headless # 화면 없이 결과만 출력
  python auto_stack.py --layers 6
  python auto_stack.py --wrist original           # 손목을 지금 조립 그대로 둔 경우
  python auto_stack.py --wrist flipped --gripper down   # 손목만 뒤집고 그리퍼는 그대로 둔 경우
"""
import argparse
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import config as C  # noqa: E402
from common import kinematics as K  # noqa: E402
from common.teleop import Teleop, HOME_TARGET  # noqa: E402
from sim.sim_arm import SimArm, DT_CTRL  # noqa: E402
from sim import model_builder  # noqa: E402

APPROACH = 0.05     # 블록 위에서 접근하는 높이
SPEED = 0.25        # 목표 이동 속도 (m/s)


def max_z(x, y):
    """(x, y) 위치에서 그리퍼를 수평으로 유지하며 올라갈 수 있는 최대 높이."""
    z = 0.25
    while z > 0 and not K.ik(x, y, z).ok:
        z -= 0.002
    return z


def plan(layers):
    """(종류, 값) 동작 목록."""
    tx, ty = C.TOWER_XY
    acts = []
    for i in range(layers):
        (bx, by, bz), _ = model_builder.block_start(i)
        bz += C.GRIP_ABOVE_CENTER                    # 블록 중심보다 조금 위를 잡음
        place_z = C.PAD_HEIGHT + C.BLOCK / 2 + i * C.BLOCK + 0.002 + C.GRIP_ABOVE_CENTER
        # 손가락(위아래 1.2cm)이 블록 윗면을 완전히 벗어나는 높이
        top = min(max(bz + APPROACH, place_z + C.BLOCK / 2 + 0.03),
                  max_z(bx, by), max_z(tx, ty))
        # 직전 위치의 높이와 거리를 유지한 채 먼저 다음 블록 방향으로 회전
        # (탑 근처에서 바로 내려가면 탑을 칠 수 있음)
        lastmove = [a for a in acts if a[0] == "move"]
        if lastmove:
            lx, ly, lz = lastmove[-1][1]
            lr, byaw = math.hypot(lx, ly), math.atan2(by, bx)
            acts.append(("move", (lr * math.cos(byaw), lr * math.sin(byaw), lz)))
        acts += [
            ("grip", 0.0),
            ("move", (bx, by, bz + APPROACH)),
            ("move", (bx, by, bz)),
            ("grip", 1.0), ("wait", 0.4),
            ("move", (bx, by, top)),
            ("check", i),
            ("move", (tx, ty, top)),
            ("move", (tx, ty, place_z)),
            ("wait", 0.4),
            ("grip", 0.0), ("wait", 0.4),
        ]
        clear = C.BLOCK / 2 + 0.012 + 0.01   # 블록 윗면 + 손가락 반높이 + 여유
        if top - place_z < clear:
            # 위로 충분히 못 빠지는 높은 층: 손가락이 블록 옆에 있으므로
            # 베이스 쪽(안쪽) 위로 비스듬히 빠짐 (이 높이에서는 안쪽일수록 더 높이 올라갈 수 있음)
            yaw = math.atan2(ty, tx)
            r0 = math.hypot(tx, ty)
            acts.append(("move", ((r0 - 0.02) * math.cos(yaw), (r0 - 0.02) * math.sin(yaw), place_z + 0.01)))
            for dr in (0.04, 0.05, 0.06, 0.03, 0.07, 0.08):   # 손가락이 블록 위로 벗어나는 높이까지 닿는 지점
                px, py = (r0 - dr) * math.cos(yaw), (r0 - dr) * math.sin(yaw)
                if max_z(px, py) >= place_z + clear:
                    acts.append(("move", (px, py, min(max_z(px, py), place_z + 0.05))))
                    break
            else:
                # 위로 빠질 수 없는 맨 꼭대기 층: 같은 높이에서 안쪽으로 수평으로 충분히 빠짐
                # (손가락 끝이 블록 안쪽 면보다 안으로 들어오면 돌아도 블록에 닿지 않음)
                for dr in (0.06, 0.07, 0.08, 0.05):
                    px, py = (r0 - dr) * math.cos(yaw), (r0 - dr) * math.sin(yaw)
                    if K.ik(px, py, place_z + 0.01).ok:
                        acts.append(("move", (px, py, place_z + 0.01)))
                        break
        else:
            acts.append(("move", (tx, ty, top)))
    # 마지막: 탑에서 위로 빠진 뒤 호를 따라 대기 자세로 (바로 이동하면 탑을 칠 수 있음)
    # 높이를 유지한 채 먼저 정면으로 돈 다음 대기 자세로 (탑 옆을 스치지 않게)
    _, last = acts[-1] if acts[-1][0] == "move" else ("move", (tx, ty, top))
    r_last = math.hypot(last[0], last[1])
    acts.append(("move", (r_last, 0.0, last[2])))
    acts.append(("move", HOME_TARGET))
    acts.append(("wait", 1.5))
    return acts


PART_NAMES = {"grip_servo": "그리퍼 서보", "palm": "그리퍼 몸체", "finger_l": "왼쪽 손가락",
              "finger_r": "오른쪽 손가락", "roll_servo": "손목 회전 서보", "wrist_servo": "손목 서보"}


def run(layers, arm=None, viewer=None, realtime=True, log=print):
    arm = arm or SimArm()
    tele = Teleop()
    arm.reset(tele.solve())
    arm.reset_blocks()
    hits = {}          # 테이블/바닥판에 닿은 부품 -> 닿아 있던 시간(틱)

    def tick():
        arm.send_us(tele.solve())
        arm.step()
        for part in arm.floor_hits():
            hits[part] = hits.get(part, 0) + 1
        if viewer is not None:
            if not viewer.is_running():
                raise SystemExit
            viewer.sync()
            if realtime:
                time.sleep(DT_CTRL)

    for kind, val in plan(layers):
        if kind == "move":
            # 베이스를 중심으로 호를 따라 이동 (직선으로 가면 베이스 근처의
            # 손이 닿지 않는 영역을 지나가기 때문)
            start = list(tele.target)
            r0, a0 = math.hypot(start[0], start[1]), math.atan2(start[1], start[0])
            r1, a1 = math.hypot(val[0], val[1]), math.atan2(val[1], val[0])
            dist = math.hypot(math.hypot(r1 - r0, val[2] - start[2]), max(r0, r1) * (a1 - a0))
            n = max(1, int(dist / (SPEED * DT_CTRL)))
            for k in range(1, n + 1):
                f = k / n
                r, a = r0 + (r1 - r0) * f, a0 + (a1 - a0) * f
                tele.set_target(r * math.cos(a), r * math.sin(a), start[2] + (val[2] - start[2]) * f)
                tick()
            if not tele.ok:
                log(f"  ! 도달 불가 {tuple(round(v * 100, 1) for v in val)}cm: {tele.reason}")
            for _ in range(15):     # 서보가 따라올 시간
                tick()
        elif kind == "grip":
            tele.grip = val
            for _ in range(10):
                tick()
        elif kind == "wait":
            for _ in range(int(val / DT_CTRL)):
                tick()
        elif kind == "home":
            tele.home()
            for _ in range(40):
                tick()
        elif kind == "check":
            # 들어 올린 뒤 블록이 그리퍼에 잡혀 있는지
            d = np.linalg.norm(arm.block_positions()[val] - arm.grip_point())
            if d > 0.025:
                log(f"  ! 블록 {val + 1}: 집지 못함 (그리퍼와 {d * 100:.0f}cm 떨어져 있음)")

    for part, n in sorted(hits.items(), key=lambda kv: -kv[1]):
        log(f"  ! 테이블/바닥판에 닿음: {PART_NAMES.get(part, part)} ({n * DT_CTRL:.1f}초 동안)")
    h = arm.tower_height()
    log(f"목표 {layers}층 -> 결과 {h}층")
    return h


def apply_assembly(wrist=None, gripper=None):
    """--wrist / --gripper 옵션을 config에 반영 (SimArm을 만들기 전에 호출)."""
    flipped = C.WRIST_FLIPPED if wrist is None else wrist == "flipped"
    up = C.GRIPPER_SERVO_UP if gripper is None else gripper == "up"
    C.set_wrist(flipped, up)
    back, fwd = -C.WRIST_RANGE[flipped][0], C.WRIST_RANGE[flipped][1]
    return (f"손목 {'뒤집어 단 뒤' if flipped else '지금 조립 그대로'} (뒤로 {back}도 / 앞으로 {fwd}도), "
            f"그리퍼 서보 {'위' if up else '아래'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--layers", type=int, default=5)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--wrist", choices=["flipped", "original"],
                    help="손목 조립: flipped = 뒤집어 단 뒤, original = 지금 그대로 (기본: config.py)")
    ap.add_argument("--gripper", choices=["up", "down"],
                    help="그리퍼 서보 몸통 위치: up = 위, down = 아래 (기본: config.py)")
    args = ap.parse_args()
    print(apply_assembly(args.wrist, args.gripper))
    if args.headless:
        run(args.layers)
        return
    import mujoco.viewer
    arm = SimArm()
    with mujoco.viewer.launch_passive(arm.model, arm.data) as v:
        v.cam.lookat[:] = (0.05, 0.0, 0.08)
        v.cam.distance, v.cam.azimuth, v.cam.elevation = 0.75, 200, -25
        try:
            run(args.layers, arm=arm, viewer=v)
        except SystemExit:
            return
        while v.is_running():
            time.sleep(0.05)


if __name__ == "__main__":
    main()
