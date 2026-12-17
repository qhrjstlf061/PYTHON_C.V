#!/usr/bin/env python3
"""Turn a video file into things a text+image model can read.

Output folder (default: <video-stem>_digest/):
  digest.md        - the summary to read first (metadata, scenes, motion, audio, transcript)
  data.json        - the same numbers, machine-readable
  sheets/sheet_NN.jpg   - contact sheets: sampled frames, each labelled with its timestamp
  keyframes/scene_NNN_<t>s.jpg - one frame per detected scene change
  audio.png        - waveform envelope + spectrogram with detected hits marked

Needs only ffmpeg/ffprobe, numpy and Pillow. Speech transcription is optional:
it runs only if faster-whisper is installed and its model can be loaded.

Usage:
  python video_digest.py VIDEO [-o OUTDIR] [--max-frames 48] [--fps F]
                         [--start S] [--end E] [--scene 0.3] [--no-transcribe]
Use --start/--end with a higher --fps to zoom into a fast moment.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


def font(size):
    for p in FONT_CANDIDATES:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def run(cmd, binary=False):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(cmd[:6])}...\n{r.stderr.decode(errors='replace')[-800:]}")
    return r.stdout if binary else r.stdout.decode(errors="replace"), r.stderr.decode(errors="replace")


def fmt_t(t):
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:05.2f}" if m else f"{s:.2f}s"


# ---------------------------------------------------------------- metadata
def probe(path):
    out, _ = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path])
    info = json.loads(out)
    v = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    a = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
    if v is None:
        raise SystemExit("no video stream found")
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    rot = int(v.get("tags", {}).get("rotate", rot))
    if abs(rot) % 180 == 90:
        w, h = h, w
    num, den = (v.get("avg_frame_rate") or "0/1").split("/")
    fps = float(num) / float(den) if float(den) else 0.0
    dur = float(info["format"].get("duration") or v.get("duration") or 0)
    return {
        "duration": dur, "width": w, "height": h, "fps": round(fps, 2),
        "video_codec": v.get("codec_name"),
        "has_audio": a is not None,
        "audio_codec": a.get("codec_name") if a else None,
        "audio_rate": int(a["sample_rate"]) if a else None,
    }


def seek_args(start, end):
    a = []
    if start:
        a += ["-ss", str(start)]
    if end:
        a += ["-to", str(end)]
    return a


# ---------------------------------------------------------------- frames
def contact_sheets(path, outdir, start, span, fps, thumb_w=360, cols=4, rows=3):
    os.makedirs(os.path.join(outdir, "sheets"), exist_ok=True)
    raw, _ = run(["ffmpeg", "-v", "error", *seek_args(start, start + span), "-i", path,
                  "-vf", f"fps={fps},scale={thumb_w}:-2", "-f", "image2pipe", "-c:v", "png", "-"], binary=True)
    frames = split_pngs(raw)
    times = [start + i / fps for i in range(len(frames))]
    f = font(max(14, thumb_w // 16))
    sheets = []
    per = cols * rows
    for si in range(0, len(frames), per):
        chunk = frames[si:si + per]
        tw, th = chunk[0].size
        sheet = Image.new("RGB", (cols * tw, math.ceil(len(chunk) / cols) * th), "black")
        for k, im in enumerate(chunk):
            im = im.convert("RGB")
            d = ImageDraw.Draw(im)
            label = fmt_t(times[si + k])
            bb = d.textbbox((0, 0), label, font=f)
            d.rectangle([0, 0, bb[2] + 10, bb[3] + 8], fill=(0, 0, 0))
            d.text((5, 3), label, fill=(255, 230, 0), font=f)
            sheet.paste(im, ((k % cols) * tw, (k // cols) * th))
        name = os.path.join("sheets", f"sheet_{si // per + 1:02d}.jpg")
        sheet.save(os.path.join(outdir, name), quality=85)
        sheets.append({"file": name, "from": round(times[si], 2), "to": round(times[si + len(chunk) - 1], 2)})
    return sheets, len(frames)


def split_pngs(raw):
    import io
    sig = b"\x89PNG\r\n\x1a\n"
    parts = raw.split(sig)[1:]
    return [Image.open(io.BytesIO(sig + p)) for p in parts]


def scene_keyframes(path, outdir, start, span, threshold, width=640):
    kd = os.path.join(outdir, "keyframes")
    os.makedirs(kd, exist_ok=True)
    tmp = os.path.join(kd, "_k_%04d.jpg")
    sel = f"select='eq(n\\,0)+gt(scene\\,{threshold})',showinfo,scale={width}:-2"
    _, err = run(["ffmpeg", "-v", "info", *seek_args(start, start + span), "-i", path,
                  "-vf", sel, "-vsync", "vfr", "-q:v", "3", tmp])
    times = [float(m) for m in re.findall(r"pts_time:([0-9.]+)", err)]
    out = []
    for i, t in enumerate(times, 1):
        src = tmp % i
        if not os.path.exists(src):
            continue
        t_abs = start + t
        name = f"scene_{i:03d}_{t_abs:.2f}s.jpg"
        os.replace(src, os.path.join(kd, name))
        out.append({"time": round(t_abs, 2), "file": os.path.join("keyframes", name)})
    return out


# ---------------------------------------------------------------- motion
def motion(path, start, span, fps=10, size=96):
    raw, _ = run(["ffmpeg", "-v", "error", *seek_args(start, start + span), "-i", path,
                  "-vf", f"fps={fps},scale={size}:{size},format=gray", "-f", "rawvideo", "-"], binary=True)
    n = len(raw) // (size * size)
    if n < 2:
        return None
    fr = np.frombuffer(raw[:n * size * size], np.uint8).reshape(n, size, size).astype(np.float32)
    diff = np.abs(np.diff(fr, axis=0)).mean(axis=(1, 2))  # 0..255
    win = np.outer(np.hanning(size), np.hanning(size))
    shifts = []
    for a, b in zip(fr[:-1], fr[1:]):
        A = np.fft.fft2((a - a.mean()) * win)
        B = np.fft.fft2((b - b.mean()) * win)
        R = A * np.conj(B)
        R /= np.abs(R) + 1e-6
        c = np.fft.ifft2(R).real
        y, x = np.unravel_index(np.argmax(c), c.shape)
        if y > size // 2: y -= size
        if x > size // 2: x -= size
        shifts.append((-x, -y))  # content moved by (dx, dy) in thumb pixels
    shifts = np.array(shifts, np.float32) / size  # fraction of frame per step
    times = start + (np.arange(1, n)) / fps
    return {"fps": fps, "times": times, "energy": diff, "shift": shifts}


def direction_word(dx, dy):
    if math.hypot(dx, dy) < 0.004:
        return "still/in place"
    ang = math.degrees(math.atan2(-dy, dx)) % 360
    names = ["right", "up-right", "up", "up-left", "left", "down-left", "down", "down-right"]
    return names[int((ang + 22.5) // 45) % 8]


def summarize_motion(m, start, span):
    per_sec = []
    for s in range(int(math.floor(start)), int(math.ceil(start + span))):
        mask = (m["times"] >= s) & (m["times"] < s + 1)
        if not mask.any():
            continue
        e = float(m["energy"][mask].mean())
        dx, dy = m["shift"][mask].mean(axis=0)
        per_sec.append({"t": s, "energy": round(e, 2), "pan": direction_word(float(dx), float(dy))})
    e = m["energy"]
    thr = max(float(np.median(e)) * 2.5, 6.0)
    segs, cur = [], None
    for t, v in zip(m["times"], e):
        if v >= thr:
            cur = [t, t, v] if cur is None else [cur[0], t, max(cur[2], v)]
        elif cur is not None:
            segs.append(cur); cur = None
    if cur is not None:
        segs.append(cur)
    segs = [{"from": round(a - 1 / m["fps"], 2), "to": round(b, 2), "peak": round(float(p), 1)}
            for a, b, p in segs if b - a >= 0.15]
    return per_sec, segs, thr


# ---------------------------------------------------------------- audio
def audio(path, start, span, sr=16000):
    raw, _ = run(["ffmpeg", "-v", "error", *seek_args(start, start + span), "-i", path,
                  "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"], binary=True)
    y = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    if y.size < sr // 10:
        return None
    n_fft, hop = 1024, 256
    pad = np.pad(y, (n_fft // 2, n_fft // 2))
    nfr = 1 + (len(pad) - n_fft) // hop
    idx = np.arange(n_fft)[None, :] + hop * np.arange(nfr)[:, None]
    S = np.abs(np.fft.rfft(pad[idx] * np.hanning(n_fft), axis=1))  # (frames, bins)
    logS = np.log1p(100 * S)
    flux = np.maximum(np.diff(logS, axis=0), 0).sum(axis=1)
    flux = np.concatenate([[0], flux])
    ft = np.arange(nfr) * hop / sr
    # adaptive threshold: local median + k * MAD over ~0.5 s
    w = max(3, int(0.5 * sr / hop))
    onsets = []
    k = 3.0
    med = np.array([np.median(flux[max(0, i - w):i + w]) for i in range(nfr)])
    mad = np.array([np.median(np.abs(flux[max(0, i - w):i + w] - med[i])) for i in range(nfr)]) + 1e-6
    rms_all = np.sqrt((pad[idx] ** 2).mean(axis=1))
    floor = max(np.percentile(rms_all, 20) * 2, 1e-3)
    last = -1.0
    for i in range(1, nfr - 1):
        if flux[i] > med[i] + k * mad[i] * 1.4826 and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1] \
                and rms_all[i] > floor and ft[i] - last >= 0.05:
            onsets.append(float(start + ft[i])); last = ft[i]
    # loudness per 0.5 s
    step = int(0.5 * sr)
    loud = []
    for i in range(0, len(y), step):
        seg = y[i:i + step]
        db = max(-80.0, 20 * math.log10(float(np.sqrt((seg ** 2).mean())) + 1e-9))
        loud.append({"t": round(start + i / sr, 1), "db": round(db, 1)})
    # band energy: where is the sound (low/mid/high)
    freqs = np.fft.rfftfreq(n_fft, 1 / sr)
    bands = {"low<300Hz": freqs < 300, "mid300-3k": (freqs >= 300) & (freqs < 3000), "high>3k": freqs >= 3000}
    tot = (S ** 2).sum() + 1e-12
    band_share = {k2: round(float((S[:, m2] ** 2).sum() / tot) * 100, 1) for k2, m2 in bands.items()}
    return {"y": y, "sr": sr, "S": logS, "ft": ft + start, "onsets": onsets, "loudness": loud,
            "bands": band_share, "peak_db": round(20 * math.log10(float(np.abs(y).max()) + 1e-9), 1)}


def group_bursts(onsets, gap=0.4):
    bursts = []
    for t in onsets:
        if bursts and t - bursts[-1][1] <= gap:
            bursts[-1][1] = t; bursts[-1][2] += 1
        else:
            bursts.append([t, t, 1])
    return [{"from": round(a, 2), "to": round(b, 2), "hits": c} for a, b, c in bursts]


def audio_image(a, path, motion_m=None, width=1600):
    S = a["S"].T  # bins x frames
    S = S[: S.shape[0] * 8000 // (a["sr"] // 2)]  # up to 8 kHz
    S = (S - S.min()) / (np.ptp(S) + 1e-9)
    spec = Image.fromarray((np.flipud(S) * 255).astype(np.uint8)).resize((width, 260))
    spec = Image.merge("RGB", [spec.point(lambda v: min(255, v * 1.6)), spec, spec.point(lambda v: v // 2)])
    h_env, h_mot, h_axis = 120, 70 if motion_m else 0, 28
    img = Image.new("RGB", (width, h_env + 260 + h_mot + h_axis), (20, 20, 24))
    d = ImageDraw.Draw(img)
    t0, t1 = a["ft"][0], a["ft"][-1] + 1e-9
    X = lambda t: int((t - t0) / (t1 - t0) * (width - 1))
    y = a["y"]
    cols = np.array_split(np.abs(y), width)
    for x, c in enumerate(cols):
        v = float(c.max()) if c.size else 0
        hh = int(v * (h_env - 10) / 2)
        d.line([(x, h_env // 2 - hh), (x, h_env // 2 + hh)], fill=(60, 200, 170))
    img.paste(spec, (0, h_env))
    for t in a["onsets"]:
        d.line([(X(t), 0), (X(t), 10)], fill=(255, 80, 80), width=2)
        d.line([(X(t), h_env), (X(t), h_env + 8)], fill=(255, 80, 80), width=2)
    if motion_m:
        e = motion_m["energy"]; e = e / (e.max() + 1e-9)
        base = h_env + 260 + h_mot - 4
        pts = [(X(t), base - int(v * (h_mot - 10))) for t, v in zip(motion_m["times"], e)]
        if len(pts) > 1:
            d.line(pts, fill=(255, 170, 60), width=2)
    f = font(14)
    ya = h_env + 260 + h_mot
    tick = 1 if t1 - t0 <= 20 else 2 if t1 - t0 <= 60 else 10 if t1 - t0 <= 300 else 30
    t = math.ceil(t0 / tick) * tick
    while t <= t1:
        d.line([(X(t), ya), (X(t), ya + 6)], fill="white")
        d.text((X(t) + 2, ya + 6), f"{t:g}s", fill="white", font=f)
        t += tick
    d.text((6, 4), "waveform  (red ticks = detected hits/onsets)", fill="white", font=f)
    d.text((6, h_env + 4), "spectrogram 0-8 kHz", fill="white", font=f)
    if motion_m:
        d.text((6, h_env + 264), "visual motion energy", fill=(255, 170, 60), font=f)
    img.save(path)


# ---------------------------------------------------------------- speech
def transcribe(path, start, span):
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError:
        return None, "faster-whisper not installed (pip install faster-whisper)"
    try:
        model = WhisperModel(os.environ.get("WHISPER_MODEL", "small"), compute_type="int8")
        raw, _ = run(["ffmpeg", "-v", "error", *seek_args(start, start + span), "-i", path,
                      "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], binary=True)
        y = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
        segs, info = model.transcribe(y, vad_filter=True)
        out = [{"from": round(start + s.start, 2), "to": round(start + s.end, 2), "text": s.text.strip()} for s in segs]
        return {"language": info.language, "segments": out}, None
    except Exception as e:  # model download blocked, etc.
        return None, f"transcription failed: {type(e).__name__}: {str(e)[:200]}"


# ---------------------------------------------------------------- report
def bar(v, vmax, width=24):
    n = int(round(v / vmax * width)) if vmax > 0 else 0
    return "█" * n + "·" * (width - n)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("-o", "--outdir")
    ap.add_argument("--max-frames", type=int, default=48, help="frames on contact sheets (default 48)")
    ap.add_argument("--fps", type=float, help="sample rate for contact sheets (overrides --max-frames)")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--scene", type=float, default=0.3, help="scene-change threshold 0-1 (lower = more keyframes)")
    ap.add_argument("--thumb", type=int, default=360, help="thumbnail width on contact sheets")
    ap.add_argument("--no-transcribe", action="store_true")
    args = ap.parse_args()

    meta = probe(args.video)
    start = max(0.0, args.start)
    end = min(args.end or meta["duration"], meta["duration"]) if meta["duration"] else (args.end or 0)
    span = max(0.1, end - start)
    outdir = args.outdir or os.path.splitext(os.path.basename(args.video))[0] + "_digest"
    os.makedirs(outdir, exist_ok=True)

    fps = args.fps or min(4.0, max(0.05, args.max_frames / span))
    thumb = args.thumb if meta["width"] <= meta["height"] else max(args.thumb, 480)
    sheets, nframes = contact_sheets(args.video, outdir, start, span, fps, thumb_w=thumb)
    scenes = scene_keyframes(args.video, outdir, start, span, args.scene)
    m = motion(args.video, start, span)
    per_sec, segs, thr = summarize_motion(m, start, span) if m else ([], [], 0)
    a = audio(args.video, start, span) if meta["has_audio"] else None
    transcript, t_note = (None, "skipped (--no-transcribe)") if args.no_transcribe or not a else transcribe(args.video, start, span)
    if a:
        audio_image(a, os.path.join(outdir, "audio.png"), m)

    L = []
    L.append(f"# Video digest: {os.path.basename(args.video)}\n")
    L.append(f"- duration {meta['duration']:.2f}s, {meta['width']}x{meta['height']}, {meta['fps']} fps, "
             f"video {meta['video_codec']}, audio {'yes (' + str(meta['audio_codec']) + ')' if meta['has_audio'] else 'none'}")
    L.append(f"- digested range: {fmt_t(start)} – {fmt_t(end)}")
    L.append(f"- contact sheets: {nframes} frames at {fps:.2f} fps (one every {1 / fps:.2f}s). "
             "Fast events between samples are NOT visible — rerun with --start/--end/--fps to zoom.\n")
    L.append("## Files to look at\n")
    for s in sheets:
        L.append(f"- `{s['file']}` — {fmt_t(s['from'])} to {fmt_t(s['to'])} (read left→right, top→bottom; timestamp top-left)")
    if a:
        L.append("- `audio.png` — waveform, spectrogram, visual-motion curve on one time axis")
    L.append(f"- `keyframes/` — {len(scenes)} scene-change frames (larger, for detail)\n")

    L.append("## Scene changes\n")
    L.append(", ".join(f"{fmt_t(s['time'])}" for s in scenes) or "none detected")
    L.append("")
    if per_sec:
        vmax = max(p["energy"] for p in per_sec)
        L.append("## Visual motion per second\n")
        L.append("Energy = mean pixel change between frames (0-255). Pan = dominant whole-frame shift "
                 "(camera move or a big object moving).\n")
        L.append("```")
        for p in per_sec:
            L.append(f"{p['t']:>5}s {bar(p['energy'], vmax)} {p['energy']:6.1f}  {p['pan']}")
        L.append("```")
        L.append(f"\nHigh-motion segments (energy ≥ {thr:.1f}): " +
                 (", ".join(f"{fmt_t(s['from'])}–{fmt_t(s['to'])} (peak {s['peak']})" for s in segs) or "none"))
        L.append("")
    L.append("## Audio\n")
    if not a:
        L.append("No audio track.\n")
    else:
        bursts = group_bursts(a["onsets"])
        L.append(f"- peak level {a['peak_db']} dBFS; energy share by band: " +
                 ", ".join(f"{k} {v}%" for k, v in a["bands"].items()))
        L.append(f"- {len(a['onsets'])} sharp onsets (hits, clicks, plosives, beats) in {len(bursts)} bursts:")
        for b in bursts[:60]:
            L.append(f"  - {fmt_t(b['from'])}–{fmt_t(b['to'])}: {b['hits']} hit(s)")
        if len(bursts) > 60:
            L.append(f"  - … {len(bursts) - 60} more in data.json")
        dbs = [x["db"] for x in a["loudness"]]
        lo, hi = max(min(dbs), -80.0), max(dbs)
        L.append("\nLoudness per 0.5 s (dBFS, floor -80 = silence):\n```")
        for x in a["loudness"]:
            L.append(f"{x['t']:>6.1f}s {bar(x['db'] - lo, max(hi - lo, 1))} {x['db']:6.1f}")
        L.append("```\n")
    L.append("## Speech\n")
    if transcript and transcript["segments"]:
        L.append(f"Language: {transcript['language']}\n")
        for s in transcript["segments"]:
            L.append(f"- [{fmt_t(s['from'])}–{fmt_t(s['to'])}] {s['text']}")
    elif transcript:
        L.append("No speech detected.")
    else:
        L.append(f"Not transcribed: {t_note}. Speech, if any, shows as dense mid-band energy in audio.png.")
    L.append("")
    with open(os.path.join(outdir, "digest.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))

    data = {"meta": meta, "range": [start, end], "sheet_fps": fps, "sheets": sheets, "scenes": scenes,
            "motion_per_second": per_sec, "motion_segments": segs,
            "audio": None if not a else {"onsets": [round(t, 3) for t in a["onsets"]],
                                         "bursts": group_bursts(a["onsets"]), "loudness": a["loudness"],
                                         "bands": a["bands"], "peak_db": a["peak_db"]},
            "transcript": transcript, "transcript_note": t_note}
    with open(os.path.join(outdir, "data.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print(os.path.abspath(os.path.join(outdir, "digest.md")))


if __name__ == "__main__":
    main()
