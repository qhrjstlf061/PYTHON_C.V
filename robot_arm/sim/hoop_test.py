"""골대 모드 시험: 골대 장면, 골 세기, 로봇팔로 실제로 넣을 수 있는지.

  1. 쌓기 / 골대 장면이 둘 다 만들어지는지
  2. 림 중심 위에서 떨어뜨린 블록 = 골 1개, 림 밖에서 떨어뜨린 블록 = 0개
  3. 로봇팔이 블록 자리에서 블록을 집어 30cm로 들고, 림 앞쪽 끝 + 5cm까지 뻗어 놓으면
     골 1개인지, 가는 길에 팔이 골대(림, 백보드, 기둥)에 안 닿는지, 림 경고가 안 뜨는지
  4. 림 바로 밑에서 위로 올리면 림에 걸리고 경고(rim_stuck)가 뜨는지

config.py의 HOOP_* 값(골대 위치, 림 높이·지름)을 고친 뒤 이 시험으로 넣을 수 있는지 확인하세요.

실행
  python sim/hoop_test.py
  python sim/hoop_test.py --show      # 3D 화면으로 보기
"""
import argparse
import math
import os
import sys
import time

import mujoco
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import config as C  # noqa: E402
from common.teleop import Teleop  # noqa: E402
from sim.sim_arm import SimArm, DT_CTRL  # noqa: E402
from sim import model_builder  # noqa: E402

SPEED = 0.2          # 목표 이동 속도 (m/s)
CARRY_Z = min(C.CV_Z_RANGE[0], max(0.30, C.HOOP_RIM_Z + 0.05))   # 골대 위로 들고 가는 높이 (손 조종 최고 높이까지)


def _hoop_geoms(arm):
    m = arm.model
    return {g for g in range(m.ngeom) if (m.geom(g).name or "").startswith(("rim", "hoop_"))}


def _set_block(arm, i, pos):
    bid = arm.block_ids[i]
    adr = arm.model.jnt_qposadr[arm.model.body_jntadr[bid]]
    arm.data.qpos[adr:adr + 3] = pos
    arm.data.qpos[adr + 3:adr + 7] = (1, 0, 0, 0)
    vadr = arm.model.jnt_dofadr[arm.model.body_jntadr[bid]]
    arm.data.qvel[vadr:vadr + 6] = 0
    mujoco.mj_forward(arm.model, arm.data)
    arm._above = [p[2] > C.HOOP_RIM_Z for p in arm.block_positions()]


def test_scenes():
    ok = True
    for game, need in (("stack", "tower_mark"), ("hoop", "rim0")):
        xml, _ = model_builder.build_xml(game)
        m = mujoco.MjModel.from_xml_string(xml)
        names = {m.geom(g).name for g in range(m.ngeom)}
        has_rim = "rim0" in names
        good = need in names and (has_rim == (game == "hoop"))
        print(f"  장면 {game}: geom {m.ngeom}개 {'OK' if good else '실패'}")
        ok &= good
    return ok


def test_drop():
    """팔은 대기 자세, 블록만 떨어뜨려 골 세기 확인."""
    hx, hy = C.HOOP_XY
    yaw = math.radians(C.HOOP_YAW_DEG)
    side = (-math.sin(yaw), math.cos(yaw))            # 골대 옆 방향 (백보드를 피함)
    out = C.HOOP_RIM_D / 2 + C.HOOP_TUBE * 2 + C.BLOCK * 0.75
    cases = (("림 중심 위", (hx, hy), 1),
             ("림 밖 (옆)", (hx + side[0] * out, hy + side[1] * out), 0))
    ok = True
    for name, (x, y), want in cases:
        tele = Teleop()
        arm = SimArm(tele.solve(), game="hoop")
        arm.reset_blocks()
        _set_block(arm, 0, (x, y, C.HOOP_RIM_Z + 0.08))
        for _ in range(int(1.5 / DT_CTRL)):
            arm.send_us(tele.solve())
            arm.step()
        good = arm.goals == want
        print(f"  {name}에서 떨어뜨림: 골 {arm.goals}개 (기대 {want}) {'OK' if good else '실패'}")
        ok &= good
    return ok


def test_arm(arm=None, viewer=None):
    """블록 자리에서 집어 골대에 넣기."""
    tele = Teleop()
    arm = arm or SimArm(tele.solve(), game="hoop")
    arm.reset(tele.solve())
    arm.reset_blocks()
    hoop = _hoop_geoms(arm)
    hits = {}
    warned = [0]

    def tick():
        arm.send_us(tele.solve())
        arm.step()
        warned[0] += arm.rim_stuck(tele.target)
        for c in arm.data.contact[:arm.data.ncon]:
            for a, b in ((c.geom1, c.geom2), (c.geom2, c.geom1)):
                if a in arm.arm_geoms and b in hoop:
                    key = (arm.model.geom(a).name or arm.model.body(arm.model.geom_bodyid[a]).name,
                           arm.model.geom(b).name)
                    hits[key] = hits.get(key, 0) + 1
        if viewer is not None:
            if not viewer.is_running():
                raise SystemExit
            viewer.sync()
            time.sleep(DT_CTRL)

    def move(x, y, z, settle=15):
        """베이스를 중심으로 호를 따라 이동."""
        sx, sy, sz = tele.target
        r0, a0 = math.hypot(sx, sy), math.atan2(sy, sx)
        r1, a1 = math.hypot(x, y), math.atan2(y, x)
        dist = math.hypot(math.hypot(r1 - r0, z - sz), max(r0, r1) * (a1 - a0))
        n = max(1, int(dist / (SPEED * DT_CTRL)))
        for k in range(1, n + 1):
            f = k / n
            r, a = r0 + (r1 - r0) * f, a0 + (a1 - a0) * f
            tele.set_target(r * math.cos(a), r * math.sin(a), sz + (z - sz) * f)
            tick()
        for _ in range(settle):
            tick()
        return tele.ok

    def wait(s):
        for _ in range(int(s / DT_CTRL)):
            tick()

    # 골대에 가장 가까운 블록 자리
    hyaw = math.radians(C.HOOP_YAW_DEG)
    i = min(range(len(C.HOOP_BLOCK_YAWS_DEG)),
            key=lambda k: abs(math.radians(C.HOOP_BLOCK_YAWS_DEG[k]) - hyaw))
    (bx, by, bz), _ = model_builder.block_start(i, "hoop")
    bz += C.GRIP_ABOVE_CENTER
    yaw_b = math.atan2(by, bx)
    r_b = math.hypot(bx, by)
    near = C.HOOP_R - C.HOOP_RIM_D / 2 - C.HOOP_TUBE * 2          # 림 앞쪽 바깥 끝
    r_drop = near + 0.05
    unreachable = []

    tele.grip = 0.0
    wait(0.2)
    for p in ((r_b, yaw_b, bz + 0.05), (r_b, yaw_b, bz)):
        if not move(p[0] * math.cos(p[1]), p[0] * math.sin(p[1]), p[2]):
            unreachable.append(p)
    tele.grip = 1.0
    wait(0.5)
    r_in = near + 0.01                                 # 림 앞쪽 끝보다 안쪽
    steps = ((r_b, yaw_b, C.HOOP_RIM_Z - 0.10),        # 블록 자리에서 림 아래 높이까지 위로
             (r_in, yaw_b, CARRY_Z),                   # 안쪽으로 당기면서 림 위 높이로
             (r_in, hyaw, CARRY_Z),                    # 골대 쪽으로 돌기
             (r_drop, hyaw, CARRY_Z))                  # 림 안쪽 위로 뻗기
    for p in steps:
        if not move(p[0] * math.cos(p[1]), p[0] * math.sin(p[1]), p[2]):
            unreachable.append(p)
    held = np.linalg.norm(arm.block_positions()[i] - arm.grip_point()) < 0.025
    wait(0.3)
    tele.grip = 0.0
    wait(1.5)
    move(r_in * math.cos(hyaw), r_in * math.sin(hyaw), CARRY_Z)      # 뒤로 빠짐
    wait(0.5)

    ok = True
    for p in unreachable:
        print(f"  ! 도달 불가: 거리 {p[0] * 100:.1f}cm, 높이 {p[2] * 100:.1f}cm")
        ok = False
    print(f"  블록 {i + 1} 들고 감: {'OK' if held else '놓침'}")
    print(f"  놓은 곳: 베이스에서 {r_drop * 100:.1f}cm (림 앞쪽 끝 {near * 100:.1f}cm + 5cm), 높이 {CARRY_Z * 100:.0f}cm")
    for (part, g), n in sorted(hits.items(), key=lambda kv: -kv[1]):
        print(f"  ! 팔이 골대에 닿음: {part} <-> {g} ({n * DT_CTRL:.2f}초)")
    print(f"  골: {arm.goals}개 (기대 1)")
    print(f"  림 경고: {'안 뜸 OK' if not warned[0] else f'{warned[0] * DT_CTRL:.1f}초 뜸 (잘못된 경고)'}")
    ok &= held and not hits and arm.goals == 1 and not warned[0]
    return ok


def test_stuck():
    """림 바로 밑에서 위로 올리면 걸리고 경고가 떠야 함. 옆에서 올리면 경고 없어야 함."""
    hyaw = math.radians(C.HOOP_YAW_DEG)
    near = C.HOOP_R - C.HOOP_RIM_D / 2
    cases = (("림 앞쪽 끝 밑", hyaw - math.radians(12), near, True),
             ("림 앞쪽 끝 밑 (정면)", hyaw, near - 0.02, True),
             ("옆 (림 없는 쪽)", hyaw + math.radians(45), near, False))
    ok = True
    for name, yaw, r, want in cases:
        tele = Teleop()
        arm = SimArm(tele.solve(), game="hoop")
        arm.reset_blocks()
        warned = 0
        for z0, z1, n in ((tele.target[2], 0.15, 100), (0.15, CARRY_Z, 150)):
            sx, sy = tele.target[0], tele.target[1]
            for k in range(1, n + 1):
                f = k / n
                tele.set_target(sx + (r * math.cos(yaw) - sx) * f, sy + (r * math.sin(yaw) - sy) * f,
                                z0 + (z1 - z0) * f)
                arm.send_us(tele.solve())
                arm.step()
                warned += arm.rim_stuck(tele.target)
        for _ in range(50):
            arm.send_us(tele.solve())
            arm.step()
            warned += arm.rim_stuck(tele.target)
        gz = arm.grip_point()[2]
        good = bool(warned) == want
        print(f"  {name}에서 {CARRY_Z * 100:.0f}cm로 올림: 실제 높이 {gz * 100:.1f}cm, 경고 "
              f"{'뜸' if warned else '안 뜸'} (기대 {'뜸' if want else '안 뜸'}) {'OK' if good else '실패'}")
        ok &= good
    return ok


def main():
    ap = argparse.ArgumentParser(description="골대 모드 시험")
    ap.add_argument("--show", action="store_true", help="팔로 넣는 시험을 3D 화면으로 보기")
    args = ap.parse_args()
    print(f"골대: 림 중심 {C.HOOP_R * 100:.0f}cm, 방향 {C.HOOP_YAW_DEG}도, "
          f"림 높이 {C.HOOP_RIM_Z * 100:.0f}cm, 림 지름 {C.HOOP_RIM_D * 100:.0f}cm")
    results = []
    print("[1] 장면")
    results.append(test_scenes())
    print("[2] 블록 떨어뜨리기")
    results.append(test_drop())
    print("[3] 로봇팔로 넣기")
    if args.show:
        import mujoco.viewer
        tele = Teleop()
        arm = SimArm(tele.solve(), game="hoop")
        with mujoco.viewer.launch_passive(arm.model, arm.data) as v:
            v.cam.lookat[:] = (0.2, 0.0, 0.15)
            v.cam.distance, v.cam.azimuth, v.cam.elevation = 0.95, 150, -20
            results.append(test_arm(arm, v))
    else:
        results.append(test_arm())
    print("[4] 림 밑에서 걸림 경고")
    results.append(test_stuck())
    print("통과" if all(results) else "실패한 항목이 있음")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
