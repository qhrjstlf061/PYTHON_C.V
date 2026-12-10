"""카메라 창에 손 인식 결과와 조종 상태를 그림.

글자는 반투명 검은 바탕 위에 같은 굵기로만 씁니다.
(OpenCV 5는 굵기에 따라 글자 폭이 달라져서, 굵은 검은 테두리를 먼저 그리면 글자가 어긋나 보임)
"""
import math

import cv2
import numpy as np

from common import config as C
from cv.hand_tracker import draw_hand

FONT = cv2.FONT_HERSHEY_SIMPLEX
KEYS_HELP = "C recalib  Space pause  M mirror  G fist/pinch  A assist  H home  B blocks  Q quit  [ ] speed  F full"

WHITE = (235, 235, 235)
GRAY = (170, 170, 170)
GREEN = (120, 230, 120)
RED = (90, 90, 255)
YELLOW = (0, 220, 255)
ORANGE = (60, 160, 255)


def _shade(img, x0, y0, x1, y1, alpha=0.6):
    """반투명 검은 바탕."""
    h, w = img.shape[:2]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 > x0 and y1 > y0:
        roi = img[y0:y1, x0:x1]
        roi[:] = (roi * (1.0 - alpha)).astype(np.uint8)


def _text(img, s, org, color=WHITE, scale=0.55, thick=1):
    cv2.putText(img, s, (org[0] + 1, org[1] + 1), FONT, scale, (0, 0, 0), thick, cv2.LINE_AA)
    cv2.putText(img, s, org, FONT, scale, color, thick, cv2.LINE_AA)


def _width(s, scale=0.55, thick=1):
    return cv2.getTextSize(s, FONT, scale, thick)[0][0]


def _status_lines(mapper, tele, score, robot=None):
    """(글자, 색, 크기, 굵기) 목록. robot = 실제 로봇 상태 (글자, 정상인지) 또는 None"""
    closed = mapper.grip > 0.5
    yaw, r, z = mapper.cur
    lines = []
    if not mapper.seen:
        lines.append(("HAND: not found - show your hand", RED))
    elif mapper.calibrating:
        n = int(mapper.calib_progress * 100)
        lines.append((f"HAND: hold still... measuring {n}%", YELLOW))
    else:
        lines.append(("HAND: tracking", GREEN))
    if mapper.grip_mode == "fist":
        val = f"   hand open {mapper.openness:.2f}" if mapper.openness is not None else ""
    else:
        val = f"   pinch {mapper.pinch_m * 100:.1f} cm" if mapper.pinch_m is not None else ""
    state = "CLOSED" if closed else "open"
    lines.append((f"GRIP ({mapper.grip_mode}): {state}{val}", ORANGE if closed else WHITE))
    lines.append((f"turn {math.degrees(yaw):+.0f} deg   reach {r * 100:.1f} cm   height {z * 100:.1f} cm", WHITE))
    if not tele.ok:
        lines.append((f"ARM: LIMIT ({tele.reason})", RED))
    elif mapper.edge:
        lines.append(("ARM: at the edge (can't go further)", YELLOW))
    else:
        lines.append(("ARM: OK", GREEN))
    if not mapper.assist:
        lines.append(("ASSIST: off (A)", (170, 170, 170)))
    elif mapper.locked is not None:
        if getattr(mapper, "slot_kind", "board") == "top":
            what = f"block {mapper.locked + 1}"
        else:
            last_tower = getattr(mapper, "game", "stack") == "stack" and mapper.locked == len(mapper.slots) - 1
            what = "tower" if last_tower else f"block spot {mapper.locked + 1}"
        lines.append((f"ASSIST: locked on {what}", GREEN))
    else:
        lines.append(("ASSIST: on", WHITE))
    lines.append((f"SPEED: {mapper.speed * 100:.0f}%  ([ slower / ] faster)", WHITE))
    if robot is not None:
        text, ok = robot
        lines.append((f"ROBOT: {text}", GREEN if ok else RED))
    out = [(s, c, 0.55, 1) for s, c in lines]
    if score is not None:                         # ("TOWER", 층수) 또는 ("HOOP", 골 수)
        name = "GOALS" if score[0] == "HOOP" else score[0]
        out.append((f"{name}: {score[1]}", (255, 200, 120), 0.8, 2))
    return out


def _reach_bar(img, mapper):
    """오른쪽 막대: 뻗는 거리 (위로 갈수록 멀리). 초록 = 지금 높이에서 갈 수 있는 범위."""
    h, w = img.shape[:2]
    bx, by0, by1 = w - 26, 66, h - 56
    lo, hi = C.CV_R_RANGE

    def bar_y(r):
        r = min(hi, max(lo, r))
        return int(round(by1 - (r - lo) / (hi - lo) * (by1 - by0)))

    _shade(img, bx - 50, by0 - 34, w, by1 + 22)
    _text(img, "REACH", (bx - 44, by0 - 16), GRAY, 0.45)
    cv2.rectangle(img, (bx, by0), (bx + 14, by1), (80, 80, 80), -1)
    band = mapper.reach.r_band(mapper.cur[2])
    if band is not None:
        cv2.rectangle(img, (bx, bar_y(band[1])), (bx + 14, bar_y(band[0])), (70, 140, 70), -1)
    if getattr(mapper, "game", "stack") == "hoop":
        marks = ((C.TRAY_R, "tray"), (C.HOOP_R - C.HOOP_RIM_D / 2, "rim"))     # rim = 림 앞쪽 끝
    else:
        marks = ((C.TRAY_R, "tray"), (C.TOWER_R, "tower"))
    for r, name in marks:
        y = bar_y(r)
        cv2.line(img, (bx - 4, y), (bx + 18, y), WHITE, 1, cv2.LINE_AA)
        _text(img, name, (bx - 44, y + 4), WHITE, 0.4)
    _text(img, "far", (bx - 2, by0 - 4), GRAY, 0.35)
    _text(img, "near", (bx - 8, by1 + 14), GRAY, 0.35)
    y = bar_y(mapper.cur[1])
    cv2.rectangle(img, (bx - 3, y - 4), (bx + 17, y + 4), YELLOW, -1)


def _top_map(img, top):
    """왼쪽 아래: 위 카메라로 본 지도 (블록 = 초록 네모, 그리퍼 = 노란 점)."""
    from cv.top_view import draw_map
    h, w = img.shape[:2]
    mw = int(w * 0.38)
    mp = top.get("map")
    scale = mw / (mp.shape[1] if mp is not None else 360)
    m = draw_map(mp, top.get("blocks", []), grip_xy=top.get("grip"), locked=top.get("locked"), scale=scale)
    mh, mw = m.shape[:2]
    x0, y1 = 6, h - 30
    y0 = y1 - mh
    if y0 < 0:
        return
    img[y0:y1, x0:x0 + mw] = m
    cv2.rectangle(img, (x0 - 1, y0 - 1), (x0 + mw, y1), (200, 200, 200), 1)
    s = f"TOP CAM: {len(top.get('blocks', []))} blocks"
    if top.get("status", "ok") != "ok":
        s = f"TOP CAM: {top['status']}"
    _text(img, s, (x0 + 4, y0 + 16), YELLOW if top.get("status", "ok") != "ok" else WHITE, 0.45)


def draw_hud(frame, obs, mapper, tele, score, paused, fps, size=C.CV_FRAME_SIZE, robot=None, top=None, rim=False):
    if frame is None:
        img = np.full((size[1], size[0], 3), 45, np.uint8)
    else:
        img = frame.copy()
    h, w = img.shape[:2]

    # 조종 영역 (이 사각형 안에서 손을 움직이면 로봇 작업 범위 전체를 씀)
    x0, x1 = int(C.CV_U_RANGE[0] * w), int(C.CV_U_RANGE[1] * w)
    y0, y1 = int(C.CV_V_RANGE[0] * h), int(C.CV_V_RANGE[1] * h)
    cv2.rectangle(img, (x0, y0), (x1, y1), (150, 150, 150), 1, cv2.LINE_AA)
    yk = int(C.CV_Z_KNEE[0] * h)                      # 이 선 위로 손을 올리면 20cm 위로 빠르게 올라감
    for x in range(x0, x1, 12):
        cv2.line(img, (x, yk), (min(x + 6, x1), yk), (150, 150, 150), 1, cv2.LINE_AA)

    if obs is not None:
        draw_hand(img, obs, mapper.grip > 0.5)

    # 왼쪽 위: 상태
    lines = _status_lines(mapper, tele, score, robot)
    pw = max(_width(s, sc, th) for s, _, sc, th in lines) + 20
    ph = 12 + 26 * (len(lines) - 1) + (34 if lines[-1][3] > 1 else 16)
    _shade(img, 0, 0, pw, ph)
    y = 24
    for s, color, scale, thick in lines:
        if thick > 1:
            y += 6
        _text(img, s, (10, y), color, scale, thick)
        y += 26

    _reach_bar(img, mapper)
    if top is not None:
        _top_map(img, top)

    s = f"{fps:.0f} fps"
    _shade(img, w - 64, 0, w, 24)
    _text(img, s, (w - 58, 17), GRAY, 0.45)

    if paused:
        s = "PAUSED (Space)"
        tw = _width(s, 0.9, 2)
        _shade(img, w // 2 - tw // 2 - 14, h // 2 - 34, w // 2 + tw // 2 + 14, h // 2 + 14)
        _text(img, s, (w // 2 - tw // 2, h // 2), YELLOW, 0.9, 2)

    if rim:                                       # 골대 모드: 림 밑에서 걸림
        s1, s2 = "STUCK UNDER THE RIM!", "lift at the side, then turn to the hoop"
        tw = max(_width(s1, 0.8, 2), _width(s2, 0.6, 1))
        _shade(img, w // 2 - tw // 2 - 14, h - 100, w // 2 + tw // 2 + 14, h - 34, 0.75)
        _text(img, s1, (w // 2 - _width(s1, 0.8, 2) // 2, h - 72), RED, 0.8, 2)
        _text(img, s2, (w // 2 - _width(s2, 0.6, 1) // 2, h - 46), WHITE, 0.6)

    _shade(img, 0, h - 26, w, h)
    _text(img, KEYS_HELP, (10, h - 9), (210, 210, 210), 0.45)
    return img
