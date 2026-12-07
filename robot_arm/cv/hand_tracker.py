"""웹캠 영상에서 손을 찾아 로봇 조종에 필요한 값만 뽑아냅니다 (MediaPipe Hand Landmarker).

HandObs (한 프레임의 손 관측값)
  u, v    : 손바닥 중심의 화면 위치 (0~1, 왼쪽 위가 0,0)
  size    : 손바닥 크기 (화면 폭 대비). 카메라에 가까울수록 커짐 -> 앞뒤 거리 추정에 사용
  pinch_m : 엄지 끝과 검지 끝 사이의 실제 거리 (m, MediaPipe의 손 3D 좌표 기준)
            화면에서 잰 거리와 달리 손 각도나 카메라 거리에 덜 민감함
  openness: 손 펴짐. 네 손가락 끝~손목 거리의 평균 / 손바닥 길이(손목~가운데 손가락 뿌리), 3D 좌표 기준
            편 손 약 1.75, 주먹 약 0.8 (MediaPipe 예제 사진으로 잰 값)
  points  : 21개 관절의 화면 위치 (그림 그리기용)

손바닥 중심과 크기는 손목과 손가락 뿌리 관절(손바닥 관절)만 써서 계산합니다.
그래서 엄지와 검지로 집는 동작을 해도 로봇 목표 위치가 거의 흔들리지 않습니다.

손 인식 모델(hand_landmarker.task, 약 8MB)은 처음 실행할 때 cv/models 폴더에 자동으로 받습니다.
"""
import os
import urllib.request
from dataclasses import dataclass

import cv2
import numpy as np

MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
             "hand_landmarker/float16/latest/hand_landmarker.task")
MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "hand_landmarker.task")

PALM = (0, 5, 9, 13, 17)          # 손목 + 네 손가락 뿌리
THUMB_TIP, INDEX_TIP = 4, 8
FINGER_TIPS = (8, 12, 16, 20)     # 검지, 중지, 약지, 새끼 끝
HAND_CONNECTIONS = ((0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
                    (5, 9), (9, 10), (10, 11), (11, 12), (9, 13), (13, 14), (14, 15), (15, 16),
                    (13, 17), (17, 18), (18, 19), (19, 20), (0, 17))


@dataclass
class HandObs:
    u: float
    v: float
    size: float
    pinch_m: float
    points: np.ndarray = None     # (21, 2), 화면 정규화 좌표. 가짜 손이면 None
    openness: float = None


def ensure_model(path=MODEL_PATH):
    """손 인식 모델 파일이 없으면 내려받음."""
    if os.path.exists(path):
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    print(f"손 인식 모델을 내려받는 중... ({MODEL_URL})")
    tmp = path + ".part"
    try:
        urllib.request.urlretrieve(MODEL_URL, tmp)
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"모델을 내려받지 못했습니다: {e}\n"
                         f"브라우저로 위 주소의 파일을 받아서 다음 위치에 두세요:\n  {path}")
    os.replace(tmp, path)
    return path


class HandTracker:
    def __init__(self, model_path=None):
        os.environ.setdefault("GLOG_minloglevel", "2")      # MediaPipe 로그 줄이기
        import mediapipe as mp
        from mediapipe.tasks.python import vision
        from mediapipe.tasks.python.core.base_options import BaseOptions

        self._mp = mp
        with open(ensure_model(model_path or MODEL_PATH), "rb") as f:
            model = f.read()        # 파일 경로 대신 내용을 넘김 (경로에 한글이 있어도 되게)
        opts = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_buffer=model),
            running_mode=vision.RunningMode.VIDEO,
            num_hands=1,
            min_hand_detection_confidence=0.5,
            min_hand_presence_confidence=0.5,
            min_tracking_confidence=0.5,
        )
        self._lm = vision.HandLandmarker.create_from_options(opts)
        self._last_ms = -1

    def process(self, frame_bgr, t_sec):
        """BGR 영상 한 장 -> HandObs, 손이 없으면 None."""
        h, w = frame_bgr.shape[:2]
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        img = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        ms = max(int(t_sec * 1000), self._last_ms + 1)      # 시간은 계속 늘어나야 함
        self._last_ms = ms
        res = self._lm.detect_for_video(img, ms)
        if not res.hand_landmarks:
            return None
        pts = np.array([(p.x, p.y) for p in res.hand_landmarks[0]], dtype=float)
        world = np.array([(p.x, p.y, p.z) for p in res.hand_world_landmarks[0]], dtype=float)
        u, v = pts[list(PALM)].mean(axis=0)

        def dist(a, b):     # 세로 좌표에 h/w를 곱해 가로세로 비율을 맞춘 거리
            return float(np.hypot(pts[a, 0] - pts[b, 0], (pts[a, 1] - pts[b, 1]) * h / w))

        size = 0.5 * (dist(0, 9) + dist(5, 17))
        pinch = float(np.linalg.norm(world[THUMB_TIP] - world[INDEX_TIP]))
        palm = max(float(np.linalg.norm(world[9] - world[0])), 1e-6)
        openness = float(np.mean([np.linalg.norm(world[k] - world[0]) for k in FINGER_TIPS])) / palm
        return HandObs(float(u), float(v), size, pinch, pts, openness)

    def close(self):
        if self._lm is not None:
            self._lm.close()
            self._lm = None


def draw_hand(img, obs, closed):
    """카메라 화면에 손 관절과 손바닥 중심, 집기 상태를 그림."""
    h, w = img.shape[:2]
    if obs.points is not None:
        p = (obs.points * (w, h)).astype(int)
        for a, b in HAND_CONNECTIONS:
            cv2.line(img, tuple(p[a]), tuple(p[b]), (80, 220, 80), 2, cv2.LINE_AA)
        for q in p:
            cv2.circle(img, tuple(q), 3, (255, 255, 255), -1, cv2.LINE_AA)
        color = (60, 60, 255) if closed else (200, 200, 200)
        cv2.line(img, tuple(p[THUMB_TIP]), tuple(p[INDEX_TIP]), color, 3, cv2.LINE_AA)
    c = (int(obs.u * w), int(obs.v * h))
    cv2.circle(img, c, 10, (0, 220, 255), 2, cv2.LINE_AA)
    cv2.circle(img, c, 3, (0, 220, 255), -1, cv2.LINE_AA)
