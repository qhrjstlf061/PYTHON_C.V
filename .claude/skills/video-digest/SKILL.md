---
name: video-digest
description: Turn a video file (mp4, mov, webm, mkv, screen recordings, phone clips, reels) into things Claude can actually read - timestamped contact sheets of frames, scene-change keyframes, a per-second motion timeline, audio hit/onset detection, a loudness timeline, a waveform+spectrogram image, and an optional speech transcript. Claude cannot watch video or hear audio directly, so use this skill whenever the user shares or points to a video file and wants it watched, described, summarized, analyzed, timed, compared, or asked about ("what happens in this video", "이 영상 봐줘", "너 이거 가능하냐?" with an attached mp4, "when does X happen", "how many times does it hit", "what does he say"), even if they don't ask for frames or a digest explicitly. Also use it to zoom into a short moment of a video at high frame rate.
---

# Video digest

You can't take video or audio as input. This skill converts a video into images and text that
you *can* read, so you can answer questions about it with timestamps instead of guessing from
a handful of random frames.

## Run it

```bash
python3 <skill-dir>/scripts/video_digest.py "<video>" -o <scratch-dir>/<name>_digest
```

Requirements: `ffmpeg`/`ffprobe`, `numpy`, `Pillow`. If numpy or Pillow is missing,
`pip install numpy pillow`. Put the output in a scratch/temp directory, not in the user's
project, unless they asked for it there. A 30 s clip takes about 10 s.

It prints the path to `digest.md`. The folder holds:

| file | what it is | when to open it |
|---|---|---|
| `digest.md` | metadata, scene list, motion per second, audio onsets/bursts, loudness, transcript | **always first** |
| `sheets/sheet_NN.jpg` | grids of up to 12 frames, timestamp burned in top-left, read left→right, top→bottom | to see what happens; open all of them for a full-video question |
| `audio.png` | waveform + spectrogram (0-8 kHz) + visual motion curve on one shared time axis, red ticks = detected hits | any question about sound, rhythm, impacts, music, or sound/picture sync |
| `keyframes/scene_*.jpg` | one larger frame per scene change | to read small text or details the thumbnails blur |
| `data.json` | all numbers (onset times to ms, motion segments, loudness) | to count, compute, or quote exact times |

## How to read the video well

1. Read `digest.md`. It tells you where the action is: high-motion segments, sound bursts,
   scene cuts, and how far apart the sampled frames are.
2. Look at the contact sheets in order. Each sheet covers a time range that is listed in the digest.
3. Combine the signals. A motion spike with no matching sound is usually a camera move,
   a scroll, or a cut. Bursts of sharp onsets are hits, taps, footsteps, beats or clicks.
   Dense mid-band (300 Hz-3 kHz) energy with no sharp ticks is usually speech or music.
4. **Zoom in when it matters.** The sheets sample about 48 frames over the whole clip, so
   anything faster than the gap (shown in the digest) can fall between frames. To look closely,
   rerun on a short window:
   ```bash
   python3 <skill-dir>/scripts/video_digest.py "<video>" -o <dir>_zoom --start 3 --end 5 --fps 8 --scene 0.2 --no-transcribe
   ```
   Do this before you claim what happened at a specific instant, for example which face a die
   landed on, whether a ball crossed a line, or what text flashed on screen.
5. Answer with timestamps ("at 3.6 s the feed scrolls to another reel"), and say what the
   digest can't tell you.

## Options

- `--max-frames N` (default 48): frames on the sheets for the whole range. Raise it for long or busy videos.
  Each sheet image costs context, so prefer zooming over a huge N.
- `--fps F`: fixed sampling rate (overrides `--max-frames`).
- `--start S --end E`: only digest this window (seconds).
- `--scene T` (default 0.3): scene-cut sensitivity, 0-1; lower gives more keyframes.
- `--thumb W` (default 360): thumbnail width. Raise it to 480-640 if text in frames matters.
- `--no-transcribe`: skip speech-to-text.

## Speech transcription

Transcription is optional. It runs only if `faster-whisper` is installed, which you can do with
`pip install faster-whisper`, and only if its model can be downloaded from huggingface.co, which
some sandboxes block. `WHISPER_MODEL=small` is the default, and you can use `base` for speed or
`medium` for accuracy. If transcription is unavailable, the digest says why, and the audio image
still shows *where* speech is. Tell the user that you couldn't read the words rather than
inventing them.

## Be honest about limits

- You saw sampled frames, not continuous video. Say so when timing or fast motion matters.
- You saw sound as numbers and pictures. You can find hits, rhythm, loudness, and where speech is,
  but not tone of voice or what instrument it is, unless that is clear from context.
- Screen recordings of social apps include UI chrome and may include scrolling to other posts.
  Motion spikes and scene cuts often mark those, so don't mistake them for the content.
