"""위 카메라(태블릿) 맞추기: 처음 한 번, 그리고 태블릿을 옮기면 다시.

  python sim/top_setup.py --real --top 192.168.0.10       (IP Webcam 앱 화면에 나오는 IP)
  python sim/top_setup.py --top sim                       (시뮬레이션으로 연습)

순서 (창에 영어로 짧게, 여기 콘솔에 한국어로 안내)
  1. 로봇이 바닥 5곳을 차례로 가리킴 -> 벌린 손가락 사이에 블록을 놓고 Enter
  2. 로봇이 비키면 화면에서 블록 '윗면 가운데'를 클릭 (다시 클릭하면 고쳐짐) -> Enter
  3. 5곳이 끝나면 오른쪽에 위에서 본 지도가 나옴. 블록 5개에 초록 네모가 딱 맞는지 확인
     안 맞거나 블록이 아닌 곳이 잡히면 위 슬라이더로 조절 (color tol: 색 허용 범위, min chroma: 흰 종이 거르기)
  4. S: 저장 (robot_arm/top_calib.json)    R: 처음부터    Q / Esc: 끝내기

키: Enter 다음   Backspace 클릭 지우기   R 처음부터   S 저장   Q 끝
태블릿이나 앱 해상도를 바꾸면 다시 해야 합니다.
"""
import argparse
import math
import os
import sys
import time

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
import cv2  # noqa: E402
import numpy as np  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import config as C  # noqa: E402
from common import kinematics as K  # noqa: E402
from common.teleop import Teleop, HOME_TARGET  # noqa: E402
from common.workspace import to_cyl  # noqa: E402
from cv import top_view as T  # noqa: E402
from sim.sim_arm import SimArm, DT_CTRL  # noqa: E402

WIN = "top setup"
HOVER = 0.06                                              # 옮겨 다닐 때 잡는 높이보다 이만큼 위 (m)
RATE = dict(yaw=math.radians(60), r=0.10, z=0.10)         # 옮기는 속도 (/s)
SETTLE_S = 0.8                                            # 도착 뒤 기다림
VIEW_H = 480                                              # 창 높이 (그림 기준. 창은 마우스로 크기를 바꿀 수 있음)
WIN_MAX_W = 1200                                          # 처음 창 너비를 이 안으로 (노트북 화면에 다 들어오게)


class Mover:
    """목표를 경유점들로 천천히 옮김 (위로 -> 옆으로 -> 아래로)."""

    def __init__(self, tele):
        self.tele = tele
        self.path = []
        self.done_t = None
        self.ticks = 0                                    # 지금 경유점으로 간 시간 (갈 수 없는 곳이면 넘어가려고)

    def go(self, yaw, r, z, lift=True):
        y0, r0, z0 = to_cyl(*self.tele.target)
        zh = max(z0, C.MIN_GRIP_Z + HOVER, z)
        self.path = ([(y0, r0, zh)] if lift else []) + [(yaw, r, zh), (yaw, r, z)]
        self.done_t = None
        self.ticks = 0

    def step(self, dt):
        if not self.path:
            return
        cur = list(to_cyl(*self.tele.target))
        goal = self.path[0]
        done = True
        for i, k in enumerate(("yaw", "r", "z")):
            lim = RATE[k] * dt
            d = goal[i] - cur[i]
            if abs(d) > lim:
                done = False
            cur[i] += max(-lim, min(lim, d))
        yaw, r, z = cur
        self.tele.set_target(r * math.cos(yaw), r * math.sin(yaw), z)
        self.ticks += 1
        if done or self.ticks * dt > 6.0:                 # 6초 넘게 못 가면 (갈 수 없는 곳) 다음으로
            self.path.pop(0)
            self.ticks = 0
            if not self.path:
                self.done_t = time.perf_counter()

    def arrived(self):
        return not self.path and self.done_t is not None and time.perf_counter() - self.done_t > SETTLE_S


def calib_targets():
    """로봇이 가리킬 곳: [(회전 rad, 거리 m, 로봇 좌표 x cm, y cm)]."""
    out = []
    for yaw_deg, r in C.TOP_CALIB_POINTS:
        a = math.radians(yaw_deg)
        out.append((a, r, r * math.cos(a) * 100, r * math.sin(a) * 100))
    return out


def park_for(yaw):
    """블록을 놓은 뒤 비켜 있을 자리: 반대쪽으로 돌려서 카메라를 가리지 않게."""
    a = math.radians(-70 if yaw >= 0 else 70)
    return a, 0.20, 0.17                                  # 그리퍼 수평으로 갈 수 있는 곳 (팔을 접고 위로)


def _text(img, s, org, color=(255, 255, 255), scale=0.6, thick=1):
    # 검은 테두리 (굵기를 바꾸면 글자 간격이 달라져서 어긋나므로, 같은 굵기로 둘레에 여러 번)
    for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1), (2, 2)):
        cv2.putText(img, s, (org[0] + dx, org[1] + dy), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick,
                    cv2.LINE_AA)
    cv2.putText(img, s, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


class Setup:
    def __init__(self, arm, cam, sim_place=None):
        self.arm, self.cam = arm, cam
        self.sim_place = sim_place                 # 시뮬레이션: Enter 때 블록을 손가락 사이에 옮겨 놓는 함수
        self.tele = Teleop()
        self.arm.reset(self.tele.solve())
        self.mover = Mover(self.tele)
        self.targets = calib_targets()
        self.view_scale = 1.0
        self.view_w = 0                            # 왼쪽 카메라 화면 너비 (창 그림 좌표)
        self.click = None
        self.model = None
        self.bars = False                          # 슬라이더를 만들었는지 (R로 다시 해도 한 번만)
        self.win_size = None                       # 창 크기를 맞춘 그림 크기
        self.restart()

    def restart(self):
        self.i = 0
        self.img_pts, self.frames = [], []
        self.click = None
        self.model = None
        self.tele.grip = 0.0
        self.tele.phi = K.HORIZONTAL
        self.state = "camera"
        self.say("위 카메라 화면이 나오면 Enter. (로봇이 첫 번째 자리로 갑니다. 팔 주변을 비워 두세요)")

    @staticmethod
    def say(msg):
        print(">> " + msg, flush=True)

    # ----- 진행 -----
    def go_point(self):
        yaw, r, _, _ = self.targets[self.i]
        self.tele.grip = 0.0
        self.mover.go(yaw, r, C.MIN_GRIP_Z)
        self.state = "move"
        self.say(f"[{self.i + 1}/{len(self.targets)}] 로봇이 자리로 가는 중...")

    def on_enter(self):
        if self.state == "camera":
            self.go_point()
        elif self.state == "place":
            if self.sim_place is not None:
                self.sim_place()
            yaw, _, _, _ = self.targets[self.i]
            self.mover.go(*park_for(yaw))
            self.state = "leave"
            self.say("로봇이 비키는 중... 블록은 그대로 두세요")
        elif self.state == "click":
            if self.click is None:
                self.say("먼저 화면에서 블록 윗면 가운데를 클릭하세요")
                return
            _, frame = self.cam.latest()
            self.img_pts.append(self.click)
            self.frames.append(frame.copy())
            self.click = None
            self.i += 1
            if self.i < len(self.targets):
                self.go_point()
            else:
                self.finish()

    def finish(self):
        frame = self.frames[-1]
        h, w = frame.shape[:2]
        table = [(x, y) for _, _, x, y in self.targets]
        try:
            self.model = T.TopModel.from_clicks(self.img_pts, table, self.frames, (w, h))
        except ValueError as e:
            self.say(f"오류: {e}. R로 처음부터 다시 하세요")
            self.state = "error"
            return
        self.mover.go(*to_cyl(*HOME_TARGET))
        self.state = "check"
        cam = self.model.cam
        cam_txt = "모름" if cam is None else f"x {cam[0]:.0f}, y {cam[1]:.0f}, 높이 약 {cam[2]:.0f}cm"
        self.say(f"맞추기 끝. 카메라 위치 추정: {cam_txt}")
        self.say("오른쪽 지도에서 블록 5개에 초록 네모가 딱 맞는지 확인하세요.")
        self.say("  블록인데 안 잡히면 color tol 올리기 / 종이나 그림자가 잡히면 min chroma 올리기")
        self.say("  블록을 옮겨 보면서 네모가 따라가는지도 보세요. 괜찮으면 S로 저장")
        if not self.bars:
            cv2.createTrackbar("color tol x10", WIN, int(self.model.color_tol * 10), 80, lambda v: None)
            cv2.createTrackbar("min chroma", WIN, int(self.model.min_chroma), 40, lambda v: None)
            self.bars = True
        else:
            cv2.setTrackbarPos("color tol x10", WIN, int(self.model.color_tol * 10))
            cv2.setTrackbarPos("min chroma", WIN, int(self.model.min_chroma))

    def tick(self):
        self.mover.step(DT_CTRL)
        if self.state == "move" and self.mover.arrived():
            self.state = "place"
            self.say("벌린 손가락 사이에 블록을 놓고 Enter")
        elif self.state == "leave" and self.mover.arrived():
            self.state = "click"
            self.say("화면에서 블록 윗면 가운데를 클릭하고 Enter (잘못 찍으면 다시 클릭)")
        self.arm.send_us(self.tele.solve())
        self.arm.step()

    # ----- 화면 -----
    def on_mouse(self, ev, x, y, flags, param):
        if ev == cv2.EVENT_LBUTTONDOWN and self.state == "click" and x < self.view_w:   # 오른쪽 지도 클릭은 무시
            self.click = (x / self.view_scale, y / self.view_scale)

    def draw(self):
        """왼쪽: 위 카메라 화면, 오른쪽: 위에서 본 지도 (맞추기 끝나면). 그림 크기는 항상 같게 (창 크기가 안 바뀌게)."""
        seq, frame = self.cam.latest()
        map_h = VIEW_H
        map_scale = map_h / T.MAP_SIZE[1]
        if frame is None:
            img = np.full((VIEW_H, int(VIEW_H * 4 / 3), 3), 40, np.uint8)
            _text(img, f"waiting for top camera... ({getattr(self.cam, 'status', '')})", (20, 240))
            return np.hstack([img, self._map_panel(None, [], None, map_scale)])
        h, w = frame.shape[:2]
        self.view_scale = VIEW_H / h
        img = cv2.resize(frame, (int(round(w * self.view_scale)), VIEW_H), interpolation=cv2.INTER_AREA)
        self.view_w = img.shape[1]
        s = self.view_scale
        for k, (u, v) in enumerate(self.img_pts):
            cv2.circle(img, (int(u * s), int(v * s)), 6, (0, 200, 0), 2, cv2.LINE_AA)
            _text(img, str(k + 1), (int(u * s) + 8, int(v * s) - 8), (0, 255, 0), 0.5)
        if self.click is not None:
            u, v = self.click
            cv2.drawMarker(img, (int(u * s), int(v * s)), (0, 255, 255), cv2.MARKER_CROSS, 18, 2)
        n = len(self.targets)
        msg = {
            "camera": "Top camera OK? Press Enter to start",
            "move": f"[{self.i + 1}/{n}] robot moving...",
            "place": f"[{self.i + 1}/{n}] put a block between the fingers, then Enter",
            "leave": f"[{self.i + 1}/{n}] robot moving away...",
            "click": f"[{self.i + 1}/{n}] click the CENTER of the block TOP, then Enter",
            "check": "Check green squares.  S save   R restart   Q quit",
            "error": "Error - press R to restart",
        }[self.state]
        _text(img, msg, (12, 28), (0, 255, 255), 0.6)
        if self.state != "check" or self.model is None:
            return np.hstack([img, self._map_panel(None, [], None, map_scale)])
        m = self.model
        m.color_tol = max(1, cv2.getTrackbarPos("color tol x10", WIN)) / 10
        m.min_chroma = cv2.getTrackbarPos("min chroma", WIN)
        blocks = m.detect(frame)
        for x, y in blocks:
            u, v = m.table_to_img(x, y)
            cv2.drawMarker(img, (int(u * s), int(v * s)), (60, 220, 60), cv2.MARKER_SQUARE, 22, 2)
        return np.hstack([img, self._map_panel(m.last_map, blocks, m.last_mask, map_scale)])

    @staticmethod
    def _map_panel(mp, blocks, mask, scale):
        out = T.draw_map(mp, blocks, mask=mask, scale=scale)
        if mp is None:
            _text(out, "top-view map: after 5 points", (10, 24), (200, 200, 200), 0.6)
        else:
            _text(out, f"blocks: {len(blocks)}", (10, 24), (60, 255, 60), 0.6)
        return out

    def fit_window(self, img):
        """처음 화면이 오면 (그리고 화면 크기가 바뀌면) 창을 화면에 들어오는 크기로."""
        h, w = img.shape[:2]
        if self.win_size == (w, h):
            return
        self.win_size = (w, h)
        k = min(1.0, WIN_MAX_W / w)
        try:
            cv2.resizeWindow(WIN, int(w * k), int(h * k))
        except cv2.error:
            pass


def clear_sim_blocks(arm):
    """시뮬레이션: 처음 블록들을 찾는 범위 밖 (뒤쪽 바닥)으로 치움."""
    import mujoco
    for k, bid in enumerate(arm.block_ids):
        adr = arm.model.jnt_qposadr[arm.model.body_jntadr[bid]]
        arm.data.qpos[adr:adr + 3] = (-0.45, -0.45 + 0.15 * k, C.BLOCK / 2)
        arm.data.qpos[adr + 3:adr + 7] = (1, 0, 0, 0)
        vadr = arm.model.jnt_dofadr[arm.model.body_jntadr[bid]]
        arm.data.qvel[vadr:vadr + 6] = 0
    mujoco.mj_forward(arm.model, arm.data)


def main():
    ap = argparse.ArgumentParser(description="위 카메라(태블릿) 맞추기")
    ap.add_argument("--top", required=True, help="위 카메라: IP Webcam 앱의 IP (예: 192.168.0.10), 주소, 카메라 번호, 또는 sim")
    ap.add_argument("--real", nargs="?", const="auto", default=None, metavar="PORT",
                    help="실제 로봇으로 (포트를 안 쓰면 아두이노를 자동으로 찾음)")
    args = ap.parse_args()

    sim_place = None
    if args.top == "sim":
        if args.real is not None:
            sys.exit("--top sim 은 시뮬레이션 로봇으로만 됩니다 (--real 빼기)")
        arm = SimArm()
        T.sim_paper_scene(arm.model)
        cam = T.SimTopCam(arm.model, arm.data)

        def _place():
            # 사람이 블록을 놓는 것 대신: 아직 안 쓴 블록 하나를 그리퍼 자리 바닥에 놓음
            import mujoco
            gx, gy, _ = arm.grip_point()
            used = getattr(_place, "used", 0)
            bid = arm.block_ids[used % len(arm.block_ids)]
            adr = arm.model.jnt_qposadr[arm.model.body_jntadr[bid]]
            yaw = math.atan2(gy, gx)
            arm.data.qpos[adr:adr + 3] = (gx, gy, C.BLOCK / 2)
            arm.data.qpos[adr + 3:adr + 7] = (math.cos(yaw / 2), 0, 0, math.sin(yaw / 2))
            vadr = arm.model.jnt_dofadr[arm.model.body_jntadr[bid]]
            arm.data.qvel[vadr:vadr + 6] = 0
            mujoco.mj_forward(arm.model, arm.data)
            _place.used = used + 1
        sim_place = _place
    else:
        if args.real is None:
            print("주의: --real 없이 실행하면 실제 로봇은 안 움직입니다 (자리를 가리킬 수 없음).")
            arm = SimArm()
        else:
            from sim.real_arm import RealArm
            arm = RealArm(None if args.real == "auto" else args.real)
        cam = T.TopCam(args.top)
        print(f"위 카메라: {cam.src}")

    setup = Setup(arm, cam, sim_place)
    if sim_place is not None:
        clear_sim_blocks(arm)
    # 크기를 바꿀 수 있는 창 (노트북 화면보다 크면 잘리지 않게). 클릭 위치는 OpenCV가 그림 좌표로 바꿔 줌
    cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
    cv2.moveWindow(WIN, 0, 0)
    cv2.setMouseCallback(WIN, setup.on_mouse)
    next_t = time.perf_counter()
    last_draw = 0.0
    try:
        while True:
            setup.tick()
            now = time.perf_counter()
            if now - last_draw > 0.05:
                last_draw = now
                img = setup.draw()
                setup.fit_window(img)
                cv2.imshow(WIN, img)
                key = cv2.waitKey(1) & 0xFF
                k = chr(key).lower() if key < 128 else ""
                if key == 27 or k == "q":
                    break
                elif key in (13, 10):
                    setup.on_enter()
                elif key == 8 and setup.state == "click":
                    setup.click = None
                elif k == "r":
                    setup.restart()
                elif k == "s" and setup.state == "check":
                    setup.model.save()
                    print(f"저장했습니다: {T.CALIB_PATH}")
                    print("이제 run_cv.bat --real --top <주소> 로 손 따라하기를 하면 블록 위치로 맞춰 줍니다.")
            next_t += DT_CTRL
            sl = next_t - time.perf_counter()
            if sl > 0:
                time.sleep(sl)
            else:
                next_t = time.perf_counter()
    finally:
        cam.stop()
        if hasattr(arm, "close"):
            arm.close()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
