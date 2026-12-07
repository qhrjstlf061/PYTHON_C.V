// 손 인식 전용 작업자 (Web Worker).
// 손 인식은 한 번에 수십 ms가 걸려서, 화면 그리기와 같은 곳에서 하면 3D 화면도 같이 끊깁니다.
// 여기서 따로 돌리면 3D 화면과 물리는 부드럽게 돌고, 손 인식 결과만 나오는 대로 받아 씁니다.
//   받음: {type: "init", vision, model}  /  {type: "frame", bitmap, t, w, h, mirror}
//   보냄: {type: "ready", delegate}  /  {type: "result", hand, t, w, h, mirror, ms}  /  {type: "error", message}
let lm = null;
let lastMs = -1;

async function init({ vision, model }) {
  const { FilesetResolver, HandLandmarker } = await import(`${vision}/vision_bundle.mjs`);
  const files = await FilesetResolver.forVisionTasks(`${vision}/wasm`, true);   // true = 작업자용 모듈 버전
  const opts = (delegate) => ({
    baseOptions: { modelAssetPath: model, delegate },
    runningMode: "VIDEO",
    numHands: 1,
    minHandDetectionConfidence: 0.5,
    minHandPresenceConfidence: 0.5,
    minTrackingConfidence: 0.5,
  });
  try {
    lm = await HandLandmarker.createFromOptions(files, opts("GPU"));
    return "GPU";
  } catch (e) {
    lm = await HandLandmarker.createFromOptions(files, opts("CPU"));
    return "CPU";
  }
}

self.onmessage = async (e) => {
  const m = e.data;
  if (m.type === "init") {
    try {
      postMessage({ type: "ready", delegate: await init(m) });
    } catch (err) {
      postMessage({ type: "error", message: String((err && err.message) || err) });
    }
    return;
  }
  if (m.type === "frame") {
    const t0 = performance.now();
    let hand = null;
    try {
      const ms = Math.max(Math.round(m.t * 1000), lastMs + 1);     // 시간은 계속 늘어나야 함
      lastMs = ms;
      const res = lm.detectForVideo(m.bitmap, ms);
      if (res.landmarks && res.landmarks.length) hand = { landmarks: res.landmarks[0], world: res.worldLandmarks[0] };
    } catch (err) {
      hand = null;
    }
    m.bitmap.close();
    postMessage({ type: "result", hand, t: m.t, w: m.w, h: m.h, mirror: m.mirror, ms: performance.now() - t0 });
  }
};
