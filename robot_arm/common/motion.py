"""동작 다듬기 (S-커브에 가까운 사다리꼴 속도 제한).

아두이노 펌웨어에서 그대로 C++로 옮길 로직입니다. 시뮬레이션에서는 이 클래스가
"아두이노 역할"을 해서, 시뮬레이션에서 맞춘 설정을 실제 로봇에 그대로 쓸 수 있습니다.

목표 펄스로 바로 점프하지 않고
  - 최대 속도(us/s)와 최대 가속도(us/s^2)를 넘지 않게 움직이고
  - 목표에 다가가면 미리 감속해서 지나치지 않게(오버슈트 없이) 멈춥니다.
"""
import math

from . import config as C

# 아두이노는 float, PC는 double로 계산해서 "딱 경계"인 값(예: 남은 거리 = 한 주기 이동 거리)에서
# 반올림 때문에 서로 다른 쪽으로 갈 수 있음. 경계에 이만큼 여유를 줘서 양쪽이 같은 쪽으로 가게 함.
TIE_EPS = 1e-3


class AxisShaper:
    def __init__(self, start_us, max_vel=C.SHAPER_MAX_VEL_US, max_acc=C.SHAPER_MAX_ACC_US,
                 snap=C.SHAPER_SNAP_US, eps=TIE_EPS):
        self.pos = float(start_us)
        self.vel = 0.0
        self.max_vel = max_vel
        self.max_acc = max_acc
        self.snap = snap
        self.eps = eps            # 경계 여유 (펌웨어와 같은 us 단위는 TIE_EPS. m, rad 단위로 쓸 때는 더 작게)

    def update(self, target_us, dt):
        err = target_us - self.pos
        if abs(err) <= self.snap + self.eps and abs(self.vel) <= self.max_acc * dt + self.eps:
            self.pos, self.vel = float(target_us), 0.0
            return self.pos
        # 남은 거리 안에서 멈출 수 있는 최대 속도
        v_stop = math.sqrt(2.0 * self.max_acc * abs(err))
        v_des = math.copysign(min(self.max_vel, v_stop), err)
        dv = self.max_acc * dt
        self.vel = min(max(v_des, self.vel - dv), self.vel + dv)
        step = self.vel * dt
        if abs(step) >= abs(err) - self.eps:   # 목표를 넘어가지 않게
            step, self.vel = err, 0.0
        self.pos += step
        return self.pos


class MotionShaper:
    """6축 묶음."""

    def __init__(self, start_us):
        self.axes = [AxisShaper(u) for u in start_us]

    def update(self, target_us, dt=1.0 / C.CONTROL_HZ):
        return [ax.update(t, dt) for ax, t in zip(self.axes, target_us)]
