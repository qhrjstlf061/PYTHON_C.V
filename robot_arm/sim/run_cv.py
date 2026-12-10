"""2단계: 웹캠으로 손을 인식해서 시뮬레이션 로봇팔 조종하기.

창이 두 개 뜹니다.
  - MuJoCo 3D 화면: 로봇 뒤에서 본 시점 (내 손 = 로봇 손 방향)
  - camera: 웹캠 화면과 손 인식 결과. 키 입력은 이 창을 클릭한 상태에서 하세요

조종
  손 좌우            : 로봇이 좌우로 돎
  손 위아래          : 그리퍼 높이
  손 앞뒤            : 카메라 쪽으로 손을 내밀면 멀리 뻗음 (손이 크게 보이는 정도로 판단)
  주먹 쥐기          : 쥐면 그리퍼 닫기, 손을 펴면 열기
                       (G 키로 "엄지 끝 + 검지 끝 붙이기"로 바꿀 수 있음)
  그리퍼는 항상 수평으로 자동 유지됩니다.

처음 손이 보이면 0.5초 정도 손을 가만히 두세요. 그때 손 크기가 "탑까지의 거리"로 맞춰집니다.
(손이 3초 넘게 안 보였다가 다시 나타나면 다음 사람으로 보고 자동으로 다시 맞춤)
로봇이 갈 수 없는 곳을 가리키면 갈 수 있는 가장 가까운 곳에 멈춥니다 (ARM: at the edge).
  C       : 지금 손 거리로 다시 맞추기
  Space   : 조종 멈춤 / 다시 시작 (로봇은 그 자리에 멈춰 있음)
  M       : 좌우 거울 모드 켜기 / 끄기
  G       : 그리퍼 조종 바꾸기 (주먹 쥐기 <-> 엄지-검지 집기)
  [ / ]   : 로봇이 따라가는 속도 느리게 / 빠르게 (기본 30%, config.py CV_SPEED)
  F       : 카메라 화면 전체 화면 켜기 / 끄기
  H       : 멈추고 대기 자세로    B : 블록 다시 놓기    Q / Esc : 종료

실행 (robot_arm 폴더에서)
  python sim/run_cv.py                    # 웹캠 0번
  python sim/run_cv.py --camera 1         # 다른 웹캠
  python sim/run_cv.py --video hand.mp4   # 녹화한 영상으로
  python sim/run_cv.py --source fake      # 웹캠 없이 가짜 손으로 시험 (3층 쌓기)
  python sim/run_cv.py --real             # 실제 로봇 (아두이노 자동으로 찾기, --real COM5 처럼 직접도 가능)
  python sim/run_cv.py --real --top 192.168.0.10   # + 위 카메라(태블릿)로 블록을 찾아 그 블록에 맞춰 줌
                                                  (먼저 sim/top_setup.py 로 맞추기. 왼쪽 아래에 위에서 본 지도)
실제 로봇일 때 MuJoCo 화면은 "로봇이 지금 하려는 자세"를 보여 줍니다 (블록은 실제와 상관없음).
끌 때는 H로 대기 자세로 보낸 뒤 Q. 프로그램이 꺼져도 로봇은 마지막 자세 그대로 힘을 주고 있습니다.
macOS에서는 python 대신 mjpython으로 실행해야 합니다.
"""
import argparse
import contextlib
import os
import sys
import time

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")    # 웹캠 번호를 찾을 때 나오는 경고 줄이기
import cv2  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import config as C  # noqa: E402
from common.teleop import Teleop  # noqa: E402
from cv.hand_mapping import HandMapper  # noqa: E402
from cv.hud import draw_hud  # noqa: E402
from cv.sources import CameraError, FakeHand, TrackedCamera  # noqa: E402
from cv import top_view  # noqa: E402
from sim.sim_arm import SimArm, DT_CTRL  # noqa: E402

WIN = "camera"


def make_source(args):
    if args.source == "fake":
        return FakeHand(args.layers)
    if args.video:
        cams = [None]
    elif args.camera is not None:
        cams = [args.camera]
    else:                                   # 번호를 안 정했으면 0번부터 차례로 찾아봄
        cams = list(dict.fromkeys([C.CV_CAMERA_INDEX, 0, 1, 2]))
    print("웹캠과 손 인식 모델을 준비하는 중...")
    for cam in cams:
        src = TrackedCamera(camera=cam or 0, video=args.video, mirror=not args.no_mirror)
        src.start()
        src.ready.wait()
        if src.error is None:
            if not args.video:
                print(f"{cam}번 웹캠을 씁니다.")
            return src
        if not isinstance(src.error, CameraError):
            break                           # 웹캠 문제가 아니면 다른 번호를 찾아봐도 소용없음
        if len(cams) > 1:
            print(f"  {src.error}")
    if isinstance(src.error, CameraError) and len(cams) > 1:
        print(f"오류: 웹캠을 찾지 못했습니다 ({', '.join(map(str, cams))}번을 시도함)")
    else:
        print(f"오류: {src.error}")
    if isinstance(src.error, CameraError) and not args.video:
        print("  - 다른 프로그램(줌, 카메라 앱 등)이 웹캠을 쓰고 있으면 끄고 다시 실행하세요.")
        print("  - 윈도우 설정 > 개인 정보 > 카메라에서 데스크톱 앱의 카메라 사용이 켜져 있는지 확인하세요.")
    sys.exit(1)


def make_arm(args):
    if args.real is None:
        return SimArm(game=args.game)
    from sim.real_arm import RealArm
    return RealArm(None if args.real == "auto" else args.real, game=args.game)


def run(args):
    if getattr(args, "game", None) is None or args.source == "fake":
        args.game = "stack" if args.source == "fake" else C.GAME     # 가짜 손 데모는 탑 쌓기용
    arm = make_arm(args)
    tele = Teleop()
    arm.reset(tele.solve())
    arm.reset_blocks()
    mapper = HandMapper()
    mapper.set_game(args.game)
    if args.grip:
        mapper.grip_mode = args.grip
    if args.no_assist:
        mapper.assist = False
    top = make_top(args, arm, mapper)
    src = make_source(args)
    fake = args.source == "fake"
    realtime = not (fake and args.headless) or args.real is not None
    show = not args.headless

    viewer_ctx = contextlib.nullcontext(None)
    if show:
        import mujoco.viewer
        viewer_ctx = mujoco.viewer.launch_passive(arm.model, arm.data)
        _open_window()
    with viewer_ctx as viewer:
        if viewer is not None:
            # 로봇 뒤에서 앞을 보는 시점: 화면 오른쪽 = 로봇 오른쪽 = 내 손 오른쪽
            if args.game == "hoop":                       # 골대까지 보이게 조금 멀리, 높이
                viewer.cam.lookat[:] = (0.2, 0.0, 0.15)
                viewer.cam.distance, viewer.cam.azimuth, viewer.cam.elevation = 0.95, 0, -30
            else:
                viewer.cam.lookat[:] = (0.15, 0.0, 0.08)
                viewer.cam.distance, viewer.cam.azimuth, viewer.cam.elevation = 0.75, 0, -35
        try:
            return _loop(args, arm, tele, mapper, src, viewer, fake, realtime, show, top)
        finally:
            if top is not None:
                top.stop()
            if hasattr(arm, "close"):
                arm.close()


def _open_window():
    """카메라 창: 크게, 화면 왼쪽 위에 (3D 화면에 가려지지 않게 맨 앞에 두는 것은 첫 화면을 띄운 뒤)."""
    cv2.namedWindow(WIN, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)
    _window_size()
    cv2.moveWindow(WIN, 0, 0)


def _window_size():
    w, h = C.CV_FRAME_SIZE
    cv2.resizeWindow(WIN, int(w * C.CV_WINDOW_SCALE), int(h * C.CV_WINDOW_SCALE))


def _set_prop(prop, value):
    try:
        cv2.setWindowProperty(WIN, prop, value)
    except (cv2.error, AttributeError):
        pass


def make_top(args, arm, mapper):
    """--top: 위 카메라로 찾은 블록을 맞추기 보조 자리로."""
    if not args.top:
        return None
    path = args.top_calib or top_view.CALIB_PATH
    if not os.path.exists(path):
        sys.exit(f"위 카메라 맞추기 파일이 없습니다: {path}\n"
                 "  먼저  python launcher.py sim/top_setup.py --real --top <주소>  로 맞추기를 하세요.")
    model = top_view.TopModel.load(path)
    if args.top == "sim":
        if args.real is not None:
            sys.exit("--top sim 은 시뮬레이션 로봇으로만 됩니다 (--real 빼기)")
        top_view.sim_paper_scene(arm.model)
        top = top_view.TopView(None, model=model, cam=top_view.SimTopCam(arm.model, arm.data))
    else:
        top = top_view.TopView(args.top, model=model)
        print(f"위 카메라: {top.cam.src}")
    mapper.slot_kind = "top"
    mapper.slots = []
    mapper.assist = not args.no_assist
    return top


def _top_update(top, tele, mapper):
    holding = tele.grip > 0.5
    x, y, z = tele.target
    grip = (x * 100, y * 100, (z + C.BLOCK / 2) * 100)          # 그리퍼 사이 블록의 윗면 (cm)
    top.poll(grip, holding)
    # 들고 있을 때, 탑 위에 놓은 직후, 위 카메라 화면이 안 올 때는 보조 안 함 (top_view.TopView.assist_slots)
    mapper.slots = top.assist_slots(grip, holding)


def _top_info(top, tele, mapper):
    x, y, _ = tele.target
    return dict(map=top.model.last_map, blocks=top.blocks_cm(), grip=(x * 100, y * 100),
                locked=None if not mapper.slots else mapper.locked, status=top.status())


def _loop(args, arm, tele, mapper, src, viewer, fake, realtime, show, top=None):
    paused = False
    last_seq = -1
    obs = frame = None
    tick = 0
    t0 = time.perf_counter()
    next_t = t0
    on_top = False
    full = False
    try:
        while True:
            t = (time.perf_counter() - t0) if realtime else tick * DT_CTRL
            seq, frame_new, obs_new, t_obs = src.poll(t)
            if seq != last_seq:
                last_seq = seq
                frame, obs = frame_new, obs_new
                if not paused:
                    mapper.update(obs, t_obs)

            if top is not None:
                _top_update(top, tele, mapper)
            x, y, z = mapper.step(DT_CTRL)
            tele.set_target(x, y, z)
            tele.grip = mapper.grip
            arm.send_us(tele.solve())
            arm.step()
            rim = arm.rim_stuck(tele.target) if hasattr(arm, "rim_stuck") else False
            tick += 1

            if viewer is not None:
                if not viewer.is_running():
                    break
                viewer.sync()
            if show and tick % 2 == 0:
                robot = arm.status() if hasattr(arm, "status") else None
                cv2.imshow(WIN, draw_hud(frame, obs, mapper, tele, arm.score(), paused, src.fps,
                                         robot=robot, rim=rim,
                                         top=None if top is None else _top_info(top, tele, mapper)))
                if not on_top:
                    _set_prop(getattr(cv2, "WND_PROP_TOPMOST", -1), 1)   # 3D 화면보다 앞에
                    on_top = True
                key = cv2.waitKey(1) & 0xFF
                k = chr(key).lower() if key < 128 else ""
                if key == 27 or k == "q":
                    break
                elif k == " ":
                    paused = not paused
                elif k == "c":
                    mapper.recalibrate()
                elif k == "m" and not fake:
                    src.mirror = not src.mirror
                elif k == "g":
                    mapper.toggle_grip_mode()
                elif k == "a":
                    mapper.assist = not mapper.assist
                elif k == "h":
                    paused = True
                    mapper.home()
                elif k == "b":
                    arm.reset_blocks()
                elif k == "[":
                    mapper.change_speed(-1)
                elif k == "]":
                    mapper.change_speed(+1)
                elif k == "f":
                    full = not full
                    _set_prop(cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN if full else cv2.WINDOW_NORMAL)
                    if not full:
                        _window_size()

            if fake and src.ended:
                break
            if getattr(src, "ended", False) and args.video:
                break
            if realtime:
                next_t += DT_CTRL
                sleep = next_t - time.perf_counter()
                if sleep > 0:
                    time.sleep(sleep)
                else:
                    next_t = time.perf_counter()
    finally:
        src.stop()
        if show:
            try:
                cv2.destroyAllWindows()
            except cv2.error:
                pass
    if args.game == "hoop":
        sc = arm.score()
        if sc is not None:
            print(f"골: {sc[1]}개")
        return None if sc is None else sc[1]
    h = arm.tower_height()
    if h is not None:
        print(f"탑 높이: {h}층")
    return h


def main():
    ap = argparse.ArgumentParser(description="웹캠 손 인식으로 시뮬레이션 로봇팔 조종")
    ap.add_argument("--camera", type=int, default=None, help="웹캠 번호 (안 정하면 0번부터 찾아봄)")
    ap.add_argument("--video", help="웹캠 대신 영상 파일로")
    ap.add_argument("--source", choices=["camera", "fake"], default="camera",
                    help="fake = 웹캠 없이 가짜 손으로 시험")
    ap.add_argument("--layers", type=int, default=3, help="가짜 손이 쌓을 층수")
    ap.add_argument("--game", choices=["hoop", "stack"], default=None,
                    help=f"hoop 골대에 넣기 / stack 탑 쌓기 (기본 {C.GAME}, 가짜 손은 stack)")
    ap.add_argument("--no-mirror", action="store_true", help="거울 모드 끄기")
    ap.add_argument("--grip", choices=["fist", "pinch"], default=None,
                    help="그리퍼 조종: fist 주먹 쥐기 / pinch 엄지-검지 집기 (기본은 config.py)")
    ap.add_argument("--no-assist", action="store_true", help="맞추기 보조 끄기 (A 키로도 바꿈)")
    ap.add_argument("--headless", action="store_true", help="화면 없이 실행 (가짜 손 시험용)")
    ap.add_argument("--real", nargs="?", const="auto", default=None, metavar="PORT",
                    help="실제 로봇으로 (포트를 안 쓰면 아두이노를 자동으로 찾음, 예: --real COM5)")
    ap.add_argument("--top", default=None, metavar="ADDR",
                    help="위 카메라(태블릿)로 블록 찾기: IP Webcam 앱의 IP (예: 192.168.0.10), 주소, 카메라 번호, sim")
    ap.add_argument("--top-calib", default=None, help="위 카메라 맞추기 파일 (기본: robot_arm/top_calib.json)")
    args = ap.parse_args()
    run(args)


if __name__ == "__main__":
    main()
