"""작업 범위 분석: 관절 각도 제한을 넣었을 때 어디에 손이 닿는지, 몇 층까지 쌓을 수 있는지.

실행
  python sim/workspace_check.py                 # config.py의 관절 제한으로 분석
  python sim/workspace_check.py --compare       # 서보 혼 조립 각도별 비교

출력
  - 그리퍼 방향(수평/아래)별로 닿는 영역 지도 (r: 베이스 축에서 거리, z: 높이)
  - 탑을 놓기 가장 좋은 거리와 최대 층수
"""
import argparse
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import config as C  # noqa: E402
from common import kinematics as K  # noqa: E402


_COLL = {}


def _collision_model():
    """팔이 바닥판/테이블/받침대에 부딪히는지 검사하기 위한 MuJoCo 모델 (블록 제외)."""
    if "m" not in _COLL:
        import mujoco
        from sim import model_builder
        xml, _ = model_builder.build_xml()
        m = mujoco.MjModel.from_xml_string(xml)
        d = mujoco.MjData(m)
        arm_bodies = {m.body(n).id for n in ("base", "upper_arm", "forearm", "wrist", "hand",
                                             "finger_l", "finger_r")}
        qadr = [m.jnt_qposadr[m.joint(n).id] for n in C.JOINT_NAMES[:5]]
        _COLL.update(m=m, d=d, arm=arm_bodies, qadr=qadr, mj=mujoco)
    return _COLL


def collides(q):
    c = _collision_model()
    m, d = c["m"], c["d"]
    d.qpos[:] = m.qpos0
    for a, v in zip(c["qadr"], list(q) + [0.0]):
        d.qpos[a] = v
    c["mj"].mj_forward(m, d)
    for i in range(d.ncon):
        b1 = m.geom_bodyid[d.contact[i].geom1]
        b2 = m.geom_bodyid[d.contact[i].geom2]
        if (b1 in c["arm"]) != (b2 in c["arm"]):
            other = b2 if b1 in c["arm"] else b1
            if m.body(other).name.startswith("block"):
                continue
            if d.contact[i].dist < -0.001:
                return True
        elif b1 in c["arm"] and b2 in c["arm"] and d.contact[i].dist < -0.001:
            return True
    return False


CHECK_COLLISION = True


def reachable(r, z, phi, yaw=0.0):
    res = K.ik(r * math.cos(yaw), r * math.sin(yaw), z, phi)
    if not res.ok:
        return False
    return not (CHECK_COLLISION and collides(res.q))


def layer_z(n):
    return C.PAD_HEIGHT + C.BLOCK / 2 + (n - 1) * C.BLOCK


def layer_ok(r, n, phi, yaw=0.0):
    """n층 블록을 놓을 수 있는지: 놓는 높이 + 위에서 접근하는 높이(2cm)까지 닿아야 함."""
    z = layer_z(n)
    return reachable(r, z, phi, yaw) and reachable(r, z + 0.02, phi, yaw)


def any_mode_ok(r, n):
    return layer_ok(r, n, K.HORIZONTAL) or layer_ok(r, n, K.DOWN)


def max_layers(r, modes, yaw=0.0):
    n = 0
    while n < 10 and any(layer_ok(r, n + 1, m, yaw) for m in modes):
        n += 1
    return n


def ascii_map(phi, title):
    print(f"\n[{title}]  # = 닿음   (가로: 베이스 축에서 거리 r cm, 세로: 높이 z cm)")
    rs = [i / 100 for i in range(0, 34, 1)]
    for zc in range(26, -1, -2):
        z = zc / 100
        row = "".join("#" if reachable(r, z, phi) else "." for r in rs)
        print(f"{zc:3d} |{row}")
    print("    +" + "".join("|" if i % 5 == 0 else "-" for i in range(len(rs))))
    print("     " + "".join(f"{i:<5d}" for i in range(0, 34, 5)))


def best_tower(modes):
    best = (0, None)
    for i in range(6, 34):
        r = i / 100
        n = max_layers(r, modes)
        if n > best[0]:
            best = (n, r)
    return best


def tray_ok(r):
    z = C.PAD_HEIGHT + C.BLOCK / 2
    return {"수평": reachable(r, z, K.HORIZONTAL) and reachable(r, z + 0.05, K.HORIZONTAL),
            "아래": reachable(r, z, K.DOWN) and reachable(r, z + 0.05, K.DOWN)}


def report():
    lim = {n: C.SERVOS[n]["limit_deg"] for n in ("shoulder", "elbow", "wrist_pitch")}
    print("관절 제한(deg):", lim)
    ascii_map(K.HORIZONTAL, "그리퍼 수평")
    ascii_map(K.DOWN, "그리퍼 아래 방향")
    for label, modes in (("수평만", [K.HORIZONTAL]), ("아래만", [K.DOWN]),
                         ("층마다 수평/아래 중 가능한 쪽", [K.HORIZONTAL, K.DOWN])):
        n, r = best_tower(modes)
        where = f"r = {r * 100:.0f}cm" if r else "-"
        print(f"  탑 최대 층수 ({label}): {n}층  {where}")
    picks = [r / 100 for r in range(6, 34) if any(tray_ok(r / 100).values())]
    if picks:
        print(f"  테이블 위 블록을 집을 수 있는 거리: {picks[0] * 100:.0f} ~ {picks[-1] * 100:.0f}cm")
    else:
        print("  테이블 위 블록을 집을 수 있는 거리: 없음")


def compare():
    """서보 혼을 끼우는 각도(=관절 범위의 위치)를 바꿔 보며 비교."""
    options = {
        "기본 (모두 -90~90)": dict(shoulder=(-90, 90), elbow=(-90, 90), wrist_pitch=(-90, 90)),
        "팔꿈치 앞쪽 (-45~135)": dict(shoulder=(-90, 90), elbow=(-45, 135), wrist_pitch=(-90, 90)),
        "어깨·팔꿈치 앞쪽": dict(shoulder=(-60, 120), elbow=(-45, 135), wrist_pitch=(-90, 90)),
        "어깨·팔꿈치·손목 앞쪽": dict(shoulder=(-60, 120), elbow=(-45, 135), wrist_pitch=(-45, 135)),
    }
    saved = {n: C.SERVOS[n]["limit_deg"] for n in ("shoulder", "elbow", "wrist_pitch")}
    print(f"{'조립 방식':<24}{'수평만':>10}{'수평+아래':>12}{'집기 가능 거리':>18}")
    for name, lims in options.items():
        for j, v in lims.items():
            C.SERVOS[j]["limit_deg"] = v
        nh, rh = best_tower([K.HORIZONTAL])
        nb, rb = best_tower([K.HORIZONTAL, K.DOWN])
        picks = [r for r in range(6, 34) if any(tray_ok(r / 100).values())]
        pk = f"{picks[0]}~{picks[-1]}cm" if picks else "없음"
        fh = f"{nh}층@{rh * 100:.0f}cm" if rh else "0층"
        fb = f"{nb}층@{rb * 100:.0f}cm" if rb else "0층"
        print(f"{name:<24}{fh:>10}{fb:>12}{pk:>18}")
    for j, v in saved.items():
        C.SERVOS[j]["limit_deg"] = v


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--compare", action="store_true")
    a = ap.parse_args()
    compare() if a.compare else report()
