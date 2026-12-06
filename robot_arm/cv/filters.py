"""손 떨림을 줄이는 필터 (One Euro Filter, Casiez 2012).

천천히 움직일 때는 강하게 다듬어서 떨림을 없애고,
빨리 움직일 때는 약하게 다듬어서 늦게 따라오지 않게 합니다.
  min_cutoff : 가만히 있을 때의 차단 주파수 (Hz). 낮을수록 떨림이 줄지만 늦게 따라옴
  beta       : 움직이는 속도에 따라 차단 주파수를 올리는 정도. 클수록 빠른 움직임에 덜 늦음
"""
import math


class OneEuro:
    def __init__(self, min_cutoff=1.0, beta=0.0, d_cutoff=1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.reset()

    def reset(self):
        self.t = None
        self.x = None
        self.dx = 0.0

    @staticmethod
    def _alpha(cutoff, dt):
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x, t):
        if self.t is None:
            self.t, self.x, self.dx = t, x, 0.0
            return x
        dt = t - self.t
        if dt <= 0:
            return self.x
        self.t = t
        dx = (x - self.x) / dt
        self.dx += self._alpha(self.d_cutoff, dt) * (dx - self.dx)
        cutoff = self.min_cutoff + self.beta * abs(self.dx)
        self.x += self._alpha(cutoff, dt) * (x - self.x)
        return self.x
