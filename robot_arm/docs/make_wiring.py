"""배선도(wiring.svg) 만들기.  python docs/make_wiring.py

좌표를 손으로 정해서 그립니다. 선이 겹치는 곳은 주황(신호)선이 빨강선 위를 지나가는 6곳뿐입니다.
"""
import html
import os

W, H = 2000, 1840
FONT = "'Malgun Gothic','Apple SD Gothic Neo','Noto Sans CJK KR','Noto Sans KR',sans-serif"

RED = "#d62828"
BLACK = "#202124"
BROWN = "#8b5a2b"
ORANGE = "#f28c00"
AC_BROWN = "#7b4b20"
BLUE = "#1f6fd1"
GREEN = "#2e9e44"
YELLOW = "#f2d22e"
INK = "#1d1d1f"
MUTED = "#5f6670"
PURPLE = "#6a3fb5"

out = []


def a(s):
    out.append(s)


def T(x, y, s, size=14, w=400, fill=INK, anchor="start", halo=False):
    h = ' stroke="#fff" stroke-width="5" paint-order="stroke" stroke-linejoin="round"' if halo else ""
    a(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{w}" fill="{fill}" '
      f'text-anchor="{anchor}"{h}>{html.escape(s)}</text>')


def P(pts, color, w=4, dash=None, halo=False):
    d = " ".join(f"{x},{y}" for x, y in pts)
    if halo:
        a(f'<polyline points="{d}" fill="none" stroke="#fff" stroke-width="{w + 6}" '
          f'stroke-linejoin="round" stroke-linecap="round"/>')
    ds = f' stroke-dasharray="{dash}"' if dash else ""
    a(f'<polyline points="{d}" fill="none" stroke="{color}" stroke-width="{w}" '
      f'stroke-linejoin="round" stroke-linecap="round"{ds}/>')


def R(x0, y0, x1, y1, fill, stroke="none", sw=1, rx=0, dash=None):
    ds = f' stroke-dasharray="{dash}"' if dash else ""
    a(f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" rx="{rx}" '
      f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{ds}/>')


def Cc(x, y, r, fill, stroke="none", sw=1):
    a(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')


def screw(x, y, r=10):
    Cc(x, y, r, "#d9dce1", "#6b7078", 1.5)
    a(f'<line x1="{x - r + 3}" y1="{y}" x2="{x + r - 3}" y2="{y}" stroke="#6b7078" stroke-width="2"/>')


def warn_icon(x, y, s=16):
    a(f'<path d="M{x},{y - s} L{x + s * 0.58},{y} L{x - s * 0.58},{y} Z" fill="{RED}"/>')
    T(x, y - 3, "!", int(s * 0.7), 900, "#fff", "middle")


def lines(x, y, rows, size=14, gap=None, fill=INK):
    """여러 줄 글자. rows의 항목은 글자 또는 (글자, 색, 굵기)."""
    gap = gap or int(size * 1.55)
    for r in rows:
        if isinstance(r, tuple):
            s, c, w = (list(r) + [None, None])[:3]
            T(x, y, s, size, w or 400, c or fill)
        elif r:
            T(x, y, r, size, 400, fill)
        y += gap
    return y


# ---------------------------------------------------------------- 좌표
def PK(k):          # + 단자대 k번 칸 가운데
    return 465 + 130 * (k - 1)


def MK(k):          # − 단자대 k번 칸 가운데
    return 401 + 130 * (k - 1)


P_TOP, P_BOT = 136, 212          # + 단자대
P_WIRE_Y, P_BAR_Y = 192, 156
M_TOP, M_BOT = 1004, 1080        # − 단자대
M_WIRE_Y, M_BAR_Y = 1024, 1060

SPLIT_Y = 785                    # 연장선에서 빨강/갈색이 갈라지는 높이
CONN_Y0, CONN_Y1 = 796, 808      # 서보 쪽 커넥터
BOX_Y0, BOX_Y1 = 830, 925        # 서보


def col_x(c):                    # 쉴드 디지털 핀 칸 (보드를 180도 돌려 그림: 0번이 왼쪽)
    return 1157 + 22 * c + (10 if c >= 8 else 0)


HDR_S, HDR_V, HDR_G = 522, 540, 558
HDR_OUT = 568

# 핀, 이름, 서보, 칸, 왼쪽/오른쪽 무리, 주황선이 지나가는 높이
SERVOS = [
    ("D3", 3, "베이스 회전", "MG996R", 4, "L", 640),
    ("D5", 5, "어깨", "DS3225", 5, "L", 690),
    ("D6", 6, "팔꿈치", "DS3225", 6, "L", 740),
    ("D9", 9, "손목 상하", "MG996R", 9, "R", 740),
    ("D10", 10, "손목 회전", "MG996R", 10, "R", 690),
    ("D11", 11, "그리퍼", "MG996R", 11, "R", 640),
]

SMPS_T = {7: 380, 6: 430, 5: 480, 4: 530, 3: 580, 2: 630, 1: 680}   # 단자 번호 -> y
SMPS_SX = 275

# ---------------------------------------------------------------- 배경, 제목
a(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
  f'font-family="{FONT}">')
R(0, 0, W, H, "#ffffff")
T(30, 50, "로봇팔 배선도 — 전원 · 서보 · 아두이노", 32, 800)
T(30, 84, "LRS-100-5 (5V) → 단자대 2개 → 서보 6개   ·   신호: Arduino Uno + 센서 쉴드 V5.0   ·   "
          "서보 전원은 쉴드를 거치지 않아요", 16, 400, MUTED)

# 범례
lx, ly = 1250, 40
for i, (c, s, dash) in enumerate([(RED, "+5V 서보 전원", None), (BLACK, "− (GND) 굵은 선", None),
                                  (BROWN, "서보 갈색선 (−)", None), (ORANGE, "신호선 (쉴드 S핀)", None)]):
    x = lx + (i % 2) * 280
    y = ly + (i // 2) * 34
    P([(x, y - 5), (x + 40, y - 5)], c, 5)
    T(x + 52, y, s, 15, 600)
R(lx + 560, ly - 16, lx + 600, ly + 2, "none", RED, 2, 4, "6 4")
T(lx + 560, ly + 34, "220V", 15, 700, RED)

# ---------------------------------------------------------------- 단자대 몸체
def block(x0, x1, top, bot, bar_y, tape, sign):
    R(x0, top, x1, bot, "#3b3f45", rx=6)
    for k in range(1, 12):
        x = x0 + 130 * k
        a(f'<line x1="{x}" y1="{top + 4}" x2="{x}" y2="{bot - 4}" stroke="#5f646b" stroke-width="2"/>')
    R(x0 + 8, bar_y - 8, x1 - 8, bar_y + 8, "#c7cbd1", "#8d939b", 1, 3)       # 쇼트바
    R(x0 - 26, top, x0 - 4, bot, tape, rx=3)                                  # 색 테이프
    T(x0 - 15, (top + bot) // 2 + 9, sign, 26, 900, "#fff", "middle")


block(400, 1960, P_TOP, P_BOT, P_BAR_Y, RED, "+")
block(336, 1896, M_TOP, M_BOT, M_BAR_Y, "#000", "−")

T(374, 124, "+ 단자대  (TB-2512 · 빨간 테이프)", 17, 800, RED)
T(700, 124, "쇼트바를 끼우면 12칸이 모두 이어져요 (위아래 나사 24개 전부 +)", 14, 400, MUTED)
T(310, 1108, "− 단자대  (TB-2512 · 검정 테이프)", 17, 800, BLACK)
T(636, 1108, "쇼트바를 끼우면 12칸이 모두 이어져요 (위아래 나사 24개 전부 −)", 14, 400, MUTED)
T(1960, 124, "쇼트바", 13, 700, "#8d939b", "end")

# ---------------------------------------------------------------- 쉴드 + 아두이노
SB0, SB1, ST, SBOT = 1130, 1485, 290, 578
R(SB0, ST, SB1, SBOT, "#1b6fa8", "#0f4f7a", 2, 10)
R(1145, 302, 1201, 332, "#2b78c9", "#14508f", 1, 3)
screw(1159, 317, 8)
screw(1187, 317, 8)
T(1208, 314, "외부 전원 단자", 12, 700, "#fff")
T(1208, 330, "→ 비워 둠", 12, 700, "#ffe08a")
R(1146, 344, 1172, 360, "#f2c200", rx=2)
a(f'<path d="M1144,342 L1174,362 M1174,342 L1144,362" stroke="{RED}" stroke-width="3"/>')
T(1180, 357, "SEL 점퍼 → 빼기", 12, 700, "#ffe08a")
T(1307, 404, "Arduino Uno", 18, 800, "#fff", "middle")
T(1307, 427, "+ 센서 쉴드 V5.0", 15, 700, "#fff", "middle")
T(1307, 449, "(아두이노 위에 쉴드를 끼운 상태)", 12, 400, "#cfe3f5", "middle")
T(1142, 484, "0·1번 칸: 사용 금지 (USB 통신)", 11, 700, "#ffb3b3")
R(1455, 300, 1485, 338, "#9aa0a6", "#5f646b", 1, 3)
T(1470, 354, "USB", 10, 700, "#fff", "middle")
R(1146, 512, 1322, 568, "#151515", rx=2)
R(1332, 512, 1462, 568, "#151515", rx=2)
for c in range(14):
    x = col_x(c)
    T(x, 503, str(c), 10, 700, "#ffb3b3" if c < 2 else "#fff", "middle")
    for y in (HDR_S, HDR_V, HDR_G):
        R(x - 3, y - 3, x + 3, y + 3, "#d4af37")
for s, y in (("S", HDR_S), ("V", HDR_V), ("G", HDR_G)):
    T(1474, y + 4, s, 10, 800, "#fff", "middle")

# USB 케이블 -> 노트북
P([(1470, 300), (1470, 262)], "#6b7078", 7)
R(1290, 228, 1485, 262, "#4a4f57", rx=6)
T(1387, 250, "USB 케이블 → 노트북", 14, 700, "#fff", "middle")

# 노트북 상자
R(1812, 290, 1988, 470, "#f4f6f8", "#c4c9d0", 1.5, 10)
R(1850, 306, 1950, 366, "#2f3338", rx=4)
R(1856, 312, 1944, 360, "#5d8fd6", rx=2)
Cc(1900, 309, 2.5, "#9be39b")
a('<path d="M1836,370 L1964,370 L1972,382 L1828,382 Z" fill="#9aa0a6"/>')
T(1900, 410, "노트북", 16, 800, INK, "middle")
T(1900, 432, "웹캠 · 프로그램 실행", 12, 400, MUTED, "middle")
T(1900, 452, "쉴드와 USB로 연결", 12, 400, MUTED, "middle")

# ---------------------------------------------------------------- SMPS
R(40, 300, 300, 740, "#c9ced6", "#8a919c", 2, 8)
R(250, 350, 300, 710, "#2d2f33", rx=3)
T(56, 334, "MEAN WELL", 12, 800, "#4a4f57")
T(56, 362, "LRS-100-5", 24, 900)
T(56, 386, "5V 18A", 15, 700, "#33373d")
for gx in range(64, 170, 14):
    for gy in range(414, 548, 14):
        Cc(gx, gy, 3, "#aeb4bc")
labels = {7: ("⑦ +V", RED), 6: ("⑥ +V", RED), 5: ("⑤ −V", BLACK), 4: ("④ −V", BLACK),
          3: ("③ FG ← 초록/노랑", GREEN), 2: ("② N ← 파랑", BLUE), 1: ("① L ← 갈색", AC_BROWN)}
for n, y in SMPS_T.items():
    s, c = labels[n]
    T(244, y + 5, s, 14, 800, c, "end")
Cc(64, 718, 9, "#e8e8e8", "#666", 1.5)
a('<path d="M58,718 L70,718 M64,712 L64,724" stroke="#666" stroke-width="2"/>')
T(80, 723, "V.ADJ", 12, 800)
T(124, 723, "(5.0 → 최대 5.5V)", 11, 400, MUTED)

# 220V 구역
R(24, 556, 366, 994, "none", RED, 2.5, 12, "9 6")

# 멀티탭
R(40, 866, 290, 930, "#f3f3f3", "#9aa0a6", 1.5, 8)
R(50, 882, 66, 914, RED, rx=3)
for ox in (110, 170, 230):
    Cc(ox, 898, 16, "#e2e2e2", "#aaa")
    Cc(ox - 5, 898, 2.5, "#666")
    Cc(ox + 5, 898, 2.5, "#666")
T(40, 952, "220V 멀티탭 (스위치 = 전체 전원 스위치)", 13, 700)
warn_icon(48, 984, 16)
T(62, 982, "220V: 꼭 플러그 뽑고, 어른과 함께 작업", 13, 800, RED)

# ---------------------------------------------------------------- 선 (주황 제외)
# 220V 코드: 단자 -> 피복 -> 멀티탭
ac = [(3, 344, GREEN), (2, 330, BLUE), (1, 316, AC_BROWN)]
for n, x, c in ac:
    y = SMPS_T[n]
    P([(SMPS_SX, y), (x, y), (x, 790)], c, 4)
    if n == 3:
        P([(SMPS_SX, y), (x, y), (x, 790)], YELLOW, 4, "6 8")
R(304, 770, 356, 802, "#8f959d", rx=7)
P([(330, 802), (330, 898), (241, 898)], "#8f959d", 10)
R(212, 886, 242, 910, "#3a3d42", rx=4)
T(322, 846, "3P 코드", 12, 700, INK, "end", halo=True)

# SMPS 출력 -> 단자대
P([(SMPS_SX, SMPS_T[7]), (PK(1), SMPS_T[7]), (PK(1), P_WIRE_Y)], RED, 6)
P([(SMPS_SX, SMPS_T[6]), (PK(2), SMPS_T[6]), (PK(2), P_WIRE_Y)], RED, 6)
P([(SMPS_SX, SMPS_T[5]), (MK(2), SMPS_T[5]), (MK(2), M_WIRE_Y)], BLACK, 6)
P([(SMPS_SX, SMPS_T[4]), (MK(1), SMPS_T[4]), (MK(1), M_WIRE_Y)], BLACK, 6)
T(530, 300, "빨강 굵은 선", 13, 800, RED, "middle", halo=True)
T(530, 318, "16~18AWG ×2", 12, 600, MUTED, "middle", halo=True)
T(466, 800, "검정 굵은 선", 13, 800, BLACK, "middle", halo=True)
T(466, 818, "16~18AWG ×2", 12, 600, MUTED, "middle", halo=True)

# 커패시터: + 3번 <-> − 3번
CX = PK(3)
P([(CX, P_WIRE_Y), (CX, 594)], INK, 3)
P([(CX, 608), (CX, 960), (MK(3), 960), (MK(3), M_WIRE_Y)], INK, 3)
a(f'<line x1="{CX - 22}" y1="594" x2="{CX + 22}" y2="594" stroke="{INK}" stroke-width="5"/>')
a(f'<path d="M{CX - 22},612 Q{CX},600 {CX + 22},612" fill="none" stroke="{INK}" stroke-width="5"/>')
T(CX + 28, 590, "+", 16, 900, RED)
T(712, 560, "커패시터", 15, 800, INK, "end", halo=True)
T(712, 579, "2200µF 16V", 12, 600, MUTED, "end", halo=True)
T(712, 604, "긴 다리 = + (위)", 12, 800, RED, "end", halo=True)
T(712, 622, "흰 띠 쪽 = − (아래)", 12, 800, BLACK, "end", halo=True)

# 공통 접지선: 쉴드 7번 칸 G -> − 단자대 8번
GX = col_x(7)
P([(GX, HDR_OUT), (GX, M_WIRE_Y)], BLACK, 3)
T(GX - 12, 872, "공통 접지선", 14, 800, BLACK, "end")
T(GX - 12, 891, "아무 점퍼선 OK", 12, 400, MUTED, "end")
T(GX - 12, 910, "꼭 연결하세요!", 12, 800, RED, "end")

# 서보 선 (빨강, 갈색)
geo = []
for pin, num, name, model, k, side, lane in SERVOS:
    xc = PK(k)
    if side == "L":
        xb, xr, xo, bc = xc - 12, xc, xc + 12, xc
    else:
        xb, xo, xr, bc = xc - 24, xc - 12, xc, xc - 12
    geo.append((pin, num, name, model, k, side, lane, xb, xr, xo, bc))
    P([(xr, BOX_Y0), (xr, P_WIRE_Y)], RED, 3)
    P([(xb, BOX_Y0), (xb, SPLIT_Y), (MK(k), SPLIT_Y), (MK(k), M_WIRE_Y)], BROWN, 3)

# 주황 신호선 (빨강 위로 지나감)
for pin, num, name, model, k, side, lane, xb, xr, xo, bc in geo:
    px = col_x(num)
    P([(xo, BOX_Y0), (xo, lane), (px, lane), (px, HDR_OUT)], ORANGE, 3, halo=True)

# 쉴드 커넥터 (연장선 쉴드 쪽, 접지선)
for pin, num, *_ in SERVOS:
    x = col_x(num)
    R(x - 9, 512, x + 9, HDR_OUT, "#0d0d0d", "#666", 1, 2)
    Cc(x, HDR_S, 4, ORANGE)
R(GX - 6, 550, GX + 6, HDR_OUT, "#0d0d0d", "#666", 1, 2)

# 단자대 나사 (선 끝 위에)
for k in range(1, 13):
    screw(PK(k), P_BAR_Y)
    screw(PK(k), P_WIRE_Y)
    T(PK(k), 178, str(k), 11, 800, "#e8eaed", "middle")
    screw(MK(k), M_WIRE_Y)
    screw(MK(k), M_BAR_Y)
    T(MK(k), 1046, str(k), 11, 800, "#e8eaed", "middle")

# SMPS 단자 나사
for n, y in SMPS_T.items():
    screw(SMPS_SX, y, 11)

# 서보와 서보 쪽 커넥터
for pin, num, name, model, k, side, lane, xb, xr, xo, bc in geo:
    R(bc - 20, CONN_Y0, bc + 20, CONN_Y1, "#111", rx=2)
    R(bc - 40, BOX_Y0, bc + 40, BOX_Y1, "#2f3338", "#1a1c1f", 1.5, 8)
    T(bc, BOX_Y0 + 26, pin, 19, 900, "#ffd08a", "middle")
    T(bc, BOX_Y0 + 50, name, 13, 700, "#fff", "middle")
    T(bc, BOX_Y0 + 72, model, 12, 400, "#c8ccd2", "middle")
x1 = PK(4)
Cc(x1 + 46, 792, 13, PURPLE)
T(x1 + 46, 798, "①", 16, 900, "#fff", "middle")
T(PK(4) - 40, BOX_Y1 + 22, "서보 6개 (로봇팔)", 13, 700, MUTED)


# ---------------------------------------------------------------- 아래쪽 확대 그림과 설명
def card(x0, y0, x1, y1, title, color=INK, fill="#f6f7f9"):
    R(x0, y0, x1, y1, fill, "#d0d4da", 1.5, 12)
    T(x0 + 20, y0 + 34, title, 19, 800, color)


IY0, IY1 = 1132, 1500
card(30, IY0, 650, IY1, "① 서보 연장선 개조 (6개 모두 똑같이)")
# 쉴드 쪽 커넥터
Y = 1232                                    # 빨강 줄 높이 (주황 +19, 갈색 +38)
R(60, Y - 12, 96, Y + 50, "#111", rx=3)
T(78, Y + 72, "쉴드 쪽", 13, 800, INK, "middle")
T(78, Y + 89, "(S·V·G에 꽂음)", 11, 400, MUTED, "middle")
# 쉴드 쪽 빨강/갈색: 잘라서 절연
P([(96, Y), (250, Y)], RED, 4)
P([(96, Y + 38), (250, Y + 38)], BROWN, 4)
R(246, Y - 8, 280, Y + 8, "#9aa0a6", rx=6)
R(246, Y + 30, 280, Y + 46, "#9aa0a6", rx=6)
T(250, Y - 16, "끝을 절연 (수축튜브)", 12, 800, INK, "middle")
# 주황: 그대로 통과
P([(96, Y + 19), (520, Y + 19)], ORANGE, 4)
T(432, Y + 66, "주황(신호)은 자르지 않음", 12, 800, ORANGE, "middle")
# 서보 쪽 빨강/갈색 -> 단자대
P([(520, Y), (322, Y), (322, Y - 34)], RED, 4)
P([(520, Y + 38), (322, Y + 38), (322, Y + 92)], BROWN, 4)
a(f'<path d="M314,{Y - 30} L322,{Y - 44} L330,{Y - 30} Z" fill="{RED}"/>')
a(f'<path d="M314,{Y + 88} L322,{Y + 102} L330,{Y + 88} Z" fill="{BROWN}"/>')
T(334, Y - 30, "+ 단자대로", 13, 800, RED)
T(334, Y + 100, "− 단자대로", 13, 800, BROWN)
a(f'<path d="M300,{Y - 6} L300,{Y + 46}" stroke="#999" stroke-width="1.5" stroke-dasharray="4 3"/>')
T(256, Y + 66, "여기서 자름 →", 11, 700, MUTED, "middle")
# 서보 쪽 커넥터와 서보
R(520, Y - 12, 556, Y + 50, "#111", rx=3)
T(538, Y + 72, "서보 쪽", 13, 800, INK, "middle")
T(538, Y + 89, "(서보를 꽂음)", 11, 400, MUTED, "middle")
for y, c in ((Y, RED), (Y + 19, ORANGE), (Y + 38, BROWN)):
    P([(556, y), (582, y)], c, 4)
R(580, Y - 16, 636, Y + 54, "#2f3338", rx=6)
T(608, Y + 24, "서보", 13, 800, "#fff", "middle")
lines(50, 1384, [
    "• 빨강과 갈색만 가운데를 자르고, 주황은 그대로 둡니다.",
    "• 서보 쪽 빨강 → + 단자대,  서보 쪽 갈색 → − 단자대.",
    "• 쉴드 쪽 빨강·갈색 끝은 수축튜브로 막아 합선을 막습니다.",
    "• 단자대까지 길이가 모자라면 같은 색 선을 이어 붙이고 수축튜브.",
    "• 쉴드에 꽂을 때 주황이 S 칸으로 가게 (쉴드 인쇄 확인).",
], 14, 23)

card(670, IY0, 1330, IY1, "② 단자대 칸 배정 (추천)")
tx0, tx1, tx2, tx3 = 690, 740, 1025, 1310
ty = 1186
R(tx0, ty, tx3, ty + 24, "#e3e6ea", rx=4)
T(tx0 + 25, ty + 17, "칸", 13, 800, INK, "middle")
T(tx1 + 12, ty + 17, "+ 단자대 (빨간 테이프)", 13, 800, RED)
T(tx2 + 12, ty + 17, "− 단자대 (검정 테이프)", 13, 800, BLACK)
rows = [
    ("SMPS ⑦ +V  (빨강 굵은 선)", "SMPS ④ −V  (검정 굵은 선)"),
    ("SMPS ⑥ +V  (빨강 굵은 선)", "SMPS ⑤ −V  (검정 굵은 선)"),
    ("커패시터 긴 다리 (+)", "커패시터 흰 띠 쪽 다리 (−)"),
    ("D3 베이스 회전 · 빨강", "D3 베이스 회전 · 갈색"),
    ("D5 어깨 · 빨강", "D5 어깨 · 갈색"),
    ("D6 팔꿈치 · 빨강", "D6 팔꿈치 · 갈색"),
    ("—", "—"),
    ("—", "쉴드 G핀 (공통 접지선)"),
    ("D9 손목 상하 · 빨강", "D9 손목 상하 · 갈색"),
    ("D10 손목 회전 · 빨강", "D10 손목 회전 · 갈색"),
    ("D11 그리퍼 · 빨강", "D11 그리퍼 · 갈색"),
    ("예비", "예비"),
]
y = ty + 24
for i, (p, m) in enumerate(rows):
    if i % 2 == 0:
        R(tx0, y, tx3, y + 20, "#ffffff")
    T(tx0 + 25, y + 15, str(i + 1), 12, 800, INK, "middle")
    T(tx1 + 12, y + 15, p, 12, 600 if p not in ("—", "예비") else 400, INK if p not in ("—", "예비") else MUTED)
    T(tx2 + 12, y + 15, m, 12, 600 if m not in ("—", "예비") else 400, INK if m not in ("—", "예비") else MUTED)
    y += 20
for x in (tx1, tx2):
    a(f'<line x1="{x}" y1="{ty}" x2="{x}" y2="{y}" stroke="#d0d4da" stroke-width="1"/>')
lines(690, y + 22, [
    "• 칸 번호는 추천이에요. 쇼트바가 있으면 같은 단자대 안에서는 어느 칸이든 같아요.",
    "• 두 단자대는 나란히 붙여 고정하고, 커패시터 다리는 짧게 연결하세요.",
], 12, 19, MUTED)

card(1350, IY0, 1970, IY1, "③ 부스용 추가 (선택): 퓨즈 + 비상정지 버튼")
R(1370, 1188, 1440, 1278, "#c9ced6", "#8a919c", 1.5, 6)
T(1405, 1296, "SMPS", 12, 800, INK, "middle")
P([(1425, 1212), (1452, 1212), (1452, 1252), (1425, 1252)], RED, 5)
P([(1452, 1232), (1510, 1232)], RED, 5)
screw(1425, 1212, 9)
screw(1425, 1252, 9)
T(1410, 1217, "⑦", 13, 800, RED, "end")
T(1410, 1257, "⑥", 13, 800, RED, "end")
R(1510, 1220, 1590, 1244, "#f5f5f5", "#888", 1.5, 4)
R(1535, 1224, 1565, 1240, "#4aa3df", rx=2)
T(1550, 1266, "퓨즈 15A", 13, 800, INK, "middle")
P([(1590, 1232), (1652, 1232)], RED, 5)
R(1652, 1204, 1708, 1260, "#f2c200", rx=6)
Cc(1680, 1232, 21, "#e53935", "#a11", 2)
T(1680, 1280, "비상정지 (NC)", 13, 800, INK, "middle")
P([(1708, 1232), (1790, 1232)], RED, 5)
R(1790, 1218, 1950, 1246, "#3b3f45", rx=5)
T(1870, 1237, "+ 단자대 1번", 13, 800, "#fff", "middle")
lines(1370, 1330, [
    "• +V 단자 두 개(⑥⑦)를 짧은 빨간 선으로 묶고, 한 가닥만 퓨즈 쪽으로.",
    "   이때 + 단자대 2번은 비워 둡니다. −V 쪽은 그림 그대로.",
    "• 비상정지 버튼은 '누르면 끊기는' NC 접점, 10A 이상.",
    "• 누르면 서보 힘이 바로 빠져서 팔이 처질 수 있어요.",
    "• 버튼을 풀면 팔이 원래 자세로 확 돌아가요. 손을 치우고 푸세요.",
    "• 퓨즈: 차량용 블레이드 퓨즈 홀더 + 15A 퓨즈.",
], 14, 24)

CY0, CY1 = 1520, 1800
card(30, CY0, 650, CY1, "켜고 끄는 순서")
lines(50, CY0 + 70, [
    ("켤 때", INK, 800),
    "  ① 노트북과 아두이노를 USB로 연결하고 프로그램 실행",
    "  ② 멀티탭 스위치 ON  (SMPS → 서보 전원)",
    ("끌 때 (반대로)", INK, 800),
    "  ① 멀티탭 스위치 OFF",
    "  ② 프로그램 종료 → USB 분리",
    ("신호가 먼저 나와 있어야 서보 전원이 들어올 때 팔이 튀지 않아요.", MUTED, 400),
], 15, 28)

card(670, CY0, 1330, CY1, "서보 꽂기 전에 한 번 (멀티미터)")
lines(690, CY0 + 70, [
    ("1. 전원 끈 채로, 통전(삐) 모드: + 단자대 ↔ − 단자대", INK, 700),
    "   계속 울리면 합선 → 찾아서 고치기 (처음 잠깐 울리는 건 커패시터라 괜찮음)",
    ("2. 서보를 연장선에서 뽑아 두고 멀티탭 ON, DC V 모드", INK, 700),
    "   빨강 리드 → + 단자대, 검정 리드 → − 단자대: 5.0V 근처면 정상",
    "   −5.0V처럼 마이너스가 나오면 +와 −가 바뀐 것 → 끄고 고치기",
    ("3. (선택) V.ADJ를 절연 드라이버로 조금씩 돌려 5.5V까지", INK, 700),
    "   5.5V보다 높이지 않기. 다 되면 끄고 서보를 꽂기",
], 14, 28)

card(1350, CY0, 1970, CY1, "절대 하지 말 것", RED)
y = CY0 + 70
for s in [
    "SMPS +V를 아두이노 5V · 쉴드 V핀 · 쉴드 외부 전원 단자에 연결",
    "SEL 점퍼 꽂기",
    "쉴드 0, 1번 칸에 서보 꽂기",
    "전원 켠 채로 선 꽂기 · 빼기",
    "220V 단자 커버를 열어 둔 채로 켜기",
    "공통 접지선 (− 단자대 ↔ 쉴드 G) 빼먹기 → 서보가 제멋대로 움직임",
]:
    T(1372, y, "×", 18, 900, RED)
    T(1394, y, s, 14, 600)
    y += 31

T(30, 1828, "※ SMPS 단자 번호 ①~⑦은 LRS-100 자료 기준이에요. 받은 제품의 라벨과 다르면 라벨을 따르세요.   "
            "※ 쉴드의 S·V·G 순서도 쉴드에 인쇄된 글자를 따르세요.", 13, 400, MUTED)

a("</svg>")

here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "wiring.svg"), "w", encoding="utf-8") as f:
    f.write("\n".join(out))
print("wiring.svg 저장")
