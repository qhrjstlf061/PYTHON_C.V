"""조작감 측정 (화면 없이, 몇 초): python sim/feel_test.py  [--fps 10 15 30]

사람 손 움직임 (최소 저크 이동 + 멈춤 + 손 떨림) -> 손 인식(프레임 간격, 지연, 잡음)
-> HandMapper -> Teleop -> SimArm(지연, 펌웨어, 서보, MuJoCo) -> 그리퍼 실제 위치.

재는 것
  lag_ms     : 손이 가리키는 곳과 그리퍼 사이의 시간 차 (교차상관, 축별)
  settle_ms  : 손이 멈춘 뒤 그리퍼가 1cm 안에 들어와 머물 때까지
  err_mm     : 움직이는 동안 그리퍼와 손 목표 사이 평균 거리
  still_mm   : 손을 멈추고 있을 때 그리퍼 떨림 (표준편차)
  chatter_us : 손을 멈추고 있을 때 서보 명령 펄스가 바뀌는 양 (초당 평균 |변화|, 서보 웅웅거림)
  jerk       : 움직이는 동안 그리퍼 속도가 '멈췄다 갔다' 하는 정도 (속도 크기의 고주파 성분 비율)
  over_mm    : 손이 멈춘 뒤 그리퍼가 목표를 지나친 거리 (이동 방향으로)
  acc        : 그리퍼 가속도 크기의 95% 값 (m/s^2). 작을수록 출발·멈춤이 부드러움 (config.py CV_EASE_S)
  tilt       : 그리퍼가 수평(20cm 위에서는 의도한 각도)에서 기울어진 최대 각도 (도). 블록을 들고 탑에 올릴 때 작을수록 좋음
손 인식 지연은 (1/fps + 40ms)로 가정. 실제 로봇에서는 카메라마다 다르니 비교용으로만 보세요.
"""
import argparse
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common import config as C  # noqa: E402
from common import kinematics as K  # noqa: E402
from common.teleop import Teleop  # noqa: E402
from common.workspace import to_cyl  # noqa: E402
from cv.hand_mapping import HandMapper, hand_for  # noqa: E402
from cv.hand_tracker import HandObs  # noqa: E402
from sim.sim_arm import SimArm, DT_CTRL  # noqa: E402


def minjerk(a, b, s):
    s = min(1.0, max(0.0, s))
    k = 10 * s**3 - 15 * s**4 + 6 * s**5
    return a + (b - a) * k


def plan(seed=1):
    """(t_start, dur, from, to) 이동 목록. (yaw rad, r m, z m)"""
    rng = np.random.default_rng(seed)
    pts = [(0.0, 0.26, 0.12)]
    moves = []
    t = 1.5                      # 처음 1.5초는 가만히 (기준 크기)
    for _ in range(14):
        a = pts[-1]
        b = (math.radians(rng.uniform(-70, 70)), rng.uniform(0.22, 0.30), rng.uniform(0.05, 0.16))
        dur = rng.uniform(0.6, 1.1)
        moves.append((t, dur, a, b))
        pts.append(b)
        t += dur + rng.uniform(0.8, 1.4)
    # 미세 조정: 작은 이동 (블록 위에 맞추는 동작)
    for _ in range(8):
        a = pts[-1]
        b = (a[0] + math.radians(rng.uniform(-6, 6)), a[1] + rng.uniform(-0.015, 0.015), a[2] + rng.uniform(-0.015, 0.015))
        dur = rng.uniform(0.3, 0.5)
        moves.append((t, dur, a, b))
        pts.append(b)
        t += dur + rng.uniform(0.8, 1.2)
    return moves, t + 1.0


def hand_at(moves, t):
    cur = moves[0][2]
    moving = False
    for (t0, dur, a, b) in moves:
        if t < t0:
            break
        s = (t - t0) / dur
        cur = tuple(minjerk(a[i], b[i], s) for i in range(3))
        moving = s < 1
    return cur, moving


def cyl_to_xyz(c):
    yaw, r, z = c
    return np.array([r * math.cos(yaw), r * math.sin(yaw), z])


def run(fps=15.0, lat_ms=None, noise_uv=0.003, noise_size=0.015, tremor=1.0, seed=1, patch=None, verbose=False):
    """fps: 손 인식 결과가 나오는 횟수, lat_ms: 손이 실제로 거기 있던 때 -> 결과가 나온 때"""
    if patch:
        patch()
    if lat_ms is None:
        lat_ms = 1000.0 / fps + 40.0        # 인식 시간(약 1프레임) + 카메라 지연
    rng = np.random.default_rng(seed + 100)
    moves, T = plan(seed)
    arm = SimArm()
    tele = Teleop()
    mapper = HandMapper()
    arm.reset(tele.solve())
    size0 = 0.12
    # 손 떨림: 약 8~10Hz 생리적 떨림 + 느린 흔들림
    ph = rng.uniform(0, 2 * math.pi, 6)

    def trem(t):
        return (tremor * (0.0015 * math.sin(2 * math.pi * 9 * t + ph[0]) + 0.003 * math.sin(2 * math.pi * 0.7 * t + ph[1])),
                tremor * (0.0015 * math.sin(2 * math.pi * 8.5 * t + ph[2]) + 0.003 * math.sin(2 * math.pi * 0.5 * t + ph[3])),
                tremor * (0.006 * math.sin(2 * math.pi * 0.6 * t + ph[4])))

    next_cap = 0.0
    pending = []                            # (도착 시각, 찍힌 시각, obs)
    n = int(T / DT_CTRL)
    log = dict(t=[], want=[], act=[], cmd=[], moving=[], tilt=[])
    for k in range(n):
        t = k * DT_CTRL
        # 카메라가 찍는 순간 (fps 간격, 약간 들쭉날쭉)
        while next_cap <= t:
            c, _ = hand_at(moves, next_cap)
            u, v, s = hand_for(c[0], c[1], c[2], size0, mapper.r_gain)
            du, dv, ds = trem(next_cap)
            obs = HandObs(u=u + du + rng.normal(0, noise_uv), v=v + dv + rng.normal(0, noise_uv),
                          size=s * (1 + ds + rng.normal(0, noise_size)), pinch_m=0.08, openness=1.7)
            pending.append((next_cap + lat_ms / 1000.0, next_cap, obs))
            next_cap += (1.0 / fps) * rng.uniform(0.85, 1.15)
        while pending and pending[0][0] <= t:
            _, tc, obs = pending.pop(0)
            mapper.update(obs, t)           # 실제 프로그램처럼 '받은 시각'을 씀
        x, y, z = mapper.step(DT_CTRL)
        tele.set_target(x, y, z)
        tele.grip = mapper.grip
        us = tele.solve()
        arm.send_us(us)
        arm.step()
        c, moving = hand_at(moves, t)
        # 손이 가리키는 곳 (갈 수 있는 곳으로)
        r2, z2, _ = mapper.reach.nearest(c[1], c[2])
        log["t"].append(t)
        log["want"].append(cyl_to_xyz((c[0], r2, z2)))
        log["act"].append(np.array(arm.grip_point()))
        log["cmd"].append(np.array(us[:5], float))
        log["moving"].append(moving)
        (_, _, gz), phi = K.fk(arm.joint_angles())
        log["tilt"].append(abs(math.degrees(phi - K.carry_phi(gz))))   # 의도한 그리퍼 각도에서 벗어난 정도
    return metrics(log, moves)


def metrics(log, moves):
    t = np.array(log["t"]); W = np.array(log["want"]); A = np.array(log["act"]); U = np.array(log["cmd"])
    mv = np.array(log["moving"])
    calib = t > 2.0
    # 축별 지연: 원통 좌표로
    def cyl(P):
        return np.stack([np.arctan2(P[:, 1], P[:, 0]), np.hypot(P[:, 0], P[:, 1]), P[:, 2]], 1)
    Wc, Ac = cyl(W), cyl(A)
    lags = []
    for i in range(3):
        w = Wc[calib, i]; a = Ac[calib, i]
        best, bl = None, 0
        for L in range(0, 40):            # 0~0.8s
            e = np.mean((w[:len(w) - L] - a[L:]) ** 2)
            if best is None or e < best:
                best, bl = e, L
        lags.append(bl * DT_CTRL * 1000)
    err = np.linalg.norm(W - A, axis=1)
    err_mv = err[calib & mv].mean() * 1000
    # 멈춘 뒤 정착 시간
    settles = []
    for (t0, dur, a, b) in moves:
        te = t0 + dur
        idx = np.where(t >= te)[0]
        if not len(idx):
            continue
        i0 = idx[0]
        end = min(len(t), i0 + int(0.8 / DT_CTRL))
        ok = err[i0:end] < 0.010
        st = None
        for j in range(len(ok)):
            if ok[j:].all():
                st = j * DT_CTRL * 1000
                break
        settles.append(st if st is not None else 800)
    # 멈춰 있을 때 (이동 끝 0.5초 뒤 ~ 다음 이동 전)
    still = np.zeros(len(t), bool)
    for idx, (t0, dur, a, b) in enumerate(moves):
        nxt = moves[idx + 1][0] if idx + 1 < len(moves) else t[-1]
        still |= (t > t0 + dur + 0.5) & (t < nxt)
    sd = []
    seg_start = None
    for i in range(len(t)):
        if still[i] and seg_start is None:
            seg_start = i
        if (not still[i] or i == len(t) - 1) and seg_start is not None:
            seg = A[seg_start:i]
            if len(seg) > 5:
                sd.append(np.sqrt(((seg - seg.mean(0)) ** 2).sum(1).mean()))
            seg_start = None
    chatter = np.abs(np.diff(U, axis=0))[still[1:]].sum(1).mean() / DT_CTRL
    # 끊김: 움직이는 중 그리퍼 속도 크기에서 0.15초 이동평균을 뺀 고주파 성분 / 평균 속도
    V = np.linalg.norm(np.diff(A, axis=0), axis=1) / DT_CTRL
    m = mv[1:] & calib[1:]
    ker = np.ones(7) / 7
    Vs = np.convolve(V, ker, mode="same")
    jerk = np.sqrt(np.mean((V - Vs)[m] ** 2)) / max(1e-6, V[m].mean())
    # 오버슛: 손이 멈춘 뒤 그리퍼가 목표를 지나친 최대 거리 (이동 방향으로)
    overs = []
    for (t0, dur, a, b) in moves:
        i0 = np.searchsorted(t, t0 + dur)
        i1 = min(len(t), i0 + int(0.8 / DT_CTRL))
        if i0 >= len(t):
            continue
        d = cyl_to_xyz(b) - cyl_to_xyz(a)
        L = np.linalg.norm(d)
        if L < 0.02:
            continue
        d /= L
        overs.append(max(0.0, ((A[i0 - int(0.3 / DT_CTRL):i1] - W[i0]) @ d).max()))
    # 부드러움: 그리퍼 가속도 (위치를 3틱 평균해서 두 번 미분)
    k3 = np.ones(3) / 3
    P = np.stack([np.convolve(A[:, i], k3, mode="same") for i in range(3)], 1)
    Acc = np.linalg.norm(np.diff(P, n=2, axis=0), axis=1) / DT_CTRL ** 2
    am = calib[2:] & (t[2:] < t[-1] - 0.1)
    acc = np.percentile(Acc[am], 95)
    tilt = np.array(log["tilt"])[calib].max()
    return dict(over_mm=float(np.mean(overs) * 1000), over_max=float(np.max(overs) * 1000),lag_yaw=lags[0], lag_r=lags[1], lag_z=lags[2], err_mm=err_mv,
                settle_ms=float(np.mean(settles)), settle_p90=float(np.percentile(settles, 90)),
                still_mm=float(np.mean(sd) * 1000), chatter_us=float(chatter), jerk=float(jerk),
                acc=float(acc), tilt=float(tilt))


def fmt(d):
    return (f"지연 회전 {d['lag_yaw']:4.0f} 거리 {d['lag_r']:4.0f} 높이 {d['lag_z']:4.0f}ms | 이동중 오차 {d['err_mm']:5.1f}mm | "
            f"정착 {d['settle_ms']:4.0f}ms (p90 {d['settle_p90']:4.0f}) | 정지 떨림 {d['still_mm']:4.1f}mm | "
            f"서보 웅웅 {d['chatter_us']:5.0f}us/s | 끊김 {d['jerk']:.2f} | 지나침 {d['over_mm']:3.1f} (최대 {d['over_max']:3.1f})mm | "
            f"가속 {d['acc']:4.2f}m/s2 | 기울기 {d['tilt']:3.1f}도")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="손 조종 조작감 측정 (config.py 값을 바꾸고 다시 돌려 비교)")
    ap.add_argument("--fps", type=float, nargs="*", default=[10, 15, 30], help="손 인식 횟수 (1초에)")
    ap.add_argument("--seeds", type=int, default=3, help="손 움직임 종류 수 (평균 냄)")
    a = ap.parse_args()
    for f in a.fps:
        r = [run(fps=f, seed=sd) for sd in range(1, a.seeds + 1)]
        print(f"{f:4.0f}fps", fmt({k: sum(x[k] for x in r) / len(r) for k in r[0]}), flush=True)
