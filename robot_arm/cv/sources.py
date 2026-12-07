"""손 관측값을 만들어 주는 입력들.

  TrackedCamera : 웹캠(또는 영상 파일)에서 프레임을 계속 읽고 손을 찾는 백그라운드 스레드
  FakeHand      : 웹캠 없이 시험하는 가짜 손. 자동 쌓기와 같은 경로를 손이 움직인 것처럼 흉내 냄
                  (손 인식 떨림과 지연도 흉내 내서, 필터 -> 목표 변환 -> 로봇 전체를 시험)

둘 다 poll(t) -> (번호, 화면, 손 관측값 또는 None, 관측 시각)을 돌려줍니다.
번호가 바뀌었을 때만 새 프레임입니다.
"""
import math
import random
import sys
import threading
import time

import cv2

from common import config as C
from common.teleop import HOME_TARGET
from common.workspace import to_cyl
from cv.hand_mapping import hand_for
from cv.hand_tracker import HandObs, HandTracker


class CameraError(RuntimeError):
    """웹캠을 열 수 없거나 화면이 안 들어옴 (다른 번호의 웹캠을 시도해 볼 만한 오류)."""


class TrackedCamera(threading.Thread):
    def __init__(self, camera=0, video=None, size=C.CV_FRAME_SIZE, mirror=C.CV_MIRROR):
        super().__init__(daemon=True)
        self.camera, self.video, self.size, self.mirror = camera, video, size, mirror
        self.lock = threading.Lock()
        self.latest = (-1, None, None, 0.0)
        self.fps = 0.0
        self.error = None
        self.ended = False
        self.running = True
        self.ready = threading.Event()

    def _open(self):
        if self.video:
            return cv2.VideoCapture(self.video)
        cap = None
        if sys.platform.startswith("win"):
            cap = cv2.VideoCapture(self.camera, cv2.CAP_DSHOW)     # 윈도우에서 훨씬 빨리 열림
            if not cap.isOpened():
                cap.release()
                cap = None
        if cap is None:
            cap = cv2.VideoCapture(self.camera)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.size[0])
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.size[1])
        cap.set(cv2.CAP_PROP_FPS, 30)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)                        # 오래된 프레임이 쌓이지 않게
        return cap

    def _first_frame(self, cap, timeout=3.0):
        """웹캠이 열려도 화면이 안 들어오는 경우가 있어서 (다른 프로그램이 사용 중 등) 확인."""
        t_end = time.perf_counter() + timeout
        while time.perf_counter() < t_end:
            ok, _ = cap.read()
            if ok:
                return True
            time.sleep(0.05)
        return False

    def run(self):
        cap = None
        try:
            cap = self._open()
            what = f"영상 파일 {self.video}" if self.video else f"{self.camera}번 웹캠"
            if not cap.isOpened():
                raise CameraError(f"{what}을(를) 열 수 없습니다.")
            if not self.video and not self._first_frame(cap):
                raise CameraError(f"{what}에서 화면이 들어오지 않습니다.")
            tracker = HandTracker()
        except BaseException as e:  # noqa: BLE001
            if cap is not None:
                cap.release()
            self.error = e
            self.ready.set()
            return
        self.ready.set()
        video_fps = cap.get(cv2.CAP_PROP_FPS) if self.video else 0
        if not video_fps or video_fps > 120:
            video_fps = 30.0
        seq = 0
        t_start = time.perf_counter()
        t_prev = None
        try:
            while self.running:
                ok, frame = cap.read()
                if not ok:
                    if self.video:
                        self.ended = True
                        break
                    time.sleep(0.01)
                    continue
                if self.video:       # 영상은 원래 속도로 재생
                    wait = t_start + seq / video_fps - time.perf_counter()
                    if wait > 0:
                        time.sleep(wait)
                if frame.shape[1] > self.size[0]:                  # 큰 화면은 줄여서 빠르게
                    h = round(frame.shape[0] * self.size[0] / frame.shape[1])
                    frame = cv2.resize(frame, (self.size[0], h), interpolation=cv2.INTER_AREA)
                if self.mirror:
                    frame = cv2.flip(frame, 1)
                t = time.perf_counter()
                obs = tracker.process(frame, t)
                if t_prev is not None:
                    self.fps += 0.1 * (1.0 / max(t - t_prev, 1e-3) - self.fps)
                t_prev = t
                seq += 1
                with self.lock:
                    self.latest = (seq, frame, obs, t)
        finally:
            tracker.close()
            cap.release()

    def poll(self, t=None):
        with self.lock:
            return self.latest

    def stop(self):
        self.running = False
        self.join(timeout=2.0)


class FakeHand:
    FPS = 30.0            # 가짜 카메라 프레임 수
    LATENCY = 0.05        # 카메라 + 손 인식 지연 (s)
    NOISE_UV = 0.002      # 화면 위치 떨림 (화면 폭의 0.2%)
    NOISE_SIZE = 0.01     # 손 크기 떨림 (1%)
    HAND_SPEED = 0.25     # 손 이동 속도 (m/s, 로봇 목표 기준)
    SIZE0 = 0.12          # 가짜 손의 기준 크기
    OPEN_M, PINCH_M = 0.07, 0.015
    OPEN_RATIO, FIST_RATIO = 1.75, 0.85   # 손 펴짐: 편 손 / 주먹
    NOISE_OPEN = 0.03

    def __init__(self, layers, seed=0, gain=C.CV_R_GAIN):
        from sim import auto_stack          # 자동 쌓기와 같은 경로 사용
        self.rng = random.Random(seed)
        self.gain = gain                    # 손 매핑과 같은 거리 감도로 손 크기를 만듦
        cur = to_cyl(*HOME_TARGET)
        pinch = self.OPEN_M
        t = 0.0
        keys = [(t, *cur, pinch)]
        t += 2.0                            # 처음 2초는 가만히 (기준 손 크기 정하는 시간)
        keys.append((t, *cur, pinch))
        for kind, val in auto_stack.plan(layers):
            if kind == "move":
                nxt = to_cyl(*val)
                dist = math.hypot(math.hypot(nxt[1] - cur[1], nxt[2] - cur[2]),
                                  max(nxt[1], cur[1]) * (nxt[0] - cur[0]))
                t += max(0.4, dist / self.HAND_SPEED)
                keys.append((t, *nxt, pinch))
                cur = nxt
                t += 0.3                    # 도착해서 잠깐 멈춤
                keys.append((t, *cur, pinch))
            elif kind == "grip":
                pinch = self.PINCH_M if val > 0.5 else self.OPEN_M
                t += 0.3
                keys.append((t, *cur, pinch))
            elif kind == "wait":
                t += val
                keys.append((t, *cur, pinch))
        self.keys = keys
        self.duration = t + 1.0
        self.seq = -1
        self.latest = (-1, None, None, 0.0)
        self.fps = self.FPS
        self.error = None
        self.ended = False

    def pose(self, t):
        keys = self.keys
        if t <= keys[0][0]:
            return keys[0][1:]
        for a, b in zip(keys, keys[1:]):
            if t <= b[0]:
                f = (t - a[0]) / max(b[0] - a[0], 1e-9)
                f = f * f * f * (10 - 15 * f + 6 * f * f)     # 사람 손처럼 부드럽게 (minimum jerk)
                return tuple(x + (y - x) * f for x, y in zip(a[1:], b[1:]))
        return keys[-1][1:]

    def poll(self, t):
        k = int(t * self.FPS)
        if k != self.seq:
            self.seq = k
            t_obs = k / self.FPS
            yaw, r, z, pinch = self.pose(t_obs - self.LATENCY)
            u, v, size = hand_for(yaw, r, z, self.SIZE0, self.gain)
            g = self.rng.gauss
            f = (pinch - self.PINCH_M) / (self.OPEN_M - self.PINCH_M)     # 0 = 쥠, 1 = 폄
            openness = self.FIST_RATIO + f * (self.OPEN_RATIO - self.FIST_RATIO)
            obs = HandObs(u + g(0, self.NOISE_UV), v + g(0, self.NOISE_UV),
                          size * (1 + g(0, self.NOISE_SIZE)), pinch,
                          openness=openness + g(0, self.NOISE_OPEN))
            self.latest = (k, None, obs, t_obs)
            self.ended = t > self.duration
        return self.latest

    def stop(self):
        pass
