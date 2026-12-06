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
"""
import argparse
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import config as C  # noqa: E402
from common.teleop import Teleop, HOME_TARGET  # noqa: E402
from sim.sim_arm import SimArm, DT_CTRL  # noqa: E402
from sim import model_builder  # noqa: E402

APPROACH = 0.05     # 블록 위에서 접근하는 높이
SPEED = 0.25        # 목표 이동 속도 (m/s)


def plan(layers):
    """(종류, 값) 동작 목록."""
    tx, ty = C.TOWER_XY
    acts = []
    for i in range(layers):
        (bx, by, bz), _ = model_builder.block_start(i)
        place_z = C.PAD_HEIGHT + C.BLOCK / 2 + i * C.BLOCK + 0.002
        # 손가락(위아래 1.2cm)이 블록 윗면을 완전히 벗어나는 높이
        top = min(max(bz + APPROACH, place_z + C.BLOCK / 2 + 0.03), 0.18)
        acts += [
            ("grip", 0.0),
            ("move", (bx, by, bz + APPROACH)),
            ("move", (bx, by, bz)),
            ("grip", 1.0), ("wait", 0.4),
            ("move", (bx, by, top)),
            ("move", (tx, ty, top)),
            ("move", (tx, ty, place_z)),
            ("wait", 0.4),
            ("grip", 0.0), ("wait", 0.4),
            ("move", (tx, ty, top)),
        ]
    # 마지막: 탑에서 위로 빠진 뒤 호를 따라 대기 자세로 (바로 이동하면 탑을 칠 수 있음)
    #   안쪽(베이스 쪽)으로 오면 더 높이 올라갈 수 있으므로 안쪽 위로 먼저 빠짐
    yaw = math.atan2(ty, tx)
    acts.append(("move", (0.20 * math.cos(yaw), 0.20 * math.sin(yaw), top + 0.01)))
    acts.append(("move", HOME_TARGET))
    acts.append(("wait", 1.5))
    return acts


def run(layers, arm=None, viewer=None, realtime=True, log=print):
    arm = arm or SimArm()
    tele = Teleop()
    arm.reset(tele.solve())
    arm.reset_blocks()

    def tick():
        arm.send_us(tele.solve())
        arm.step()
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

    h = arm.tower_height()
    log(f"목표 {layers}층 -> 결과 {h}층")
    return h


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--layers", type=int, default=5)
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()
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
