"""위 카메라 (태블릿)로 바닥의 블록 위치 찾기.

흰 종이 위의 나무색 블록을 색으로 찾습니다.
  1. 맞추기 (sim/top_setup.py, 처음 한 번): 로봇이 바닥 5곳을 가리키면 손가락 사이에 블록을 놓고,
     로봇이 비킨 뒤 화면에서 블록 윗면 가운데를 클릭 -> 화면 위치와 로봇 위치의 관계(호모그래피)와 블록 색을 배움
  2. 카메라 화면을 "위에서 본 지도"로 펴고 (블록 윗면 높이 기준), 블록 색인 네모난 덩어리를 블록으로 봄
  3. 덩어리의 가운데를 블록 위치로 봄 (시뮬레이션 시험: 비스듬한 카메라에서도 평균 오차 0.3~0.6cm.
     옆면 때문에 길어지는 것을 고치는 계산은 오히려 오차가 커져서 안 씀)
  4. 블록은 기억해 둠: 팔에 가려져도 그대로, 그 자리가 빈 종이로 보여야 지움
  카메라 위치는 대략 추정해서, 그리퍼가 들고 있는 블록이 화면 어디에 보일지 계산하는 데만 씀

좌표: 로봇 기준 cm. x = 앞, y = 왼쪽, 베이스 회전축이 (0, 0).
지도 그림: 위쪽 = 로봇 앞, 왼쪽 = 로봇 왼쪽 (로봇 뒤에서 내려다본 모습).
"""
import json
import math
import os
import threading
import time

# 태블릿 연결이 끊겼을 때 콘솔에 나오는 영상 라이브러리 경고 끄기 (상태는 카메라 창에 나옴)
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from common import config as C  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CALIB_PATH = os.path.join(ROOT, C.TOP_CALIB_FILE)
BLOCK_CM = C.BLOCK * 100
TOP_H_CM = BLOCK_CM                      # 맞추기 클릭 = 블록 윗면 -> 지도는 이 높이의 평면 기준

# 블록 색 비교: 색상(hue)이 비슷하고 + 밝기가 배운 윗면 밝기와 비슷하면 블록 윗면
#   진하기(chroma)는 조명에 따라 많이 달라져서 최소값만 봄. 옆면은 색상은 같지만 어두워서 밝기로 빠짐
#   (옆면까지 넣으면 덩어리가 카메라 쪽으로 길어져서 위치가 틀어짐)
HUE_STD_FLOOR = 6.0                      # 배운 색상 흩어짐의 최소값 (도)
L_STD_FLOOR = 12.0                       # 배운 밝기 흩어짐의 최소값 (OpenCV 8비트 Lab)
L_TOL_SCALE = 1.5                        # 밝기는 색상보다 이만큼 더 넉넉히


def _hue_chroma(lab):
    a = lab[..., 1] - 128.0
    b = lab[..., 2] - 128.0
    return np.degrees(np.arctan2(b, a)), np.hypot(a, b)


def _learn_hue(samples):
    """Lab 샘플들 -> (색상 평균 도, 색상 흩어짐 도)."""
    hue, chroma = _hue_chroma(np.asarray(samples, float))
    keep = chroma >= 6
    if keep.sum() >= 10:
        hue = hue[keep]
    r = np.radians(hue)
    mean = math.degrees(math.atan2(np.sin(r).mean(), np.cos(r).mean()))
    dev = np.abs((hue - mean + 180) % 360 - 180)
    return float(mean), float(np.median(dev) * 1.4826)


# ---------------------------------------------------------------------------
# 카메라 입력
# ---------------------------------------------------------------------------
def parse_source(src):
    """'1' -> 카메라 1번, '192.168.0.10' -> http://192.168.0.10:8080/video.
    앱 화면에 나오는 'http://192.168.0.10:8080' 을 그대로 써도 /video 를 붙임. 다른 주소는 그대로."""
    s = str(src).strip()
    if s.isdigit():
        return int(s)
    if "://" not in s:
        host = s if ":" in s else f"{s}:{C.TOP_URL_PORT}"
        return f"http://{host}/video"
    scheme, rest = s.split("://", 1)
    if scheme.lower() in ("http", "https") and "/" not in rest.rstrip("/"):
        return f"{scheme}://{rest.rstrip('/')}/video"
    return s


class TopCam:
    """카메라나 앱 주소에서 계속 받아서 가장 최근 화면만 들고 있음 (따로 도는 스레드). 끊기면 다시 연결."""

    def __init__(self, src):
        self.src = parse_source(src)
        self.frame = None
        self.seq = 0
        self.t = 0.0
        self.status = "connecting"
        self._lock = threading.Lock()
        self._stop = False
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()

    def _open(self):
        if isinstance(self.src, int):
            cap = cv2.VideoCapture(self.src, cv2.CAP_DSHOW) if os.name == "nt" else cv2.VideoCapture(self.src)
        else:
            cap = cv2.VideoCapture(self.src, cv2.CAP_FFMPEG)      # 앱 주소 (MJPEG 스트림)
            if not cap.isOpened():
                cap = cv2.VideoCapture(self.src)
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except cv2.error:
            pass
        return cap

    def _run(self):
        cap = None
        while not self._stop:
            if cap is None or not cap.isOpened():
                cap = self._open()
                if not cap.isOpened():
                    self.status = f"cannot open {self.src}"
                    time.sleep(1.0)
                    continue
            ok, f = cap.read()
            if not ok or f is None:
                self.status = "no frame - reconnecting"
                cap.release()
                cap = None
                time.sleep(0.5)
                continue
            with self._lock:
                self.frame = f
                self.seq += 1
                self.t = time.perf_counter()
            self.status = "ok"
        if cap is not None:
            cap.release()

    def latest(self):
        with self._lock:
            return self.seq, self.frame

    def stop(self):
        self._stop = True


class SimTopCam:
    """시험용: 시뮬레이션 장면을 위(비스듬히)에서 찍는 가상 카메라. 화면은 호출한 스레드에서 그림."""

    def __init__(self, model, data, size=(640, 480), lookat=(0.17, 0.02, 0.0), distance=0.95,
                 azimuth=200.0, elevation=-58.0):
        import mujoco
        self._mj = mujoco
        self.model, self.data = model, data
        self.w, self.h = size
        self.renderer = mujoco.Renderer(model, self.h, self.w)
        self.cam = mujoco.MjvCamera()
        self.cam.lookat[:] = lookat
        self.cam.distance, self.cam.azimuth, self.cam.elevation = distance, azimuth, elevation
        self.seq = 0
        self.status = "ok"
        self._last = -1.0

    def latest(self, period=1.0 / C.TOP_FPS):
        now = time.perf_counter()
        if now - self._last >= period or self.seq == 0:
            self._last = now
            self.renderer.update_scene(self.data, self.cam)
            self.frame = self.renderer.render()[:, :, ::-1].copy()
            self.seq += 1
        return self.seq, self.frame

    def project(self, p):
        """3D 점 (m) -> 화면 픽셀 (시험에서 '사람이 클릭한 곳' 대신 씀)."""
        self.renderer.update_scene(self.data, self.cam)
        cams = self.renderer.scene.camera                  # 왼눈/오른눈 (사이 거리만큼 옆으로 벌어져 있음) -> 가운데
        pos = (np.array(cams[0].pos) + np.array(cams[1].pos)) / 2
        fwd, up = np.array(cams[0].forward), np.array(cams[0].up)
        right = np.cross(fwd, up)
        f = (self.h / 2) / math.tan(math.radians(self.model.vis.global_.fovy) / 2)
        d = np.asarray(p, float) - pos
        zc = d @ fwd
        return self.w / 2 + f * (d @ right) / zc, self.h / 2 - f * (d @ up) / zc

    def stop(self):
        pass


def sim_paper_scene(model):
    """시험용: 시뮬레이션 바닥을 흰 종이로, 블록을 나무색으로 (실제 부스와 비슷하게)."""
    import mujoco
    wood = (0.80, 0.62, 0.42, 1.0)
    for g in range(model.ngeom):
        name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_GEOM, g) or ""
        body = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, model.geom_bodyid[g]) or ""
        if name == "table":
            model.geom_matid[g] = -1
            model.geom_rgba[g] = (0.94, 0.94, 0.92, 1.0)
        elif name == "tower_mark" or name.startswith("tray_pad") or name == "tower_pad":
            model.geom_rgba[g] = (0.94, 0.94, 0.92, 0.0)
        elif body.startswith("block"):
            model.geom_rgba[g] = wood


# ---------------------------------------------------------------------------
# 맞추기 결과 + 블록 찾기
# ---------------------------------------------------------------------------
def _map_matrix():
    """로봇 좌표 (cm) -> 지도 픽셀."""
    s = C.TOP_MAP_PX_PER_CM
    x1, y1 = C.TOP_MAP_X_CM[1], C.TOP_MAP_Y_CM[1]
    return np.array([[0.0, -s, y1 * s],
                     [-s, 0.0, x1 * s],
                     [0.0, 0.0, 1.0]])


MAP_SIZE = (int(round((C.TOP_MAP_Y_CM[1] - C.TOP_MAP_Y_CM[0]) * C.TOP_MAP_PX_PER_CM)),
            int(round((C.TOP_MAP_X_CM[1] - C.TOP_MAP_X_CM[0]) * C.TOP_MAP_PX_PER_CM)))   # (가로, 세로)
A_MAP = _map_matrix()
A_INV = np.linalg.inv(A_MAP)


def table_to_map(x, y):
    u, v, w = A_MAP @ (x, y, 1.0)
    return u / w, v / w


def _map_grid_xy():
    """지도 각 픽셀의 로봇 좌표 (cm)."""
    w, h = MAP_SIZE
    u, v = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
    s = C.TOP_MAP_PX_PER_CM
    y = C.TOP_MAP_Y_CM[1] - u / s
    x = C.TOP_MAP_X_CM[1] - v / s
    return x, y


def _lab(img):
    return cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)


def estimate_camera(img_pts, table_pts, img_size, hfov_deg=C.TOP_CAM_HFOV_DEG):
    """카메라 위치 (cm, 로봇 좌표, 높이는 바닥 기준) 대략 추정. 실패하면 None.

    화각은 대략값이라 높이는 틀릴 수 있지만, 블록에서 본 카메라 '방향'은 거의 맞음 (그것만 씀).
    """
    w, h = img_size
    f = (w / 2) / math.tan(math.radians(hfov_deg) / 2)
    K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1]], float)
    obj = np.array([[x, y, TOP_H_CM] for x, y in table_pts], float)
    img = np.array(img_pts, float).reshape(-1, 1, 2)
    best = None
    for name in ("SOLVEPNP_SQPNP", "SOLVEPNP_ITERATIVE"):
        flag = getattr(cv2, name, None)
        if flag is None:
            continue
        try:
            ok, rvec, tvec = cv2.solvePnP(obj, img, K, None, flags=flag)
        except cv2.error:
            continue
        if not ok:
            continue
        R, _ = cv2.Rodrigues(rvec)
        cam = (-R.T @ tvec).ravel()
        if cam[2] < TOP_H_CM + 5:        # 바닥 아래 = 잘못 푼 것
            continue
        proj, _ = cv2.projectPoints(obj, rvec, tvec, K, None)
        err = float(np.abs(proj.reshape(-1, 2) - img.reshape(-1, 2)).mean())
        if best is None or err < best[0]:
            best = (err, cam)
    if best is None:
        return None
    return [float(v) for v in best[1]]


class TopModel:
    """맞추기 결과 (호모그래피, 블록 색, 카메라 위치)와 블록 찾기."""

    def __init__(self, H, img_size, color_mean, color_std, cam=None, paper=None,
                 color_tol=C.TOP_COLOR_TOL, min_chroma=C.TOP_MIN_CHROMA, points=None, hue=None, hue_std=None):
        self.H = np.array(H, float)                    # 화면 픽셀 -> 로봇 좌표 cm (블록 윗면 높이)
        self.img_size = tuple(int(v) for v in img_size)
        self.color_mean = np.array(color_mean, float)
        self.color_std = np.array(color_std, float)
        if hue is None:
            hue, hue_std = _learn_hue([self.color_mean])
        self.hue = float(hue)                          # 블록 색상 (도)
        self.hue_std = max(float(hue_std or 0.0), HUE_STD_FLOOR)
        self.cam = cam                                 # 카메라 위치 (cm) 또는 None
        self.paper = None if paper is None else np.array(paper, float)
        self.color_tol = float(color_tol)
        self.min_chroma = float(min_chroma)
        self.points = points or {}
        self.M = A_MAP @ self.H                        # 화면 픽셀 -> 지도 픽셀
        gx, gy = _map_grid_xy()
        r = np.hypot(gx, gy)
        self.search = ((r >= C.TOP_SEARCH_R_CM[0]) & (r <= C.TOP_SEARCH_R_CM[1])).astype(np.uint8)
        self.gx, self.gy = gx, gy
        self.last_map = None
        self.last_mask = None
        self.last_lab = None

    # ----- 만들기 / 저장 -----
    @classmethod
    def from_clicks(cls, img_pts, table_pts, frames, img_size):
        """클릭한 화면 위치들과 로봇이 가리킨 곳들로 맞추기. frames: 클릭할 때의 화면 (블록 색 배우기)."""
        src = np.array(img_pts, np.float64)
        dst = np.array(table_pts, np.float64)
        H, _ = cv2.findHomography(src, dst, 0)
        if H is None:
            raise ValueError("맞추기 계산 실패: 클릭한 점들이 한 줄에 있지 않은지 확인")
        Hinv = np.linalg.inv(H)
        samples = []
        half = BLOCK_CM * 0.3                           # 윗면 가운데 부분만 (가장자리 빼고)
        offs = np.linspace(-half, half, 7)
        for (x, y), frame in zip(table_pts, frames):
            pts = np.array([[x + dx, y + dy] for dx in offs for dy in offs], np.float64).reshape(-1, 1, 2)
            uv = cv2.perspectiveTransform(pts, Hinv).reshape(-1, 2)
            lab = _lab(frame)
            for u, v in uv:
                iu, iv = int(round(u)), int(round(v))
                if 0 <= iv < lab.shape[0] and 0 <= iu < lab.shape[1]:
                    samples.append(lab[iv, iu])
        if len(samples) < 20:
            raise ValueError("블록 색을 배울 수 없음: 클릭이 화면 밖인지 확인")
        s = np.array(samples)
        med = np.median(s, axis=0)
        mad = np.median(np.abs(s - med), axis=0) * 1.4826
        cam = estimate_camera(img_pts, table_pts, img_size)
        hue, hue_std = _learn_hue(s)
        m = cls(H, img_size, med, mad, cam=cam, hue=hue, hue_std=hue_std,
                points=dict(img=[list(map(float, p)) for p in img_pts],
                            table=[list(map(float, p)) for p in table_pts]))
        m.learn_paper(frames[-1], table_pts)
        return m

    def learn_paper(self, frame, block_xy):
        """종이 색 (블록이 없어진 자리를 알아보는 데 씀): 찾는 범위 안에서 블록 근처를 뺀 곳의 중간값."""
        lab = _lab(self.to_map(frame))
        keep = self.search.astype(bool).copy()
        for x, y in block_xy:
            keep &= np.hypot(self.gx - x, self.gy - y) > BLOCK_CM * 1.5
        if keep.sum() > 100:
            self.paper = np.median(lab[keep], axis=0)

    def to_dict(self):
        return dict(H=self.H.tolist(), img_size=list(self.img_size),
                    color_mean=self.color_mean.tolist(), color_std=self.color_std.tolist(),
                    cam=self.cam, paper=None if self.paper is None else self.paper.tolist(),
                    color_tol=self.color_tol, min_chroma=self.min_chroma, points=self.points,
                    hue=self.hue, hue_std=self.hue_std,
                    saved=time.strftime("%Y-%m-%d %H:%M:%S"))

    def save(self, path=CALIB_PATH):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=1)

    @classmethod
    def load(cls, path=CALIB_PATH):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return cls(d["H"], d["img_size"], d["color_mean"], d["color_std"], cam=d.get("cam"),
                   paper=d.get("paper"), color_tol=d.get("color_tol", C.TOP_COLOR_TOL),
                   min_chroma=d.get("min_chroma", C.TOP_MIN_CHROMA), points=d.get("points"),
                   hue=d.get("hue"), hue_std=d.get("hue_std"))

    # ----- 좌표 -----
    def to_map(self, frame):
        return cv2.warpPerspective(frame, self.M, MAP_SIZE, flags=cv2.INTER_LINEAR,
                                   borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))

    def table_to_img(self, x, y):
        p = cv2.perspectiveTransform(np.array([[[x, y]]], np.float64), np.linalg.inv(self.H))
        return float(p[0, 0, 0]), float(p[0, 0, 1])

    def seen_xy(self, x, y, z):
        """높이 z(cm)에 있는 점 (x, y)가 지도(블록 윗면 높이 평면)에서 보이는 곳 (카메라 원근)."""
        if self.cam is None:
            return x, y
        cx, cy, cz = self.cam
        if cz <= z + 1:
            return x, y
        k = (cz - TOP_H_CM) / (cz - z)
        return cx + (x - cx) * k, cy + (y - cy) * k

    # ----- 블록 찾기 -----
    def masks(self, lab):
        hue, chroma = _hue_chroma(lab)
        dh = np.abs((hue - self.hue + 180) % 360 - 180)
        l_tol = self.color_tol * max(self.color_std[0], L_STD_FLOOR) * L_TOL_SCALE
        block = ((dh < self.color_tol * self.hue_std) & (chroma >= self.min_chroma)
                 & (np.abs(lab[..., 0] - self.color_mean[0]) < l_tol))
        block = block.astype(np.uint8) & self.search
        block = cv2.morphologyEx(block, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        block = cv2.morphologyEx(block, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        return block

    def paper_like(self, lab):
        """빈 종이로 보이는 픽셀."""
        if self.paper is None:
            ref_l = 200.0
        else:
            ref_l = self.paper[0]
        chroma = np.hypot(lab[..., 1] - 128.0, lab[..., 2] - 128.0)
        return (np.abs(lab[..., 0] - ref_l) < 40) & (chroma < max(self.min_chroma, 8))

    def detect(self, frame):
        """화면 한 장 -> 블록 목록 [(x, y) cm]. 지도와 마스크는 last_map / last_mask 에 남김."""
        mp = self.to_map(frame)
        lab = _lab(mp)
        mask = self.masks(lab)
        self.last_map, self.last_mask, self.last_lab = mp, mask, lab
        n, labels, stats, cents = cv2.connectedComponentsWithStats(mask, connectivity=8)
        s = C.TOP_MAP_PX_PER_CM
        out = []
        for i in range(1, n):
            area_px = stats[i, cv2.CC_STAT_AREA]
            area = area_px / (s * s)
            if not (C.TOP_BLOCK_AREA_CM2[0] <= area <= C.TOP_BLOCK_AREA_CM2[1]):
                continue
            ys, xs = np.nonzero(labels == i)
            pts = np.stack([xs, ys], axis=1).astype(np.float32)
            (_, _), (rw, rh), _ = cv2.minAreaRect(pts)
            rw, rh = (rw + 1) / s, (rh + 1) / s
            if min(rw, rh) < C.TOP_BLOCK_SIDE_CM[0] or max(rw, rh) > C.TOP_BLOCK_SIDE_CM[1]:
                continue
            if area / max(rw * rh, 1e-6) < C.TOP_BLOCK_FILL:
                continue
            px = np.stack([self.gx[ys, xs], self.gy[ys, xs]], axis=1)       # 덩어리 픽셀의 로봇 좌표
            out.extend(self._split(px, area))
        return out

    @staticmethod
    def _center(px):
        """덩어리 -> 블록 가운데 (덩어리 픽셀의 평균)."""
        c = px.mean(axis=0)
        return float(c[0]), float(c[1])

    @classmethod
    def _split(cls, px, area):
        """붙어 있는 블록은 한 덩어리로 보임 -> 넓이로 몇 개인지 보고 나눔 (안 나누면 두 블록 사이를 가리킴)."""
        one = BLOCK_CM * BLOCK_CM
        n = 1 + sum(area >= k * one for k in C.TOP_SPLIT_AREA)
        if n == 1 or len(px) < n * 4:
            return [cls._center(px)]
        crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.01)
        _, lbl, _ = cv2.kmeans(px.astype(np.float32), n, None, crit, 3, cv2.KMEANS_PP_CENTERS)
        lbl = lbl.ravel()
        return [cls._center(px[lbl == j]) for j in range(n) if np.any(lbl == j)]

    def spot_state(self, x, y):
        """그 자리가 지금 'block' (블록 색), 'paper' (빈 종이), 'covered' (팔 등에 가려짐) 중 무엇인지."""
        if self.last_lab is None:
            return "covered"
        u, v = table_to_map(x, y)
        r = int(round(BLOCK_CM * 0.6 * C.TOP_MAP_PX_PER_CM))
        u0, u1 = int(u) - r, int(u) + r + 1
        v0, v1 = int(v) - r, int(v) + r + 1
        h, w = self.last_mask.shape
        if u1 <= 0 or v1 <= 0 or u0 >= w or v0 >= h:
            return "covered"
        sl = (slice(max(v0, 0), min(v1, h)), slice(max(u0, 0), min(u1, w)))
        if self.last_mask[sl].mean() > 0.25:
            return "block"
        if self.paper_like(self.last_lab[sl]).mean() > 0.6:
            return "paper"
        return "covered"


# ---------------------------------------------------------------------------
# 블록 기억
# ---------------------------------------------------------------------------
class BlockTracker:
    """찾은 블록을 기억: 몇 번 연속 보이면 인정, 팔에 가려져도 기억, 빈 종이가 되면 지움."""

    def __init__(self):
        self.blocks = []            # dict(x, y, hits, gone, ok)

    def update(self, dets, model, ignore=None, freeze=()):
        """dets: [(x, y)], ignore: (x, y, 반지름) 이 안의 블록은 안 봄 (그리퍼가 들고 있는 블록).
        freeze: [(x, y, 반지름)] 이 안의 블록은 보여도 위치를 안 고침 (그리퍼에 일부 가려져서 틀어진 위치를 따라가지 않게)."""
        if ignore is not None:
            ix, iy, ir = ignore
            dets = [d for d in dets if math.hypot(d[0] - ix, d[1] - iy) > ir]
        free = list(dets)
        for b in self.blocks:
            best, bd = None, C.TOP_MATCH_CM
            for d in free:
                dist = math.hypot(d[0] - b["x"], d[1] - b["y"])
                if dist < bd:
                    best, bd = d, dist
            if best is not None:
                free.remove(best)
                frozen = b["ok"] and any(math.hypot(b["x"] - fx, b["y"] - fy) < fr for fx, fy, fr in freeze)
                if not frozen:
                    b["x"] += (best[0] - b["x"]) * 0.5
                    b["y"] += (best[1] - b["y"]) * 0.5
                b["hits"] += 1
                b["gone"] = 0
                if b["hits"] >= C.TOP_CONFIRM_FRAMES:
                    b["ok"] = True
                continue
            if not b["ok"]:
                b["gone"] = C.TOP_GONE_FRAMES                  # 인정 전에 사라지면 바로 지움
                continue
            held = ignore is not None and math.hypot(b["x"] - ignore[0], b["y"] - ignore[1]) <= ignore[2]
            state = model.spot_state(b["x"], b["y"])
            if state == "paper" or held:
                b["gone"] += 1
            else:
                b["gone"] = 0                                  # 가려짐: 그대로 기억
        self.blocks = [b for b in self.blocks if b["gone"] < C.TOP_GONE_FRAMES]
        for d in free:
            self.blocks.append(dict(x=d[0], y=d[1], hits=1, gone=0, ok=C.TOP_CONFIRM_FRAMES <= 1))

    def confirmed(self):
        return [(b["x"], b["y"]) for b in self.blocks if b["ok"]]


def grip_zones(model, grip_xyz_cm, holding):
    """그리퍼 주변 -> (ignore, freeze) (BlockTracker.update 에 넘김).
    들고 있으면: 화면에서 그리퍼가 보이는 곳 주변의 블록은 무시 (들고 있는 블록).
    안 들고 있으면: 그리퍼 아래와 화면에서 그리퍼가 보이는 곳 주변의 블록은 위치를 안 고침 (일부 가려져서 틀어지니까)."""
    if grip_xyz_cm is None:
        return None, []
    gx, gy, gz = grip_xyz_cm
    sx, sy = model.seen_xy(gx, gy, gz)
    if holding:
        return (sx, sy, C.TOP_HOLD_IGNORE_CM), []
    return None, [(gx, gy, C.TOP_FREEZE_CM), (sx, sy, C.TOP_FREEZE_CM)]


class TopView:
    """카메라 + 맞추기 + 블록 기억을 묶음. 손 따라하기에서 제어 주기마다 poll() 호출."""

    def __init__(self, src, model=None, cam=None):
        self.model = model or TopModel.load()
        self.cam = cam or TopCam(src)
        self.tracker = BlockTracker()
        self.last_seq = -1
        self.last_t = 0.0
        self.new_t = None                   # 마지막으로 새 화면이 온 시각
        self.size_msg = None                # 화면 크기가 맞추기 때와 달라서 못 쓸 때의 안내
        self.warned_size = False
        self.was_holding = False
        self.release_xy = None              # 탑 위에서 블록을 놓은 곳 (멀어질 때까지 보조 안 함)

    def _fit_size(self, frame):
        """앱 해상도가 맞추기 때와 다르면: 가로세로 비율이 같으면 크기만 맞춰 씀, 다르면 못 씀 (None)."""
        h, w = frame.shape[:2]
        w0, h0 = self.model.img_size
        if (w, h) == (w0, h0):
            self.size_msg = None
            return frame
        same_ratio = abs(w / h - w0 / h0) < 0.02 * (w0 / h0)
        if not self.warned_size:
            self.warned_size = True
            if same_ratio:
                print(f"알림: 위 카메라 화면 {w}x{h}가 맞추기 때({w0}x{h0})와 달라서 크기를 맞춰 씁니다.")
            else:
                print(f"경고: 위 카메라 화면 {w}x{h}의 모양이 맞추기 때({w0}x{h0})와 다릅니다 (회전?). "
                      "앱 해상도/방향을 맞추기 때와 같게 하거나 top_setup을 다시 하세요. 그 전까지 보조 안 함.")
        if not same_ratio:
            self.size_msg = "picture size changed - redo top_setup"
            return None
        self.size_msg = None
        return cv2.resize(frame, (w0, h0), interpolation=cv2.INTER_AREA if w > w0 else cv2.INTER_LINEAR)

    def poll(self, grip_xyz_cm=None, holding=False):
        """새 화면이 있고 시간이 됐으면 블록 찾기. 바뀌었으면 True."""
        now = time.perf_counter()
        if now - self.last_t < 1.0 / C.TOP_FPS:
            return False
        seq, frame = self.cam.latest()
        if frame is None or seq == self.last_seq:
            return False
        self.last_seq, self.last_t, self.new_t = seq, now, now
        frame = self._fit_size(frame)
        if frame is None:
            return False
        dets = self.model.detect(frame)
        self.tracker.update(dets, self.model, *grip_zones(self.model, grip_xyz_cm, holding))
        return True

    def status(self):
        """'ok' 또는 화면에 띄울 짧은 영어 안내."""
        cam = getattr(self.cam, "status", "ok")
        if self.size_msg:
            return self.size_msg
        if self.new_t is None:
            return cam if cam != "ok" else "waiting for picture"
        if time.perf_counter() - self.new_t > C.TOP_STALE_S:
            return cam if cam != "ok" else "no new picture"
        return "ok"

    def blocks_cm(self):
        return self.tracker.confirmed()

    def slots(self):
        """맞추기 보조 자리 (회전 rad, 거리 m)."""
        return [(math.atan2(y, x), math.hypot(x, y) / 100) for x, y in self.blocks_cm()]

    def assist_slots(self, grip_xyz_cm, holding):
        """손 따라하기의 맞추기 보조 자리. 이럴 때는 없음 (손 그대로):
          - 블록을 들고 있을 때 (탑 위는 원근 때문에 위치가 틀어짐)
          - 바닥보다 높은 곳(탑 위)에서 블록을 놓은 직후: 그리퍼가 놓은 곳에서 멀어질 때까지
            (바로 옆으로 끌면 벌린 손가락이 탑을 칠 수 있음. 바닥에서 놓으면 그대로 보조 -> 놓쳐서 다시 잡기 편하게)
          - 위 카메라 화면이 안 올 때 (오래된 위치로 끌지 않게)"""
        x, y, z = grip_xyz_cm
        if holding:
            self.was_holding = True
            return []
        if self.was_holding:
            self.was_holding = False
            floor_z = (C.MIN_GRIP_Z + C.BLOCK / 2) * 100           # 바닥 블록을 잡을 때의 블록 윗면 높이
            if z > floor_z + 0.4 * BLOCK_CM:
                self.release_xy = (x, y)
        if self.release_xy is not None:
            if math.hypot(x - self.release_xy[0], y - self.release_xy[1]) < C.TOP_RELEASE_CLEAR_CM:
                return []
            self.release_xy = None
        if self.status() != "ok":
            return []
        return self.slots()

    def stop(self):
        self.cam.stop()


# ---------------------------------------------------------------------------
# 화면에 그리기
# ---------------------------------------------------------------------------
def draw_map(mp, blocks, grip_xy=None, locked=None, mask=None, scale=1.0):
    """위에서 본 지도에 블록(초록 네모), 그리퍼(노란 점), 베이스, 닿는 거리 원을 그림."""
    img = mp.copy() if mp is not None else np.full((MAP_SIZE[1], MAP_SIZE[0], 3), 60, np.uint8)
    if mask is not None:
        tint = img.copy()
        tint[mask > 0] = (0, 200, 255)
        img = cv2.addWeighted(img, 0.6, tint, 0.4, 0)
    if scale != 1.0:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

    def pt(x, y):
        u, v = table_to_map(x, y)
        return int(round(u * scale)), int(round(v * scale))

    s = C.TOP_MAP_PX_PER_CM * scale
    o = pt(0, 0)
    for r in C.TOP_SEARCH_R_CM:
        cv2.circle(img, o, int(r * s), (150, 150, 150), 1, cv2.LINE_AA)
    cv2.circle(img, o, int(6 * s), (90, 90, 90), -1, cv2.LINE_AA)
    cv2.line(img, o, pt(10, 0), (200, 200, 200), 1, cv2.LINE_AA)        # 로봇 앞 방향
    hb = BLOCK_CM / 2 * s
    for i, (x, y) in enumerate(blocks):
        u, v = pt(x, y)
        col = (0, 255, 255) if locked is not None and i == locked else (60, 220, 60)
        cv2.rectangle(img, (int(u - hb), int(v - hb)), (int(u + hb), int(v + hb)), col, 2)
    if grip_xy is not None:
        cv2.circle(img, pt(*grip_xy), max(3, int(1.0 * s)), (0, 230, 255), -1, cv2.LINE_AA)
        cv2.circle(img, pt(*grip_xy), max(4, int(1.0 * s)) + 1, (0, 0, 0), 1, cv2.LINE_AA)
    return img
