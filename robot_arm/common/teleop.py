"""조종기: 손(또는 키보드)이 정한 목표 위치 -> 서보 6개 펄스.

입력이 키보드든 웹캠 손 추적이든 이 클래스에 "잡는 지점 목표 위치"와 "집기"만 넣으면 됩니다.
  - 바닥 보호: 잡는 지점이 MIN_GRIP_Z 아래로 내려가지 않음
  - 도달 불가: 가능한 가장 가까운 자세로 멈추고 status에 이유 표시
  - 손목 상하: 그리퍼가 항상 수평(또는 수직)이 되도록 자동 계산 (수평 모드는 20cm 위에서 살짝 들림, K.carry_phi)
  - 손목 회전: 0으로 고정 (블록이 기울지 않게)
"""
import math

from . import config as C
from . import kinematics as K
from . import servo_map as S

HOME_TARGET = (0.26, 0.0, 0.12)   # 대기 자세 (작업 범위 안쪽)


class Teleop:
    def __init__(self):
        self.target = list(HOME_TARGET)
        self.phi = K.HORIZONTAL
        self.grip = 0.0               # 0 열림 ~ 1 닫힘
        self.q = K.ik(*self.target, self.grip_phi()).q
        self.ok = True
        self.reason = ""

    # ----- 입력 -----
    def set_target(self, x, y, z):
        self.target = [x, y, max(z, C.MIN_GRIP_Z)]

    def move(self, dx=0.0, dy=0.0, dz=0.0):
        x, y, z = self.target
        self.set_target(x + dx, y + dy, z + dz)

    def toggle_phi(self):
        self.phi = K.DOWN if self.phi == K.HORIZONTAL else K.HORIZONTAL

    def home(self):
        self.target = list(HOME_TARGET)
        self.phi = K.HORIZONTAL

    # ----- 출력 -----
    def grip_phi(self):
        """지금 목표에서 쓸 그리퍼 방향 (수평 모드는 높은 곳에서 살짝 들림)."""
        return K.carry_phi(self.target[2]) if self.phi == K.HORIZONTAL else self.phi

    def solve(self):
        res = K.ik(*self.target, self.grip_phi(), q_prev=self.q)
        self.q, self.ok, self.reason = res.q, res.ok, res.reason
        if not res.ok:
            # 도달 불가 시 목표를 실제로 갈 수 있는 위치로 끌어와서
            # 손을 되돌렸을 때 바로 따라오게 함
            (x, y, z), _ = K.fk(self.q)
            self.target = [x, y, max(z, C.MIN_GRIP_Z)]
        return self.us()

    def us(self):
        q5 = list(self.q) + [0.0]          # wrist_roll 고정
        return S.joints_to_us(q5, self.grip)

    def status(self):
        x, y, z = self.target
        return dict(
            target_cm=(x * 100, y * 100, z * 100),
            joints_deg=[math.degrees(a) for a in self.q],
            mode="HORIZONTAL" if self.phi == K.HORIZONTAL else "DOWN",
            grip=self.grip, ok=self.ok, reason=self.reason,
        )
