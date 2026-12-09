"""그리퍼 방향을 유지한 채 갈 수 있는 영역 (베이스 축에서 거리 r, 높이 z).

손이 로봇이 갈 수 없는 곳(너무 가깝거나, 너무 높거나, 관절 제한 밖)을 가리키면
갈 수 있는 가장 가까운 곳으로 바꿔 줍니다. 그래서 로봇이 이상한 자세로 꺾이지 않고
갈 수 있는 영역의 가장자리를 따라 미끄러지듯 움직입니다.

그리퍼 수평일 때 갈 수 있는 영역 (손목 뒤집은 조립 기준)
  높이 2~11cm  : 거리 24~33cm   (테이블 위 블록, 탑 아래층)
  높이 12~17cm : 거리 20~33cm
  높이 18~20cm : 거리 16~30cm   (탑 위층)
  높이 20cm 위 : 그리퍼를 들면서 (K.carry_phi, 최대 30도) 26cm 13~28, 28cm 12~27, 30cm 10.5~25.5cm, 약 33cm까지
"""
import math

import numpy as np

from . import config as C
from . import kinematics as K

STEP = 0.0025          # 영역 지도 칸 크기 (m)


class Workspace:
    def __init__(self, phi=K.HORIZONTAL):
        self.phi = phi
        rs = np.arange(0.0, C.MAX_RADIUS + STEP, STEP)
        self.z0 = C.MIN_GRIP_Z
        zs = np.arange(self.z0, C.H0 + C.MAX_RADIUS + STEP, STEP)
        pts, bands = [], []
        for z in zs:
            row = [r for r in rs if self.ok(r, z)]
            pts += [(r, z) for r in row]
            bands.append((float(row[0]), float(row[-1])) if row else None)
        self.pts = np.array(pts)
        self.bands = bands

    def ok(self, r, z):
        phi = K.carry_phi(z) if self.phi == K.HORIZONTAL else self.phi
        return z >= C.MIN_GRIP_Z - 1e-9 and K.ik(r, 0.0, z, phi).ok

    def nearest(self, r, z):
        """(r, z) -> 갈 수 있는 가장 가까운 (r, z)와 바뀌었는지 여부."""
        if self.ok(r, z):
            return r, z, False
        i = int(np.argmin(((self.pts - (r, z)) ** 2).sum(axis=1)))
        r0, z0 = self.pts[i]
        # (r0, z0)는 갈 수 있고 (r, z)는 못 감: 둘 사이에서 경계를 찾음
        lo, hi = 0.0, 1.0
        for _ in range(12):
            mid = 0.5 * (lo + hi)
            if self.ok(r0 + (r - r0) * mid, z0 + (z - z0) * mid):
                lo = mid
            else:
                hi = mid
        return float(r0 + (r - r0) * lo), float(z0 + (z - z0) * lo), True

    def r_band(self, z):
        """높이 z에서 갈 수 있는 거리 범위 (가장 가까운, 가장 먼). 없으면 None."""
        i = int(round((z - self.z0) / STEP))
        if 0 <= i < len(self.bands):
            return self.bands[i]
        return None


def to_cyl(x, y, z):
    """(x, y, z) -> (회전 rad, 거리 m, 높이 m)"""
    return math.atan2(y, x), math.hypot(x, y), z
