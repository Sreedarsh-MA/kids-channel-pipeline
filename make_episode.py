"""Kids-channel episode pipeline.

    python make_episode.py episodes/pending/ep02.json
    python make_episode.py --pending        (runs every *.json in episodes/pending)

Images: pollinations (free, keyless, 1 per 45 s) | cloudflare (free tier, needs
cf_token.txt + cf_account.txt) | local (assets/<slug>/images/*.png).

Needs on this machine: python (edge-tts, pillow, numpy installed) and ffmpeg.
No API keys are stored in this file.
"""
import argparse, asyncio, glob, json, math, os, re, shutil, subprocess, sys, time, wave
from urllib.parse import quote

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageEnhance

HERE = os.path.dirname(os.path.abspath(__file__))
SR = 44100
FPS = 30
W, H = 1080, 1920
CF = 0x08000000
DESKTOP = os.path.join(os.path.expanduser("~"), "Desktop", "Kids Videos")
FONT = r"C:\Windows\Fonts\comicbd.ttf"

FF = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
FP = os.environ.get("FFPROBE") or shutil.which("ffprobe")
if not FF or not FP:
    sys.exit("ffmpeg/ffprobe not found on PATH. Install ffmpeg or set FFMPEG / FFPROBE.")

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)


def run(args, **kw):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", creationflags=CF, **kw)


def ffprobe_duration(path):
    out = run([FP, "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nw=1:nk=1", path])
    return float((out.stdout or "0").strip() or 0)


# ---------------------------------------------------------------- images

def _norm_image(src, dst):
    """Cover-crop to 9:16, upscale to 1080x1920, light sharpen."""
    im = Image.open(src).convert("RGB")
    w, h = im.size
    target = W / H
    if w / h > target:                      # too wide: crop sides
        keep = int(h * target)
        x = (w - keep) // 2
        im = im.crop((x, 0, x + keep, h))
    else:                                   # too tall: crop top/bottom
        keep = int(w / target)
        y = (h - keep) // 2
        im = im.crop((0, y, w, y + keep))
    im = im.resize((W, H), Image.LANCZOS)
    im = im.filter(ImageFilter.UnsharpMask(radius=2, percent=65, threshold=3))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    im.save(dst, quality=95)


def gen_pollinations(prompt, seed, dst, state):
    import requests
    url = ("https://image.pollinations.ai/prompt/" + quote(prompt, safe="")
           + f"?width=1024&height=1792&seed={seed}&nologo=true&referrer=kids-videos")
    wait_between = 47
    delay = max(0, state.get("next_allowed", 0) - time.time())
    if delay:
        log(f"  rate limit: waiting {delay:.0f}s")
        time.sleep(delay)
    for attempt in range(1, 7):
        try:
            r = requests.get(url, timeout=180)
            if r.status_code == 200 and len(r.content) > 15000:
                tmp = dst + ".src.jpg"
                open(tmp, "wb").write(r.content)
                Image.open(tmp).verify()
                # free tier stamps a watermark bottom-right: trim the bottom strip
                im = Image.open(tmp).convert("RGB")
                im = im.crop((0, 0, im.width, int(im.height * 0.94)))
                im.save(tmp, quality=95)
                _norm_image(tmp, dst)
                os.remove(tmp)
                state["next_allowed"] = time.time() + wait_between
                return True
            body = r.text[:200]
            if r.status_code == 402 and "FREE_LIMIT" in body:
                m = re.search(r"Retry after (\d+)s", body)
                pause = int(m.group(1)) + 4 if m else 50
                log(f"  free limit hit, retrying in {pause}s")
                time.sleep(pause)
                state["next_allowed"] = time.time() + wait_between
                continue
            log(f"  pollinations {r.status_code}, retry in 15s ({body[:120]})")
            time.sleep(15)
        except Exception as exc:
            log(f"  image attempt {attempt} failed: {exc}")
            time.sleep(15)
    return False


def gen_cloudflare(prompt, seed, dst, state):
    import requests
    token = open(os.path.join(HERE, "cf_token.txt")).read().strip()
    account = open(os.path.join(HERE, "cf_account.txt")).read().strip()
    url = (f"https://api.cloudflare.com/client/v4/accounts/{account}"
           "/ai/run/@cf/black-forest-labs/flux-1-schnell")
    r = requests.post(url, headers={"Authorization": f"Bearer {token}"},
                      json={"prompt": prompt, "steps": 6}, timeout=180)
    if r.status_code != 200:
        log("  cloudflare error:", r.text[:300])
        return False
    data = r.json()
    import base64
    raw = base64.b64decode(data["result"]["image"])
    tmp = dst + ".src.jpg"
    open(tmp, "wb").write(raw)
    _square_fill(tmp, dst)      # flux returns 1024x1024: soft blurred side fill
    os.remove(tmp)
    return True


def _square_fill(src, dst):
    im = Image.open(src).convert("RGB")
    bg = im.resize((H, H), Image.LANCZOS).crop(((H - W) // 2, 0, (H + W) // 2, H))
    bg = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(28))).enhance(0.92)
    fg = im.resize((W, W), Image.LANCZOS)
    bg.paste(fg, (0, (H - W) // 2))
    bg.save(dst, quality=95)


def build_images(cfg, slug, work, provider, regen=None):
    img_dir = os.path.join(work, "images")
    os.makedirs(img_dir, exist_ok=True)
    state = {}
    for i, sc in enumerate(cfg["scenes"]):
        name = sc["image"]
        dst = os.path.join(img_dir, name + ".jpg")
        if os.path.isfile(dst) and name != regen:
            log(f"image {name}: exists")
            continue
        prompt = f'{sc["prompt"]}. Style: {cfg["style"]}'
        seed = sc.get("seed", 100 + i * 7)
        if name == regen:
            seed += int(time.time()) % 997
        log(f'image {name}: generating ({provider})')
        ok = False
        if provider == "pollinations":
            for bump in range(3):
                ok = gen_pollinations(prompt, seed + bump * 13, dst, state)
                if ok:
                    break
        elif provider == "cloudflare":
            ok = gen_cloudflare(prompt, seed, dst, state)
        else:
            raise SystemExit("provider 'local': put images in " + img_dir)
        if not ok:
            raise SystemExit(f"image {name} failed after retries")
    return img_dir


# ---------------------------------------------------------------- voice

def build_voice(cfg, work):
    import edge_tts
    vo_dir = os.path.join(work, "vo")
    os.makedirs(vo_dir, exist_ok=True)
    manifest = {}

    async def synth(text, path):
        words = []
        comm = edge_tts.Communicate(text, cfg.get("voice", "en-US-AnaNeural"),
                                    rate=cfg.get("rate", "+0%"),
                                    boundary="WordBoundary")
        with open(path, "wb") as fh:
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    fh.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    words.append({"t": chunk["offset"] / 1e7,
                                  "d": chunk["duration"] / 1e7,
                                  "w": chunk["text"]})
        return words

    async def go():
        for i, sc in enumerate(cfg["scenes"]):
            key = f"s{i}"
            path = os.path.join(vo_dir, key + ".mp3")
            words = await synth(sc["line"], path)
            manifest[key] = {"file": path, "duration": ffprobe_duration(path),
                             "words": words}
            log(f'voice {key}: {manifest[key]["duration"]:.2f}s')
    asyncio.run(go())
    return manifest


# ---------------------------------------------------------------- timeline

def timeline(cfg, man):
    scenes, cursor = [], 0.35
    for i, sc in enumerate(cfg["scenes"]):
        key = f"s{i}"
        dur = man[key]["duration"]
        start = cursor
        vo_at = start + 0.25
        end = vo_at + dur + 0.40
        if i == len(cfg["scenes"]) - 1:
            end += 0.9
        scenes.append({"cfg": sc, "key": key, "name": sc["image"],
                       "start": start, "vo_at": vo_at, "end": end,
                       "dur": end - start})
        cursor = end
    return scenes


def ass_time(t):
    cs = int(round(t * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m}:{s:02d}.{cs:02d}"


def srt_time(t):
    ms = int(round(t * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def chunk_words(words):
    chunks, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        gap = 0.0
        if i + 1 < len(words):
            gap = words[i + 1]["t"] - (w["t"] + w["d"])
        if len(cur) >= 3 or gap > 0.30:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    merged = []
    for ch in chunks:
        if merged and len(ch) == 1 and len(merged[-1]) < 5:
            merged[-1].extend(ch)
        else:
            merged.append(ch)
    return merged


HEADER = """[Script Info]
Title: {title}
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Lyric,Comic Sans MS,80,&H00FFFFFF,&H000000FF,&H00233A4D,&H96000000,-1,0,0,0,100,100,0,0,1,6,1,2,50,50,240,1
Style: Title,Comic Sans MS,108,&H0000D6FF,&H000000FF,&H00233A4D,&H96000000,-1,0,0,0,100,100,0,0,1,7,2,8,40,40,170,1
Style: Card,Comic Sans MS,112,&H00FFFFFF,&H000000FF,&H00233A4D,&H96000000,-1,0,0,0,100,100,0,0,1,7,2,8,40,40,300,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def build_subs(cfg, man, scenes, work, out_dir):
    events, srt, idx = [], [], 0
    for sc in scenes:
        chunks = chunk_words(man[sc["key"]]["words"])
        for j, ch in enumerate(chunks):
            st = sc["vo_at"] + ch[0]["t"] - 0.04
            en = sc["vo_at"] + ch[-1]["t"] + ch[-1]["d"] + 0.45
            nxt = None
            if j + 1 < len(chunks):
                nxt = sc["vo_at"] + chunks[j + 1][0]["t"] - 0.06
            en = max(en, st + 0.9)
            if nxt is not None:
                en = min(en, nxt)
            text = " ".join(w["w"] for w in ch).strip()
            events.append(f"Dialogue: 0,{ass_time(st)},{ass_time(en)},Lyric,,0,0,0,,"
                          f"{{\\fad(120,120)}}{text}")
            idx += 1
            srt.append(f"{idx}\n{srt_time(st)} --> {srt_time(en)}\n{text}\n")
        if sc["cfg"].get("title"):
            st = sc["start"] + 0.1
            en = sc["start"] + min(3.4, sc["dur"] - 0.4)
            events.append(f"Dialogue: 1,{ass_time(st)},{ass_time(en)},Title,,0,0,0,,"
                          f"{{\\fad(300,300)}}{sc['cfg']['title']}")
        if sc["cfg"].get("card"):
            events.append(f"Dialogue: 1,{ass_time(sc['vo_at'] + 0.4)},{ass_time(sc['end'])},"
                          f"Card,,0,0,0,,{{\\fad(250,250)}}{sc['cfg']['card']}")
    subs = os.path.join(work, "subs.ass")
    with open(subs, "w", encoding="utf-8") as fh:
        fh.write(HEADER.format(title=cfg["title"]) + "\n".join(events) + "\n")
    with open(os.path.join(out_dir, "captions.srt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(srt))
    return subs


# ---------------------------------------------------------------- audio

def decode_mono(path):
    r = subprocess.run([FF, "-v", "error", "-i", path, "-f", "s16le",
                        "-ac", "1", "-ar", str(SR), "-"],
                       capture_output=True, creationflags=CF)
    if r.returncode != 0:
        raise RuntimeError("decode failed: " + r.stderr.decode("utf-8", "replace")[:400])
    return np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def make_music(total, bpm):
    beat = 60.0 / bpm
    bar = 4 * beat
    chords = [(60, [72, 76, 79, 84]), (57, [69, 72, 76, 81]),
              (53, [65, 69, 72, 77]), (55, [67, 71, 74, 79])]
    n = int(total * SR) + SR
    mix = np.zeros(n, dtype=np.float32)

    def note(freq, start, dur, amp, decay=3.2):
        i0 = int(start * SR)
        ln = min(int(dur * SR), n - i0)
        if i0 >= n or ln <= 0:
            return
        t = np.arange(ln) / SR
        env = np.exp(-decay * t) * amp
        w = (np.sin(2 * np.pi * freq * t) * 0.62 +
             np.sin(2 * np.pi * freq * 2 * t) * 0.26 +
             np.sin(2 * np.pi * freq * 3 * t) * 0.12)
        mix[i0:i0 + ln] += (w * env).astype(np.float32)

    for b in range(int(math.ceil(total / bar))):
        root, tones = chords[b % 4]
        t0 = b * bar
        for k in range(8):
            note(440.0 * 2 ** ((tones[k % 4] - 69) / 12.0), t0 + k * beat / 2, 0.75, 0.16)
        i0 = int(t0 * SR)
        ln = min(int(bar * SR), n - i0)
        if ln > 0:
            tt = np.arange(ln) / SR
            env = np.minimum(tt / 0.08, 1.0) * np.exp(-1.1 * tt)
            bf = 440.0 * 2 ** ((root - 69) / 12.0)
            mix[i0:i0 + ln] += (np.sin(2 * np.pi * bf * tt) * 0.18 * env).astype(np.float32)
    fl = min(int(0.8 * SR), n)
    mix[:fl] *= np.linspace(0, 1, fl)
    tail = min(int(2.0 * SR), n)
    mix[-tail:] *= np.linspace(1, 0, tail)
    peak = np.max(np.abs(mix)) or 1.0
    return mix / peak * 0.55


def build_mix(man, scenes, video_dur, bpm, work):
    n = int((video_dur + 0.2) * SR)
    vo = np.zeros(n, dtype=np.float32)
    for sc in scenes:
        clip = decode_mono(man[sc["key"]]["file"])
        i0 = int(sc["vo_at"] * SR)
        ln = min(len(clip), n - i0)
        if ln <= 0:
            continue
        seg = clip[:ln].copy()
        fi = min(int(0.01 * SR), ln)
        if fi:
            seg[:fi] *= np.linspace(0, 1, fi)
            seg[-fi:] *= np.linspace(1, 0, fi)
        vo[i0:i0 + ln] += seg
    music = make_music(video_dur + 0.2, bpm)[:n]
    mixed = vo + music * 0.16
    peak = np.max(np.abs(mixed)) or 1.0
    mixed = mixed / max(1.0, peak / 0.95) * 0.95
    pcm = np.repeat((np.clip(mixed, -1, 1) * 32767).astype(np.int16)[:, None], 2, axis=1)
    wav = os.path.join(work, "mix.wav")
    with wave.open(wav, "wb") as fh:
        fh.setnchannels(2)
        fh.setsampwidth(2)
        fh.setframerate(SR)
        fh.writeframes(pcm.tobytes())
    return wav


# ---------------------------------------------------------------- render

def render(cfg, scenes, man, img_dir, work, out_file, subs, wavwav):
    segs = []
    for i, sc in enumerate(scenes):
        frames = max(2, int(round(sc["dur"] * FPS)))
        seg = os.path.join(work, f"seg{i}.mp4")
        z = "min(1+0.0009*on,1.13)" if i % 2 == 0 else "max(1.13-0.0009*on,1.0)"
        vf = (f"scale=1440:2560:force_original_aspect_ratio=increase,crop=1440:2560,"
              f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
              f"d={frames}:s={W}x{H}:fps={FPS},format=yuv420p")
        r = run([FF, "-y", "-i", os.path.join(img_dir, sc["name"] + ".jpg"),
                 "-vf", vf, "-frames:v", str(frames), "-an", "-c:v", "libx264",
                 "-preset", "veryfast", "-crf", "18", seg])
        if r.returncode != 0:
            raise RuntimeError("segment failed:\n" + r.stderr[-1200:])
        segs.append(seg)
        log(f"  scene {i} {sc['name']} {sc['dur']:.1f}s")
    lst = os.path.join(work, "segments.txt")
    with open(lst, "w", encoding="utf-8") as fh:
        for s in segs:
            fh.write("file '" + s.replace("\\", "/") + "'\n")
    silent = os.path.join(work, "silent.mp4")
    r = run([FF, "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", silent])
    if r.returncode != 0:
        raise RuntimeError("concat failed:\n" + r.stderr[-1200:])
    args = [FF, "-y", "-i", silent, "-i", wavwav, "-vf", "ass=subs.ass",
            "-af", "loudnorm=I=-15:TP=-1.2:LRA=9",
            "-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq",
            "-rc", "vbr", "-cq", "19", "-b:v", "0", "-maxrate", "12M",
            "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-ar", str(SR),
            "-movflags", "+faststart", "-shortest", out_file]
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=work, creationflags=CF)
    if r.returncode != 0:
        log("NVENC failed, using libx264")
        args = [FF, "-y", "-i", silent, "-i", wavwav, "-vf", "ass=subs.ass",
                "-af", "loudnorm=I=-15:TP=-1.2:LRA=9",
                "-c:v", "libx264", "-preset", "medium", "-crf", "19",
                "-pix_fmt", "yuv420p", "-r", str(FPS),
                "-c:a", "aac", "-b:a", "192k", "-ar", str(SR),
                "-movflags", "+faststart", "-shortest", out_file]
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", cwd=work, creationflags=CF)
        if r.returncode != 0:
            raise RuntimeError("final encode failed:\n" + r.stderr[-1500:])


# ---------------------------------------------------------------- artwork

def make_art(cfg, images, out_dir):
    """Thumbnail, poster and a contact sheet that makes count checks fast."""
    cover = os.path.join(images, cfg["scenes"][0]["image"] + ".jpg")
    im = Image.open(cover).convert("RGB")
    th = cfg.get("thumbnail", {})
    l1, l2 = th.get("line1", cfg["title"].upper()), th.get("line2", "")
    bg = im.resize((1280, int(1280 * im.height / im.width)), Image.LANCZOS)
    top = (bg.height - 720) // 2
    bg = bg.crop((0, top, 1280, top + 720)).filter(ImageFilter.GaussianBlur(18))
    fg = im.resize((int(im.width * 700 / im.height), 700), Image.LANCZOS)
    bg.paste(fg, ((1280 - fg.width) // 2, 10))
    d = ImageDraw.Draw(bg)
    f1 = ImageFont.truetype(FONT, 92)
    box = d.textbbox((0, 0), l1, font=f1, stroke_width=10)
    d.text(((1280 - (box[2] - box[0])) // 2, 22), l1, font=f1, fill=(255, 255, 255),
           stroke_width=10, stroke_fill=(23, 42, 58))
    if l2:
        f2 = ImageFont.truetype(FONT, 58)
        b2 = d.textbbox((0, 0), l2, font=f2, stroke_width=8)
        d.text(((1280 - (b2[2] - b2[0])) // 2, 630), l2, font=f2, fill=(255, 214, 0),
               stroke_width=8, stroke_fill=(23, 42, 58))
    bg.save(os.path.join(out_dir, "thumbnail_1280x720.jpg"), quality=94)

    p = im.copy()
    d = ImageDraw.Draw(p)
    f3 = ImageFont.truetype(FONT, 120)
    b3 = d.textbbox((0, 0), l1, font=f3, stroke_width=12)
    d.text(((p.width - (b3[2] - b3[0])) // 2, 60), l1, font=f3, fill=(255, 255, 255),
           stroke_width=12, stroke_fill=(23, 42, 58))
    p.save(os.path.join(out_dir, "poster_1080x1920.jpg"), quality=94)

    tiles = []
    for sc in cfg["scenes"]:
        t = Image.open(os.path.join(images, sc["image"] + ".jpg"))
        t.thumbnail((250, 444))
        tiles.append((sc["image"], t))
    sheet = Image.new("RGB", (len(tiles) * 260, 500), (255, 255, 255))
    ds = ImageDraw.Draw(sheet)
    f4 = ImageFont.truetype(FONT, 26)
    for i, (name, t) in enumerate(tiles):
        sheet.paste(t, (i * 260 + 5, 5))
        ds.text((i * 260 + 8, 452), f"{i}: {name}", font=f4, fill=(20, 20, 20))
    path = os.path.join(out_dir, "contact_sheet.jpg")
    sheet.save(path, quality=92)
    return path


def write_upload_notes(cfg, out_dir):
    yt = cfg.get("youtube", {})
    lines = [f'Title:\n{yt.get("title", cfg["title"])}', "",
             f'Description:\n{yt.get("description", "")}', "",
             f'Tags:\n{yt.get("tags", "")}', "",
             "Upload: Made for Kids = Yes | Category = Education | attach captions.srt"]
    with open(os.path.join(out_dir, "upload_notes.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


# ---------------------------------------------------------------- main

def process(path, provider=None, regen=None):
    cfg = json.load(open(path, encoding="utf-8"))
    slug = cfg["slug"]
    provider = provider or cfg.get("images", {}).get("provider", "pollinations")
    work = os.path.join(HERE, "work", slug)
    out_dir = os.path.join(HERE, "out", slug)
    os.makedirs(work, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    log(f"=== {cfg['title']} ({slug}) provider={provider}")

    images = build_images(cfg, slug, work, provider, regen=regen)
    log("voice...")
    man = build_voice(cfg, work)
    scenes = timeline(cfg, man)
    total = scenes[-1]["end"]
    log(f"timeline {total:.1f}s, {len(scenes)} scenes")
    subs = build_subs(cfg, man, scenes, work, out_dir)
    log("music...")
    wavwav = build_mix(man, scenes, total, cfg.get("music", {}).get("bpm", 104), work)
    out_file = os.path.join(out_dir, slug + ".mp4")
    log("render...")
    render(cfg, scenes, man, images, work, out_file, subs, wavwav)
    log("artwork...")
    sheet = make_art(cfg, images, out_dir)
    write_upload_notes(cfg, out_dir)
    dur = ffprobe_duration(out_file)

    dest = os.path.join(DESKTOP, cfg["title"])
    os.makedirs(dest, exist_ok=True)
    for name, src in (("video.mp4", out_file),
                      ("captions.srt", os.path.join(out_dir, "captions.srt")),
                      ("thumbnail.jpg", os.path.join(out_dir, "thumbnail_1280x720.jpg")),
                      ("poster.jpg", os.path.join(out_dir, "poster_1080x1920.jpg")),
                      ("upload_notes.txt", os.path.join(out_dir, "upload_notes.txt"))):
        shutil.copy2(src, os.path.join(dest, name))
    log(f"DONE {out_file} ({dur:.1f}s, {os.path.getsize(out_file)/1e6:.1f} MB)")
    log(f"Desktop copy: {dest}")
    try:
        # os.startfile can block on the Windows open-with dialog; `start` never does
        subprocess.Popen(["cmd", "/c", "start", "", sheet], close_fds=True)
    except OSError:
        pass
    return out_file


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("episode", nargs="?")
    ap.add_argument("--pending", action="store_true")
    ap.add_argument("--provider", choices=["pollinations", "cloudflare", "local"])
    ap.add_argument("--regen", help="scene image name to regenerate")
    args = ap.parse_args()
    if args.pending:
        todo = sorted(glob.glob(os.path.join(HERE, "episodes", "pending", "*.json")))
        if not todo:
            print("no episodes in episodes/pending")
            return
        for path in todo:
            process(path, args.provider)
            os.replace(path, os.path.join(HERE, "episodes", "done", os.path.basename(path)))
            log("moved config to episodes/done")
    elif args.episode:
        process(args.episode, args.provider, args.regen)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
