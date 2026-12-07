"""초보자 흉내 (화면 없이, 약 1분): python sim/novice_test.py  [--no-assist]

초보자 흉내: 화면으로 로봇 그리퍼를 보고 손을 고쳐 가며 목표(블록 자리, 탑 위)에 맞추는 시간.

사람 모델 (간헐적 보정):
  - 처음엔 목표로 손을 옮기지만 깊이(앞뒤)를 잘못 판단해서 치우침이 있음
  - 손을 고친 뒤 0.15~0.3초 지켜보고 다시 화면을 보고 (시각 지연 0.1초) 그리퍼와 목표의 차이만큼 손을 고침
    (차이를 잘못 봄: 앞뒤는 화면으로 보기 어려워서 크게 틀림, 고치는 양도 들쭉날쭉)
  - 손 떨림, 손 인식 잡음, 인식 지연은 feel_test와 같음
두 가지로 잼
  맞추기 : 그리퍼가 목표의 가로 8mm, 높이 10mm 안에 0.4초 머물면 성공
  잡기   : 사람이 '맞았다'고 보면 주먹을 쥠 -> 0.15초 뒤 실제로 8mm 안이면 성공 (게임과 같음)
사람 모델은 대략적인 흉내라서 절대값보다는 설정을 바꿨을 때 비교용으로 보세요.
"""
import argparse
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common import config as C  # noqa: E402
from common.teleop import Teleop  # noqa: E402
from cv.hand_mapping import HandMapper, hand_for  # noqa: E402
from cv.hand_tracker import HandObs  # noqa: E402
from sim.sim_arm import SimArm, DT_CTRL  # noqa: E402


TOL_XY, TOL_Z = 0.008, 0.010


def cyl_xyz(c):
    return np.array([c[1] * math.cos(c[0]), c[1] * math.sin(c[0]), c[2]])


def xyz_cyl(p):
    return np.array([math.atan2(p[1], p[0]), math.hypot(p[0], p[1]), p[2]])


def goals(rng, n=10):
    """블록 자리(잡는 높이)와 탑 위(놓는 높이)를 번갈아."""
    out = []
    for i in range(n):
        if i % 2 == 0:
            yaw = math.radians(C.TRAY_YAWS_DEG[rng.integers(len(C.TRAY_YAWS_DEG))])
            out.append(np.array([yaw, C.TRAY_R, C.MIN_GRIP_Z]))
        else:
            layer = rng.integers(1, 5)
            z = C.PAD_HEIGHT + C.BLOCK * (layer + 0.5) + C.GRIP_ABOVE_CENTER + 0.005
            out.append(np.array([math.radians(C.TOWER_YAW_DEG), C.TOWER_R, z]))
    return out


def run(seed=1, fps=15.0, skill=1.0, n_goals=10, timeout=8.0, verbose=False, noise=1.0, lat=None, grab=False):
    """skill: 1 = 처음 하는 사람, 0.5 = 조금 익숙한 사람 (판단 오차 크기)"""
    rng = np.random.default_rng(seed)
    lat = 1.0 / fps + 0.04 if lat is None else lat
    arm, tele, mapper = SimArm(), Teleop(), HandMapper()
    arm.reset(tele.solve())
    size0 = 0.12
    ph = rng.uniform(0, 2 * math.pi, 6)

    def trem(t):
        return tuple(noise * x for x in _trem(t))

    def _trem(t):
        return (0.0015 * math.sin(2 * math.pi * 9 * t + ph[0]) + 0.003 * math.sin(2 * math.pi * 0.7 * t + ph[1]),
                0.0015 * math.sin(2 * math.pi * 8.5 * t + ph[2]) + 0.003 * math.sin(2 * math.pi * 0.5 * t + ph[3]),
                0.006 * math.sin(2 * math.pi * 0.6 * t + ph[4]))

    G = goals(rng, n_goals)
    hand = xyz_cyl(np.array(arm.grip_point()))       # 손이 '가리킨다고 생각하는' 로봇 위치 (원통 좌표)
    move = None                                       # (t0, dur, from, to)
    hist = []                                         # (t, 그리퍼 위치)  시각 지연용
    pending, next_cap = [], 0.0
    t = 0.0
    results = []
    # 처음 1.5초는 가만히 (기준 크기)
    gi, t_goal, t_next_look, t_in = -1, 1.5, 1.5, None
    grab_at = None
    while gi < len(G):
        # --- 사람 ---
        if gi < 0 and t >= 1.5:
            gi, t_goal = 0, t
            t_next_look = t + 0.25
            bias = np.array([rng.normal(0, 0.012), rng.normal(0, 0.02), rng.normal(0, 0.01)]) * skill
            tgt = G[0] + np.array([bias[0] / G[0][1], bias[1], bias[2]])
            move = (t, 0.6 + 0.4 * rng.random(), hand.copy(), tgt)
        elif gi >= 0 and t >= t_next_look:
            # 시각 지연 0.1초 전의 그리퍼를 봄
            seen = None
            for (th, p) in reversed(hist):
                if th <= t - 0.1:
                    seen = p
                    break
            if seen is not None:
                sc = xyz_cyl(seen)
                g = G[gi]
                e_tan = (g[0] - sc[0]) * g[1]
                e_r = g[1] - sc[1]
                e_z = g[2] - sc[2]
                # 잘못 봄: 앞뒤는 크게, 옆과 높이는 작게
                e_tan = e_tan * (1 + rng.normal(0, 0.15 * skill)) + rng.normal(0, 0.002 * skill)
                e_r = e_r * (1 + rng.normal(0, 0.35 * skill)) + rng.normal(0, 0.005 * skill)
                e_z = e_z * (1 + rng.normal(0, 0.2 * skill)) + rng.normal(0, 0.003 * skill)
                if grab and math.sqrt(e_tan ** 2 + e_r ** 2) < 0.008 and abs(e_z) < 0.010 and grab_at is None:
                    grab_at = t + 0.15                  # 맞았다고 보고 주먹을 쥠 (그리퍼가 닫히는 시간)
                k = rng.uniform(0.6, 1.0)
                cur = move[3] if move else hand
                tgt = cur + k * np.array([e_tan / g[1], e_r, e_z])
                move = (t, 0.25 + 0.15 * rng.random(), hand.copy(), tgt)
            # 고친 손 움직임이 끝나고 조금 더 지켜본 뒤 다시 봄 (사람의 보정 간격 약 0.4~0.6초)
            t_next_look = (move[0] + move[1] if move else t) + rng.uniform(0.15, 0.3)
        if move:
            s = min(1.0, (t - move[0]) / move[1])
            kk = 10 * s**3 - 15 * s**4 + 6 * s**5
            hand = move[2] + (move[3] - move[2]) * kk
        # --- 카메라, 손 인식 ---
        while next_cap <= t:
            u, v, sz = hand_for(hand[0], hand[1], hand[2], size0, mapper.r_gain)
            du, dv, ds = trem(next_cap)
            obs = HandObs(u=u + du + noise * rng.normal(0, 0.003), v=v + dv + noise * rng.normal(0, 0.003),
                          size=sz * (1 + ds + noise * rng.normal(0, 0.015)), pinch_m=0.08, openness=1.7)
            pending.append((next_cap + lat, obs))
            next_cap += (1.0 / fps) * rng.uniform(0.85, 1.15)
        while pending and pending[0][0] <= t:
            mapper.update(pending.pop(0)[1], t)
        # --- 로봇 ---
        x, y, z = mapper.step(DT_CTRL)
        tele.set_target(x, y, z)
        arm.send_us(tele.solve())
        arm.step()
        p = np.array(arm.grip_point())
        hist.append((t, p))
        if len(hist) > 50:
            hist.pop(0)
        # --- 성공 판정 ---
        if gi >= 0:
            g = cyl_xyz(G[gi])
            ok = np.hypot(*(p[:2] - g[:2])) < TOL_XY and abs(p[2] - g[2]) < TOL_Z
            if ok:
                t_in = t if t_in is None else t_in
            else:
                t_in = None
            if grab:
                done = grab_at is not None and t >= grab_at
                hit = done and ok
            else:
                done = hit = t_in is not None and t - t_in >= 0.4
            if done or t - t_goal > timeout:
                results.append((t - t_goal) if hit else (-(t - t_goal) if done else None))
                grab_at = None
                gi += 1
                t_in = None
                t_goal = t
                if gi < len(G):
                    bias = np.array([rng.normal(0, 0.012), rng.normal(0, 0.02), rng.normal(0, 0.01)]) * skill
                    tgt = G[gi] + np.array([bias[0] / G[gi][1], bias[1], bias[2]])
                    move = (t, 0.6 + 0.4 * rng.random(), hand.copy(), tgt)
                    t_next_look = t + move[1] * 0.7
        t += DT_CTRL
    return results


def summary(rs):
    times = [x for r in rs for x in r]
    if any(x is not None and x < 0 for x in times):     # 잡기 모드: 음수 = 잡았는데 빗나감
        hit = [x for x in times if x is not None and x > 0]
        miss = [x for x in times if x is not None and x < 0]
        return dict(mean=float(np.mean([abs(x) for x in hit + miss])), med=float(np.median(hit)) if hit else float("nan"),
                    p90=len(hit) / len(times), fail=len(miss), n=len(times), grab=True)
    ok = [x for x in times if x is not None]
    fail = len(times) - len(ok)
    return dict(mean=float(np.mean(ok)) if ok else float("nan"), med=float(np.median(ok)) if ok else float("nan"),
                p90=float(np.percentile(ok, 90)) if ok else float("nan"), fail=fail, n=len(times))


def fmt(s):
    if s.get("grab"):
        return f"잡기까지 평균 {s['mean']:.2f}s | 제대로 잡음 {s['p90'] * 100:.0f}% | 잡았는데 빗나감 {s['fail']}/{s['n']}"
    return f"맞추는 시간 평균 {s['mean']:.2f}s  중간 {s['med']:.2f}s  느린 10% {s['p90']:.2f}s  | 8초 안에 실패 {s['fail']}/{s['n']}"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="초보자가 블록 자리와 탑에 맞추는 시간, 잡기 성공률 (시뮬레이션)")
    ap.add_argument("--no-assist", action="store_true", help="맞추기 보조 끄고 재기")
    ap.add_argument("--fps", type=float, default=15.0, help="손 인식 횟수 (1초에)")
    ap.add_argument("--people", type=int, default=10, help="흉내 낼 사람 수 (한 사람당 목표 10개)")
    a = ap.parse_args()
    if a.no_assist:
        C.CV_ASSIST = False
    print(f"맞추기 보조 {'켜짐' if C.CV_ASSIST else '꺼짐'}, 손 인식 {a.fps:.0f}fps, {a.people}명 x 목표 10개")
    print("잡기  ", fmt(summary([run(seed=sd, fps=a.fps, grab=True) for sd in range(1, a.people + 1)])), flush=True)
    print("맞추기", fmt(summary([run(seed=sd, fps=a.fps) for sd in range(1, a.people + 1)])), flush=True)
