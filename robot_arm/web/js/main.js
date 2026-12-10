// 웹 버전 본체: 파이썬 sim/run_cv.py와 같은 흐름
//   카메라 프레임마다: 손 인식 -> HandMapper.update
//   20ms마다: HandMapper.step -> Teleop(IK) -> 6개 펄스 -> SimArm (지연, 펌웨어, 서보, MuJoCo)
//
// 주소 뒤에 붙이는 옵션 (시험용)
//   ?fake=3        가짜 손으로 3층 쌓기 데모 (1~5, 쌓기 모드일 때만. config.py GAME = "stack"으로 내보낸 경우)
//   &fast=1        가짜 손을 실제 시간보다 빠르게 (자동 시험용)
//   &sens=0|1|2    거리 감도 보통 / 높게 / 최고
//   &grip=fist|pinch  그리퍼 조종: 주먹 쥐기 / 엄지-검지 집기
import load from "mujoco";
import { C, setConfig, Teleop } from "./robot.js";
import { HandMapper, FakeHand, HandTracker, HAND_CONNECTIONS, THUMB_TIP, INDEX_TIP, FINGER_TIPS } from "./hand.js";
import { SimArm, DT_CTRL } from "./sim.js";
import { View } from "./view.js";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const state = { ready: false, mode: null, paused: false, mirror: true, tower: 0, score: ["TOWER", 0], rim: false, ended: false, simT: 0, ticks: 0 };
window.__robot = state;   // 자동 시험에서 읽음

let arm, tele, mapper, view, tracker = null, trackerPromise = null, fake = null;
let lastObs = null, lastSeq = -1, lastVideoTime = -1, detFps = 0, tDetPrev = null, detMs = 0;
let acc = 0, lastNow = null;

function setMsg(text, err = false) {
  const m = $("msg");
  m.textContent = text;
  m.classList.toggle("err", err);
}

// ---------------------------------------------------------------- 불러오기
async function boot() {
  const [mj, xml, cfg] = await Promise.all([
    load(),
    fetch("robot.xml").then((r) => { if (!r.ok) throw new Error("robot.xml"); return r.text(); }),
    fetch("config.json").then((r) => { if (!r.ok) throw new Error("config.json"); return r.json(); }),
  ]);
  setConfig(cfg);
  arm = new SimArm(mj, xml);
  tele = new Teleop();
  arm.reset(tele.solve());
  arm.resetBlocks();
  mapper = new HandMapper();
  mapper.setGame(arm.game);
  applyGame();
  applySens();
  applyAssist();
  applyGripMode();
  view = new View($("three"), arm);
  buildReachBar();
  onResize();
  state.ready = true;
  requestAnimationFrame(frame);
}

function prepareTracker() {
  if (!trackerPromise) {
    trackerPromise = HandTracker.create((s) => setMsg(s)).then((t) => { state.where = t.where; return (tracker = t); });
    trackerPromise.catch(() => { trackerPromise = null; });
  }
  return trackerPromise;
}

// ---------------------------------------------------------------- 게임 종류 (골대 / 탑 쌓기)
const hoop = () => arm && arm.game === "hoop";

function applyGame() {
  if (hoop()) {
    $("scoreTop").textContent = "넣은 골";
    $("scoreUnit").textContent = "개";
    $("startSub").textContent = "앞카메라로 손을 인식해서 로봇팔을 움직여요. 블록을 집어서 농구 골대에 넣어 보세요.";
    $("bFake").style.display = "none";               // 가짜 손 데모는 탑 쌓기용
  }
}

// ---------------------------------------------------------------- 시작 버튼
async function startCamera() {
  $("bCamera").disabled = $("bFake").disabled = true;
  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw Object.assign(new Error(), { name: "Insecure" });
    }
    setMsg("카메라 켜는 중… (권한을 물어보면 '허용'을 누르세요)");
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "user", width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } },
      audio: false,
    });
    const video = $("video");
    video.srcObject = stream;
    await video.play();
    setMsg("손 인식 모델 불러오는 중… (처음 한 번은 10초쯤 걸릴 수 있어요)");
    await prepareTracker();
    state.mode = "camera";
    keepAwake();
    mapper.recalibrate();
    $("start").style.display = "none";
    $("cam").style.display = "block";
    sizeCam();
  } catch (e) {
    const why = {
      Insecure: "이 주소에서는 카메라를 쓸 수 없어요. https:// 로 시작하는 주소로 열어 주세요.",
      NotAllowedError: "카메라 권한이 거부됐어요. 주소창 옆 설정(자물쇠 아이콘)에서 카메라를 허용하고 새로고침하세요.",
      NotFoundError: "카메라를 찾지 못했어요.",
      NotReadableError: "다른 앱이 카메라를 쓰고 있어요. 그 앱을 끄고 다시 시도하세요.",
      OverconstrainedError: "카메라 설정이 맞지 않아요. 다시 시도하세요.",
    }[e.name] || `시작하지 못했어요: ${e.message || e}`;
    setMsg(why, true);
    $("bCamera").disabled = $("bFake").disabled = false;
  }
}

// ---------------------------------------------------------------- 거리 감도 (손 앞뒤 -> 뻗는 거리)
// 손을 카메라 쪽으로 조금만 내밀어도 멀리 뻗게. 보통 = 파이썬 설정(CV_R_GAIN) 그대로
const SENS = [["보통", 1.0], ["높게", 1.6], ["최고", 2.4]];
let sensIdx = 1;
try {
  const saved = localStorage.getItem("reachSens");
  if (saved !== null && SENS[+saved]) sensIdx = +saved;
} catch (e) { /* 저장 못 하는 브라우저면 기본값 */ }
if (params.get("sens") !== null && SENS[+params.get("sens")]) sensIdx = +params.get("sens");

function applySens() {
  if (mapper) mapper.rGain = C.CV_R_GAIN * SENS[sensIdx][1];
  $("bSens").textContent = `감도 ${SENS[sensIdx][0]}`;
}

// ---------------------------------------------------------------- 맞추기 보조 (블록 자리, 탑 자리에 딱 맞춰 줌)
let assistOn = null;                          // null = config.py CV_ASSIST 그대로
try { const a = localStorage.getItem("assist"); if (a !== null) assistOn = a === "1"; } catch (e) { /* 무시 */ }
if (params.get("assist") !== null) assistOn = params.get("assist") !== "0";

function applyAssist() {
  if (assistOn === null) assistOn = !!C.CV_ASSIST;
  if (mapper) mapper.assist = assistOn;
  $("bAssist").textContent = assistOn ? "보조 켜짐" : "보조 꺼짐";
  $("bAssist").classList.toggle("off", !assistOn);
}

function toggleAssist() {
  assistOn = !assistOn;
  try { localStorage.setItem("assist", assistOn ? "1" : "0"); } catch (e) { /* 무시 */ }
  applyAssist();
}

// ---------------------------------------------------------------- 그리퍼 조종 방식 (주먹 / 집기)
const GRIP_TEXT = {
  fist: { button: "주먹 잡기", key: "주먹 쥐기", how: "쥐면 잡고, 손을 펴면 놓아요" },
  pinch: { button: "집게 잡기", key: "엄지+검지", how: "붙이면 잡고, 떼면 놓아요" },
};
let gripMode = null;
try { gripMode = localStorage.getItem("gripMode"); } catch (e) { /* 무시 */ }
if (["fist", "pinch"].includes(params.get("grip"))) gripMode = params.get("grip");

function applyGripMode() {
  if (!["fist", "pinch"].includes(gripMode)) gripMode = C.CV_GRIP_MODE;
  if (mapper) mapper.gripMode = gripMode;
  const t = GRIP_TEXT[gripMode];
  $("bGrip").textContent = t.button;
  $("gripKey").textContent = t.key;
  $("gripHow").textContent = t.how;
}

function toggleGripMode() {
  gripMode = gripMode === "fist" ? "pinch" : "fist";
  try { localStorage.setItem("gripMode", gripMode); } catch (e) { /* 무시 */ }
  applyGripMode();
}

function cycleSens() {
  if (state.mode === "fake") return;        // 가짜 손은 시작할 때 감도에 맞춰 손을 만들어서 도중에 못 바꿈
  sensIdx = (sensIdx + 1) % SENS.length;
  try { localStorage.setItem("reachSens", String(sensIdx)); } catch (e) { /* 무시 */ }
  applySens();
}

function startFake(layers) {
  fake = new FakeHand(layers, 0, mapper.rGain);
  state.mode = "fake";
  keepAwake();
  state.simT = 0;
  lastSeq = -1;
  mapper.recalibrate();
  $("start").style.display = "none";
  $("cam").style.display = "block";
  $("bMirror").disabled = true;
  sizeCam();
}

// ---------------------------------------------------------------- 태블릿: 화면 꺼짐 방지, 전체 화면
let wakeLock = null;
async function keepAwake() {
  try {
    if ("wakeLock" in navigator && document.visibilityState === "visible" && !wakeLock) {
      wakeLock = await navigator.wakeLock.request("screen");
      wakeLock.addEventListener("release", () => { wakeLock = null; });
    }
  } catch (e) { /* 지원 안 하면 그냥 둠 */ }
}
document.addEventListener("visibilitychange", () => { if (state.mode) keepAwake(); });

const fsEl = () => document.fullscreenElement || document.webkitFullscreenElement;
const fsOk = () => document.fullscreenEnabled || document.webkitFullscreenEnabled;
function toggleFullscreen() {
  const de = document.documentElement;
  if (fsEl()) (document.exitFullscreen || document.webkitExitFullscreen).call(document);
  else (de.requestFullscreen || de.webkitRequestFullscreen).call(de);
}

// ---------------------------------------------------------------- 매 화면
const FAST_TICKS = 25;

function controlTick() {
  const dt = DT_CTRL();
  if (state.mode === "fake" && !state.ended) {
    const p = fake.poll(state.simT);
    if (p.seq !== lastSeq) {
      lastSeq = p.seq;
      lastObs = p.obs;
      if (!state.paused) mapper.update(p.obs, p.t);
    }
    if (fake.ended) finishFake();
  }
  const [x, y, z] = mapper.step(dt);
  tele.setTarget(x, y, z);
  tele.grip = mapper.grip;
  arm.sendUs(tele.solve());
  arm.step();
  state.rim = arm.rimStuck(tele.target);       // 골대 모드: 림 밑에서 걸림
  state.simT += dt;
  state.ticks += 1;
  if (state.ticks % 10 === 0) updateScore();
}

function updateScore() {
  state.score = arm.score();
  state.tower = state.score[1];
}

let drawFps = 0;
function frame(nowMs) {
  const now = nowMs / 1000;
  const dt = lastNow === null ? 0 : now - lastNow;
  lastNow = now;
  if (dt > 0) drawFps += 0.05 * (1 / dt - drawFps);

  if (state.mode === "camera" && tracker) {
    const video = $("video");
    if (video.readyState >= 2 && video.currentTime !== lastVideoTime && !tracker.busy) {
      lastVideoTime = video.currentTime;
      tracker.request(video, now, state.mirror);       // 작업자에서 인식 (결과는 나중에 take로)
    }
    const res = tracker.take();
    if (res) {
      lastObs = res.obs;
      if (!state.paused) mapper.update(res.obs, res.t);
      if (tDetPrev !== null) detFps += 0.1 * (1 / Math.max(now - tDetPrev, 1e-3) - detFps);
      tDetPrev = now;
      detMs += 0.1 * (res.ms - detMs);
    }
  }

  let n;
  if (state.mode === "fake" && params.get("fast")) n = FAST_TICKS;
  else {
    acc = Math.min(acc + dt, 0.2);           // 화면이 잠깐 멈췄다 돌아와도 한꺼번에 몰아서 돌리지 않음
    n = Math.floor(acc / DT_CTRL());
    acc -= n * DT_CTRL();
  }
  for (let i = 0; i < n; i++) controlTick();

  view.render(tele.target, mapper.locked !== null);
  drawHud();
  if (state.mode) drawCam();
  requestAnimationFrame(frame);
}

function finishFake() {
  if (state.ended) return;
  state.ended = true;
  updateScore();
  $("resultText").textContent = "가짜 손 데모 끝";
  $("resultN").textContent = `탑 ${state.tower}층`;
  $("result").style.display = "block";
  setTimeout(() => { $("result").style.display = "none"; }, 5000);
}

// ---------------------------------------------------------------- 상태 표시
const REASON = { "base range": "회전 범위", "too far": "너무 멂", "too close": "너무 가까움", "joint limit": "관절 한계" };
const shown = {};
function put(id, text, cls) {
  const key = text + "|" + cls;
  if (shown[id] === key) return;
  shown[id] = key;
  const el = $(id);
  el.textContent = text;
  el.className = cls;
}

function drawHud() {
  const fakeTag = state.mode === "fake" ? "가짜 손 · " : "";
  if (!state.mode) put("sHand", "시작 버튼을 누르세요", "big dim");
  else if (!mapper.seen) put("sHand", "손을 카메라에 보여주세요", "big red");
  else if (mapper.calibrating) put("sHand", `${fakeTag}가만히… 손 크기 재는 중 ${Math.round(mapper.calibProgress * 100)}%`, "big yellow");
  else if (state.mode === "camera" && lastObs && outside(lastObs)) put("sHand", outside(lastObs), "big yellow");
  else put("sHand", `${fakeTag}손 인식 중`, "big green");

  const closed = mapper.grip > 0.5;
  let val = "";
  if (mapper.gripMode === "fist" && mapper.openness !== null) {
    const pct = Math.round(100 * Math.min(1, Math.max(0, (mapper.openness - 0.8) / (1.75 - 0.8))));
    val = ` · 손 ${pct}% 펴짐`;
  } else if (mapper.pinchM !== null) val = ` · 집기 ${(mapper.pinchM * 100).toFixed(1)}cm`;
  put("sGrip", `그리퍼 ${closed ? "닫힘" : "열림"}${val}`, closed ? "orange" : "");
  const [yaw, r, z] = mapper.cur;
  const sgn = yaw * 180 / Math.PI;
  put("sPose", `회전 ${sgn >= 0 ? "+" : ""}${sgn.toFixed(0)}° · 거리 ${(r * 100).toFixed(1)} · 높이 ${(z * 100).toFixed(1)}cm`, "dim");
  if (state.rim) put("sArm", "팔: 림에 걸림", "red");
  else if (!tele.ok) put("sArm", `팔: 한계 (${REASON[tele.reason] || tele.reason})`, "red");
  else if (mapper.edge) put("sArm", "팔: 가장자리 (더 못 가요)", "yellow");
  else if (mapper.locked !== null) put("sArm", !hoop() && mapper.locked === mapper.slots.length - 1 ? "팔: 탑 위에 딱 맞춤" : "팔: 블록 자리에 딱 맞춤", "green");
  else put("sArm", "팔: 정상", "green");

  put("towerN", String(state.tower), "");
  state.drawFps = drawFps; state.detFps = detFps; state.detMs = detMs;
  put("fps", state.mode === "camera" ? `화면 ${drawFps.toFixed(0)} · 손 ${detFps.toFixed(0)} fps` : "", "");
  $("pausedTag").style.display = state.paused ? "block" : "none";
  $("rimTag").style.display = state.rim && !state.paused ? "block" : "none";
  $("bPause").textContent = state.paused ? "계속" : "멈춤";
  $("bPause").classList.toggle("on", state.paused);
  $("bMirror").classList.toggle("on", state.mirror);

  // 뻗는 거리 막대
  const band = mapper.reach.rBand(mapper.cur[2]);
  const bandEl = $("reachBand");
  if (band) {
    bandEl.style.display = "block";
    bandEl.style.top = `${barPct(band[1])}%`;
    bandEl.style.height = `${barPct(band[0]) - barPct(band[1])}%`;
  } else bandEl.style.display = "none";
  $("reachCur").style.top = `${barPct(mapper.cur[1])}%`;
}

// 손바닥이 조종 네모 밖에 있으면 어느 쪽으로 옮기라고 알려 줌 (네모 밖은 더 움직여도 로봇이 안 움직임)
function outside(o) {
  const m = 0.02;
  if (o.v > C.CV_V_RANGE[1] + m) return "손을 조금 올려 주세요 (네모 아래로 나감)";
  if (o.v < C.CV_V_RANGE[0] - m) return "손을 조금 내려 주세요 (네모 위로 나감)";
  if (o.u < C.CV_U_RANGE[0] - m || o.u > C.CV_U_RANGE[1] + m) return "손을 가운데 쪽으로 (네모 옆으로 나감)";
  return "";
}

function barPct(r) {
  const [lo, hi] = C.CV_R_RANGE;
  return 100 * (1 - (Math.min(hi, Math.max(lo, r)) - lo) / (hi - lo));
}

function buildReachBar() {
  const track = $("reachTrack");
  const marks = hoop() ? [[C.TRAY_R, "블록"], [C.HOOP_R - C.HOOP_RIM_D / 2, "림"]]    // 림 = 림 앞쪽 끝
    : [[C.TRAY_R, "블록"], [C.TOWER_R, "탑"]];
  for (const [r, name] of marks) {
    const m = document.createElement("div");
    m.className = "mark";
    m.style.top = `${barPct(r)}%`;
    const s = document.createElement("span");
    s.textContent = name;
    m.appendChild(s);
    track.appendChild(m);
  }
}

// ---------------------------------------------------------------- 카메라 작은 화면
function sizeCam() {
  const v = $("video");
  const cam = $("cam");
  const ar = state.mode === "camera" && v.videoWidth ? v.videoWidth / v.videoHeight : 3 / 4;
  cam.style.aspectRatio = `${ar}`;
  cam.classList.toggle("mirror", state.mirror && state.mode === "camera");
  const cv = $("overlay");
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  cv.width = Math.round(cam.clientWidth * dpr);
  cv.height = Math.round(cam.clientHeight * dpr);
}

function drawCam() {
  const cv = $("overlay");
  const g = cv.getContext("2d");
  const w = cv.width, h = cv.height;
  if (!w || !h) return;
  g.clearRect(0, 0, w, h);
  if (state.mode === "fake") { g.fillStyle = "#24282f"; g.fillRect(0, 0, w, h); }
  const s = w / 300;
  // 조종 영역: 이 사각형 안에서 손을 움직이면 로봇 작업 범위 전체를 씀
  const out = state.mode === "camera" && lastObs && outside(lastObs);
  g.strokeStyle = out ? "#ffd23f" : "rgba(255,255,255,0.6)";
  g.lineWidth = (out ? 3 : 2) * s;
  g.setLineDash([6 * s, 5 * s]);
  g.strokeRect(C.CV_U_RANGE[0] * w, C.CV_V_RANGE[0] * h, (C.CV_U_RANGE[1] - C.CV_U_RANGE[0]) * w, (C.CV_V_RANGE[1] - C.CV_V_RANGE[0]) * h);
  // 무릎 선: 이 선 위쪽에서는 손을 조금만 올려도 높이 빨리 올라감 (CV_Z_KNEE)
  const kv = C.CV_Z_KNEE[0] * h;
  g.strokeStyle = "rgba(255,255,255,0.35)";
  g.lineWidth = 1.5 * s;
  g.setLineDash([3 * s, 6 * s]);
  g.beginPath(); g.moveTo(C.CV_U_RANGE[0] * w, kv); g.lineTo(C.CV_U_RANGE[1] * w, kv); g.stroke();
  g.setLineDash([]);
  const obs = lastObs;
  if (!obs) return;
  const closed = mapper.grip > 0.5;
  if (obs.points) {
    const P = obs.points.map(([x, y]) => [x * w, y * h]);
    g.strokeStyle = "#50dc50";
    g.lineWidth = 2.5 * s;
    g.beginPath();
    for (const [a, b] of HAND_CONNECTIONS) { g.moveTo(...P[a]); g.lineTo(...P[b]); }
    g.stroke();
    g.fillStyle = "#fff";
    for (const p of P) { g.beginPath(); g.arc(p[0], p[1], 3 * s, 0, 2 * Math.PI); g.fill(); }
    if (mapper.gripMode === "pinch") {                    // 집기: 엄지-검지 사이 선
      g.strokeStyle = closed ? "#ff5a5a" : "#cfcfcf";
      g.lineWidth = 4 * s;
      g.beginPath(); g.moveTo(...P[THUMB_TIP]); g.lineTo(...P[INDEX_TIP]); g.stroke();
    } else {                                              // 주먹: 손가락 끝 표시
      g.fillStyle = closed ? "#ff5a5a" : "#cfcfcf";
      for (const k of FINGER_TIPS) { g.beginPath(); g.arc(P[k][0], P[k][1], 6 * s, 0, 2 * Math.PI); g.fill(); }
    }
  }
  g.strokeStyle = g.fillStyle = closed ? "#ff9a3c" : "#ffd23f";
  g.lineWidth = 2.5 * s;
  g.beginPath(); g.arc(obs.u * w, obs.v * h, 11 * s, 0, 2 * Math.PI); g.stroke();
  g.beginPath(); g.arc(obs.u * w, obs.v * h, 3.5 * s, 0, 2 * Math.PI); g.fill();
}

// ---------------------------------------------------------------- 버튼과 키
const actions = {
  calib: () => mapper.recalibrate(),
  pause: () => { state.paused = !state.paused; },
  mirror: () => {
    if (state.mode === "fake") return;
    state.mirror = !state.mirror;
    sizeCam();
  },
  home: () => { state.paused = true; mapper.home(); },
  blocks: () => { arm.resetBlocks(); updateScore(); },
};
$("bCalib").onclick = () => actions.calib();
$("bPause").onclick = () => actions.pause();
$("bMirror").onclick = () => actions.mirror();
$("bHome").onclick = () => actions.home();
$("bBlocks").onclick = () => actions.blocks();
$("bGrip").onclick = toggleGripMode;
$("bFull").onclick = toggleFullscreen;
$("bSens").onclick = cycleSens;
$("bAssist").onclick = toggleAssist;
if (!fsOk()) $("bFull").remove();             // 아이폰처럼 전체 화면을 못 하는 기기는 버튼 없음
document.addEventListener("fullscreenchange", () => { $("bFull").textContent = fsEl() ? "창 모드" : "전체 화면"; });
document.addEventListener("webkitfullscreenchange", () => { $("bFull").textContent = fsEl() ? "창 모드" : "전체 화면"; });
$("bCamera").onclick = startCamera;
$("bFake").onclick = () => startFake(5);   // 데모는 최대 층수(5층)까지
window.addEventListener("keydown", (e) => {
  if (!state.ready) return;
  const k = { c: "calib", " ": "pause", m: "mirror", h: "home", b: "blocks" }[e.key.toLowerCase()];
  if (k) { e.preventDefault(); actions[k](); }
  if (e.key.toLowerCase() === "g") toggleGripMode();
  if (e.key.toLowerCase() === "a") toggleAssist();
});

function onResize() {
  if (view) view.resize(window.innerWidth, window.innerHeight);
  if (state.mode) sizeCam();
}
window.addEventListener("resize", onResize);
$("video").addEventListener("loadedmetadata", sizeCam);
$("three").addEventListener("dblclick", () => view && view.home());   // 두 번 누르면 시점 처음으로

boot().then(() => {
  const fakeN = parseInt(params.get("fake") || "", 10);
  if (fakeN >= 1 && fakeN <= 5 && !hoop()) { startFake(fakeN); return; }
  $("bCamera").disabled = $("bFake").disabled = false;
  setMsg("준비 완료");
  prepareTracker().then(() => setMsg("준비 완료 · 손 인식 모델도 받았어요"), () => {});
}).catch((e) => {
  console.error(e);
  setMsg(`불러오지 못했어요: ${e.message || e}. 인터넷 연결을 확인하고 새로고침하세요.`, true);
});
