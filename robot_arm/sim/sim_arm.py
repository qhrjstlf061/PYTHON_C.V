"""시뮬레이션 로봇팔: 실제 아두이노 + 서보 대신 MuJoCo 로봇을 움직입니다.

실제 로봇과 같은 입력을 받습니다:  send_us([6개 펄스])  (시리얼 패킷과 같은 내용)
내부 동작 순서 (현실을 흉내 냄):
  1) 통신 지연 (SIM_LATENCY_TICKS)
  2) 아두이노 펌웨어의 동작 다듬기 (common.motion.MotionShaper, 펌웨어와 같은 로직)
  3) 서보 특성: 데드밴드, 최대 속도, 기어 유격
  4) MuJoCo 위치 제어 액추에이터 (토크 한계 = 서보 토크)
"""
import collections
import math
import os
import sys

import mujoco
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import config as C  # noqa: E402
from common import servo_map as S  # noqa: E402
from common.motion import MotionShaper  # noqa: E402
from sim import model_builder  # noqa: E402

DT_CTRL = 1.0 / C.CONTROL_HZ


RIM_NEAR_M = 0.045       # 림 파이프에서 이만큼 안(수평)이면 "림 밑" (손가락, 블록이 앞으로 2cm쯤 나와 있음)
RIM_WARN_HOLD_S = 1.0    # 림 경고를 띄운 뒤 유지하는 시간 (깜빡이지 않게)


class ServoSim:
    """서보 한 개의 현실 특성."""

    def __init__(self, name, start_us):
        s = C.SERVOS[name]
        self.name = name
        self.deadband = s["deadband_us"]
        self.speed = s["speed"]
        self.accepted_us = float(start_us)
        self.setpoint = S.us_to_angle(name, start_us) if name != "gripper" else S.us_to_grip(start_us)
        self.out = self.setpoint
        self.backlash = math.radians(C.SIM_BACKLASH_DEG) if name != "gripper" else 0.0

    def update(self, us, dt):
        # 데드밴드: 아주 작은 변화는 서보가 반응하지 않음
        if abs(us - self.accepted_us) > self.deadband:
            self.accepted_us = us
        if self.name == "gripper":
            target = S.us_to_grip(self.accepted_us)
            max_step = self.speed * dt / math.radians(90)   # 0~1을 약 90도 회전으로 가정
        else:
            target = S.us_to_angle(self.name, self.accepted_us)
            max_step = self.speed * dt
        # 최대 속도
        self.setpoint += max(-max_step, min(max_step, target - self.setpoint))
        # 기어 유격: 방향이 바뀌면 유격만큼은 출력축이 따라오지 않음
        half = self.backlash / 2
        if self.setpoint > self.out + half:
            self.out = self.setpoint - half
        elif self.setpoint < self.out - half:
            self.out = self.setpoint + half
        if self.backlash == 0:
            self.out = self.setpoint
        return self.out


class SimArm:
    def __init__(self, start_us=None, game="stack"):
        self.game = game                          # "stack" 탑 쌓기 / "hoop" 골대에 넣기 (장면과 점수)
        xml, self.close_max = model_builder.build_xml(game)
        self.model = mujoco.MjModel.from_xml_string(xml)
        self.data = mujoco.MjData(self.model)
        self.substeps = max(1, int(round(DT_CTRL / self.model.opt.timestep)))
        self.act = {n: self.model.actuator(n).id for n in list(C.JOINT_NAMES[:5]) + ["finger_l", "finger_r"]}
        self.jnt_qpos = {n: self.model.jnt_qposadr[self.model.joint(n).id] for n in C.JOINT_NAMES[:5]}
        self.grip_site = self.model.site("grip_center").id
        self.rim_bodies = [self.model.body(n).id for n in ("wrist", "hand")]   # 림 걸림 확인에 쓰는 손목, 손
        self.block_ids = [self.model.body(f"block{i}").id for i in range(C.N_BLOCKS)]
        arm_bodies = {self.model.body(n).id for n in
                      ("base", "upper_arm", "forearm", "wrist", "hand", "finger_l", "finger_r")}
        self.arm_geoms = {g for g in range(self.model.ngeom) if self.model.geom_bodyid[g] in arm_bodies}
        self.floor_geoms = {self.model.geom("table").id, self.model.geom("plate").id}

        if start_us is None:
            start_us = [C.SERVOS[n]["center_us"] for n in C.JOINT_NAMES[:5]] + [S.grip_to_us(0.0)]
        self.goals = 0
        self.reset(start_us)

    def reset(self, start_us):
        mujoco.mj_resetData(self.model, self.data)
        for n, u in zip(C.JOINT_NAMES[:5], start_us[:5]):
            self.data.qpos[self.jnt_qpos[n]] = S.us_to_angle(n, u)
        self.cmd = list(start_us)
        self.queue = collections.deque([list(start_us)] * C.SIM_LATENCY_TICKS)
        self.shaper = MotionShaper(start_us)
        self.servos = [ServoSim(n, u) for n, u in zip(C.JOINT_NAMES, start_us)]
        self._apply([s.out for s in self.servos])
        mujoco.mj_forward(self.model, self.data)
        self._above = [p[2] > C.HOOP_RIM_Z for p in self.block_positions()]
        self._rim_t = None

    def reset_blocks(self):
        for i, bid in enumerate(self.block_ids):
            (x, y, z), yaw = model_builder.block_start(i, self.game)
            adr = self.model.jnt_qposadr[self.model.body_jntadr[bid]]
            self.data.qpos[adr:adr + 3] = (x, y, z)
            self.data.qpos[adr + 3:adr + 7] = (math.cos(yaw / 2), 0, 0, math.sin(yaw / 2))
            vadr = self.model.jnt_dofadr[self.model.body_jntadr[bid]]
            self.data.qvel[vadr:vadr + 6] = 0
        mujoco.mj_forward(self.model, self.data)
        self.goals = 0
        self._above = [p[2] > C.HOOP_RIM_Z for p in self.block_positions()]

    # ----- 아두이노로 패킷을 보내는 것과 같은 역할 -----
    def send_us(self, us6):
        self.cmd = [int(u) for u in us6]

    def _apply(self, outs):
        for n, a in zip(C.JOINT_NAMES[:5], outs[:5]):
            self.data.ctrl[self.act[n]] = a
        finger = outs[5] * self.close_max
        self.data.ctrl[self.act["finger_l"]] = finger
        self.data.ctrl[self.act["finger_r"]] = finger

    def step(self):
        """제어 한 주기(20ms) 진행."""
        self.queue.append(list(self.cmd))
        arrived = self.queue.popleft()
        shaped = self.shaper.update(arrived, DT_CTRL)          # 아두이노 펌웨어
        outs = [s.update(u, DT_CTRL) for s, u in zip(self.servos, shaped)]   # 서보
        self._apply(outs)
        for _ in range(self.substeps):
            mujoco.mj_step(self.model, self.data)
        if self.game == "hoop":
            self._count_goals()
        return shaped

    def _count_goals(self):
        """블록 중심이 림 높이를 위에서 아래로, 림 안쪽에서 지나가면 골 (그리퍼에 쥔 채로는 안 셈)."""
        hx, hy = C.HOOP_XY
        gp = self.grip_point()
        holding = self.servos[5].out > 0.5
        for i, p in enumerate(self.block_positions()):
            above = p[2] > C.HOOP_RIM_Z
            if self._above[i] and not above and math.hypot(p[0] - hx, p[1] - hy) < C.HOOP_RIM_D / 2:
                if not (holding and np.linalg.norm(p - gp) < C.BLOCK * 0.75):
                    self.goals += 1
            self._above[i] = above

    def rim_stuck(self, target):
        """골대 모드: 그리퍼가 림 바로 밑에서 위로 가려는데 못 올라가는지 (림에 걸림). 화면 경고용, 제어 주기마다 부름.

        그리퍼, 손, 손목 중 하나가 림 파이프 근처(수평 RIM_NEAR_M 안)에서 림 높이 바로 아래에 있고, 목표는
        그리퍼보다 2cm 넘게 위에 있으면 걸린 것으로 봄 (거기서는 위로 가면 림에 닿음).
        한 번 뜨면 RIM_WARN_HOLD_S초 동안 유지."""
        if self.game != "hoop":
            return False
        g = self.grip_point()
        now = self.data.time
        if target[2] - g[2] > 0.02:
            hx, hy = C.HOOP_XY
            rc = C.HOOP_RIM_D / 2 + C.HOOP_TUBE
            for p in [g] + [self.data.xpos[b] for b in self.rim_bodies]:
                near = abs(math.hypot(p[0] - hx, p[1] - hy) - rc) < RIM_NEAR_M
                if near and C.HOOP_RIM_Z - 0.08 < p[2] < C.HOOP_RIM_Z + 0.01:
                    self._rim_t = now
                    break
        return self._rim_t is not None and now - self._rim_t < RIM_WARN_HOLD_S

    # ----- 상태 읽기 -----
    def floor_hits(self):
        """지금 테이블이나 바닥판에 닿아 있는 로봇 부품 이름 목록."""
        hits = set()
        for c in self.data.contact[:self.data.ncon]:
            for a, b in ((c.geom1, c.geom2), (c.geom2, c.geom1)):
                if a in self.arm_geoms and b in self.floor_geoms:
                    hits.add(self.model.geom(a).name or self.model.body(self.model.geom_bodyid[a]).name)
        return hits

    def joint_angles(self):
        return [float(self.data.qpos[self.jnt_qpos[n]]) for n in C.JOINT_NAMES[:5]]

    def grip_point(self):
        return np.array(self.data.site_xpos[self.grip_site])

    def block_positions(self):
        return [np.array(self.data.xpos[b]) for b in self.block_ids]

    def score(self):
        """(이름, 수): 골대 모드는 넣은 골 수, 쌓기 모드는 탑 층수."""
        if self.game == "hoop":
            return "HOOP", self.goals
        return "TOWER", self.tower_height()

    def tower_height(self):
        """탑 자리 위에 서 있는 블록 층수 (블록 중심이 탑 자리 근처이고 정지해 있는 것)."""
        tx, ty = C.TOWER_XY
        gp = self.grip_point()
        holding = self.servos[5].out > 0.5
        zs = []
        for i, p in enumerate(self.block_positions()):
            if holding and np.linalg.norm(p - gp) < C.BLOCK * 0.75:
                continue                    # 그리퍼에 쥐고 있는 블록은 안 셈
            if math.hypot(p[0] - tx, p[1] - ty) < C.BLOCK * 0.6:
                zs.append(p[2] - C.PAD_HEIGHT)
        zs.sort()
        layers = 0
        for z in zs:
            expected = C.BLOCK / 2 + layers * C.BLOCK
            if abs(z - expected) < C.BLOCK * 0.3:
                layers += 1
        return layers
