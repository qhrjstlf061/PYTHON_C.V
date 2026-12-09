"""정기구학(FK)과 역기구학(IK).

관절 각도 q (rad), 0 = 팔을 똑바로 위로 세운 자세
  q[0] base_yaw    : z축 회전, +이면 왼쪽(+y)으로 돌아감
  q[1] shoulder    : +이면 앞으로 숙임
  q[2] elbow       : +이면 앞으로 굽힘
  q[3] wrist_pitch : +이면 앞으로 굽힘
  q[4] wrist_roll  : 그리퍼 축 회전 (블록 쌓기에서는 0으로 고정)

그리퍼 방향 phi: 수평선 기준 각도. 0 = 수평으로 앞을 향함, -90deg = 아래를 향함.
팔이 놓인 수직 평면에서 각 링크의 방향은 "수직선에서 앞으로 기운 각도"로 계산합니다.
"""
import math
from dataclasses import dataclass

from . import config as C

HORIZONTAL = 0.0
DOWN = -math.pi / 2


@dataclass
class IKResult:
    q: list          # [base, shoulder, elbow, wrist_pitch] (rad)
    ok: bool         # 목표에 정확히 도달 가능하면 True
    reason: str = "" # 도달 불가 이유


def _limits(name):
    lo, hi = C.SERVOS[name]["limit_deg"]
    return math.radians(lo), math.radians(hi)


def fk(q):
    """관절 각도 -> 잡는 지점 (x, y, z)와 그리퍼 방향 phi."""
    yaw, q1, q2, q3 = q[0], q[1], q[2], q[3]
    a1 = q1
    a2 = q1 + q2
    g = q1 + q2 + q3
    r = C.SHOULDER_OFFSET + C.L1 * math.sin(a1) + C.L2 * math.sin(a2) + C.L3 * math.sin(g)
    z = C.H0 + C.L1 * math.cos(a1) + C.L2 * math.cos(a2) + C.L3 * math.cos(g)
    phi = math.pi / 2 - g
    return (r * math.cos(yaw), r * math.sin(yaw), z), phi


def carry_phi(z):
    """수평 모드에서 잡는 지점 높이 z일 때의 그리퍼 방향.

    TILT_FROM_Z까지는 수평, 그 위로는 조금씩 위로 듦 (손목 제한 때문에 수평으로는 22cm가 한계라서).
    """
    deg = (z - C.TILT_FROM_Z) * 100 * C.TILT_DEG_PER_CM
    return math.radians(min(C.TILT_MAX_DEG, max(0.0, deg)))


def wrist_point(q):
    """손목 상하 축 위치 (시각화, 점검용)."""
    yaw, q1, q2 = q[0], q[1], q[2]
    r = C.SHOULDER_OFFSET + C.L1 * math.sin(q1) + C.L2 * math.sin(q1 + q2)
    z = C.H0 + C.L1 * math.cos(q1) + C.L2 * math.cos(q1 + q2)
    return r * math.cos(yaw), r * math.sin(yaw), z


def _in_limits(name, v, eps=1e-6):
    lo, hi = _limits(name)
    return lo - eps <= v <= hi + eps


def ik(x, y, z, phi=HORIZONTAL, q_prev=None):
    """잡는 지점 (x, y, z)에 그리퍼 방향 phi로 가기 위한 관절 각도.

    도달할 수 없으면 가장 가까운 자세를 돌려주고 ok=False.
    """
    r = math.hypot(x, y)
    yaw = math.atan2(y, x) if r > 1e-6 else (q_prev[0] if q_prev else 0.0)
    ok, reason = True, ""

    if not _in_limits("base_yaw", yaw):
        lo, hi = _limits("base_yaw")
        yaw = min(max(yaw, lo), hi)
        ok, reason = False, "base range"

    g = math.pi / 2 - phi                  # 그리퍼 방향 (수직선 기준)
    wr = r - C.L3 * math.sin(g) - C.SHOULDER_OFFSET
    wz = z - C.L3 * math.cos(g) - C.H0
    d = math.hypot(wr, wz)
    reach = C.L1 + C.L2
    if d > reach * 0.9999:
        s = reach * 0.9999 / d
        wr, wz, d = wr * s, wz * s, reach * 0.9999
        ok, reason = False, "too far"
    min_reach = abs(C.L1 - C.L2)
    if d < min_reach * 1.0001:
        s = min_reach * 1.0001 / max(d, 1e-9)
        wr, wz, d = wr * s, wz * s, min_reach * 1.0001
        ok, reason = False, "too close"

    beta = math.atan2(wr, wz)              # 어깨 -> 손목 방향 (수직선 기준)
    c2 = (d * d - C.L1 ** 2 - C.L2 ** 2) / (2 * C.L1 * C.L2)
    c2 = max(-1.0, min(1.0, c2))

    candidates = []
    for sign in (1, -1):
        q2 = sign * math.acos(c2)
        q1 = beta - math.atan2(C.L2 * math.sin(q2), C.L1 + C.L2 * math.cos(q2))
        q3 = g - q1 - q2
        valid = (_in_limits("shoulder", q1) and _in_limits("elbow", q2)
                 and _in_limits("wrist_pitch", q3))
        candidates.append((valid, [yaw, q1, q2, q3]))

    valid = [c for v, c in candidates if v]
    if valid:
        if q_prev is not None and len(valid) > 1:
            valid.sort(key=lambda c: sum((a - b) ** 2 for a, b in zip(c[1:], q_prev[1:4])))
        return IKResult(valid[0], ok, reason)

    # 둘 다 관절 제한을 넘으면: 제한 안으로 자른 자세를 돌려줌
    best = None
    for _, c in candidates:
        clipped = list(c)
        for i, name in ((1, "shoulder"), (2, "elbow"), (3, "wrist_pitch")):
            lo, hi = _limits(name)
            clipped[i] = min(max(clipped[i], lo), hi)
        err = sum((a - b) ** 2 for a, b in zip(fk(clipped)[0], (x, y, z)))
        if best is None or err < best[0]:
            best = (err, clipped)
    return IKResult(best[1], False, "joint limit")
