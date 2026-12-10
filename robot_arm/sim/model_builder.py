"""config.py 치수로 MuJoCo 모델(MJCF XML)을 만듭니다.

로봇 형상은 측정한 링크 길이를 기준으로 상자와 원기둥으로 단순화했습니다.
서보 몸체 위치, 그리퍼 몸체 두께 같은 세부 형상은 사진을 보고 추정한 값입니다.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import config as C  # noqa: E402


def _yaw_quat(yaw):
    return f"{math.cos(yaw / 2):.6f} 0 0 {math.sin(yaw / 2):.6f}"


def tray_positions(game="stack"):
    """블록이 처음 놓이는 자리 (x, y). 골대 모드는 골대 밑을 피한 자리."""
    yaws = C.HOOP_BLOCK_YAWS_DEG if game == "hoop" else C.TRAY_YAWS_DEG
    return [(C.TRAY_R * math.cos(math.radians(a)), C.TRAY_R * math.sin(math.radians(a))) for a in yaws]


def block_start(i, game="stack"):
    x, y = tray_positions(game)[i]
    return (x, y, C.PAD_HEIGHT + C.BLOCK / 2), math.atan2(y, x)


def hoop_xml():
    """농구 골대: 림(캡슐 16개를 원으로), 받침, 백보드(반투명), 양옆 기둥. 모두 블록, 팔과 부딪힘."""
    yaw = math.radians(C.HOOP_YAW_DEG)
    cy, sy = math.cos(yaw), math.sin(yaw)

    def w(lx, ly):                               # 골대 방향 좌표 (lx: 로봇에서 멀어지는 쪽) -> 세계 좌표
        return lx * cy - ly * sy, lx * sy + ly * cy

    t = C.HOOP_TUBE
    rc = C.HOOP_RIM_D / 2 + t                    # 림 파이프 중심의 반지름
    zr = C.HOOP_RIM_Z - t
    out = []
    n = 16
    for i in range(n):
        a0, a1 = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n
        x0, y0 = w(C.HOOP_R + rc * math.cos(a0), rc * math.sin(a0))
        x1, y1 = w(C.HOOP_R + rc * math.cos(a1), rc * math.sin(a1))
        out.append(f'<geom name="rim{i}" type="capsule" fromto="{x0:.5f} {y0:.5f} {zr:.5f} {x1:.5f} {y1:.5f} {zr:.5f}" '
                   f'size="{t}" rgba="0.95 0.45 0.1 1"/>')
    q = _yaw_quat(yaw)
    back = C.HOOP_R + rc + t                     # 림 뒤쪽 끝
    xb = back + 0.04                             # 백보드 (림에서 4cm 뒤)
    bx, by = w((back + xb) / 2, 0)
    out.append(f'<geom name="hoop_bracket" type="box" pos="{bx:.5f} {by:.5f} {zr:.5f}" size="0.022 0.03 0.008" '
               f'quat="{q}" rgba="0.95 0.45 0.1 1"/>')
    top = C.HOOP_RIM_Z + 0.25
    px, py = w(xb, 0)
    out.append(f'<geom name="hoop_board" type="box" pos="{px:.5f} {py:.5f} {(C.HOOP_RIM_Z - 0.05 + top) / 2:.5f}" '
               f'size="0.004 0.225 {(top - C.HOOP_RIM_Z + 0.05) / 2:.5f}" quat="{q}" rgba="0.85 0.9 0.95 0.35"/>')
    for side in (1, -1):
        x, y = w(xb + 0.015, side * 0.235)
        out.append(f'<geom name="hoop_post{"lr"[side < 0]}" type="box" pos="{x:.5f} {y:.5f} {top / 2:.5f}" '
                   f'size="0.01 0.01 {top / 2:.5f}" quat="{q}" rgba="0.75 0.76 0.78 1"/>')
    return "\n    ".join(out)


def build_xml(game="stack"):
    lim = {n: [math.radians(v) for v in C.SERVOS[n]["limit_deg"]] for n in C.JOINT_NAMES[:5]}
    hb = C.BLOCK / 2
    hand_grip = C.L3 - C.WRIST_TO_ROLL        # hand 좌표계에서 잡는 지점
    hand_tip = C.WRIST_TO_TIP - C.WRIST_TO_ROLL
    finger_open = hb + 0.012                  # 완전히 열었을 때 손가락 안쪽 면 (중심에서)
    finger_t = 0.004                          # 손가락 두께 (반)
    close_max = finger_open - 0.004           # 손가락끼리 닿지 않을 만큼만 닫힘
    palm_gap = 0.010                          # 블록 뒷면과 그리퍼 몸체 사이 여유
    finger_start = hand_grip - hb - palm_gap  # 손가락은 그리퍼 몸체 앞면부터 그리퍼 끝까지
    finger_hz = (hand_tip - finger_start) / 2
    finger_cz = (hand_tip + finger_start) / 2 - hand_grip

    plate_cx = (C.PLATE_LEN / 2) - C.PLATE_BACK
    # 그리퍼 서보 몸통: 손가락 판에서 1.2~5cm 떨어져 서 있음 (사진 추정)
    # hand 좌표계 -x 가 "그리퍼를 수평으로 했을 때 위쪽"
    grip_servo_x = -0.031 if C.GRIPPER_SERVO_UP else 0.031

    blocks = []
    colors = ["0.95 0.35 0.3 1", "0.3 0.7 0.95 1", "0.35 0.85 0.45 1", "0.95 0.8 0.3 1"]
    for i in range(C.N_BLOCKS):
        (x, y, z), yaw = block_start(i, game)
        blocks.append(f"""
    <body name="block{i}" pos="{x} {y} {z}" quat="{_yaw_quat(yaw)}">
      <freejoint name="block{i}"/>
      <geom class="block" size="{hb} {hb} {hb}" rgba="{colors[i % 4]}"/>
    </body>""")

    tx, ty = C.TOWER_XY
    tyaw = math.atan2(ty, tx)
    pads = ""
    if C.PAD_HEIGHT > 0:
        ph = C.PAD_HEIGHT / 2
        # 트레이 받침대: 블록 호를 덮는 상자 여러 개
        tray = tray_positions(game)
        pads = f"""
""" + "".join(
            f'\n    <geom name="tray_pad{i}" type="box" pos="{x} {y} {ph}" size="0.035 0.035 {ph}" '
            f'quat="{_yaw_quat(math.atan2(y, x))}" rgba="0.6 0.5 0.4 1"/>' for i, (x, y) in enumerate(tray)) + f"""
    <geom name="tower_pad" type="box" pos="{tx} {ty} {ph}" size="0.04 0.04 {ph}" quat="{_yaw_quat(tyaw)}" rgba="0.6 0.5 0.4 1"/>"""

    if game == "hoop":
        scene = hoop_xml()
    else:
        scene = (f'<geom name="tower_mark" class="visual" type="box" pos="{tx} {ty} {C.PAD_HEIGHT + 0.0006}" '
                 f'size="{hb + 0.002} {hb + 0.002} 0.0005" quat="{_yaw_quat(tyaw)}" rgba="0.9 0.2 0.2 0.5"/>')

    def servo(name, pos, size, mass):
        return (f'<geom name="{name}" type="box" pos="{pos}" size="{size}" mass="{mass}" '
                f'rgba="0.1 0.1 0.12 1"/>')

    xml = f"""
<mujoco model="robocon_6dof">
  <compiler angle="radian" autolimits="true"/>
  <option timestep="0.002" integrator="implicitfast" cone="elliptic" impratio="10"/>
  <visual>
    <global offwidth="1280" offheight="720"/>
    <headlight ambient="0.4 0.4 0.4" diffuse="0.6 0.6 0.6"/>
  </visual>

  <default>
    <joint armature="0.005" damping="0.02"/>
    <geom friction="0.8 0.01 0.001" solref="0.004 1" solimp="0.95 0.99 0.001"/>
    <default class="link">
      <geom type="box" rgba="0.15 0.15 0.18 1"/>
    </default>
    <default class="visual">
      <geom contype="0" conaffinity="0" group="2"/>
    </default>
    <default class="finger">
      <geom type="box" friction="1.5 0.02 0.002" condim="6" rgba="0.25 0.25 0.28 1"/>
    </default>
    <default class="block">
      <geom type="box" mass="{C.BLOCK_MASS}" friction="0.7 0.01 0.001" condim="4"/>
    </default>
  </default>

  <asset>
    <texture name="grid" type="2d" builtin="checker" rgb1="0.82 0.82 0.8" rgb2="0.75 0.75 0.73"
             width="300" height="300"/>
    <material name="table" texture="grid" texrepeat="10 10"/>
  </asset>

  <worldbody>
    <light pos="0.2 0.3 0.8" dir="-0.2 -0.3 -1" diffuse="0.6 0.6 0.6"/>
    <geom name="table" type="plane" size="0.6 0.6 0.01" material="table"/>
    <geom name="plate" type="box" pos="{plate_cx} 0 {C.PLATE_THICK / 2}"
          size="{C.PLATE_LEN / 2} {C.PLATE_WIDTH / 2} {C.PLATE_THICK / 2}" rgba="0.12 0.12 0.14 1"/>
    <geom name="pedestal" class="visual" type="box" pos="0 0 {(C.H0 - 0.02) / 2}"
          size="0.032 0.028 {(C.H0 - 0.02) / 2}" rgba="0.15 0.15 0.18 1"/>
    {scene}
    {pads}

    <body name="base" pos="0 0 0">
      <joint name="base_yaw" axis="0 0 1" range="{lim['base_yaw'][0]} {lim['base_yaw'][1]}"/>
      <geom class="visual" type="box" pos="0 0 {C.H0 - 0.01}" size="0.025 0.035 0.012"
            rgba="0.15 0.15 0.18 1" mass="0.03"/>
      {servo("shoulder_servo", f"0 0.025 {C.H0}", "0.02 0.01 0.02", 0.06)}

      <body name="upper_arm" pos="{C.SHOULDER_OFFSET} 0 {C.H0}">
        <joint name="shoulder" axis="0 1 0" range="{lim['shoulder'][0]} {lim['shoulder'][1]}"/>
        <geom class="link" pos="0 0 {C.L1 / 2}" size="0.012 0.028 {C.L1 / 2 - 0.012}" mass="0.05"/>

        <body name="forearm" pos="0 0 {C.L1}">
          <joint name="elbow" axis="0 1 0" range="{lim['elbow'][0]} {lim['elbow'][1]}"/>
          {servo("elbow_servo", "0 0 0.006", "0.02 0.02 0.01", 0.06)}
          <geom class="link" pos="0 0 {C.L2 / 2}" size="0.012 0.026 {C.L2 / 2 - 0.004}" mass="0.03"/>

          <body name="wrist" pos="0 0 {C.L2}">
            <joint name="wrist_pitch" axis="0 1 0" range="{lim['wrist_pitch'][0]} {lim['wrist_pitch'][1]}"/>
            {servo("wrist_servo", f"0 0 {C.WRIST_TO_ROLL / 2}", f"0.02 0.012 {C.WRIST_TO_ROLL / 2 - 0.004}", 0.08)}

            <body name="hand" pos="0 0 {C.WRIST_TO_ROLL}">
              <joint name="wrist_roll" axis="0 0 1" range="{lim['wrist_roll'][0]} {lim['wrist_roll'][1]}"/>
              {servo("roll_servo", "0 0 0.012", "0.01 0.02 0.012", 0.055)}
              <geom name="palm" class="link" pos="0 0 {finger_start - 0.013}"
                    size="0.015 {finger_open + 2 * finger_t} 0.013" mass="0.04"/>
              {servo("grip_servo", f"{grip_servo_x} 0 {finger_start - 0.02}", "0.019 0.01 0.02", 0.055)}
              <site name="grip_center" pos="0 0 {hand_grip}" size="0.004" rgba="1 0 0 1"/>

              <body name="finger_l" pos="0 {finger_open + finger_t} {hand_grip}">
                <joint name="finger_l" type="slide" axis="0 -1 0" range="0 {close_max}"/>
                <geom class="finger" pos="0 0 {finger_cz}"
                      size="0.012 {finger_t} {finger_hz}" mass="0.01"/>
              </body>
              <body name="finger_r" pos="0 {-(finger_open + finger_t)} {hand_grip}">
                <joint name="finger_r" type="slide" axis="0 1 0" range="0 {close_max}"/>
                <geom class="finger" pos="0 0 {finger_cz}"
                      size="0.012 {finger_t} {finger_hz}" mass="0.01"/>
              </body>
            </body>
          </body>
        </body>
      </body>
    </body>
    {''.join(blocks)}
  </worldbody>

  <contact>
    <exclude body1="base" body2="forearm"/>
    <exclude body1="upper_arm" body2="wrist"/>
    <exclude body1="forearm" body2="hand"/>
  </contact>

  <actuator>
"""
    gain = dict(kp=60, kv=1.5)
    for name in C.JOINT_NAMES[:5]:
        tq = C.SERVOS[name]["torque"]
        lo, hi = lim[name]
        xml += (f'    <position name="{name}" joint="{name}" kp="{gain["kp"]}" kv="{gain["kv"]}" '
                f'ctrlrange="{lo} {hi}" forcerange="{-tq} {tq}"/>\n')
    grip_force = 8.0
    for f in ("finger_l", "finger_r"):
        xml += (f'    <position name="{f}" joint="{f}" kp="400" kv="4" ctrlrange="0 {close_max}" '
                f'forcerange="{-grip_force} {grip_force}"/>\n')
    xml += "  </actuator>\n</mujoco>\n"
    return xml, close_max


if __name__ == "__main__":
    print(build_xml(C.GAME)[0])
