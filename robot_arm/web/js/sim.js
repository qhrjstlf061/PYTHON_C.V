// 시뮬레이션 로봇팔 (파이썬 sim/sim_arm.py를 그대로 옮김). MuJoCo 공식 웹 버전으로 같은 물리를 돌림
//   send_us(6개 펄스) -> 통신 지연 -> MotionShaper(펌웨어) -> ServoSim(서보) -> MuJoCo

import { C, MotionShaper, ServoSim, usToAngle, gripToUs } from "./robot.js";

export const DT_CTRL = () => 1 / C.CONTROL_HZ;
const RIM_NEAR_M = 0.045;      // 림 파이프에서 이만큼 안(수평)이면 "림 밑" (sim_arm.py와 같음)
const RIM_WARN_HOLD_S = 1.0;   // 림 경고를 띄운 뒤 유지하는 시간

export class SimArm {
  constructor(mj, xml) {
    this.mj = mj;
    this.model = mj.MjModel.from_xml_string(xml);
    this.data = new mj.MjData(this.model);
    const m = this.model;
    this.substeps = Math.max(1, Math.round(DT_CTRL() / m.opt.timestep));
    const id = (fn, name) => {
      const h = m[fn](name);
      const i = h.id;
      h.delete();
      return i;
    };
    this.act = {};
    for (const n of [...C.JOINT_NAMES.slice(0, 5), "finger_l", "finger_r"]) this.act[n] = id("actuator", n);
    this.jntQpos = {};
    for (const n of C.JOINT_NAMES.slice(0, 5)) this.jntQpos[n] = m.jnt_qposadr[id("jnt", n)];
    this.gripSite = id("site", "grip_center");
    this.rimBodies = ["wrist", "hand"].map((n) => id("body", n));   // 림 걸림 확인에 쓰는 손목, 손
    this.blockIds = [];
    for (let i = 0; i < C.N_BLOCKS; i++) this.blockIds.push(id("body", `block${i}`));
    this.game = C.GAME;            // "hoop" 골대에 넣기 / "stack" 탑 쌓기 (robot.xml도 이 장면으로 내보냄)
    this.goals = 0;
    const start = [...C.JOINT_NAMES.slice(0, 5).map((n) => C.SERVOS[n].center_us), gripToUs(0)];
    this.reset(start);
  }

  reset(startUs) {
    const { mj, model: m, data: d } = this;
    mj.mj_resetData(m, d);
    const qpos = d.qpos;
    C.JOINT_NAMES.slice(0, 5).forEach((n, i) => { qpos[this.jntQpos[n]] = usToAngle(n, startUs[i]); });
    this.cmd = startUs.slice();
    this.queue = Array.from({ length: C.SIM_LATENCY_TICKS }, () => startUs.slice());
    this.shaper = new MotionShaper(startUs);
    this.servos = C.JOINT_NAMES.map((n, i) => new ServoSim(n, startUs[i]));
    this.apply(this.servos.map((s) => s.out));
    mj.mj_forward(m, d);
    this.above = this.blockPositions().map((p) => p[2] > C.HOOP_RIM_Z);
    this.time = 0;
    this.rimT = null;
  }

  resetBlocks() {
    const { mj, model: m, data: d } = this;
    const qpos = d.qpos, qvel = d.qvel;
    this.blockIds.forEach((bid, i) => {
      const [x, y, z, yaw] = C.BLOCK_START[i];
      const j = m.body_jntadr[bid];
      const a = m.jnt_qposadr[j];
      qpos.set([x, y, z, Math.cos(yaw / 2), 0, 0, Math.sin(yaw / 2)], a);
      const v = m.jnt_dofadr[j];
      for (let k = 0; k < 6; k++) qvel[v + k] = 0;
    });
    mj.mj_forward(m, d);
    this.goals = 0;
    this.above = this.blockPositions().map((p) => p[2] > C.HOOP_RIM_Z);
  }

  // 아두이노로 패킷을 보내는 것과 같은 역할
  sendUs(us6) { this.cmd = us6.map((u) => Math.trunc(u)); }

  apply(outs) {
    const ctrl = this.data.ctrl;
    C.JOINT_NAMES.slice(0, 5).forEach((n, i) => { ctrl[this.act[n]] = outs[i]; });
    const f = outs[5] * C.CLOSE_MAX;
    ctrl[this.act.finger_l] = f;
    ctrl[this.act.finger_r] = f;
  }

  // 제어 한 주기(20ms) 진행
  step() {
    const dt = DT_CTRL();
    this.queue.push(this.cmd.slice());
    const arrived = this.queue.shift();
    const shaped = this.shaper.update(arrived, dt);                 // 아두이노 펌웨어
    const outs = this.servos.map((s, i) => s.update(shaped[i], dt)); // 서보
    this.apply(outs);
    for (let k = 0; k < this.substeps; k++) this.mj.mj_step(this.model, this.data);
    this.time += this.substeps * this.model.opt.timestep;
    if (this.game === "hoop") this.countGoals();
    return shaped;
  }

  // 블록 중심이 림 높이를 위에서 아래로, 림 안쪽에서 지나가면 골 (그리퍼에 쥔 채로는 안 셈)
  countGoals() {
    const [hx, hy] = C.HOOP_XY;
    const g = this.gripPoint();
    const holding = this.servos[5].out > 0.5;
    this.blockPositions().forEach((p, i) => {
      const above = p[2] > C.HOOP_RIM_Z;
      if (this.above[i] && !above && Math.hypot(p[0] - hx, p[1] - hy) < C.HOOP_RIM_D / 2) {
        if (!(holding && Math.hypot(p[0] - g[0], p[1] - g[1], p[2] - g[2]) < C.BLOCK * 0.75)) this.goals += 1;
      }
      this.above[i] = above;
    });
  }

  // 골대 모드: 그리퍼가 림 바로 밑에서 위로 가려는데 못 올라가는지 (림에 걸림). 화면 경고용, 제어 주기마다 부름.
  // 그리퍼, 손, 손목 중 하나가 림 파이프 근처에서 림 높이 바로 아래에 있고, 목표는 그리퍼보다 2cm 넘게 위면 걸린 것
  rimStuck(target) {
    if (this.game !== "hoop") return false;
    const g = this.gripPoint();
    if (target[2] - g[2] > 0.02) {
      const [hx, hy] = C.HOOP_XY;
      const rc = C.HOOP_RIM_D / 2 + C.HOOP_TUBE;
      const xp = this.data.xpos;
      const pts = [g, ...this.rimBodies.map((b) => [xp[3 * b], xp[3 * b + 1], xp[3 * b + 2]])];
      for (const p of pts) {
        const near = Math.abs(Math.hypot(p[0] - hx, p[1] - hy) - rc) < RIM_NEAR_M;
        if (near && C.HOOP_RIM_Z - 0.08 < p[2] && p[2] < C.HOOP_RIM_Z + 0.01) { this.rimT = this.time; break; }
      }
    }
    return this.rimT !== null && this.time - this.rimT < RIM_WARN_HOLD_S;
  }

  // [이름, 수]: 골대 모드는 넣은 골 수, 쌓기 모드는 탑 층수
  score() {
    return this.game === "hoop" ? ["HOOP", this.goals] : ["TOWER", this.towerHeight()];
  }

  blockPositions() {
    const xp = this.data.xpos;
    return this.blockIds.map((b) => [xp[3 * b], xp[3 * b + 1], xp[3 * b + 2]]);
  }

  gripPoint() {
    const s = this.data.site_xpos, i = 3 * this.gripSite;
    return [s[i], s[i + 1], s[i + 2]];
  }

  // 탑 자리 위에 서 있는 블록 층수
  towerHeight() {
    const [tx, ty] = C.TOWER_XY;
    const g = this.gripPoint();
    const holding = this.servos[5].out > 0.5;
    const zs = this.blockPositions()
      .filter((p) => !(holding && Math.hypot(p[0] - g[0], p[1] - g[1], p[2] - g[2]) < C.BLOCK * 0.75))   // 쥐고 있는 블록은 안 셈
      .filter((p) => Math.hypot(p[0] - tx, p[1] - ty) < C.BLOCK * 0.6)
      .map((p) => p[2] - C.PAD_HEIGHT)
      .sort((a, b) => a - b);
    let layers = 0;
    for (const z of zs) {
      if (Math.abs(z - (C.BLOCK / 2 + layers * C.BLOCK)) < C.BLOCK * 0.3) layers += 1;
    }
    return layers;
  }
}
