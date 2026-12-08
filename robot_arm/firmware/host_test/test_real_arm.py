"""sim/real_arm.py(RealArm)를 가짜 아두이노(PC에서 돌린 펌웨어)에 붙여서 시험합니다.
  python firmware/host_test/test_real_arm.py      (리눅스/맥, g++ 필요)

확인하는 것: 포트 연결과 cfg 확인, 서보를 켜는 동안 대기 자세를 보내는지,
켜진 뒤에는 보낸 목표대로 가는지, 신호가 끊기면 상태 표시, 다시 이어지는지.
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(HERE))

from check_firmware import Pacer, start_fake  # noqa: E402
from common import config as C  # noqa: E402
from common import protocol as P  # noqa: E402
from common.teleop import Teleop  # noqa: E402
from sim.real_arm import RealArm  # noqa: E402


def main():
    port, stop = start_fake()
    fails = []

    def check(ok, msg):
        print(("  통과  " if ok else "  실패  ") + msg)
        if not ok:
            fails.append(msg)

    try:
        time.sleep(0.3)                                  # 가짜 아두이노가 READY를 먼저 보내 버린 상태
        arm = RealArm(port)
        tele = Teleop()
        arm.reset(tele.solve())
        home = arm.home_us
        check(arm.link.cfg is not None and arm.cfg_ok, f"cfg 확인 ({arm.link.cfg})")
        check(arm.tower_height() is None, "탑 높이는 모름 (None)")
        arm.link.keep_echo = True
        arm.link.write(P.command("E"))

        tele.move(0.03, 0.04, 0.02)
        tele.grip = 1.0
        want = P.clamp_us(tele.solve())
        pace = Pacer()
        texts = []
        for _ in range(int(3.0 * C.CONTROL_HZ)):
            arm.send_us(want)
            arm.step()
            texts.append(arm.status())
            pace.wait()
        echo = list(arm.link.echo)
        n_att = next(i for i, e in enumerate(echo) if e["target"] != home)
        check(n_att > 60, f"서보를 켜는 동안 대기 자세를 보냄 ({n_att * 20}ms)")
        check(echo[-1]["target"] == want and echo[-1]["out"] == want, "다 켜진 뒤 보낸 목표로 감")
        check(any(t.startswith("starting servos") for t, _ in texts), "표시: starting servos")
        check(texts[-1][0].startswith("OK") and texts[-1][1], f"표시: {texts[-1][0]}")
        twin_cmd = arm.twin.cmd
        check(twin_cmd == want, "MuJoCo 쌍둥이도 같은 목표")

        time.sleep(1.2)                                  # PC 쪽이 멈춤
        st = arm.status()
        check(st[0].startswith("signal lost") and not st[1], f"표시: {st[0]}")
        pace = Pacer()
        for _ in range(int(1.0 * C.CONTROL_HZ)):
            arm.send_us(home)
            arm.step()
            pace.wait()
        st = arm.status()
        check(st[0].startswith("OK"), f"다시 이어짐: {st[0]}")
        check(arm.link.echo[-1]["out"] == home, "다시 대기 자세로 감")

        arm.expected_cfg = "0000"
        arm._check_cfg()
        st = arm.status()
        check(st[0].startswith("firmware config differs") and not st[1], f"cfg 다르면 표시: {st[0]}")
        arm.close()
    finally:
        stop()
    print()
    print(f"실패 {len(fails)}개" if fails else "모두 통과")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
