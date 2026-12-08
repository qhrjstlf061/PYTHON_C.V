"""관절 각도 <-> 서보 펄스 폭(us) 변환.

PC는 각도를 계산하고, 아두이노에는 펄스 폭(us)을 보냅니다.
서보마다 중앙값(center_us), 방향(direction), 회전 범위(travel_deg)가 다를 수 있어서
여기서 서보별로 변환합니다. 실제 로봇에서는 캘리브레이션 후 config.py 값을 고칩니다.
"""
import math

from . import config as C


def rad_per_us(name):
    s = C.SERVOS[name]
    return math.radians(s["travel_deg"]) / (C.US_MAX - C.US_MIN)


def us_limits(name):
    """소프트웨어 각도 제한을 펄스 범위로 바꾼 값."""
    s = C.SERVOS[name]
    if name == "gripper":
        if "us_range" in s:
            return tuple(s["us_range"])
        return min(s["open_us"], s["close_us"]), max(s["open_us"], s["close_us"])
    a = angle_to_us(name, math.radians(s["limit_deg"][0]), clamp=False)
    b = angle_to_us(name, math.radians(s["limit_deg"][1]), clamp=False)
    return max(C.US_MIN, min(a, b)), min(C.US_MAX, max(a, b))


def angle_to_us(name, angle, clamp=True):
    s = C.SERVOS[name]
    us = s["center_us"] + s["direction"] * angle / rad_per_us(name)
    if clamp:
        lo, hi = us_limits(name)
        us = min(max(us, lo), hi)
    return us


def us_to_angle(name, us):
    s = C.SERVOS[name]
    return s["direction"] * (us - s["center_us"]) * rad_per_us(name)


def grip_to_us(close_fraction):
    """그리퍼 닫힘 정도 0(열림)~1(닫힘) -> 펄스."""
    s = C.SERVOS["gripper"]
    f = min(max(close_fraction, 0.0), 1.0)
    return s["open_us"] + f * (s["close_us"] - s["open_us"])


def us_to_grip(us):
    s = C.SERVOS["gripper"]
    f = (us - s["open_us"]) / (s["close_us"] - s["open_us"])
    return min(max(f, 0.0), 1.0)


def joints_to_us(q5, grip_fraction):
    """[base, shoulder, elbow, wrist_pitch, wrist_roll] + 그리퍼 -> 6개 펄스 (정수)."""
    names = C.JOINT_NAMES[:5]
    out = [angle_to_us(n, a) for n, a in zip(names, q5)]
    out.append(grip_to_us(grip_fraction))
    return [int(round(u)) for u in out]
