// 손 -> 로봇 목표 (파이썬 cv/ 폴더를 그대로 옮김)
//   OneEuro      <- cv/filters.py
//   HandMapper   <- cv/hand_mapping.py
//   handFor      <- cv/hand_mapping.py hand_for
//   FakeHand     <- cv/sources.py FakeHand (웹캠 없이 시험하는 가짜 손)
//   HandTracker  <- cv/hand_tracker.py (MediaPipe 손 인식)

import { C, rad, deg, clamp, HORIZONTAL, Workspace, toCyl } from "./robot.js";

const EDGE_M = 0.005;   // 손이 가리키는 곳이 갈 수 있는 곳에서 이만큼 넘게 벗어나면 "가장자리" 표시

export const PALM = [0, 5, 9, 13, 17];
export const THUMB_TIP = 4, INDEX_TIP = 8;
export const FINGER_TIPS = [8, 12, 16, 20];   // 검지, 중지, 약지, 새끼 끝
export const HAND_CONNECTIONS = [[0, 1], [1, 2], [2, 3], [3, 4], [0, 5], [5, 6], [6, 7], [7, 8],
  [5, 9], [9, 10], [10, 11], [11, 12], [9, 13], [13, 14], [14, 15], [15, 16],
  [13, 17], [17, 18], [18, 19], [19, 20], [0, 17]];

// ---------------------------------------------------------------- 떨림 줄이는 필터
export class OneEuro {
  constructor({ min_cutoff = 1.0, beta = 0.0, d_cutoff = 1.0 } = {}) {
    this.minCutoff = min_cutoff; this.beta = beta; this.dCutoff = d_cutoff;
    this.reset();
  }

  reset() { this.t = null; this.x = null; this.dx = 0; }

  static alpha(cutoff, dt) {
    const tau = 1 / (2 * Math.PI * cutoff);
    return 1 / (1 + tau / dt);
  }

  filter(x, t) {
    if (this.t === null) { this.t = t; this.x = x; this.dx = 0; return x; }
    const dt = t - this.t;
    if (dt <= 0) return this.x;
    this.t = t;
    const dx = (x - this.x) / dt;
    this.dx += OneEuro.alpha(this.dCutoff, dt) * (dx - this.dx);
    const cutoff = this.minCutoff + this.beta * Math.abs(this.dx);
    this.x += OneEuro.alpha(cutoff, dt) * (x - this.x);
    return this.x;
  }
}

// ---------------------------------------------------------------- 손 -> 목표
function map(x, src, dst) {
  const f = clamp((x - src[0]) / (src[1] - src[0]), 0, 1);
  return dst[0] + f * (dst[1] - dst[0]);
}

// 한 축(회전, 거리, 높이)을 목표 쪽으로 한 주기 옮김 -> [새 위치, 새 속도]
// 최고 속도의 free배까지는 바로 내고 (작은 고침은 늦지 않게), 나머지는 easeS초에 걸쳐 올림.
// 멈출 때는 남은 거리에서 멈출 수 있게 미리 감속 (지나치지 않음)
export function easeAxis(pos, vel, target, vmax, dt, easeS = C.CV_EASE_S, free = C.CV_EASE_FREE) {
  const err = target - pos;
  const acc = (vmax * (1 - free)) / easeS;
  const vFree = free * vmax;
  if (Math.abs(err) < 1e-7 && Math.abs(vel) <= vFree + acc * dt) return [target, 0];
  const vDes = Math.sign(err) * Math.min(vmax, vFree + Math.sqrt(2 * acc * Math.abs(err)));
  const jump = Math.abs(vel) <= vFree || Math.abs(vDes) <= vFree ? vFree : 0;
  const lim = acc * dt + jump;
  const v = clamp(vDes, vel - lim, vel + lim);
  const step = v * dt;
  if (Math.abs(step) >= Math.abs(err)) return [target, 0];
  return [pos + step, v];
}

// 손 화면 세로 위치 v -> 잡는 지점 높이. 무릎(CV_Z_KNEE) 위쪽은 더 빠르게 올라감
export function handZ(v) {
  const [kv, kz] = C.CV_Z_KNEE;
  if (v < kv) return map(v, [C.CV_V_RANGE[0], kv], [C.CV_Z_RANGE[0], kz]);
  return map(v, [kv, C.CV_V_RANGE[1]], [kz, C.CV_Z_RANGE[1]]);
}

// 반대 방향: 로봇 목표 -> 그 목표를 가리키는 손의 (u, v, size). 가짜 손 시험용
export function handFor(yaw, r, z, size0, gain = C.CV_R_GAIN) {
  const inv = (y, src, dst) => src[0] + ((y - dst[0]) / (dst[1] - dst[0])) * (src[1] - src[0]);
  const [kv, kz] = C.CV_Z_KNEE;
  const v = z > kz ? inv(z, [C.CV_V_RANGE[0], kv], [C.CV_Z_RANGE[0], kz])
    : inv(z, [kv, C.CV_V_RANGE[1]], [kz, C.CV_Z_RANGE[1]]);
  return [inv(deg(yaw), C.CV_U_RANGE, C.CV_YAW_RANGE_DEG), v, size0 * (1 + (r - C.CV_R_MID) / gain)];
}

function median(a) {
  const s = a.slice().sort((p, q) => p - q);
  const n = s.length;
  return n % 2 ? s[(n - 1) / 2] : 0.5 * (s[n / 2 - 1] + s[n / 2]);
}

// 맞추기 보조 자리 [회전, 거리]: 블록 트레이 자리들과 탑 자리 (마지막). 골대 모드는 블록 자리만
export function assistSlots(game = "stack") {
  if (game === "hoop") return C.HOOP_BLOCK_YAWS_DEG.map((y) => [rad(y), C.TRAY_R]);
  const slots = C.TRAY_YAWS_DEG.map((y) => [rad(y), C.TRAY_R]);
  slots.push([rad(C.TOWER_YAW_DEG), C.TOWER_R]);
  return slots;
}

function smoothstep(x) {
  x = clamp(x, 0, 1);
  return x * x * (3 - 2 * x);
}

export class HandMapper {
  constructor() {
    this.fU = new OneEuro(C.CV_FILTER_UV);
    this.fV = new OneEuro(C.CV_FILTER_UV);
    this.fS = new OneEuro(C.CV_FILTER_SIZE);
    this.reach = new Workspace(HORIZONTAL);    // 그리퍼 수평으로 갈 수 있는 영역
    this.rGain = C.CV_R_GAIN;                  // 거리 감도: 손 크기가 1배 커질 때 더 뻗는 거리 (m)
    this.gripMode = C.CV_GRIP_MODE;            // "fist" 주먹 / "pinch" 엄지-검지 집기
    this.size0 = null;
    this.calib = [];
    this.cur = toCyl(...C.HOME_TARGET);        // 지금 로봇에 주는 목표 (회전, 거리, 높이)
    this.curVel = [0, 0, 0];                   // 목표가 움직이는 속도 (출발·멈춤 부드럽게, easeAxis)
    this.want = this.cur.slice();              // 손이 가리키는 목표
    this.grip = 0;
    this.seen = false;
    this.edge = false;
    this.tLast = null;
    this.pinchM = null;
    this.openness = null;
    this.holding = false;                      // 손 모양이 바뀌는 중이라 목표를 멈춰 둔 상태
    this.holdStart = null;
    this.holdUntil = null;
    this.openSince = null;                     // 편 손이 처음 보인 때 (놓기 확인용)
    this.sizeOff = 0;                          // 손 모양이 바뀐 뒤 맞춘 손 크기 보정
    this.holdSizes = [];
    this.rawR = this.want[1];                  // 갈 수 있는 곳으로 옮기기 전의 거리
    this.vel = [0, 0, 0];                      // 손이 가리키는 목표가 움직이는 속도 (늦음 보정용)
    this.tWant = null;                         // want를 마지막으로 정한 시각
    this.since = 0;                            // 마지막 손 인식 뒤 지난 시간
    this.peak = 0;                             // 최근 가장 빨랐던 손 목표 속도 (멈추는 중인지 알려고)
    this.still = this.cur.slice();             // 멈춤 구간을 적용한 목표
    this.assist = C.CV_ASSIST;                 // 맞추기 보조 켜짐
    this.game = "stack";                       // "stack" 탑 쌓기 / "hoop" 골대 (보조 자리, 화면 표시)
    this.slots = assistSlots();
    this.speedMul = C.CV_SPEED;                // 따라가는 속도 배율
    this.locked = null;                        // 보조가 끌어당기는 자리 번호 (화면 표시용)
  }

  stopPredict() { this.vel = [0, 0, 0]; this.tWant = null; this.peak = 0; }
  setGame(game) { this.game = game; this.slots = assistSlots(game); }
  speed(r) { return Math.hypot(this.vel[0] * r, this.vel[1], this.vel[2]); }

  recalibrate() { this.size0 = null; this.calib = []; this.sizeOff = 0; }
  get calibrating() { return this.size0 === null; }
  get calibProgress() { return Math.min(1, this.calib.length / C.CV_CALIB_FRAMES); }
  toggleGripMode() { this.gripMode = this.gripMode === "fist" ? "pinch" : "fist"; }

  // [값, 닫기 기준, 열기 기준]: 값이 닫기 기준보다 작으면 닫고 열기 기준보다 크면 엶
  gripSignal(obs) {
    if (this.gripMode === "fist" && obs.openness != null) return [obs.openness, C.CV_FIST_CLOSE, C.CV_FIST_OPEN];
    return [obs.pinchM, C.CV_PINCH_CLOSE_M, C.CV_PINCH_OPEN_M];
  }

  // 새 카메라 프레임마다. obs = {u, v, size, pinchM, openness} 또는 null(손 없음)
  update(obs, t) {
    if (!obs) { this.seen = false; this.stopPredict(); return; }
    const gone = this.tLast === null ? null : t - this.tLast;
    if (gone === null || gone > C.CV_LOST_RESET_S) {
      [this.fU, this.fV, this.fS].forEach((f) => f.reset());
      this.sizeOff = 0;
      this.holdStart = this.holdUntil = this.openSince = null;
      this.holding = false;
      this.stopPredict();
    } else {
      this.sizeOff *= Math.exp(-gone / C.CV_SIZE_ANCHOR_TAU_S);
    }
    if (gone !== null && gone > C.CV_RECALIB_LOST_S) this.recalibrate();   // 다음 사람일 수 있음
    this.tLast = t;
    this.seen = true;
    this.pinchM = obs.pinchM;
    this.openness = obs.openness ?? null;

    if (this.size0 === null) {
      this.calib.push(obs.size);
      if (this.calib.length >= C.CV_CALIB_FRAMES) {
        this.size0 = median(this.calib);
        this.fS.reset();
      }
    }
    const u = this.fU.filter(obs.u, t);
    const v = this.fV.filter(obs.v, t);
    const sRaw = this.size0 === null ? null : obs.size / this.size0;
    let s = sRaw === null ? null : this.fS.filter(sRaw, t);

    // 잡기 / 놓기 (중간 값에서는 이전 상태 유지)
    const [x, closeAt, openAt] = this.gripSignal(obs);
    if (this.grip < 0.5 && x < closeAt) { this.grip = 1; this.holdUntil = t + C.CV_GRIP_HOLD_S; }
    else if (this.grip > 0.5 && x > openAt) {
      if (this.openSince === null) this.openSince = t;
      if (t - this.openSince >= C.CV_GRIP_OPEN_CONFIRM_S - 1e-9) {    // 한 순간 튄 값으로 놓치지 않게
        this.grip = 0;
        this.holdUntil = t + C.CV_GRIP_HOLD_S;
      }
    }
    if (!(this.grip > 0.5 && x > openAt)) this.openSince = null;

    // 손 모양이 바뀌는 중(중간 값)이거나 막 바뀌었으면 목표를 멈춰 둠
    const changing = (closeAt <= x && x <= openAt) || (this.holdUntil !== null && t < this.holdUntil);
    if (!changing) this.holdStart = null;
    else if (this.holdStart === null) this.holdStart = t;
    const wasHolding = this.holding;
    this.holding = changing && t - this.holdStart <= C.CV_GRIP_HOLD_MAX_S;
    if (this.holding) {
      if (sRaw !== null) this.holdSizes.push(sRaw);
      this.stopPredict();                      // 멈춰 둔 동안은 앞을 내다보지 않음
      return;
    }
    if (wasHolding && sRaw !== null && this.holdSizes.length) {
      // 손 모양이 바뀌어 손 크기가 달라 보여도 멈췄던 거리에서 이어지게 (필터도 새로 시작)
      this.fS.reset();
      s = this.fS.filter(median(this.holdSizes.slice(-4)), t);
      this.sizeOff = 1 + (this.rawR - C.CV_R_MID) / this.rGain - s;
    }
    this.holdSizes = [];

    const yaw = rad(map(u, C.CV_U_RANGE, C.CV_YAW_RANGE_DEG));
    const z = handZ(v);
    let r;
    if (s === null) r = this.want[1];                          // 기준 크기를 정하는 동안은 거리 유지
    else r = clamp(C.CV_R_MID + this.rGain * (s + this.sizeOff - 1), C.CV_R_RANGE[0], C.CV_R_RANGE[1]);
    this.rawR = r;
    const [r2, z2, moved] = this.reach.nearest(r, z);          // 갈 수 없는 곳이면 가장 가까운 곳으로
    this.edge = moved && Math.hypot(r2 - r, z2 - z) > EDGE_M;
    const want = [yaw, r2, z2];
    if (s === null) this.stopPredict();                        // 기준 크기를 정하는 중
    else if (this.tWant !== null && t > this.tWant) {
      const dt = t - this.tWant;
      const a = 1 - Math.exp(-2 * Math.PI * C.CV_PREDICT_VEL_HZ * dt);
      for (let i = 0; i < 3; i++) this.vel[i] += a * ((want[i] - this.want[i]) / dt - this.vel[i]);
      this.peak = Math.max(this.speed(want[1]), this.peak * Math.exp(-dt / C.CV_PREDICT_PEAK_TAU_S));
      this.tWant = t;
    } else this.tWant = t;
    this.want = want;
    this.since = 0;
  }

  // 맞추기 보조: 자리 가까이에서는 그리퍼를 자리 한가운데로 끌어당김 (회전, 거리만)
  assisted(g) {
    this.locked = null;
    if (!this.assist) return g;
    const x = g[1] * Math.cos(g[0]), y = g[1] * Math.sin(g[0]);
    let best = null;
    this.slots.forEach(([yaw, r], i) => {
      const sx = r * Math.cos(yaw), sy = r * Math.sin(yaw);
      const d = Math.hypot(x - sx, y - sy);
      if (d < C.CV_ASSIST_R_M && (best === null || d < best[0])) best = [d, i, sx, sy];
    });
    if (best === null) return g;
    const [d, i, sx, sy] = best;
    const [lo, hi] = C.CV_ASSIST_FAST;
    const hs = Math.hypot(this.vel[0] * g[1], this.vel[1]);                       // 가로 속도만 (블록을 내리는 동안은 보조 유지)
    const w = 1 - smoothstep((hs - lo) / Math.max(hi - lo, 1e-6));                 // 옆으로 빨리 움직이면 보조 끔
    if (w <= 0) return g;
    const rIn = C.CV_ASSIST_LOCK_M;
    let k = smoothstep((d - rIn) / Math.max(C.CV_ASSIST_R_M - rIn, 1e-6));        // 0 = 자리에 딱, 1 = 손 그대로
    k = w * k + (1 - w);
    this.locked = k < 0.5 ? i : null;
    const nx = sx + (x - sx) * k, ny = sy + (y - sy) * k;
    return [Math.atan2(ny, nx), Math.hypot(nx, ny), g[2]];
  }

  // 손 인식이 늦는 만큼 손이 움직이는 방향으로 앞을 내다본 목표 (회전, 거리, 높이)
  predicted(dt = 0) {
    this.since += dt;
    const gap = C.CV_PREDICT_GAP_S;
    const fade = this.since <= gap ? 1 : gap > 0 ? Math.max(0, 1 - (this.since - gap) / gap) : 0;
    let ahead = Math.min(C.CV_PREDICT_S + Math.min(this.since, gap), C.CV_PREDICT_AHEAD_MAX_S) * fade;
    if (C.CV_PREDICT_S <= 0 || ahead <= 0) return this.want.slice();
    // 느리게 움직일 때(가만히 있을 때 떨림 포함)는 앞을 덜 봄
    const v0 = C.CV_PREDICT_MIN_SPEED;
    const sp = this.speed(this.want[1]);
    if (v0 > 0) ahead *= clamp((sp - v0) / v0, 0, 1);
    // 손이 멈추는 중이면 (조금 전보다 느려짐) 앞을 덜 봐서 목표를 지나치지 않게
    if (this.peak > 1e-6) ahead *= Math.min(1, sp / this.peak) ** C.CV_PREDICT_DECEL_POW;
    const g = ["yaw", "r", "z"].map((k, i) => {
      const m = C.CV_PREDICT_MAX[k];
      return this.want[i] + clamp(this.vel[i] * ahead, -m, m);
    });
    const [r, z] = this.reach.nearest(g[1], g[2]);
    return [g[0], r, z];
  }

  // 제어 주기마다: 목표를 손이 가리키는 위치 쪽으로 속도 제한을 두고 옮김
  step(dt) {
    const goal = this.assisted(this.predicted(dt));
    // 멈춤 구간: 목표가 정해진 점에서 CV_STILL_DEADBAND_M 넘게 멀어질 때만 따라감 (끈으로 끄는 것처럼)
    const st = this.still, D = C.CV_STILL_DEADBAND_M;
    const d = [(goal[0] - st[0]) * Math.max(goal[1], 0.05), goal[1] - st[1], goal[2] - st[2]];
    const n = Math.hypot(...d);
    if (n > D) {
      const f = (n - D) / n;
      st[0] += (goal[0] - st[0]) * f;
      st[1] += d[1] * f;
      st[2] += d[2] * f;
    }
    ["yaw", "r", "z"].forEach((k, i) => {
      const vmax = C.CV_RATE[k] * this.speedMul;
      if (C.CV_EASE_S > 0 && C.CV_EASE_FREE < 1) {
        [this.cur[i], this.curVel[i]] = easeAxis(this.cur[i], this.curVel[i], st[i], vmax, dt);
      } else {                                 // 최고 속도로 바로 출발, 바로 멈춤
        const lim = vmax * dt;
        this.cur[i] += clamp(st[i] - this.cur[i], -lim, lim);
        this.curVel[i] = 0;
      }
    });
    const [r, z] = this.reach.nearest(this.cur[1], this.cur[2]);
    this.cur[1] = r; this.cur[2] = z;
    const yaw = this.cur[0];
    return [r * Math.cos(yaw), r * Math.sin(yaw), z];
  }

  home() {
    this.stopPredict();
    this.want = toCyl(...C.HOME_TARGET);
    this.rawR = this.want[1];
    this.edge = false;
  }
}

// ---------------------------------------------------------------- 가짜 손
function rng(seed) {                       // 같은 시드면 같은 떨림 (mulberry32 + 박스-뮬러)
  let a = seed >>> 0;
  const uni = () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  return (mu, sigma) => mu + sigma * Math.sqrt(-2 * Math.log(1 - uni())) * Math.cos(2 * Math.PI * uni());
}

export class FakeHand {
  static FPS = 30;           // 가짜 카메라 프레임 수
  static LATENCY = 0.05;     // 카메라 + 손 인식 지연 (s)
  static NOISE_UV = 0.002;
  static NOISE_SIZE = 0.01;
  static HAND_SPEED = 0.25;  // m/s
  static SIZE0 = 0.12;
  static OPEN_M = 0.07;
  static PINCH_M = 0.015;
  static OPEN_RATIO = 1.75;  // 손 펴짐: 편 손
  static FIST_RATIO = 0.85;  //          주먹
  static NOISE_OPEN = 0.03;

  constructor(layers, seed = 0, gain = C.CV_R_GAIN) {
    const F = FakeHand;
    this.gain = gain;                       // 손 매핑과 같은 거리 감도로 손 크기를 만듦
    this.gauss = rng(seed + 1);
    let cur = toCyl(...C.HOME_TARGET);
    let pinch = F.OPEN_M;
    let t = 0;
    const keys = [[t, ...cur, pinch]];
    t += 2.0;                               // 처음 2초는 가만히 (기준 손 크기 정하는 시간)
    keys.push([t, ...cur, pinch]);
    for (const [kind, val] of C.PLANS[String(layers)]) {
      if (kind === "move") {
        const nxt = toCyl(...val);
        const dist = Math.hypot(Math.hypot(nxt[1] - cur[1], nxt[2] - cur[2]),
          Math.max(nxt[1], cur[1]) * (nxt[0] - cur[0]));
        t += Math.max(0.4, dist / F.HAND_SPEED);
        keys.push([t, ...nxt, pinch]);
        cur = nxt;
        t += 0.3;
        keys.push([t, ...cur, pinch]);
      } else if (kind === "grip") {
        pinch = val > 0.5 ? F.PINCH_M : F.OPEN_M;
        t += 0.3;
        keys.push([t, ...cur, pinch]);
      } else if (kind === "wait") {
        t += val;
        keys.push([t, ...cur, pinch]);
      }
    }
    this.keys = keys;
    this.duration = t + 1.0;
    this.seq = -1;
    this.latest = null;
    this.ended = false;
  }

  pose(t) {
    const k = this.keys;
    if (t <= k[0][0]) return k[0].slice(1);
    for (let i = 0; i + 1 < k.length; i++) {
      const a = k[i], b = k[i + 1];
      if (t <= b[0]) {
        let f = (t - a[0]) / Math.max(b[0] - a[0], 1e-9);
        f = f * f * f * (10 - 15 * f + 6 * f * f);            // 사람 손처럼 부드럽게
        return a.slice(1).map((x, j) => x + (b[j + 1] - x) * f);
      }
    }
    return k[k.length - 1].slice(1);
  }

  // t(초) -> {seq, obs, t}. seq가 바뀌었을 때만 새 프레임
  poll(t) {
    const F = FakeHand;
    const k = Math.floor(t * F.FPS);
    if (k !== this.seq) {
      this.seq = k;
      const tObs = k / F.FPS;
      const [yaw, r, z, pinch] = this.pose(tObs - F.LATENCY);
      const [u, v, size] = handFor(yaw, r, z, F.SIZE0, this.gain);
      const g = this.gauss;
      const f = (pinch - F.PINCH_M) / (F.OPEN_M - F.PINCH_M);     // 0 = 쥠, 1 = 폄
      const openness = F.FIST_RATIO + f * (F.OPEN_RATIO - F.FIST_RATIO) + g(0, F.NOISE_OPEN);
      this.latest = {
        seq: k, t: tObs,
        obs: { u: u + g(0, F.NOISE_UV), v: v + g(0, F.NOISE_UV), size: size * (1 + g(0, F.NOISE_SIZE)), pinchM: pinch, openness, points: null },
      };
      this.ended = t > this.duration;
    }
    return this.latest;
  }
}

// ---------------------------------------------------------------- MediaPipe 손 인식
// landmarks: 21개 화면 좌표 (0~1), world: 21개 3D 좌표 (m), w/h: 영상 크기, mirror: 좌우 뒤집기
export function obsFromLandmarks(landmarks, world, w, h, mirror) {
  const pts = landmarks.map((p) => [mirror ? 1 - p.x : p.x, p.y]);
  let u = 0, v = 0;
  for (const i of PALM) { u += pts[i][0]; v += pts[i][1]; }
  u /= PALM.length; v /= PALM.length;
  const dist = (a, b) => Math.hypot(pts[a][0] - pts[b][0], ((pts[a][1] - pts[b][1]) * h) / w);
  const size = 0.5 * (dist(0, 9) + dist(5, 17));
  const d3 = (p, q) => Math.hypot(p.x - q.x, p.y - q.y, p.z - q.z);
  const pinchM = d3(world[THUMB_TIP], world[INDEX_TIP]);
  // 손 펴짐: 네 손가락 끝~손목 거리의 평균 / 손바닥 길이 (편 손 약 1.75, 주먹 약 0.8)
  const palm = Math.max(d3(world[9], world[0]), 1e-6);
  const openness = FINGER_TIPS.reduce((acc, k) => acc + d3(world[k], world[0]), 0) / FINGER_TIPS.length / palm;
  return { u, v, size, pinchM, openness, points: pts };
}

export const MODEL_URL = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task";
export const VISION_URL = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.2.3";

// 손 인식기. 작업자(handworker.js)에서 돌리고, 안 되는 브라우저면 화면과 같은 곳에서 돌림.
//   request(video, t, mirror): 지금 영상 한 장을 인식 시작 (바쁘면 false)
//   take(): 새 결과 {obs, t, ms}가 있으면 돌려줌, 없으면 null
export class HandTracker {
  static async create(onStatus = () => {}) {
    const noWorker = new URLSearchParams(location.search).get("worker") === "0";   // ?worker=0 이면 예전처럼 화면 쪽에서
    try {
      if (!noWorker) return await WorkerTracker.create();
    } catch (e) {
      console.warn("작업자에서 손 인식을 못 해서 화면 쪽에서 합니다:", e);
      return await MainTracker.create(onStatus);
    }
    return await MainTracker.create(onStatus);
  }
}

class WorkerTracker {
  static create() {
    return new Promise((resolve, reject) => {
      const w = new Worker(new URL("./handworker.js", import.meta.url), { type: "module" });
      const fail = (err) => { clearTimeout(timer); w.terminate(); reject(err); };
      const timer = setTimeout(() => fail(new Error("손 인식 준비 시간 초과")), 90000);
      w.onerror = (e) => fail(new Error(e.message || "worker error"));
      w.onmessage = (e) => {
        const m = e.data;
        if (m.type === "error") fail(new Error(m.message));
        else if (m.type === "ready") {
          clearTimeout(timer);
          const t = new WorkerTracker(w, m.delegate);
          w.onmessage = (ev) => t.onResult(ev.data);
          resolve(t);
        }
      };
      w.postMessage({ type: "init", vision: VISION_URL, model: MODEL_URL });
    });
  }

  constructor(w, delegate) {
    this.w = w;
    this.where = `작업자 ${delegate}`;
    this.busy = false;
    this.result = null;
  }

  request(video, t, mirror) {
    if (this.busy) return false;
    this.busy = true;
    const w = video.videoWidth, h = video.videoHeight;
    createImageBitmap(video).then((bitmap) => {
      this.w.postMessage({ type: "frame", bitmap, t, w, h, mirror }, [bitmap]);
    }, () => { this.busy = false; });
    return true;
  }

  onResult(m) {
    if (m.type !== "result") return;
    this.busy = false;
    const obs = m.hand ? obsFromLandmarks(m.hand.landmarks, m.hand.world, m.w, m.h, m.mirror) : null;
    this.result = { obs, t: m.t, ms: m.ms };
  }

  take() {
    const r = this.result;
    this.result = null;
    return r;
  }
}

class MainTracker {
  static async create(onStatus) {
    const vision = await import(`${VISION_URL}/vision_bundle.mjs`);
    const files = await vision.FilesetResolver.forVisionTasks(`${VISION_URL}/wasm`);
    const opts = (delegate) => ({
      baseOptions: { modelAssetPath: MODEL_URL, delegate },
      runningMode: "VIDEO",
      numHands: 1,
      minHandDetectionConfidence: 0.5,
      minHandPresenceConfidence: 0.5,
      minTrackingConfidence: 0.5,
    });
    const t = new MainTracker();
    try {
      t.lm = await vision.HandLandmarker.createFromOptions(files, opts("GPU"));
      t.where = "화면 GPU";
    } catch (e) {
      onStatus("GPU를 못 써서 CPU로 손 인식을 해요 (조금 느릴 수 있어요)");
      t.lm = await vision.HandLandmarker.createFromOptions(files, opts("CPU"));
      t.where = "화면 CPU";
    }
    return t;
  }

  constructor() {
    this.lm = null;
    this.lastMs = -1;
    this.busy = false;
    this.result = null;
  }

  request(video, t, mirror) {
    const t0 = performance.now();
    const ms = Math.max(Math.round(t * 1000), this.lastMs + 1);   // 시간은 계속 늘어나야 함
    this.lastMs = ms;
    const res = this.lm.detectForVideo(video, ms);
    const obs = res.landmarks && res.landmarks.length
      ? obsFromLandmarks(res.landmarks[0], res.worldLandmarks[0], video.videoWidth, video.videoHeight, mirror) : null;
    this.result = { obs, t, ms: performance.now() - t0 };
    return true;
  }

  take() {
    const r = this.result;
    this.result = null;
    return r;
  }
}
