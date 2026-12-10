"""실제 로봇팔: 아두이노(firmware/robot_arm)에 USB 시리얼로 서보 펄스를 보냅니다.

SimArm과 똑같이 쓰면 됩니다:  send_us([6개 펄스]) -> step() (20ms마다)
MuJoCo 화면에는 "로봇이 지금 하려는 자세"를 보여 주는 쌍둥이 시뮬레이션(twin)이 같이 움직입니다.
(펌웨어와 같은 계산이라 실제 팔도 거의 똑같이 움직임. 블록은 실제와 상관없음)

켤 때
  - 아두이노 포트를 자동으로 찾음 (못 찾으면 --real COM5 처럼 직접 지정)
  - 아두이노가 막 켜졌으면 서보를 하나씩 켜는 동안(약 2초) 대기 자세를 보냄
  - 펌웨어 설정 번호(cfg)가 지금 config.py와 다르면 "다시 업로드하세요"라고 알려 줌
USB가 빠지면 1초마다 다시 연결해 봄. 그동안 로봇은 펌웨어가 마지막 자세 그대로 잡고 있음.
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import config as C  # noqa: E402
from common import protocol as P  # noqa: E402
from sim.sim_arm import SimArm  # noqa: E402

# 아두이노 우노 / 호환보드에 흔한 USB 칩 (VID)
KNOWN_VIDS = {0x2341: "Arduino", 0x2A03: "Arduino", 0x1A86: "CH340", 0x0403: "FTDI", 0x10C4: "CP210x"}
NO_REPLY_S = 1.5                          # 상태 줄이 이만큼 안 오면 "응답 없음"


def _serial():
    try:
        import serial
        import serial.tools.list_ports  # noqa: F401
    except ImportError:
        sys.exit("pyserial이 없습니다:  pip install pyserial   (run_cv.bat은 자동으로 설치)")
    return serial


def find_ports():
    """아두이노로 보이는 포트 목록 (가능성 높은 것부터)."""
    serial = _serial()
    found = []
    for p in serial.tools.list_ports.comports():
        desc = f"{p.description or ''} {p.manufacturer or ''}".lower()
        score = 0
        if p.vid in KNOWN_VIDS:
            score = 2
        elif any(k in desc for k in ("arduino", "ch340", "usb-serial", "usb serial", "wch")):
            score = 1
        if score:
            found.append((score, p.device, p.description))
    found.sort(key=lambda x: -x[0])
    return [(dev, desc) for _, dev, desc in found]


def all_ports():
    serial = _serial()
    return [(p.device, p.description) for p in serial.tools.list_ports.comports()]


class Link:
    """시리얼 연결 + 아두이노가 보내는 줄을 읽는 스레드."""

    def __init__(self, port, baud=C.SERIAL_BAUD):
        self.serial = _serial()
        self.port, self.baud = port, baud
        self.ser = None
        self.lock = threading.Lock()
        self.state = "none"          # none / wait / run / lost (펌웨어 상태)
        self.attached = 0
        self.rx = self.bad = self.lost = 0
        self.cfg = None
        self.last_line_t = 0.0
        self.usb_ok = False
        self.echo = []               # 'E' 줄 (확인 도구용)
        self.keep_echo = False
        self.running = True
        self.thread = None

    # ----- 연결 -----
    def open(self, reset=True):
        """reset=False면 DTR을 안 건드려서 (윈도우에서는 대부분) 아두이노가 다시 켜지지 않음."""
        ser = self.serial.Serial()
        ser.port, ser.baudrate, ser.timeout = self.port, self.baud, 0.1
        if not reset:
            ser.dtr = False
        ser.open()
        with self.lock:
            self.ser = ser
            self.usb_ok = True
        if self.thread is None:
            self.thread = threading.Thread(target=self._reader, daemon=True)
            self.thread.start()

    def wait_hello(self, timeout=3.0):
        """READY 또는 상태 줄이 올 때까지 기다림. 오면 True."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.state != "none":
                return True
            time.sleep(0.02)
        return False

    def write(self, data):
        with self.lock:
            ser = self.ser
        if ser is None:
            return False
        try:
            ser.write(data)
            return True
        except (self.serial.SerialException, OSError):
            self._lost_usb()
            return False

    def _lost_usb(self):
        with self.lock:
            ser, self.ser = self.ser, None
            self.usb_ok = False
            self.state = "none"
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass

    def close(self):
        self.running = False
        self._lost_usb()

    # ----- 읽기 -----
    def _reader(self):
        buf = b""
        while self.running:
            with self.lock:
                ser = self.ser
            if ser is None:
                time.sleep(1.0)                 # USB가 빠졌으면 1초마다 다시 연결
                try:
                    self.open(reset=False)
                except (self.serial.SerialException, OSError):
                    pass
                continue
            try:
                chunk = ser.read(256)
            except (self.serial.SerialException, OSError, TypeError):
                self._lost_usb()
                continue
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self._on_line(line.decode("ascii", "replace"))
            if len(buf) > 1024:
                buf = b""

    def _on_line(self, line):
        msg = P.parse_line(line)
        if msg is None:
            return
        now = time.monotonic()
        self.last_line_t = now
        kind = msg["kind"]
        if kind in ("READY", "INFO"):
            self.cfg = msg["cfg"]
            if kind == "READY":
                self.state, self.attached = "wait", 0
        elif kind == "S":
            self.state = msg["state"]
            self.rx, self.bad, self.lost, self.attached = msg["rx"], msg["bad"], msg["lost"], msg["attached"]
        elif kind == "E" and self.keep_echo:
            self.echo.append(msg)

    def booting(self):
        """아두이노가 막 켜져서 서보를 하나씩 켜는 중인지."""
        return self.state == "wait" or (self.state in ("run", "lost") and self.attached < 6)


def _expected_cfg():
    """지금 config.py로 만든 펌웨어 설정 번호."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "firmware"))
    from export_config import config_id
    return config_id()


class RealArm:
    def __init__(self, port=None, start_us=None, game="stack"):
        self.twin = SimArm(start_us, game=game)
        self.model, self.data = self.twin.model, self.twin.data
        self.home_us = list(self.twin.cmd)
        self.cmd = list(self.home_us)
        self.port = port or self._pick_port()
        self.expected_cfg = _expected_cfg()
        print(f"로봇 연결: {self.port}")
        self.link = Link(self.port)
        try:
            self.link.open(reset=False)
        except self.link.serial.SerialException as e:
            sys.exit(f"오류: {self.port} 포트를 열 수 없습니다 ({e})\n"
                     "  - 아두이노 IDE의 시리얼 모니터가 켜져 있으면 끄세요.")
        if not self.link.wait_hello(3.0):
            # 리눅스/맥이나 일부 보드는 포트를 열면 아두이노가 다시 켜져서 2초쯤 걸림
            print("경고: 아두이노 응답이 없습니다. 펌웨어(firmware/robot_arm)를 올렸는지 확인하세요.")
        elif self.link.cfg is None:
            self.link.write(P.command("?"))
            time.sleep(0.2)
        self.cfg_ok = True
        self._check_cfg()

    @staticmethod
    def _pick_port():
        ports = find_ports()
        if not ports:
            others = ", ".join(d for d, _ in all_ports()) or "없음"
            sys.exit("오류: 아두이노를 찾지 못했습니다. USB를 꽂았는지 확인하세요.\n"
                     f"  보이는 포트: {others}\n"
                     "  포트를 직접 정하려면:  --real COM5")
        if len(ports) > 1:
            print("아두이노로 보이는 포트가 여러 개입니다: " + ", ".join(d for d, _ in ports))
            print(f"{ports[0][0]}을 씁니다. 다른 포트면 --real COM5 처럼 정하세요.")
        return ports[0][0]

    def _check_cfg(self):
        cfg = self.link.cfg
        if cfg is not None and cfg != self.expected_cfg:
            self.cfg_ok = False
            print(f"경고: 아두이노 펌웨어 설정(cfg={cfg})이 지금 config.py(cfg={self.expected_cfg})와 다릅니다.")
            print("  python firmware/export_config.py 실행 후 아두이노 IDE로 펌웨어를 다시 올리세요.")

    # ----- SimArm과 같은 사용법 -----
    def reset(self, start_us):
        self.twin.reset(start_us)
        self.home_us = list(self.twin.cmd)
        self.cmd = list(self.home_us)

    def reset_blocks(self):
        self.twin.reset_blocks()

    def send_us(self, us6):
        self.cmd = P.clamp_us(us6)

    def step(self):
        # 아두이노가 막 켜졌으면 서보를 하나씩 켜는 동안 대기 자세를 보냄
        # (켜지는 순간 서보는 받은 값으로 바로 가니까 그 값이 대기 자세여야 안전)
        us = self.home_us if self.link.booting() else self.cmd
        self.link.write(P.encode(us))
        self.twin.send_us(us)
        return self.twin.step()

    def tower_height(self):
        return None             # 실제 블록은 알 수 없음

    def rim_stuck(self, target):
        """쌍둥이 시뮬(config.py 골대 위치) 기준으로 짐작한 림 걸림."""
        return self.twin.rim_stuck(target)

    def score(self):
        return None             # 실제 골은 알 수 없음

    def status(self):
        """(HUD 글자, 정상인지)."""
        lk = self.link
        if not lk.usb_ok:
            return "USB disconnected - reconnecting", False
        if time.monotonic() - lk.last_line_t > NO_REPLY_S:
            return "no reply (firmware uploaded?)", False
        if not self.cfg_ok:
            return "firmware config differs - re-upload", False
        if lk.booting():
            return f"starting servos {lk.attached}/6", True
        if lk.state == "lost":
            return "signal lost - holding", False
        return f"OK   bad packets {lk.bad}", True

    def close(self):
        self.link.close()
