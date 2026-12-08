"""PC <-> 아두이노 통신 형식 (firmware/robot_arm/robot_arm.ino 와 같은 내용).

PC -> 아두이노 (USB 시리얼, 115200, 1초에 50번)
  서보 묶음 15바이트:  FF FE  s1_H s1_L ... s6_H s6_L  합계
     s1~s6 : 서보 6개 펄스(us), 2바이트씩 큰 자리 먼저 (JOINT_NAMES 순서)
     합계  : 데이터 12바이트를 더한 값의 아래 8비트
  명령 4바이트:  FF FD  명령  명령
     'E' : 매 주기 결과 보내기 켜기 (확인 도구용)   'e' : 끄기   '?' : 정보 다시 보내기

아두이노 -> PC (글자 한 줄씩)
  READY robot_arm v1 cfg=1a2b      켜졌을 때 한 번 (cfg = config.h 확인 번호)
  INFO robot_arm v1 cfg=1a2b       '?' 명령의 답
  S run 1234 0 0 6                 1초에 4번: 상태 받은묶음 틀린묶음 끊긴횟수 켜진서보수
                                   상태 wait(첫 신호 기다림) / run / lost(끊겨서 멈춰 있음)
  E t1 .. t6 p1 .. p6              'E' 켰을 때 매 주기: 받은 목표, 서보에 보낸 값
"""
import math

from . import config as C
from . import servo_map as S

HEADER = b"\xff\xfe"
CMD_HEADER = b"\xff\xfd"
PACKET_LEN = 15


def int_limits(name):
    """관절 허용 펄스 범위를 정수로 (범위 안쪽으로 반올림). 펌웨어 config.h에 들어가는 값."""
    lo, hi = S.us_limits(name)
    return int(math.ceil(lo - 1e-9)), int(math.floor(hi + 1e-9))


def clamp_us(us6):
    """관절별 허용 범위로 자르고 정수로. 펌웨어도 같은 범위로 한 번 더 자름."""
    out = []
    for name, u in zip(C.JOINT_NAMES, us6):
        lo, hi = int_limits(name)
        out.append(min(max(int(round(u)), lo), hi))
    return out


def checksum(data):
    return sum(data) & 0xFF


def encode(us6):
    """서보 6개 펄스 -> 15바이트 묶음."""
    data = bytearray()
    for u in us6:
        u = int(round(min(max(u, C.US_MIN), C.US_MAX)))
        data += bytes((u >> 8, u & 0xFF))
    return HEADER + bytes(data) + bytes((checksum(data),))


def command(c):
    b = ord(c)
    return CMD_HEADER + bytes((b, b))


def parse_line(line):
    """아두이노가 보낸 한 줄 -> dict (모르는 줄은 None)."""
    parts = line.strip().split()
    if not parts:
        return None
    kind = parts[0]
    try:
        if kind in ("READY", "INFO") and len(parts) >= 4:
            cfg = parts[3].split("=", 1)[1] if "=" in parts[3] else ""
            return dict(kind=kind, name=parts[1], version=parts[2], cfg=cfg)
        if kind == "S" and len(parts) >= 6:
            return dict(kind="S", state=parts[1], rx=int(parts[2]), bad=int(parts[3]),
                        lost=int(parts[4]), attached=int(parts[5]))
        if kind == "E" and len(parts) >= 13:
            nums = [int(p) for p in parts[1:13]]
            return dict(kind="E", target=nums[:6], out=nums[6:])
    except (ValueError, IndexError):
        return None
    return None
