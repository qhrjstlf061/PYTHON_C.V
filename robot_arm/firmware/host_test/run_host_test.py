"""펌웨어(robot_arm.ino)를 아두이노 없이 PC에서 돌려 보는 시험.

가짜 Arduino.h / Servo.h 로 펌웨어를 g++로 컴파일해서, 시간을 1ms씩 흘리며 바이트를 넣고
결과를 파이썬 쪽 계산(common/motion.py, common/protocol.py)과 비교합니다.
  python firmware/host_test/run_host_test.py
g++ 가 필요합니다 (리눅스/맥, 또는 윈도우 MSYS2). 실제 아두이노 확인은 firmware/check_firmware.py.

확인하는 것
  - 첫 신호 전에는 서보 신호 없음, LED 천천히 깜빡임
  - 첫 신호 뒤 서보를 0.3초 간격으로 베이스 -> 그리퍼 순서로 켬, 켜기 전에 값부터 설정
  - 다듬은 출력이 파이썬 MotionShaper와 같음 (틀려도 반올림 1us 이내)
  - 합계가 틀린 묶음, 범위 밖 값, 쓰레기 바이트는 버리고 다음 묶음은 정상으로 받음
  - 관절별 범위로 자름
  - 0.5초 끊기면 lost: 서보를 끄지 않고 마지막 자세(그리퍼 쥔 채) 그대로, LED 빠르게 깜빡임
  - 다시 오면 그 자리에서 부드럽게 이어서 움직임
"""
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FW = os.path.join(os.path.dirname(HERE), "robot_arm")
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from common import config as C  # noqa: E402
from common import protocol as P  # noqa: E402
from common import servo_map as S  # noqa: E402
from common.motion import MotionShaper  # noqa: E402

sys.path.insert(0, os.path.dirname(HERE))
from export_config import config_id, render  # noqa: E402

DT = 1.0 / C.CONTROL_HZ
TICK_MS = int(round(1000 * DT))


def build(out_dir):
    cxx = shutil.which("g++") or shutil.which("clang++")
    if cxx is None:
        sys.exit("g++ 가 없어서 시험할 수 없습니다.")
    exe = os.path.join(out_dir, "fw_host")
    cmd = [cxx, "-std=gnu++11", "-O1", "-Wall", "-Wextra", "-Werror", "-I", HERE, "-I", FW,
           os.path.join(HERE, "host_main.cpp"), "-o", exe]
    subprocess.run(cmd, check=True)
    return exe


class Script:
    def __init__(self):
        self.lines = []
        self.t = 0

    def raw(self, data):
        self.lines.append("B " + " ".join(f"{b:02x}" for b in data))

    def send(self, us6):
        self.raw(P.encode(us6))

    def cmd(self, c):
        self.raw(P.command(c))

    def wait(self, ms):
        self.lines.append(f"W {ms}")
        self.t += ms

    def mark(self, label):
        self.lines.append(f"M {label}")
        self.marks = getattr(self, "marks", {})
        self.marks[label] = self.t


def home_us():
    return [C.SERVOS[n]["center_us"] for n in C.JOINT_NAMES[:5]] + [round(S.grip_to_us(0.0))]


def make_script(rng):
    sc = Script()
    home = home_us()
    open_us, close_us = C.SERVOS["gripper"]["open_us"], C.SERVOS["gripper"]["close_us"]
    sc.sent = []                     # (시각, 보낸 값) 파이썬 비교용

    def send(us):
        sc.send(us)
        sc.sent.append((sc.t, list(us)))

    sc.mark("boot")
    sc.wait(2000)

    sc.mark("first")
    sc.cmd("E")
    for _ in range(100):             # 2초 동안 대기 자세
        send(home)
        sc.wait(TICK_MS)

    sc.mark("parity")
    cur = list(home)
    for k in range(600):             # 12초: 천천히 + 갑자기 움직이기, 그리퍼 열고 닫기
        t = k * DT
        if k % 75 == 0:
            jump = [rng.uniform(-400, 400) for _ in range(5)]
        smooth = [150 * math.sin(2 * math.pi * (0.3 + 0.1 * j) * t) for j in range(5)]
        cur = [h + j + s for h, j, s in zip(home[:5], jump, smooth)]
        grip = close_us if (k // 120) % 2 else open_us
        us = P.clamp_us(cur + [grip])
        r = rng.random()
        if r < 0.1:
            pass                         # 이번엔 안 보냄
        elif r < 0.2:
            send(us)
            send(P.clamp_us([u + rng.uniform(-30, 30) for u in us]))   # 한 주기에 두 번
        else:
            send(us)
        sc.wait(rng.choice((TICK_MS, TICK_MS - 3, TICK_MS + 3, TICK_MS + 1)))

    sc.mark("bad")
    hold = P.clamp_us(home[:5] + [close_us])
    for _ in range(20):
        send(hold)
        sc.wait(TICK_MS)
    bad_pkt = bytearray(P.encode([2400, 2400, 2400, 2000, 2400, 1100]))
    bad_pkt[-1] ^= 0x55                                            # 합계 틀림
    sc.raw(bad_pkt)
    sc.wait(TICK_MS)
    data = bytearray()
    for u in (3000, 1500, 1500, 1500, 1500, 1500):                  # 범위 밖 (합계는 맞음)
        data += bytes((u >> 8, u & 0xFF))
    sc.raw(P.HEADER + bytes(data) + bytes((P.checksum(data),)))
    sc.wait(TICK_MS)
    sc.raw(bytes((0xFF, 0xFF, 0x00, 0x12, 0xFE, 0x33)))            # 쓰레기
    sc.raw(bytes((0xFF, 0xFD, ord("E"), ord("x"))))                # 틀린 명령
    sc.raw(P.encode(hold)[:7])                                     # 반쯤 끊긴 묶음
    for _ in range(10):
        send(hold)
        sc.wait(TICK_MS)
    sc.expect_bad = 4            # 합계, 범위, 끊긴 묶음(뒤 묶음을 먹어서 합계 틀림), 틀린 명령

    sc.mark("clamp")
    for _ in range(40):
        send([1500, 1500, 1500, 500, 1500, 2400])                  # 손목 범위 밖, 그리퍼 범위 밖
        sc.wait(TICK_MS)

    sc.mark("grab")
    for _ in range(50):
        send(hold)                                                 # 그리퍼 쥔 자세
        sc.wait(TICK_MS)

    sc.mark("lost")
    sc.wait(1500)                                                  # PC가 멈춤

    sc.mark("resume")
    far = P.clamp_us([h + 500 for h in home[:5]] + [close_us])
    for _ in range(100):
        send(far)
        sc.wait(TICK_MS)

    sc.mark("off")
    sc.cmd("e")
    sc.cmd("?")
    for _ in range(10):
        send(far)
        sc.wait(TICK_MS)
    return sc


def parse(out):
    ev = []
    for ln in out.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        if ln.startswith("#"):
            parts = ln.split()
            ev.append((parts[0], [int(x) for x in parts[1:]]))
        else:
            ev.append(("serial", P.parse_line(ln) or ln))
    return ev


def run():
    rng = random.Random(7)
    sc = make_script(rng)
    tmp = tempfile.mkdtemp()
    try:
        exe = build(tmp)
        out = subprocess.run([exe], input="\n".join(sc.lines) + "\n", capture_output=True,
                             text=True, check=True).stdout
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    ev = parse(out)
    fails = []

    def check(ok, msg):
        print(("  통과  " if ok else "  실패  ") + msg)
        if not ok:
            fails.append(msg)

    def at(name):
        return sc.marks[name]

    serial = [e for k, e in ev if k == "serial"]
    stat = [e for e in serial if isinstance(e, dict) and e["kind"] == "S"]
    echo = [e for e in serial if isinstance(e, dict) and e["kind"] == "E"]
    attach = [a for k, a in ev if k == "#A"]
    pre = [a for k, a in ev if k == "#w"]
    writes = [(k, a) for k, a in ev if k in ("#W", "#w")]
    leds = [a for k, a in ev if k == "#L"]

    print("config.h")
    on_disk = open(os.path.join(FW, "config.h"), encoding="utf-8").read()
    check(on_disk == render(), "config.h가 지금 config.py와 같음 (다르면 export_config.py 실행)")
    ready = [e for e in serial if isinstance(e, dict) and e["kind"] == "READY"]
    check(len(ready) == 1 and ready[0]["cfg"] == config_id(), f"켜질 때 READY cfg={config_id()}")

    print("켜진 직후 (첫 신호 전)")
    first_w = min([a[-1] for a in attach] + [a[-1] for _, a in writes] + [10 ** 9])
    check(first_w >= at("first"), "첫 신호 전에는 서보 신호 없음")
    boot_led = [a[1] for a in leds if a[1] < at("first")]
    gaps = {b - a for a, b in zip(boot_led, boot_led[1:])}
    check(gaps == {500}, f"LED 0.5초마다 깜빡임 (간격 {sorted(gaps)})")
    waits = [s for s in stat if s["state"] == "wait"]
    check(len(waits) >= 6 and all(s["attached"] == 0 for s in waits), "상태 wait, 켜진 서보 0개")

    print("서보 켜기")
    check([a[0] for a in attach] == list(range(6)), "6개를 베이스 -> 그리퍼 순서로 한 번씩 켬")
    check([a[1] for a in attach] == list(C.SERVO_PINS), f"핀 {list(C.SERVO_PINS)}")
    times = [a[-1] for a in attach]
    gap_ms = int(round(C.ATTACH_GAP_S * 1000))
    check(all(b - a == gap_ms for a, b in zip(times, times[1:])), f"{gap_ms}ms 간격")
    check(times[0] - at("first") <= TICK_MS, "첫 신호 뒤 20ms 안에 첫 서보")
    ok = all(any(p[0] == a[0] and p[-1] == a[-1] for p in pre) for a in attach)
    check(ok, "켜기 전에 값부터 설정")
    home = P.clamp_us(home_us())
    check(all(p[1] == home[p[0]] for p in pre if p[-1] < at("parity")), "처음 켤 때 값 = 보낸 대기 자세")

    print("동작 다듬기 (파이썬 MotionShaper와 비교)")
    sh = MotionShaper(P.clamp_us(sc.sent[0][1]))
    diffs = []
    for e in echo:
        py = sh.update(e["target"], DT)
        diffs += [abs(o - math.floor(p + 0.5)) for o, p in zip(e["out"], py)]
    n_ticks = len(echo)
    check(n_ticks > 900, f"주기 {n_ticks}번 비교")
    check(max(diffs) <= 1, f"최대 차이 {max(diffs)}us (반올림 1us 이내)")
    exact = sum(d == 0 for d in diffs) / len(diffs)
    check(exact > 0.99, f"정확히 같은 값 {exact * 100:.2f}%")
    sent_set = {tuple(P.clamp_us(u)) for _, u in sc.sent}
    check(all(tuple(e["target"]) in sent_set for e in echo), "받은 목표 = 파이썬이 보낸 값")
    steps = [max(abs(a - b) for a, b in zip(e1["out"], e2["out"])) for e1, e2 in zip(echo, echo[1:])]
    lim = C.SHAPER_MAX_VEL_US * DT + 1
    check(max(steps) <= lim, f"한 주기 최대 이동 {max(steps)}us (속도 제한 {lim:.0f})")

    print("틀린 묶음")
    bad_sum = tuple(P.clamp_us([2400, 2400, 2400, 2000, 2400, 1100]))
    bad_range = tuple(P.clamp_us([3000, 1500, 1500, 1500, 1500, 1500]))
    check(not any(tuple(e["target"]) == bad_sum for e in echo), "합계 틀린 묶음은 안 씀")
    check(not any(tuple(e["target"]) == bad_range for e in echo), "범위 밖 값(3000us)이 든 묶음은 안 씀")
    last_bad = stat[-1]["bad"]
    check(last_bad == sc.expect_bad, f"틀린 묶음 {last_bad}개 (예상 {sc.expect_bad})")

    print("범위 자르기")
    lo_w, _ = P.int_limits("wrist_pitch")
    _, hi_g = P.int_limits("gripper")
    clamped = [e for e in echo if e["target"][3] == lo_w and e["target"][5] == hi_g]
    check(len(clamped) >= 30, f"손목 500 -> {lo_w}, 그리퍼 2400 -> {hi_g}")

    print("신호 끊김 (그리퍼 쥔 채)")
    lost_s = [s for s in stat if s["state"] == "lost"]
    check(len(lost_s) >= 3, "상태 lost")
    check(stat[-1]["lost"] == 1, "끊긴 횟수 1")
    check(not any(k == "#D" for k, _ in ev), "서보를 끄지 않음 (힘 안 뺌)")
    t_lost, t_res = at("lost"), at("resume")
    in_lost = [a for k, a in writes if k == "#W" and t_lost + 100 < a[-1] < t_res]
    check(not in_lost, "끊긴 동안 자세 그대로 (서보 값 안 바뀜)")
    hold = P.clamp_us(home_us()[:5] + [C.SERVOS["gripper"]["close_us"]])
    last_before = {}
    for k, a in writes:
        if a[-1] < t_res:
            last_before[a[0]] = a[1]
    check([last_before[i] for i in range(6)] == hold, f"멈춘 자세 = 마지막 자세, 그리퍼 {hold[5]}us 쥔 채")
    fast = [a[1] for a in leds if t_lost + 600 < a[1] < t_res]
    gaps = {b - a for a, b in zip(fast, fast[1:])}
    check(gaps == {100}, f"LED 빠르게 깜빡임 (간격 {sorted(gaps)})")

    print("다시 연결")
    run_after = [s for s in stat if s["state"] == "run"]
    check(stat[-1]["state"] == "run" and len(run_after) > 0, "상태 run으로 돌아옴")
    far = P.clamp_us([h + 500 for h in home_us()[:5]] + [C.SERVOS["gripper"]["close_us"]])
    final = {}
    for k, a in writes:
        final[a[0]] = a[1]
    check([final[i] for i in range(6)] == far, "새 목표까지 감")
    late = [a for a in leds if a[1] > t_res + 2 * TICK_MS]
    check(not late and leds[-1][0] == 1, "LED 계속 켜짐")

    print("명령")
    info = [e for e in serial if isinstance(e, dict) and e["kind"] == "INFO"]
    check(len(info) == 1, "'?' -> INFO")
    check(not any(isinstance(e, dict) and e["kind"] == "E" for e in serial[serial.index(info[0]):]),
          "'e' -> 결과 보내기 꺼짐")

    print()
    if fails:
        print(f"실패 {len(fails)}개")
        return 1
    print("모두 통과")
    return 0


if __name__ == "__main__":
    sys.exit(run())
