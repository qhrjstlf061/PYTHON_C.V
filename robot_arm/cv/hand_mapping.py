"""손 관측값 -> 로봇 잡는 지점 목표 + 그리퍼.

  손 좌우 (u)       -> 베이스 회전 (손을 왼쪽으로 옮기면 로봇도 왼쪽으로 돎)
  손 위아래 (v)     -> 높이
  손 앞뒤 (손 크기) -> 뻗는 거리 (카메라 쪽으로 손을 내밀면 손이 크게 보여서 멀리 뻗음)
  엄지-검지 집기    -> 그리퍼 닫기, 떼면 열기 (중간 거리에서는 이전 상태 유지)

손 크기는 사람마다, 카메라와의 거리마다 다르므로, 손이 처음 보일 때(또는 C 키를 누른 뒤,
또는 손이 3초 넘게 안 보였다가 다시 나타났을 때 = 다음 사람) 잠깐 동안의 손 크기를
"기준 크기"로 잡고, 그 크기일 때 탑까지의 거리(CV_R_MID)로 맞춥니다.

손이 로봇이 갈 수 없는 곳을 가리키면 갈 수 있는 가장 가까운 곳을 목표로 합니다 (common/workspace.py).

update()는 새 카메라 프레임마다, step()은 제어 주기(20ms)마다 부릅니다.
step()은 목표를 손이 가리키는 위치 쪽으로 최대 속도 이하로만 옮겨서,
손을 놓쳤다가 다시 잡았을 때 로봇이 갑자기 튀지 않게 합니다.
"""
import math
import statistics

from common import config as C
from common import kinematics as K
from common.teleop import HOME_TARGET
from common.workspace import Workspace, to_cyl
from cv.filters import OneEuro

EDGE_M = 0.005      # 손이 가리키는 곳이 갈 수 있는 곳에서 이만큼 넘게 벗어나면 "가장자리" 표시


def _map(x, src, dst):
    f = (x - src[0]) / (src[1] - src[0])
    f = min(1.0, max(0.0, f))
    return dst[0] + f * (dst[1] - dst[0])


def hand_for(yaw, r, z, size0):
    """반대 방향: 로봇 목표 -> 그 목표를 가리키는 손의 (u, v, size). 가짜 손 시험용."""
    def inv(y, src, dst):
        return src[0] + (y - dst[0]) / (dst[1] - dst[0]) * (src[1] - src[0])
    u = inv(math.degrees(yaw), C.CV_U_RANGE, C.CV_YAW_RANGE_DEG)
    v = inv(z, C.CV_V_RANGE, C.CV_Z_RANGE)
    size = size0 * (1 + (r - C.CV_R_MID) / C.CV_R_GAIN)
    return u, v, size


class HandMapper:
    def __init__(self):
        self.f_u = OneEuro(**C.CV_FILTER_UV)
        self.f_v = OneEuro(**C.CV_FILTER_UV)
        self.f_s = OneEuro(**C.CV_FILTER_SIZE)
        self.reach = Workspace(K.HORIZONTAL)      # 그리퍼 수평으로 갈 수 있는 영역
        self.size0 = None
        self._calib = []
        self.cur = list(to_cyl(*HOME_TARGET))     # 지금 로봇에 주는 목표 (회전, 거리, 높이)
        self.want = list(self.cur)                # 손이 가리키는 목표
        self.grip = 0.0
        self.seen = False
        self.edge = False                         # 손이 갈 수 없는 곳을 가리키는 중
        self.t_last = None
        self.pinch_m = None

    # ----- 기준 손 크기 -----
    def recalibrate(self):
        self.size0 = None
        self._calib = []

    @property
    def calibrating(self):
        return self.size0 is None

    @property
    def calib_progress(self):
        return min(1.0, len(self._calib) / C.CV_CALIB_FRAMES)

    # ----- 새 카메라 프레임 -----
    def update(self, obs, t):
        if obs is None:
            self.seen = False
            return
        gone = None if self.t_last is None else t - self.t_last
        if gone is None or gone > C.CV_LOST_RESET_S:
            for f in (self.f_u, self.f_v, self.f_s):
                f.reset()
        if gone is not None and gone > C.CV_RECALIB_LOST_S:
            self.recalibrate()                    # 오래 안 보이다 나타난 손 = 다음 사람일 수 있음
        self.t_last = t
        self.seen = True
        self.pinch_m = obs.pinch_m

        if self.size0 is None:
            self._calib.append(obs.size)
            if len(self._calib) >= C.CV_CALIB_FRAMES:
                self.size0 = statistics.median(self._calib)
                self.f_s.reset()

        u = self.f_u(obs.u, t)
        v = self.f_v(obs.v, t)
        yaw = math.radians(_map(u, C.CV_U_RANGE, C.CV_YAW_RANGE_DEG))
        z = _map(v, C.CV_V_RANGE, C.CV_Z_RANGE)
        if self.size0 is None:
            r = self.want[1]                      # 기준 크기를 정하는 동안은 거리 유지
        else:
            s = self.f_s(obs.size / self.size0, t)
            r = min(C.CV_R_RANGE[1], max(C.CV_R_RANGE[0], C.CV_R_MID + C.CV_R_GAIN * (s - 1)))
        r2, z2, moved = self.reach.nearest(r, z)  # 갈 수 없는 곳이면 가장 가까운 곳으로
        self.edge = moved and math.hypot(r2 - r, z2 - z) > EDGE_M
        self.want = [yaw, r2, z2]

        if self.grip < 0.5 and obs.pinch_m < C.CV_PINCH_CLOSE_M:
            self.grip = 1.0
        elif self.grip > 0.5 and obs.pinch_m > C.CV_PINCH_OPEN_M:
            self.grip = 0.0

    # ----- 제어 주기마다 -----
    def step(self, dt):
        """목표를 손이 가리키는 위치 쪽으로 속도 제한을 두고 옮기고 (x, y, z)를 돌려줌."""
        for i, k in enumerate(("yaw", "r", "z")):
            lim = C.CV_RATE[k] * dt
            self.cur[i] += max(-lim, min(lim, self.want[i] - self.cur[i]))
        # 가는 길이 갈 수 없는 영역을 살짝 지나갈 때도 가장자리를 따라가게
        self.cur[1], self.cur[2], _ = self.reach.nearest(self.cur[1], self.cur[2])
        yaw, r, z = self.cur
        return r * math.cos(yaw), r * math.sin(yaw), z

    def home(self):
        self.want = list(to_cyl(*HOME_TARGET))
        self.edge = False
