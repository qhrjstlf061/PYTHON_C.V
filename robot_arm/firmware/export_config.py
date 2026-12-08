"""common/config.py 값으로 아두이노 펌웨어 설정 파일(firmware/robot_arm/config.h)을 만듭니다.

config.py에서 서보 범위(limit_deg, trim_us, direction, 그리퍼 open_us/close_us), 핀,
동작 다듬기 값을 바꿨으면 이걸 실행한 뒤 아두이노에 펌웨어를 다시 올리세요.
  python firmware/export_config.py

펌웨어는 켜질 때 cfg=번호 를 보냅니다. PC 프로그램(--real)이 이 번호를 지금 config.py로
계산한 번호와 비교해서, 다르면 "펌웨어를 다시 올리세요"라고 알려 줍니다.
"""
import os
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from common import config as C  # noqa: E402
from common.protocol import int_limits  # noqa: E402

OUT = os.path.join(HERE, "robot_arm", "config.h")
FW_NAME = "robot_arm"
FW_VERSION = 1


def values():
    """펌웨어에 들어가는 값 (이 값이 같으면 cfg 번호도 같음)."""
    lo, hi = zip(*(int_limits(n) for n in C.JOINT_NAMES))
    return dict(
        pins=[int(p) for p in C.SERVO_PINS],
        lo=list(lo), hi=list(hi),
        us_min=int(C.US_MIN), us_max=int(C.US_MAX),
        ctrl_ms=int(round(1000 / C.CONTROL_HZ)),
        max_vel=float(C.SHAPER_MAX_VEL_US),
        max_acc=float(C.SHAPER_MAX_ACC_US),
        snap=float(C.SHAPER_SNAP_US),
        timeout_ms=int(round(C.LINK_TIMEOUT_S * 1000)),
        attach_ms=int(round(C.ATTACH_GAP_S * 1000)),
        baud=int(C.SERIAL_BAUD),
    )


def config_id(v=None):
    """설정 확인 번호 (16비트, 4자리 16진수 글자)."""
    v = v or values()
    s = repr(sorted(v.items())) + f"v{FW_VERSION}"
    return f"{zlib.crc32(s.encode()) & 0xFFFF:04x}"


def _arr(xs):
    return "{" + ", ".join(str(x) for x in xs) + "}"


def render():
    v = values()
    assert len(v["pins"]) == len(C.JOINT_NAMES) == 6
    names = ", ".join(f'"{n}"' for n in C.JOINT_NAMES)
    lines = [
        "// 자동으로 만든 파일입니다. 직접 고치지 마세요.",
        "// common/config.py를 고친 뒤  python firmware/export_config.py  를 실행하면 다시 만들어집니다.",
        "#pragma once",
        "",
        f'#define FW_NAME "{FW_NAME}"',
        f"#define FW_VERSION {FW_VERSION}",
        f'#define CONFIG_ID "{config_id(v)}"',
        "",
        "const uint8_t N_JOINTS = 6;",
        f"// {names}",
        f"const uint8_t PINS[N_JOINTS] = {_arr(v['pins'])};",
        "// 관절별 허용 펄스 범위 (us). 이 밖의 값은 잘라서 씀",
        f"const int US_LO[N_JOINTS] = {_arr(v['lo'])};",
        f"const int US_HI[N_JOINTS] = {_arr(v['hi'])};",
        f"const int US_MIN = {v['us_min']}, US_MAX = {v['us_max']};   // 이 밖의 값이 오면 묶음 전체를 버림",
        "",
        "// 동작 다듬기 (common/motion.py 와 같은 계산)",
        f"const uint16_t CTRL_MS = {v['ctrl_ms']};",
        f"const float CTRL_DT = {v['ctrl_ms'] / 1000:.3f}f;",
        f"const float MAX_VEL_US = {v['max_vel']:.1f}f;",
        f"const float MAX_ACC_US = {v['max_acc']:.1f}f;",
        f"const float SNAP_US = {v['snap']:.3f}f;",
        "",
        "// 안전",
        f"const uint16_t LINK_TIMEOUT_MS = {v['timeout_ms']};   // 신호가 끊기면 그 자세 그대로 멈춤",
        f"const uint16_t ATTACH_GAP_MS = {v['attach_ms']};    // 서보를 하나씩 켜는 간격",
        f"const long BAUD = {v['baud']};",
        "",
    ]
    return "\n".join(lines)


def main():
    text = render()
    old = open(OUT, encoding="utf-8").read() if os.path.exists(OUT) else None
    if old == text:
        print(f"config.h 그대로 (cfg={config_id()})")
        return
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"config.h 새로 만듦 (cfg={config_id()}): {OUT}")
    print("아두이노 IDE로 firmware/robot_arm/robot_arm.ino 를 다시 업로드하세요.")


if __name__ == "__main__":
    main()
