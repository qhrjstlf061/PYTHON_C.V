"""위 카메라 블록 찾기 시험 (화면 없이): python sim/top_test.py  [--save-calib 파일]

시뮬레이션에 비스듬한 가상 위 카메라를 달고 (교탁 위 태블릿처럼), 바닥은 흰 종이, 블록은 나무색으로 바꿔서
  1. 맞추기: 로봇이 5곳을 가리킴 -> 블록을 놓음 -> 로봇이 비킴 -> 블록 윗면 가운데를 '클릭' (실제 위치 + 손 떨림 1.5px)
  2. 블록 찾기 정확도: 블록을 아무 데나 여러 번 놓고 찾은 위치와 실제 위치 차이
  3. 기억: 팔이 블록 위를 가려도 기억하는지, 블록을 집어 옮기면 원래 자리는 지우고 새 자리를 찾는지,
     들고 다니는 블록을 블록으로 잘못 보지 않는지
카메라 위치를 몇 가지로 바꿔 가며 해 봄.
"""
import argparse
import math
import os
import sys

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
    os.environ.setdefault("MUJOCO_GL", "egl")

import mujoco  # noqa: E402
import numpy as np  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common import config as C  # noqa: E402
from common.teleop import Teleop  # noqa: E402
from cv import top_view as T  # noqa: E402
from sim.sim_arm import SimArm, DT_CTRL  # noqa: E402
from sim.top_setup import Mover, calib_targets, park_for  # noqa: E402

CAMS = {
    "교탁 (뒤 오른쪽, 58도)": dict(lookat=(0.17, 0.02, 0.0), distance=0.95, azimuth=200.0, elevation=-58.0),
    "옆 (왼쪽, 45도)": dict(lookat=(0.15, 0.0, 0.0), distance=1.0, azimuth=100.0, elevation=-45.0),
    "거의 위 (80도)": dict(lookat=(0.15, 0.0, 0.0), distance=0.85, azimuth=180.0, elevation=-80.0),
}


class Rig:
    def __init__(self, cam_kw, seed=0):
        self.rng = np.random.default_rng(seed)
        self.arm = SimArm()
        T.sim_paper_scene(self.arm.model)
        self.cam = T.SimTopCam(self.arm.model, self.arm.data, **cam_kw)
        self.tele = Teleop()
        self.arm.reset(self.tele.solve())
        self.mover = Mover(self.tele)
        self.ticks = 0
        for k in range(len(self.arm.block_ids)):
            self.place(k, -0.6, -0.6 + 0.08 * k, 0.0)      # 처음엔 모든 블록을 화면 밖으로

    def place(self, k, x, y, yaw):
        bid = self.arm.block_ids[k]
        m, d = self.arm.model, self.arm.data
        adr = m.jnt_qposadr[m.body_jntadr[bid]]
        d.qpos[adr:adr + 3] = (x, y, C.BLOCK / 2)
        d.qpos[adr + 3:adr + 7] = (math.cos(yaw / 2), 0, 0, math.sin(yaw / 2))
        vadr = m.jnt_dofadr[m.body_jntadr[bid]]
        d.qvel[vadr:vadr + 6] = 0
        mujoco.mj_forward(m, d)

    def step(self, n=1, on_tick=None):
        for _ in range(n):
            self.mover.step(DT_CTRL)
            self.arm.send_us(self.tele.solve())
            self.arm.step()
            self.ticks += 1
            if on_tick is not None:
                on_tick()

    def go(self, yaw, r, z, on_tick=None, settle=40):
        self.mover.go(yaw, r, z)
        guard = 0
        while self.mover.path and guard < 3000:
            self.step(1, on_tick)
            guard += 1
        self.step(settle, on_tick)

    def frame(self):
        return self.cam.latest(period=0)[1]

    def true_cam_cm(self):
        self.cam.renderer.update_scene(self.arm.data, self.cam.cam)
        cams = self.cam.renderer.scene.camera
        return (np.array(cams[0].pos) + np.array(cams[1].pos)) / 2 * 100


def calibrate(rig, click_noise=1.5):
    img_pts, frames, table = [], [], []
    for k, (yaw, r, x, y) in enumerate(calib_targets()):
        rig.go(yaw, r, C.MIN_GRIP_Z)
        gx, gy, _ = rig.arm.grip_point()
        rig.place(k, gx, gy, yaw)                           # 사람이 손가락 사이에 블록을 놓음
        rig.go(*park_for(yaw))
        top = rig.arm.block_positions()[k] + np.array([0, 0, C.BLOCK / 2])
        u, v = rig.cam.project(top)
        u += rig.rng.normal(0, click_noise)
        v += rig.rng.normal(0, click_noise)
        img_pts.append((u, v))
        frames.append(rig.frame().copy())
        table.append((x, y))
    h, w = frames[-1].shape[:2]
    return T.TopModel.from_clicks(img_pts, table, frames, (w, h))


def random_layout(rig, n, keep_out=None):
    """블록 n개를 겹치지 않게 아무 데나 (닿는 범위 안). 실제 위치 목록 (cm)."""
    pts = []
    guard = 0
    while len(pts) < n and guard < 2000:
        guard += 1
        r = rig.rng.uniform(0.19, 0.33)
        a = math.radians(rig.rng.uniform(-80, 80))
        x, y = r * math.cos(a), r * math.sin(a)
        if any(math.hypot(x - px, y - py) < 0.08 for px, py in pts):
            continue
        if keep_out is not None and math.hypot(x - keep_out[0], y - keep_out[1]) < 0.10:
            continue
        pts.append((x, y))
    for k in range(len(rig.arm.block_ids)):
        if k < len(pts):
            rig.place(k, pts[k][0], pts[k][1], rig.rng.uniform(0, math.pi / 2))
        else:
            rig.place(k, -0.6, -0.6 + 0.08 * k, 0.0)
    return [(x * 100, y * 100) for x, y in pts]


def match(found, truth, tol=3.0):
    errs, used = [], set()
    for tx, ty in truth:
        best = None
        for i, (fx, fy) in enumerate(found):
            if i in used:
                continue
            d = math.hypot(fx - tx, fy - ty)
            if d < tol and (best is None or d < best[0]):
                best = (d, i)
        if best is not None:
            used.add(best[1])
            errs.append(best[0])
    return errs, len(found) - len(used)


def accuracy(rig, model, trials=6, n=6):
    errs, missed, extra, total = [], 0, 0, 0
    for _ in range(trials):
        truth = random_layout(rig, n)
        rig.go(*park_for(1 if _ % 2 else -1), settle=10)       # 팔을 옆으로 비킴
        found = model.detect(rig.frame())
        e, ex = match(found, truth)
        errs += e
        missed += len(truth) - len(e)
        extra += ex
        total += len(truth)
    return errs, missed, extra, total


def tracking(rig, model):
    """블록 위를 가림 -> 기억 / 집어서 옮김 -> 원래 자리 지우고 새 자리 찾음 / 들고 있는 블록 무시."""
    out = {}
    trk = T.BlockTracker()
    truth = random_layout(rig, 4)
    # 0번 블록은 집을 수 있게 로봇 쪽을 보도록 (비스듬하면 손가락이 모서리에 걸림)
    tx, ty = truth[0]
    rig.place(0, tx / 100, ty / 100, math.atan2(ty, tx))
    state = dict(holding=False, ghost=0)

    def on_tick():
        if state["holding"]:                                  # 집은 블록은 그리퍼와 같이 움직임 (물리 잡기 대신)
            gx, gy, gz = rig.arm.grip_point()
            rig.place(0, gx, gy, math.atan2(gy, gx))
            m, d = rig.arm.model, rig.arm.data
            adr = m.jnt_qposadr[m.body_jntadr[rig.arm.block_ids[0]]]
            d.qpos[adr + 2] = gz
            mujoco.mj_forward(m, d)
        if rig.ticks % 5:
            return
        dets = model.detect(rig.frame())
        ignore = None
        if state["holding"]:
            x, y, z = rig.tele.target
            gx, gy = model.seen_xy(x * 100, y * 100, (z + C.BLOCK / 2) * 100)
            ignore = (gx, gy, C.TOP_HOLD_IGNORE_CM)
        trk.update(dets, model, ignore)
        if state["holding"]:
            gx, gy, _ = rig.arm.grip_point() * 100
            # 들고 있는 블록을 새 블록으로 잘못 봄 (원래 자리에 남은 기록은 빼고: 그건 0.5초 안에 지워져야 함)
            real = [(tx, ty)] + truth[1:]                     # 실제로 바닥에 있는 블록들 (지나가는 길 아래)
            if any(math.hypot(bx - gx, by - gy) < 6 and all(math.hypot(bx - rx, by - ry) > 3 for rx, ry in real)
                   for bx, by in trk.confirmed()):
                state["ghost"] += 1

    rig.go(*park_for(math.atan2(ty, tx)), on_tick, settle=30)          # 0번 블록 반대쪽으로 비킴
    e, ex = match(trk.confirmed(), truth)
    out["처음 블록 인정"] = f"{len(e)}/{len(truth)} (엉뚱한 것 {ex})"

    # 0번 블록 위를 팔로 가림
    tx, ty = truth[0]
    yaw, r = math.atan2(ty, tx), math.hypot(tx, ty) / 100
    rig.go(yaw, r, C.MIN_GRIP_Z + 0.05, on_tick, settle=40)
    kept = any(math.hypot(bx - tx, by - ty) < 3 for bx, by in trk.confirmed())
    out["팔이 위를 가려도 기억"] = "OK" if kept else "잃어버림"

    # 내려가서 집고 다른 곳으로 옮김
    rig.go(yaw, r, C.MIN_GRIP_Z, on_tick, settle=20)
    rig.tele.grip = 1.0
    state["holding"] = True
    rig.step(40, on_tick)
    rig.go(yaw, r, C.MIN_GRIP_Z + 0.05, on_tick, settle=10)
    others = truth[1:]
    for _ in range(200):
        a = math.radians(rig.rng.uniform(-70, 70))
        rr = rig.rng.uniform(0.25, 0.31)
        nx, ny = rr * math.cos(a) * 100, rr * math.sin(a) * 100
        if all(math.hypot(nx - ox, ny - oy) > 10 for ox, oy in others) and math.hypot(nx - tx, ny - ty) > 10:
            break
    rig.go(a, rr, C.MIN_GRIP_Z + 0.08, on_tick, settle=20)
    out["들고 다닐 때 잘못 본 블록"] = f"{state['ghost']}번"
    rig.go(a, rr, C.MIN_GRIP_Z + 0.002, on_tick, settle=20)
    state["holding"] = False
    gx, gy, _ = rig.arm.grip_point()
    rig.place(0, gx, gy, math.atan2(gy, gx))
    rig.tele.grip = 0.0
    rig.step(30, on_tick)
    rig.go(*park_for(a), on_tick, settle=40)
    conf = trk.confirmed()
    old = any(math.hypot(bx - tx, by - ty) < 3 for bx, by in conf)
    bp = rig.arm.block_positions()[0] * 100
    new = any(math.hypot(bx - bp[0], by - bp[1]) < 3 for bx, by in conf)
    out["원래 자리 지움"] = "OK" if not old else "남아 있음"
    out["옮긴 자리 찾음"] = "OK" if new else "못 찾음"
    e, ex = match(conf, [(bp[0], bp[1])] + others)
    out["끝난 뒤 블록"] = f"{len(e)}/{len(others) + 1} (엉뚱한 것 {ex})"
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--save-calib", help="첫 번째 카메라 위치의 맞추기 결과를 이 파일로 저장 (run_cv --top sim 시험용)")
    ap.add_argument("--trials", type=int, default=6)
    ap.add_argument("--cam", type=int, default=None, help="카메라 위치 하나만 (0, 1, 2)")
    args = ap.parse_args()
    all_ok = True
    for ci, (name, kw) in enumerate(CAMS.items()):
        if args.cam is not None and ci != args.cam:
            continue
        rig = Rig(kw, seed=ci + 1)
        model = calibrate(rig)
        if ci == 0 and args.save_calib:
            model.save(args.save_calib)
        tc = rig.true_cam_cm()
        print(f"\n[{name}]")
        if model.cam is not None:
            dirs = []
            for x, y in ((25, 0), (0, 25), (0, -25)):
                a = math.atan2(model.cam[1] - y, model.cam[0] - x)
                b = math.atan2(tc[1] - y, tc[0] - x)
                dirs.append(abs(math.degrees((a - b + math.pi) % (2 * math.pi) - math.pi)))
            print(f"  카메라 추정 ({model.cam[0]:.0f}, {model.cam[1]:.0f}, {model.cam[2]:.0f}) cm"
                  f"  실제 ({tc[0]:.0f}, {tc[1]:.0f}, {tc[2]:.0f})  블록에서 본 방향 오차 최대 {max(dirs):.1f}도")
        else:
            print("  카메라 추정 실패 (가운데로만 계산)")
        errs, missed, extra, total = accuracy(rig, model, trials=args.trials)
        e = np.array(errs) if errs else np.array([99.0])
        print(f"  블록 찾기: {total - missed}/{total} 찾음, 엉뚱한 것 {extra}개 | "
              f"위치 오차 평균 {e.mean():.2f}cm  최대 {e.max():.2f}cm")
        for k, v in tracking(rig, model).items():
            print(f"  {k}: {v}")
        if missed > total * 0.1 or extra > 2 or e.mean() > 1.0:
            all_ok = False
    print("\n" + ("통과" if all_ok else "확인 필요"))


if __name__ == "__main__":
    main()
