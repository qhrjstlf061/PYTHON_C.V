"""아두이노에 올린 펌웨어가 시뮬레이션과 똑같이 동작하는지 확인합니다.

아두이노가 매 주기(20ms) "받은 목표, 서보에 보낸 값"을 보내게 하고(E 명령),
같은 목표를 파이썬 MotionShaper(시뮬레이션이 쓰는 계산)에 넣어서 결과를 비교합니다.
신호를 일부러 1초 끊어서 "그 자세 그대로, 그리퍼 쥔 채 멈추는지"도 확인합니다.

  python firmware/check_firmware.py            # 아두이노 자동으로 찾기
  python firmware/check_firmware.py COM5       # 포트 직접 정하기
  python firmware/check_firmware.py --fake     # 아두이노 없이 PC에서 펌웨어를 돌려서 (리눅스/맥, g++)

서보 전원(SMPS)은 꺼 두는 게 안전합니다 (아두이노는 USB 전원으로 돌아감).
켜 두면 팔이 대기 자세 근처에서 조금씩(10도 정도) 움직이고 그리퍼가 열렸다 닫힙니다.
"""
import argparse
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from common import config as C  # noqa: E402
from common import protocol as P  # noqa: E402
from common.motion import MotionShaper  # noqa: E402
from common.teleop import Teleop  # noqa: E402
from export_config import config_id  # noqa: E402

DT = 1.0 / C.CONTROL_HZ


class Pacer:
    def __init__(self):
        self.next = time.perf_counter()

    def wait(self):
        self.next += DT
        s = self.next - time.perf_counter()
        if s > 0:
            time.sleep(s)
        else:
            self.next = time.perf_counter()


def start_fake():
    """PC에서 펌웨어를 실제 시간으로 돌리고, 가짜 시리얼 포트(pty) 이름을 돌려줌."""
    if os.name == "nt":
        sys.exit("--fake는 리눅스/맥에서만 됩니다 (가짜 시리얼 포트를 씀).")
    import shutil
    import subprocess
    import tempfile
    import tty
    sys.path.insert(0, os.path.join(HERE, "host_test"))
    from run_host_test import build
    tmp = tempfile.mkdtemp()
    exe = build(tmp)
    master, slave = os.openpty()
    tty.setraw(slave)
    proc = subprocess.Popen([exe, "--live"], stdin=master, stdout=master,
                            stderr=subprocess.DEVNULL)
    os.close(master)

    def stop():
        proc.terminate()
        proc.wait()
        os.close(slave)
        shutil.rmtree(tmp, ignore_errors=True)
    return os.ttyname(slave), stop


def run_check(port, reset=True, out=print):
    """확인을 돌리고 실패 목록을 돌려줌."""
    from sim.real_arm import Link
    fails = []

    def check(ok, msg):
        out(("  통과  " if ok else "  실패  ") + msg)
        if not ok:
            fails.append(msg)

    link = Link(port)
    link.open(reset=reset)
    out(f"{port} 연결. 아두이노 응답 기다리는 중...")
    if not link.wait_hello(4.0):
        link.close()
        check(False, "아두이노 응답 없음 (펌웨어를 올렸는지, 포트가 맞는지 확인)")
        return fails
    if link.cfg is None:
        link.write(P.command("?"))
        t_end = time.monotonic() + 1.0
        while link.cfg is None and time.monotonic() < t_end:
            time.sleep(0.02)
    want = config_id()
    check(link.cfg == want, f"펌웨어 설정 cfg={link.cfg} = 지금 config.py cfg={want}"
          + ("" if link.cfg == want else "  -> export_config.py 실행 후 다시 업로드"))
    bad0 = link.bad

    tele = Teleop()
    home = P.clamp_us(tele.solve())
    g_open, g_close = C.SERVOS["gripper"]["open_us"], C.SERVOS["gripper"]["close_us"]
    hold = P.clamp_us(home[:5] + [g_close])
    sent = []
    pace = Pacer()

    def send(us, seconds):
        for _ in range(int(round(seconds / DT))):
            link.write(P.encode(us))
            sent.append(tuple(us))
            pace.wait()

    link.keep_echo = True
    link.write(P.command("E"))

    out("1) 대기 자세 보내기 (서보 하나씩 켜짐)")
    send(home, 2.5)
    check(link.state == "run", f"상태 run (지금 {link.state})")
    check(link.attached == 6, f"서보 6개 켜짐 (지금 {link.attached}개)")

    out("2) 움직이기 (천천히 + 갑자기, 그리퍼 열고 닫기)")
    for k in range(int(6 / DT)):
        t = k * DT
        step = 200 if (k // 50) % 2 else -200
        us = [h + 100 * math.sin(2 * math.pi * (0.4 + 0.15 * j) * t) + (step if j == 0 else 0)
              for j, h in enumerate(home[:5])]
        grip = g_close if (k // 75) % 2 else g_open
        send(P.clamp_us(us + [grip]), DT)

    out("3) 그리퍼 쥔 채로 신호 1.2초 끊기")
    send(hold, 1.0)
    n_before = len(link.echo)
    time.sleep(1.2)
    pace = Pacer()
    lost_seen = link.state == "lost"
    check(lost_seen, f"상태 lost (지금 {link.state})")
    during = link.echo[n_before + 30:]                 # 0.6초 뒤부터
    check(len(during) > 10 and all(e["out"] == hold for e in during),
          f"끊긴 동안 마지막 자세 그대로, 그리퍼 {g_close}us 쥔 채")
    check(link.lost >= 1, f"끊긴 횟수 {link.lost}")
    check(link.attached == 6, "서보를 끄지 않음")

    out("4) 다시 보내기")
    far = P.clamp_us([h + 150 for h in home[:5]] + [g_close])
    send(far, 1.5)
    check(link.state == "run", f"상태 run으로 돌아옴 (지금 {link.state})")
    link.write(P.command("e"))
    time.sleep(0.2)
    echo = list(link.echo)
    check(bool(echo) and echo[-1]["out"] == far, "새 목표까지 감")

    out("5) 파이썬 계산과 비교")
    start = next((i for i, e in enumerate(echo) if e["target"] == home and e["out"] == home), None)
    if start is None:
        check(False, "비교 시작점(대기 자세에 멈춘 순간)을 못 찾음")
    else:
        sh = MotionShaper(home)
        diffs = []
        for e in echo[start + 1:]:
            py = sh.update(e["target"], DT)
            diffs += [abs(o - math.floor(p + 0.5)) for o, p in zip(e["out"], py)]
        n = len(echo) - start - 1
        check(n > 400, f"주기 {n}번 비교")
        check(diffs and max(diffs) <= 1, f"최대 차이 {max(diffs) if diffs else '-'}us (반올림 1us 이내)")
        sent_set = {tuple(P.clamp_us(u)) for u in sent}
        check(all(tuple(e["target"]) in sent_set for e in echo), "받은 목표 = 보낸 값")
    check(link.bad == bad0, f"틀린 묶음 {link.bad - bad0}개")
    link.close()
    return fails


def main():
    ap = argparse.ArgumentParser(description="아두이노 펌웨어 확인")
    ap.add_argument("port", nargs="?", help="포트 (예: COM5). 안 정하면 자동으로 찾음")
    ap.add_argument("--fake", action="store_true", help="아두이노 없이 PC에서 펌웨어를 돌려서 확인")
    ap.add_argument("--yes", action="store_true", help="시작 전에 묻지 않기")
    args = ap.parse_args()

    stop = None
    if args.fake:
        port, stop = start_fake()
        reset = False
    else:
        from sim.real_arm import all_ports, find_ports
        port = args.port
        if port is None:
            ports = find_ports()
            if not ports:
                others = ", ".join(d for d, _ in all_ports()) or "없음"
                sys.exit(f"아두이노를 찾지 못했습니다. 보이는 포트: {others}")
            port = ports[0][0]
        reset = True
        if not args.yes:
            print("서보 전원(SMPS)을 끄고 하는 게 안전합니다.")
            print("켜 두면 팔이 대기 자세 근처에서 조금씩 움직이고 그리퍼가 열렸다 닫힙니다.")
            input("준비되면 Enter (그만두려면 Ctrl+C) ")
    try:
        fails = run_check(port, reset=reset)
    finally:
        if stop:
            stop()
    print()
    if fails:
        print(f"실패 {len(fails)}개")
        sys.exit(1)
    print("모두 통과: 펌웨어가 시뮬레이션과 똑같이 움직입니다.")


if __name__ == "__main__":
    main()
