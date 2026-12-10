// 로봇 계산 (파이썬 common/ 폴더를 그대로 옮김)
//   config.json  <- common/config.py  (web/export.py로 만듦)
//   ik, fk       <- common/kinematics.py
//   서보 변환    <- common/servo_map.py
//   MotionShaper <- common/motion.py   (아두이노 펌웨어 역할)
//   ServoSim     <- sim/sim_arm.py     (서보 데드밴드, 속도, 유격)
//   Teleop       <- common/teleop.py
//   Workspace    <- common/workspace.py

export const C = {};
export const rad = (d) => (d * Math.PI) / 180;
export const deg = (r) => (r * 180) / Math.PI;
export const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);

export function setConfig(cfg) {
  Object.assign(C, cfg);
}

// ---------------------------------------------------------------- 기구학
export const HORIZONTAL = 0;
export const DOWN = -Math.PI / 2;

function limits(name) {
  const [lo, hi] = C.SERVOS[name].limit_deg;
  return [rad(lo), rad(hi)];
}

function inLimits(name, v, eps = 1e-6) {
  const [lo, hi] = limits(name);
  return lo - eps <= v && v <= hi + eps;
}

// 관절 각도 -> 잡는 지점 p (x, y, z)와 그리퍼 방향 phi
export function fk(q) {
  const [yaw, q1, q2, q3] = q;
  const a1 = q1, a2 = q1 + q2, g = q1 + q2 + q3;
  const r = C.SHOULDER_OFFSET + C.L1 * Math.sin(a1) + C.L2 * Math.sin(a2) + C.L3 * Math.sin(g);
  const z = C.H0 + C.L1 * Math.cos(a1) + C.L2 * Math.cos(a2) + C.L3 * Math.cos(g);
  return { p: [r * Math.cos(yaw), r * Math.sin(yaw), z], phi: Math.PI / 2 - g };
}

// 수평 모드에서 잡는 지점 높이 z일 때의 그리퍼 방향: TILT_FROM_Z까지는 수평, 그 위로는 조금씩 위로 듦
export function carryPhi(z) {
  const d = (z - C.TILT_FROM_Z) * 100 * C.TILT_DEG_PER_CM;
  return rad(Math.min(C.TILT_MAX_DEG, Math.max(0, d)));
}

// 잡는 지점 (x, y, z)에 그리퍼 방향 phi로 가기 위한 관절 각도. 못 가면 가장 가까운 자세와 ok=false
export function ik(x, y, z, phi = HORIZONTAL, qPrev = null) {
  const r = Math.hypot(x, y);
  let yaw = r > 1e-6 ? Math.atan2(y, x) : qPrev ? qPrev[0] : 0;
  let ok = true, reason = "";
  if (!inLimits("base_yaw", yaw)) {
    const [lo, hi] = limits("base_yaw");
    yaw = clamp(yaw, lo, hi);
    ok = false; reason = "base range";
  }
  const g = Math.PI / 2 - phi;
  let wr = r - C.L3 * Math.sin(g) - C.SHOULDER_OFFSET;
  let wz = z - C.L3 * Math.cos(g) - C.H0;
  let d = Math.hypot(wr, wz);
  const reach = C.L1 + C.L2;
  if (d > reach * 0.9999) {
    const s = (reach * 0.9999) / d;
    wr *= s; wz *= s; d = reach * 0.9999;
    ok = false; reason = "too far";
  }
  const minReach = Math.abs(C.L1 - C.L2);
  if (d < minReach * 1.0001) {
    const s = (minReach * 1.0001) / Math.max(d, 1e-9);
    wr *= s; wz *= s; d = minReach * 1.0001;
    ok = false; reason = "too close";
  }
  const beta = Math.atan2(wr, wz);
  const c2 = clamp((d * d - C.L1 ** 2 - C.L2 ** 2) / (2 * C.L1 * C.L2), -1, 1);

  const cands = [];
  for (const sign of [1, -1]) {
    const q2 = sign * Math.acos(c2);
    const q1 = beta - Math.atan2(C.L2 * Math.sin(q2), C.L1 + C.L2 * Math.cos(q2));
    const q3 = g - q1 - q2;
    const valid = inLimits("shoulder", q1) && inLimits("elbow", q2) && inLimits("wrist_pitch", q3);
    cands.push([valid, [yaw, q1, q2, q3]]);
  }
  const valid = cands.filter((c) => c[0]).map((c) => c[1]);
  if (valid.length) {
    if (qPrev && valid.length > 1) {
      const d2 = (c) => (c[1] - qPrev[1]) ** 2 + (c[2] - qPrev[2]) ** 2 + (c[3] - qPrev[3]) ** 2;
      valid.sort((a, b) => d2(a) - d2(b));
    }
    return { q: valid[0], ok, reason };
  }
  // 둘 다 관절 제한을 넘으면: 제한 안으로 자른 자세 중 목표에 가까운 것
  let best = null;
  for (const [, c] of cands) {
    const cl = c.slice();
    [[1, "shoulder"], [2, "elbow"], [3, "wrist_pitch"]].forEach(([i, n]) => {
      const [lo, hi] = limits(n);
      cl[i] = clamp(cl[i], lo, hi);
    });
    const p = fk(cl).p;
    const err = (p[0] - x) ** 2 + (p[1] - y) ** 2 + (p[2] - z) ** 2;
    if (!best || err < best[0]) best = [err, cl];
  }
  return { q: best[1], ok: false, reason: "joint limit" };
}

// ---------------------------------------------------------------- 서보 펄스 변환
export function radPerUs(name) {
  return rad(C.SERVOS[name].travel_deg) / (C.US_MAX - C.US_MIN);
}

export function usLimits(name) {
  const s = C.SERVOS[name];
  if (name === "gripper") {
    if (s.us_range) return s.us_range.slice();
    return [Math.min(s.open_us, s.close_us), Math.max(s.open_us, s.close_us)];
  }
  const a = angleToUs(name, rad(s.limit_deg[0]), false);
  const b = angleToUs(name, rad(s.limit_deg[1]), false);
  return [Math.max(C.US_MIN, Math.min(a, b)), Math.min(C.US_MAX, Math.max(a, b))];
}

export function angleToUs(name, angle, doClamp = true) {
  const s = C.SERVOS[name];
  let us = s.center_us + (s.direction * angle) / radPerUs(name);
  if (doClamp) {
    const [lo, hi] = usLimits(name);
    us = clamp(us, lo, hi);
  }
  return us;
}

export function usToAngle(name, us) {
  const s = C.SERVOS[name];
  return s.direction * (us - s.center_us) * radPerUs(name);
}

export function gripToUs(f) {
  const s = C.SERVOS.gripper;
  return s.open_us + clamp(f, 0, 1) * (s.close_us - s.open_us);
}

export function usToGrip(us) {
  const s = C.SERVOS.gripper;
  return clamp((us - s.open_us) / (s.close_us - s.open_us), 0, 1);
}

export function jointsToUs(q5, grip) {
  const out = C.JOINT_NAMES.slice(0, 5).map((n, i) => angleToUs(n, q5[i]));
  out.push(gripToUs(grip));
  return out.map((u) => Math.round(u));
}

// ---------------------------------------------------------------- 동작 다듬기 (아두이노 펌웨어)
// 아두이노는 float, 여기는 double이라 "딱 경계"인 값에서 서로 다른 쪽으로 갈 수 있어 경계에 여유를 줌
const TIE_EPS = 1e-3;

class AxisShaper {
  constructor(startUs) {
    this.pos = startUs;
    this.vel = 0;
    this.maxVel = C.SHAPER_MAX_VEL_US;
    this.maxAcc = C.SHAPER_MAX_ACC_US;
    this.snap = C.SHAPER_SNAP_US;
  }

  update(target, dt) {
    const err = target - this.pos;
    if (Math.abs(err) <= this.snap + TIE_EPS && Math.abs(this.vel) <= this.maxAcc * dt + TIE_EPS) {
      this.pos = target;
      this.vel = 0;
      return this.pos;
    }
    const vStop = Math.sqrt(2 * this.maxAcc * Math.abs(err));       // 남은 거리 안에서 멈출 수 있는 속도
    const vDes = Math.sign(err) * Math.min(this.maxVel, vStop);
    const dv = this.maxAcc * dt;
    this.vel = clamp(vDes, this.vel - dv, this.vel + dv);
    let step = this.vel * dt;
    if (Math.abs(step) >= Math.abs(err) - TIE_EPS) {                   // 목표를 넘어가지 않게
      step = err;
      this.vel = 0;
    }
    this.pos += step;
    return this.pos;
  }
}

export class MotionShaper {
  constructor(startUs) {
    this.axes = startUs.map((u) => new AxisShaper(u));
  }

  update(target, dt) {
    return this.axes.map((ax, i) => ax.update(target[i], dt));
  }
}

// ---------------------------------------------------------------- 서보 한 개의 현실 특성
export class ServoSim {
  constructor(name, startUs) {
    const s = C.SERVOS[name];
    this.name = name;
    this.deadband = s.deadband_us;
    this.speed = s.speed;
    this.accepted = startUs;
    this.setpoint = name === "gripper" ? usToGrip(startUs) : usToAngle(name, startUs);
    this.out = this.setpoint;
    this.backlash = name === "gripper" ? 0 : rad(C.SIM_BACKLASH_DEG);
  }

  update(us, dt) {
    if (Math.abs(us - this.accepted) > this.deadband) this.accepted = us;   // 데드밴드
    let target, maxStep;
    if (this.name === "gripper") {
      target = usToGrip(this.accepted);
      maxStep = (this.speed * dt) / rad(90);       // 0~1을 약 90도 회전으로 가정
    } else {
      target = usToAngle(this.name, this.accepted);
      maxStep = this.speed * dt;
    }
    this.setpoint += clamp(target - this.setpoint, -maxStep, maxStep);      // 최대 속도
    const half = this.backlash / 2;                                         // 기어 유격
    if (this.setpoint > this.out + half) this.out = this.setpoint - half;
    else if (this.setpoint < this.out - half) this.out = this.setpoint + half;
    if (this.backlash === 0) this.out = this.setpoint;
    return this.out;
  }
}

// ---------------------------------------------------------------- 조종기
export class Teleop {
  constructor() {
    this.target = C.HOME_TARGET.slice();
    this.phi = HORIZONTAL;
    this.grip = 0;
    this.q = ik(...this.target, this.gripPhi()).q;
    this.ok = true;
    this.reason = "";
  }

  setTarget(x, y, z) {
    this.target = [x, y, Math.max(z, C.MIN_GRIP_Z)];
  }

  // 지금 목표에서 쓸 그리퍼 방향 (수평 모드는 높은 곳에서 살짝 들림)
  gripPhi() {
    return this.phi === HORIZONTAL ? carryPhi(this.target[2]) : this.phi;
  }

  solve() {
    const res = ik(...this.target, this.gripPhi(), this.q);
    this.q = res.q; this.ok = res.ok; this.reason = res.reason;
    if (!res.ok) {
      const p = fk(this.q).p;
      this.target = [p[0], p[1], Math.max(p[2], C.MIN_GRIP_Z)];
    }
    return jointsToUs([...this.q, 0], this.grip);
  }
}

// ---------------------------------------------------------------- 그리퍼 수평으로 갈 수 있는 영역
export const toCyl = (x, y, z) => [Math.atan2(y, x), Math.hypot(x, y), z];

export class Workspace {
  constructor(phi = HORIZONTAL) {
    const STEP = 0.0025;
    this.phi = phi;
    this.step = STEP;
    this.z0 = C.MIN_GRIP_Z;
    const pts = [];
    this.bands = [];
    for (let j = 0; this.z0 + j * STEP < C.H0 + C.MAX_RADIUS + STEP - 1e-12; j++) {
      const z = this.z0 + j * STEP;
      let lo = null, hi = null;
      for (let i = 0; i * STEP < C.MAX_RADIUS + STEP - 1e-12; i++) {
        const r = i * STEP;
        if (this.ok(r, z)) {
          pts.push(r, z);
          if (lo === null) lo = r;
          hi = r;
        }
      }
      this.bands.push(lo === null ? null : [lo, hi]);
    }
    this.pts = Float64Array.from(pts);
  }

  ok(r, z) {
    const phi = this.phi === HORIZONTAL ? carryPhi(z) : this.phi;
    return z >= C.MIN_GRIP_Z - 1e-9 && ik(r, 0, z, phi).ok;
  }

  // (r, z) -> 갈 수 있는 가장 가까운 [r, z, 바뀌었는지]
  nearest(r, z) {
    if (this.ok(r, z)) return [r, z, false];
    const p = this.pts;
    let bi = 0, bd = Infinity;
    for (let i = 0; i < p.length; i += 2) {
      const d = (p[i] - r) ** 2 + (p[i + 1] - z) ** 2;
      if (d < bd) { bd = d; bi = i; }
    }
    const r0 = p[bi], z0 = p[bi + 1];
    let lo = 0, hi = 1;
    for (let k = 0; k < 12; k++) {          // 갈 수 있는 점과 못 가는 점 사이에서 경계를 찾음
      const mid = 0.5 * (lo + hi);
      if (this.ok(r0 + (r - r0) * mid, z0 + (z - z0) * mid)) lo = mid;
      else hi = mid;
    }
    return [r0 + (r - r0) * lo, z0 + (z - z0) * lo, true];
  }

  rBand(z) {
    const i = Math.round((z - this.z0) / this.step);
    return i >= 0 && i < this.bands.length ? this.bands[i] : null;
  }
}
