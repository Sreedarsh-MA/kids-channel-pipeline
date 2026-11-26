# KidsChannel pipeline

One command turns an episode JSON into a finished 1080x1920 short:
images -> voice -> captions -> music -> render -> thumbnail -> Desktop copy.

Two episodes were built end-to-end with it (AI images, neural TTS, karaoke captions,
synthesised music bed, ffmpeg render, thumbnail + upload copy):

![Episode contact sheet](docs/contact-sheet-ep02.jpg)

*Contact sheet auto-generated after each build — each frame is one scene, so character
counts are checkable at a glance.*

![Generated thumbnail](docs/thumbnail-ep02.jpg)

## Pipeline stages

1. **Images** — one per scene from Pollinations (free) or Cloudflare Workers AI, normalised and square-filled
2. **Voice** — `edge-tts` neural narration, one clip per scene (`en-US-AnaNeural` by default)
3. **Timeline** — per-scene durations from the audio, word-level karaoke captions in **SRT**
4. **Music** — a simple synthesised bed generated with numpy at the episode's BPM, mixed under the voice
5. **Render** — ffmpeg: 1080x1920 MP4, slow zoompan per scene, H.264 via `h264_nvenc` (libx264 fallback), loudness normalised to -15 LUFS
6. **Artwork** — YouTube thumbnail (1280x720), 1080x1920 poster, `upload_notes.txt` with title/description/tags

## Run

Drop a `.json` episode into `episodes\pending\`, then:

    python make_episode.py --pending

or just double-click `make_episode.bat`.

Output: `out\<slug>\` plus a copy in `Desktop\Kids Videos\<title>\`.
A contact sheet opens when the build finishes - **check the character counts**,
AI image models miscount ("exactly five ducks" often returns six).

Bad count? Regenerate just that scene, then rerun:

    python make_episode.py episodes\done\<file>.json --regen s3

## Images

Set `"images": {"provider": ...}` in the episode JSON:

| provider     | cost / limits                          | quality |
|--------------|----------------------------------------|---------|
| pollinations | free, no key, 1 image / 45 s per IP    | 580x1015, watermark (auto-cropped) |
| cloudflare   | free tier, needs token                 | 1024x1024, no watermark |
| local        | free, you supply files                 | anything |

**Quality verdict (2026-11-18):** pollinations is fine for testing the pipeline, not
for publishing. It ignores character counts, drifts in style between images, and
returns 580 px. Use `cloudflare` or `local` for real episodes.

Local: put `cover.jpg`, `s4.jpg`, ... in `work\<slug>\images\`.

Cloudflare setup (one time):
1. dash.cloudflare.com -> AI -> Workers AI, enable it (free tier, 10k neurons/day).
2. My Profile -> API Tokens -> Create Token -> custom token with **Workers AI: Read**.
3. Save the token in `cf_token.txt` and your account ID (Workers AI page, right side)
   in `cf_account.txt`, both next to this file.
4. Set `"images": {"provider": "cloudflare"}` in the episode JSON.
Never paste keys into chat or into the JSON.

## Dependencies

    pip install edge-tts pillow numpy requests

Needs Python 3.10+ and `ffmpeg` on PATH (or set `FFMPEG` / `FFPROBE`). Rendering
tries `h264_nvenc` and falls back to libx264, so a GPU is optional. Captions use the
Windows Comic Sans font — on another OS, point `FONT` in `make_episode.py` at a bold TTF.

## Upload (manual)

Open `Desktop\Kids Videos\<title>\`:
- `video.mp4` - upload
- `captions.srt` - YouTube Studio -> Subtitles -> Add -> Upload file
- `thumbnail.jpg` - custom thumbnail
- `upload_notes.txt` - ready-made title / description / tags
- In Studio set **Made for kids = Yes**, and if you tag it as a Short keep it
  under 3 minutes.

## Episode JSON shape

See `episodes/done/` for working examples. Required keys:
`slug, title, style, scenes[{image, prompt, line}]`; optional per scene:
`title` (big yellow title), `card` (end text), `seed`.
`thumbnail.line1/line2` and `youtube.title/description/tags` feed the artwork
and `upload_notes.txt`.
