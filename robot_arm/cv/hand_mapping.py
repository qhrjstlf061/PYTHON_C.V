"""손 관측값 -> 로봇 잡는 지점 목표 + 그리퍼.

  손 좌우 (u)       -> 베이스 회전 (손을 왼쪽으로 옮기면 로봇도 왼쪽으로 돎)
  손 위아래 (v)     -> 높이
  손 앞뒤 (손 크기) -> 뻗는 거리 (카메라 쪽으로 손을 내밀면 손이 크게 보여서 멀리 뻗음)
  주먹 쥐기         -> 그리퍼 닫기, 손을 펴면 열기 (CV_GRIP_MODE="fist", 기본)
  엄지-검지 집기    -> 그리퍼 닫기, 떼면 열기 (CV_GRIP_MODE="pinch")
  둘 다 중간 값에서는 이전 상태 유지

손 모양이 바뀌는 동안(쥐는 중, 펴는 중)과 바뀐 직후 잠깐은 목표를 멈춰 둡니다.
주먹을 쥐면 손바닥 위치와 크기도 조금 달라 보여서, 그대로 따라가면 블록을 잡는 순간 로봇이 움찔합니다.
바뀐 뒤에는 손 크기 보정을 새로 맞춰서 뻗는 거리가 튀지 않게 합니다.

손 크기는 사람마다, 카메라와의 거리마다 다르므로, 손이 처음 보일 때(또는 C 키를 누른 뒤,
또는 손이 3초 넘게 안 보였다가 다시 나타났을 때 = 다음 사람) 잠깐 동안의 손 크기를
"기준 크기"로 잡고, 그 크기일 때 탑까지의 거리(CV_R_MID)로 맞춥니다.

손이 로봇이 갈 수 없는 곳을 가리키면 갈 수 있는 가장 가까운 곳을 목표로 합니다 (common/workspace.py).

update()는 새 카메라 프레임마다, step()은 제어 주기(20ms)마다 부릅니다.
step()은 목표를 손이 가리키는 위치 쪽으로 최대 속도 이하로만 옮겨서,
손을 놓쳤다가 다시 잡았을 때 로봇이 갑자기 튀지 않게 합니다.

조작감을 위해 step()에서 두 가지를 더 합니다 (값은 config.py, 측정은 시뮬레이션으로):
  늦음 보정 : 카메라, 손 인식, 필터, 서보가 합쳐 0.2초 넘게 늦으므로, 손이 움직이는 속도를 보고
              다음 손 인식 결과가 올 때까지 그 방향으로 이어 가고 조금 더 앞을 목표로 줌.
              천천히 움직이거나 멈추는 중이면 앞을 덜 봐서 목표를 지나치지 않게 함
  멈춤 구간 : 목표가 2mm보다 조금 움직이는 것은 무시. 손을 멈추면 로봇도 딱 멈추고 서보가 웅웅거리지 않음
"""
import math
import statistics

from common import config as C
from common import kinematics as K
from common.teleop import HOME_TARGET
from common.workspace import Workspace, to_cyl
from cv.filters import OneEuro

EDGE_M = 0.005


def assist_slots(game="stack"):
    """맞추기 보조 자리 (회전, 거리): 블록 트레이 자리들과 탑 자리. 골대 모드는 블록 자리만."""
    if game == "hoop":
        return [(math.radians(y), C.TRAY_R) for y in C.HOOP_BLOCK_YAWS_DEG]
    slots = [(math.radians(y), C.TRAY_R) for y in C.TRAY_YAWS_DEG]
    slots.append((math.radians(C.TOWER_YAW_DEG), C.TOWER_R))
    return slots


def ease_axis(pos, vel, target, vmax, dt, ease_s=None, free=None):
    """한 축(회전, 거리, 높이)을 목표 쪽으로 한 주기 옮김 -> (새 위치, 새 속도).
    최고 속도의 free배까지는 바로 내고 (작은 고침은 늦지 않게), 나머지는 ease_s초에 걸쳐 올림.
    멈출 때는 남은 거리에서 멈출 수 있게 미리 감속 (지나치지 않음)."""
    ease_s = C.CV_EASE_S if ease_s is None else ease_s
    free = C.CV_EASE_FREE if free is None else free
    err = target - pos
    acc = vmax * (1.0 - free) / ease_s
    v_free = free * vmax
    if abs(err) < 1e-7 and abs(vel) <= v_free + acc * dt:
        return target, 0.0
    v_des = math.copysign(min(vmax, v_free + math.sqrt(2.0 * acc * abs(err))), err)
    jump = v_free if (abs(vel) <= v_free or abs(v_des) <= v_free) else 0.0
    lim = acc * dt + jump
    v = min(max(v_des, vel - lim), vel + lim)
    step = v * dt
    if abs(step) >= abs(err):
        return target, 0.0
    return pos + step, v


def smoothstep(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)      # 손이 가리키는 곳이 갈 수 있는 곳에서 이만큼 넘게 벗어나면 "가장자리" 표시


def _map(x, src, dst):
    f = (x - src[0]) / (src[1] - src[0])
    f = min(1.0, max(0.0, f))
    return dst[0] + f * (dst[1] - dst[0])


def hand_z(v):
    """손 화면 세로 위치 v -> 잡는 지점 높이. 무릎(CV_Z_KNEE) 위쪽은 더 빠르게 올라감."""
    kv, kz = C.CV_Z_KNEE
    if v < kv:
        return _map(v, (C.CV_V_RANGE[0], kv), (C.CV_Z_RANGE[0], kz))
    return _map(v, (kv, C.CV_V_RANGE[1]), (kz, C.CV_Z_RANGE[1]))


def hand_for(yaw, r, z, size0, gain=C.CV_R_GAIN):
    """반대 방향: 로봇 목표 -> 그 목표를 가리키는 손의 (u, v, size). 가짜 손 시험용."""
    def inv(y, src, dst):
        return src[0] + (y - dst[0]) / (dst[1] - dst[0]) * (src[1] - src[0])
    u = inv(math.degrees(yaw), C.CV_U_RANGE, C.CV_YAW_RANGE_DEG)
    kv, kz = C.CV_Z_KNEE
    if z > kz:
        v = inv(z, (C.CV_V_RANGE[0], kv), (C.CV_Z_RANGE[0], kz))
    else:
        v = inv(z, (kv, C.CV_V_RANGE[1]), (kz, C.CV_Z_RANGE[1]))
    size = size0 * (1 + (r - C.CV_R_MID) / gain)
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
        self.cur_vel = [0.0, 0.0, 0.0]            # 목표가 움직이는 속도 (출발·멈춤 부드럽게, ease_axis)
        self.want = list(self.cur)                # 손이 가리키는 목표
        self.grip = 0.0
        self.seen = False
        self.edge = False                         # 손이 갈 수 없는 곳을 가리키는 중
        self.t_last = None
        self.pinch_m = None
        self.openness = None
        self.r_gain = C.CV_R_GAIN                 # 거리 감도: 손 크기가 1배 커질 때 더 뻗는 거리 (m)
        self.grip_mode = C.CV_GRIP_MODE           # "fist" 주먹 / "pinch" 집기
        self.holding = False                      # 손 모양이 바뀌는 중이라 목표를 멈춰 둔 상태
        self._hold_start = None
        self._hold_until = None
        self._open_since = None                   # 편 손이 처음 보인 때 (놓기 확인용)
        self._size_off = 0.0                      # 손 모양이 바뀐 뒤 맞춘 손 크기 보정
        self._hold_sizes = []                     # 멈춰 있는 동안의 손 크기 (보정에 씀)
        self._raw_r = self.want[1]                # 갈 수 있는 곳으로 옮기기 전의 거리
        self.vel = [0.0, 0.0, 0.0]                # 손이 가리키는 목표가 움직이는 속도 (늦음 보정용)
        self._t_want = None                       # want를 마지막으로 정한 시각
        self._since = 0.0                         # 마지막 손 인식 뒤 지난 시간
        self._peak = 0.0                          # 최근 가장 빨랐던 손 목표 속도 (멈추는 중인지 알려고)
        self._still = list(self.cur)              # 멈춤 구간을 적용한 목표
        self.assist = C.CV_ASSIST                 # 맞추기 보조 켜짐
        self.game = "stack"                       # "stack" 탑 쌓기 / "hoop" 골대 (보조 자리, 화면 표시)
        self.slots = assist_slots()
        self.slot_kind = "board"                  # "board" 판 위 고정 자리 / "top" 위 카메라가 찾은 블록
        self.speed = C.CV_SPEED                   # 따라가는 속도 배율 ([ / ] 키)
        self.locked = None                        # 보조가 끌어당기는 자리 번호 (화면 표시용)

    # ----- 기준 손 크기 -----
    def recalibrate(self):
        self.size0 = None
        self._calib = []
        self._size_off = 0.0

    def set_game(self, game):
        self.game = game
        if self.slot_kind == "board":
            self.slots = assist_slots(game)

    def change_speed(self, d):
        """속도 배율을 한 단계 바꿈 (d = +1 빠르게, -1 느리게)."""
        steps = C.CV_SPEED_STEPS
        i = min(range(len(steps)), key=lambda j: abs(steps[j] - self.speed))
        self.speed = steps[max(0, min(len(steps) - 1, i + d))]

    def toggle_grip_mode(self):
        self.grip_mode = "pinch" if self.grip_mode == "fist" else "fist"

    def grip_signal(self, obs):
        """(값, 닫기 기준, 열기 기준): 값이 닫기 기준보다 작으면 닫고 열기 기준보다 크면 엶."""
        if self.grip_mode == "fist" and obs.openness is not None:
            return obs.openness, C.CV_FIST_CLOSE, C.CV_FIST_OPEN
        return obs.pinch_m, C.CV_PINCH_CLOSE_M, C.CV_PINCH_OPEN_M

    @property
    def calibrating(self):
        return self.size0 is None

    @property
    def calib_progress(self):
        return min(1.0, len(self._calib) / C.CV_CALIB_FRAMES)

    # ----- 새 카메라 프레임 -----
    def _stop_predict(self):
        self.vel = [0.0, 0.0, 0.0]
        self._t_want = None
        self._peak = 0.0

    def update(self, obs, t):
        if obs is None:
            self.seen = False
            self._stop_predict()
            return
        gone = None if self.t_last is None else t - self.t_last
        if gone is None or gone > C.CV_LOST_RESET_S:
            for f in (self.f_u, self.f_v, self.f_s):
                f.reset()
            self._size_off = 0.0
            self._hold_start = self._hold_until = self._open_since = None
            self.holding = False
            self._stop_predict()
        else:
            self._size_off *= math.exp(-gone / C.CV_SIZE_ANCHOR_TAU_S)
        if gone is not None and gone > C.CV_RECALIB_LOST_S:
            self.recalibrate()                    # 오래 안 보이다 나타난 손 = 다음 사람일 수 있음
        self.t_last = t
        self.seen = True
        self.pinch_m = obs.pinch_m
        self.openness = obs.openness

        if self.size0 is None:
            self._calib.append(obs.size)
            if len(self._calib) >= C.CV_CALIB_FRAMES:
                self.size0 = statistics.median(self._calib)
                self.f_s.reset()

        u = self.f_u(obs.u, t)
        v = self.f_v(obs.v, t)
        s_raw = None if self.size0 is None else obs.size / self.size0
        s = None if s_raw is None else self.f_s(s_raw, t)

        # 잡기 / 놓기
        x, close_at, open_at = self.grip_signal(obs)
        if self.grip < 0.5 and x < close_at:
            self.grip = 1.0
            self._hold_until = t + C.CV_GRIP_HOLD_S
        elif self.grip > 0.5 and x > open_at:
            if self._open_since is None:
                self._open_since = t
            if t - self._open_since >= C.CV_GRIP_OPEN_CONFIRM_S - 1e-9:   # 한 순간 튄 값으로 놓치지 않게
                self.grip = 0.0
                self._hold_until = t + C.CV_GRIP_HOLD_S
        if not (self.grip > 0.5 and x > open_at):
            self._open_since = None

        # 손 모양이 바뀌는 중(중간 값)이거나 막 바뀌었으면 목표를 멈춰 둠
        changing = close_at <= x <= open_at or (self._hold_until is not None and t < self._hold_until)
        if not changing:
            self._hold_start = None
        elif self._hold_start is None:
            self._hold_start = t
        was_holding = self.holding
        self.holding = changing and t - self._hold_start <= C.CV_GRIP_HOLD_MAX_S
        if self.holding:
            if s_raw is not None:
                self._hold_sizes.append(s_raw)
            self._stop_predict()                  # 멈춰 둔 동안은 앞을 내다보지 않음
            return
        if was_holding and s_raw is not None and self._hold_sizes:
            # 손 모양이 바뀌어 손 크기가 달라 보여도 멈췄던 거리에서 이어지게.
            # 필터는 바뀐 손 크기에서 새로 시작 (안 그러면 필터가 천천히 따라오면서 거리가 밀림)
            self.f_s.reset()
            s = self.f_s(statistics.median(self._hold_sizes[-4:]), t)
            self._size_off = 1 + (self._raw_r - C.CV_R_MID) / self.r_gain - s
        self._hold_sizes = []

        yaw = math.radians(_map(u, C.CV_U_RANGE, C.CV_YAW_RANGE_DEG))
        z = hand_z(v)
        if s is None:
            r = self.want[1]                      # 기준 크기를 정하는 동안은 거리 유지
        else:
            r = min(C.CV_R_RANGE[1], max(C.CV_R_RANGE[0],
                                          C.CV_R_MID + self.r_gain * (s + self._size_off - 1)))
        self._raw_r = r
        r2, z2, moved = self.reach.nearest(r, z)  # 갈 수 없는 곳이면 가장 가까운 곳으로
        self.edge = moved and math.hypot(r2 - r, z2 - z) > EDGE_M
        want = [yaw, r2, z2]
        if s is None:
            self._stop_predict()                  # 기준 크기를 정하는 중
        elif self._t_want is not None and t > self._t_want:
            dt = t - self._t_want
            a = 1.0 - math.exp(-2 * math.pi * C.CV_PREDICT_VEL_HZ * dt)
            for i in range(3):
                self.vel[i] += a * ((want[i] - self.want[i]) / dt - self.vel[i])
            self._peak = max(self._speed(want[1]), self._peak * math.exp(-dt / C.CV_PREDICT_PEAK_TAU_S))
            self._t_want = t
        else:
            self._t_want = t
        self.want = want
        self._since = 0.0

    # ----- 제어 주기마다 -----
    def step(self, dt):
        """목표를 손이 가리키는 위치 쪽으로 속도 제한을 두고 옮기고 (x, y, z)를 돌려줌."""
        goal = self.assisted(self.predicted(dt))
        # 멈춤 구간: 목표가 정해진 점에서 CV_STILL_DEADBAND_M 넘게 멀어질 때만 따라감 (끈으로 끄는 것처럼)
        st = self._still
        d = [(goal[0] - st[0]) * max(goal[1], 0.05), goal[1] - st[1], goal[2] - st[2]]
        n = math.sqrt(sum(x * x for x in d))
        if n > C.CV_STILL_DEADBAND_M:
            f = (n - C.CV_STILL_DEADBAND_M) / n
            st[0] += (goal[0] - st[0]) * f
            st[1] += d[1] * f
            st[2] += d[2] * f
        for i, k in enumerate(("yaw", "r", "z")):
            vmax = C.CV_RATE[k] * self.speed
            if C.CV_EASE_S > 0 and C.CV_EASE_FREE < 1:
                self.cur[i], self.cur_vel[i] = ease_axis(self.cur[i], self.cur_vel[i], st[i], vmax, dt)
            else:                                  # 최고 속도로 바로 출발, 바로 멈춤
                lim = vmax * dt
                self.cur[i] += max(-lim, min(lim, st[i] - self.cur[i]))
                self.cur_vel[i] = 0.0
        # 가는 길이 갈 수 없는 영역을 살짝 지나갈 때도 가장자리를 따라가게
        self.cur[1], self.cur[2], _ = self.reach.nearest(self.cur[1], self.cur[2])
        yaw, r, z = self.cur
        return r * math.cos(yaw), r * math.sin(yaw), z

    def predicted(self, dt=0.0):
        """손 인식이 늦는 만큼 손이 움직이는 방향으로 앞을 내다본 목표 (회전, 거리, 높이)."""
        self._since += dt
        gap = C.CV_PREDICT_GAP_S
        fade = 1.0 if self._since <= gap else (max(0.0, 1.0 - (self._since - gap) / gap) if gap > 0 else 0.0)
        ahead = min(C.CV_PREDICT_S + min(self._since, gap), C.CV_PREDICT_AHEAD_MAX_S) * fade
        if C.CV_PREDICT_S <= 0 or ahead <= 0:
            return list(self.want)
        # 느리게 움직일 때(가만히 있을 때 떨림 포함)는 앞을 덜 봄
        v0 = C.CV_PREDICT_MIN_SPEED
        speed = self._speed(self.want[1])
        ahead *= min(1.0, max(0.0, (speed - v0) / v0)) if v0 > 0 else 1.0
        # 손이 멈추는 중이면 (조금 전보다 느려짐) 앞을 덜 봐서 목표를 지나치지 않게
        if self._peak > 1e-6:
            ahead *= min(1.0, speed / self._peak) ** C.CV_PREDICT_DECEL_POW
        g = []
        for i, k in enumerate(("yaw", "r", "z")):
            m = C.CV_PREDICT_MAX[k]
            g.append(self.want[i] + max(-m, min(m, self.vel[i] * ahead)))
        g[1], g[2], _ = self.reach.nearest(g[1], g[2])
        return g

    def assisted(self, g):
        """맞추기 보조: 자리 가까이에서는 손 움직임을 덜 반영해서 자리 쪽으로 끌려가게 (회전, 거리만)."""
        self.locked = None
        if not self.assist:
            return g
        x, y = g[1] * math.cos(g[0]), g[1] * math.sin(g[0])
        best = None
        for i, (yaw, r) in enumerate(self.slots):
            sx, sy = r * math.cos(yaw), r * math.sin(yaw)
            d = math.hypot(x - sx, y - sy)
            if d < C.CV_ASSIST_R_M and (best is None or d < best[0]):
                best = (d, i, sx, sy)
        if best is None:
            return g
        d, i, sx, sy = best
        lo, hi = C.CV_ASSIST_FAST
        hs = math.hypot(self.vel[0] * g[1], self.vel[1])        # 가로 속도만 (블록을 내리는 동안은 보조 유지)
        w = 1.0 - smoothstep((hs - lo) / max(hi - lo, 1e-6))     # 옆으로 빨리 움직이면 보조 끔
        if w <= 0:
            return g
        r_in = C.CV_ASSIST_LOCK_M
        k = smoothstep((d - r_in) / max(C.CV_ASSIST_R_M - r_in, 1e-6))   # 0 = 자리에 딱, 1 = 손 그대로
        k = w * k + (1 - w)
        self.locked = i if k < 0.5 else None
        nx, ny = sx + (x - sx) * k, sy + (y - sy) * k
        return [math.atan2(ny, nx), math.hypot(nx, ny), g[2]]

    def _speed(self, r):
        return math.sqrt((self.vel[0] * r) ** 2 + self.vel[1] ** 2 + self.vel[2] ** 2)

    def home(self):
        self._stop_predict()
        self.want = list(to_cyl(*HOME_TARGET))
        self._raw_r = self.want[1]
        self.edge = False
