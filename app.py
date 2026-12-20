"""Kadr - lokalny edytor pionowych klipow (TikTok / Shorts / Reels).

Serwer HTTP na 127.0.0.1 + panel.html. Pobiera film z linku (yt-dlp), przycina, uklada kadr 9:16,
rozpoznaje mowe (faster-whisper), dodaje napisy, tytul, nakladke PNG i muzyke, eksportuje przez ffmpeg.
"""
import json
import math
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shutil import which

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
SRC, ASSETS, TMP, OUT = DATA / "src", DATA / "assets", DATA / "tmp", BASE / "out"
HOST, PORT = "127.0.0.1", 8770
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
W, H = 1080, 1920

CAP_STYLES = {
    "clean": {"name": "Czysty", "font": "Poppins ExtraBold", "size": 74, "upper": False, "color": "#FFFFFF",
              "outline": "#000000", "ow": 7, "shadow": 0, "box": False, "hi": "", "pop": False, "words": 4},
    "hook": {"name": "Mocny", "font": "Anton", "size": 96, "upper": True, "color": "#FFFFFF",
             "outline": "#000000", "ow": 9, "shadow": 3, "box": False, "hi": "#FFE600", "pop": False, "words": 3},
    "pop": {"name": "Słowo po słowie", "font": "Poppins ExtraBold", "size": 112, "upper": True, "color": "#FFFFFF",
            "outline": "#000000", "ow": 9, "shadow": 0, "box": False, "hi": "", "pop": True, "words": 1},
    "box": {"name": "Na tle", "font": "Poppins SemiBold", "size": 60, "upper": False, "color": "#FFFFFF",
            "outline": "#000000", "ow": 16, "shadow": 0, "box": True, "hi": "", "pop": False, "words": 5},
    "comic": {"name": "Komiks", "font": "Bangers", "size": 104, "upper": True, "color": "#FFFFFF",
              "outline": "#000000", "ow": 8, "shadow": 4, "box": False, "hi": "#39FF88", "pop": False, "words": 3},
    "thin": {"name": "Delikatny", "font": "Bebas Neue", "size": 88, "upper": True, "color": "#FFFFFF",
             "outline": "#000000", "ow": 4, "shadow": 2, "box": False, "hi": "", "pop": False, "words": 4},
}
TITLE_STYLES = {
    "bold": {"name": "Mocny", "font": "Anton", "size": 92, "upper": True, "color": "#FFFFFF",
             "outline": "#000000", "ow": 9, "shadow": 3, "box": False},
    "white": {"name": "Biała plakietka", "font": "Poppins ExtraBold", "size": 62, "upper": False, "color": "#111111",
              "outline": "#FFFFFF", "ow": 18, "shadow": 0, "box": True},
    "black": {"name": "Czarna plakietka", "font": "Poppins ExtraBold", "size": 62, "upper": False, "color": "#FFFFFF",
              "outline": "#000000", "ow": 18, "shadow": 0, "box": True},
    "yellow": {"name": "Żółty", "font": "Anton", "size": 92, "upper": True, "color": "#FFE600",
               "outline": "#000000", "ow": 9, "shadow": 3, "box": False},
    "clean": {"name": "Czysty", "font": "Poppins ExtraBold", "size": 70, "upper": False, "color": "#FFFFFF",
              "outline": "#000000", "ow": 7, "shadow": 0, "box": False},
}
EDITABLE = ("name", "in", "out", "layout", "title", "caps", "segs", "overlay", "music", "src_vol", "fade", "lang", "texts", "zooms", "images")
TRANS = ("cut", "slide", "zoom", "flash")
SFX = ("auto", "none", "whoosh", "hit", "ching")
TEMPLATE_KEYS = ("layout", "title", "caps", "overlay", "music", "src_vol", "fade")


def run(cmd, timeout=None, cwd=None):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, cwd=str(cwd) if cwd else None, creationflags=NO_WINDOW)


def even(x):
    return max(2, int(math.ceil(x / 2.0)) * 2)


def clamp(v, a, b):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return a
    return max(a, min(b, v))


def new_project():
    return {
        "id": uuid.uuid4().hex[:10], "name": "Nowy projekt", "url": "", "src": "", "dur": 0, "w": 0, "h": 0,
        "audio": True, "in": 0, "out": 30, "srv": 0, "created": time.time(), "lang": "auto",
        "layout": {"mode": "blur", "zoom": 1.0, "x": 0.5, "y": 0.5, "ratio": 0.38,
                   "cam": {"x": 0.0, "y": 0.0, "w": 0.28, "h": 0.3}},
        "title": {"text": "", "style": "bold", "size": 92, "y": 0.14, "secs": 0, "upper": True, "color": "#FFFFFF"},
        "caps": {"on": True, "style": "hook", "size": 96, "y": 0.72, "upper": True, "words": 3,
                 "color": "#FFFFFF", "hi": "#FFE600", "punct": False},
        "segs": [], "tr": None,
        "overlay": {"file": "", "on": True, "x": 0.0, "y": 0.0, "w": 1.0},
        "music": {"file": "", "name": "", "vol": 0.25, "on": True},
        "src_vol": 1.0, "fade": False, "outputs": [],
        "clips": [], "media": [], "minfo": {}, "texts": [], "zooms": [], "images": [], "tl_sig": None,
    }


# ---------------------------------------------------------------- napisy (ASS)

def ass_color(hx, alpha=0):
    hx = (hx or "#FFFFFF").lstrip("#")
    if len(hx) != 6:
        hx = "FFFFFF"
    return "&H%02X%s%s%s" % (alpha, hx[4:6].upper(), hx[2:4].upper(), hx[0:2].upper())


def ass_time(t):
    t = max(0.0, t)
    cs = int(round(t * 100))
    return "%d:%02d:%02d.%02d" % (cs // 360000, cs // 6000 % 60, cs // 100 % 60, cs % 100)


def ass_esc(t):
    return t.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", "\\N")


def cap_groups(words, n):
    out, cur = [], []
    for w in words:
        if cur and (len(cur) >= n or w["s"] - cur[-1]["e"] > 0.7 or re.search(r"[.!?…]$", cur[-1]["t"])):
            out.append(cur)
            cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    return out


def cap_text(t, c):
    if not c.get("punct"):
        t = re.sub(r"[.,;:…]+$", "", t)
    return t.upper() if c.get("upper") else t


def style_line(name, st, size, color):
    box = st.get("box")
    return "Style: %s,%s,%d,%s,&H000000FF,%s,&H96000000,0,0,0,0,100,100,0,0,%d,%d,%d,5,70,70,0,1" % (
        name, st["font"], size, ass_color(color), ass_color(st["outline"]),
        3 if box else 1, st["ow"], 0 if box else st.get("shadow", 0))


def build_ass(p, shift=0.0):
    a, b = p["in"], p["out"]
    D = b - a
    c, t = p["caps"], p["title"]
    cs = CAP_STYLES.get(c.get("style"), CAP_STYLES["clean"])
    ts = TITLE_STYLES.get(t.get("style"), TITLE_STYLES["bold"])
    L = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: %d" % W, "PlayResY: %d" % H, "WrapStyle: 0",
         "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
         "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
         "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
         "MarginR, MarginV, Encoding",
         style_line("Cap", cs, int(clamp(c.get("size"), 20, 220)), c.get("color") or cs["color"]),
         style_line("Title", ts, int(clamp(t.get("size"), 20, 220)), t.get("color") or ts["color"])]
    texts = [x for x in (p.get("texts") or []) if (x.get("text") or "").strip()]
    for i, x in enumerate(texts):
        xs = TITLE_STYLES.get(x.get("style"), TITLE_STYLES["bold"])
        L.append(style_line("Tx%d" % i, xs, int(clamp(x.get("size"), 20, 220)), x.get("color") or xs["color"]))
    L += ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]

    def ev(s, e, style, text):
        s, e = s - shift, e - shift
        if e > 0 and e > s:
            L.append("Dialogue: 0,%s,%s,%s,,0,0,0,,%s" % (ass_time(s), ass_time(e), style, text))

    txt = (t.get("text") or "").strip()
    if txt:
        secs = clamp(t.get("secs"), 0, 600)
        end = D if secs <= 0 else min(D, secs)
        txt = txt.upper() if t.get("upper") else txt
        fad = "" if secs <= 0 else "\\fad(0,200)"
        ev(0, end, "Title", "{\\an5\\pos(%d,%d)%s}%s" % (W // 2, int(clamp(t.get("y"), 0, 1) * H), fad, ass_esc(txt)))

    for i, x in enumerate(texts):
        s0, e0 = clamp(x.get("s"), 0, D), clamp(x.get("e"), 0, D)
        if e0 - s0 >= 0.05:
            tx = x["text"].strip()
            tx = tx.upper() if x.get("upper", True) else tx
            ev(s0, e0, "Tx%d" % i, "{\\an5\\pos(%d,%d)\\fad(120,120)}%s" % (W // 2, int(clamp(x.get("y"), 0, 1) * H), ass_esc(tx)))

    if c.get("on"):
        words = []
        for sg in p.get("segs") or []:
            for w in sg.get("words") or []:
                if w["e"] > a and w["s"] < b and (w.get("t") or "").strip():
                    words.append({"s": max(0.0, w["s"] - a), "e": min(D, w["e"] - a), "t": w["t"].strip()})
        words.sort(key=lambda w: w["s"])
        groups = cap_groups(words, int(clamp(c.get("words"), 1, 8)))
        pos = "\\an5\\pos(%d,%d)" % (W // 2, int(clamp(c.get("y"), 0, 1) * H))
        base = ass_color(c.get("color") or cs["color"])
        hi = c.get("hi") or ""
        for gi, g in enumerate(groups):
            g_end = min(g[-1]["e"] + 0.35, D)
            if gi + 1 < len(groups):
                g_end = min(g_end, groups[gi + 1][0]["s"])
            g_end = max(g_end, g[0]["s"] + 0.12)
            pop = "\\fscx82\\fscy82\\t(0,90,\\fscx100\\fscy100)" if cs.get("pop") else ""
            toks = [ass_esc(cap_text(w["t"], c)) for w in g]
            if hi and len(g) > 1:
                for i, w in enumerate(g):
                    s = g[0]["s"] if i == 0 else w["s"]
                    e = g_end if i == len(g) - 1 else g[i + 1]["s"]
                    parts = ["{\\c%s&}%s{\\c%s&}" % (ass_color(hi), tk, base) if j == i else tk
                             for j, tk in enumerate(toks)]
                    ev(s, e, "Cap", "{%s%s}%s" % (pos, pop if i == 0 else "", " ".join(parts)))
            else:
                col = "\\c%s&" % ass_color(hi) if hi else ""
                ev(g[0]["s"], g_end, "Cap", "{%s%s%s}%s" % (pos, col, pop, " ".join(toks)))
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- ffmpeg

def probe(path):
    r = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], timeout=60)
    j = json.loads(r.stdout or "{}")
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        raise RuntimeError("Plik nie zawiera obrazu wideo")
    w, h = int(v["width"]), int(v["height"])
    rot = str((v.get("tags") or {}).get("rotate") or "")
    for sd in v.get("side_data_list") or []:
        if "rotation" in sd:
            rot = str(abs(int(sd["rotation"])))
    if rot in ("90", "270"):
        w, h = h, w
    return {"dur": float(j.get("format", {}).get("duration") or v.get("duration") or 0), "w": w, "h": h,
            "audio": any(s.get("codec_type") == "audio" for s in j.get("streams", [])),
            "vcodec": v.get("codec_name", "")}


def layout_filter(p, k=1):
    """Zwraca lancuch filtrow [0:v] -> [base] dla wybranego ukladu kadru (k=2: w podwojnej rozdzielczosci pod zblizenia)."""
    W, H = globals()["W"] * k, globals()["H"] * k
    lay = p["layout"]
    w, h = p["w"], p["h"]
    z = clamp(lay.get("zoom"), 1, 3)
    cx, cy = clamp(lay.get("x"), 0, 1), clamp(lay.get("y"), 0, 1)
    mode = lay.get("mode")
    if mode == "crop":
        s = max(W / w, H / h) * z
        sw, sh = even(s * w), even(s * h)
        return "[0:v]scale=%d:%d,crop=%d:%d:%d:%d[base]" % (sw, sh, W, H, int((sw - W) * cx), int((sh - H) * cy))
    if mode == "split":
        cam = lay.get("cam") or {}
        cw = even(clamp(cam.get("w"), 0.05, 1) * w)
        ch = even(clamp(cam.get("h"), 0.05, 1) * h)
        cw, ch = min(cw, w // 2 * 2), min(ch, h // 2 * 2)
        px = int(min(clamp(cam.get("x"), 0, 1) * w, w - cw))
        py = int(min(clamp(cam.get("y"), 0, 1) * h, h - ch))
        th = even(H * clamp(lay.get("ratio"), 0.2, 0.6))
        bh = H - th
        s1 = max(W / cw, th / ch)
        a1, b1 = even(s1 * cw), even(s1 * ch)
        s2 = max(W / w, bh / h) * z
        a2, b2 = even(s2 * w), even(s2 * h)
        return ("[0:v]split[c0][g0];"
                "[c0]crop=%d:%d:%d:%d,scale=%d:%d,crop=%d:%d[top];"
                "[g0]scale=%d:%d,crop=%d:%d:%d:%d[bot];[top][bot]vstack[base]" % (
                    cw, ch, px, py, a1, b1, W, th, a2, b2, W, bh, int((a2 - W) * cx), int((b2 - bh) * cy)))
    # blur: caly obraz na rozmytym tle
    sb = max(270 / w, 480 / h)
    fw = even(W * z)
    fh = even(fw * h / w)
    vis = min(fh, H)
    return ("[0:v]split[b0][f0];"
            "[b0]scale=%d:%d,crop=270:480,boxblur=10:3,eq=brightness=-0.12,scale=%d:%d[bg];"
            "[f0]scale=%d:%d,crop=%d:%d:%d:%d[fg];[bg][fg]overlay=0:%d[base]" % (
                even(sb * w), even(sb * h), W, H, fw, fh, W, vis, int((fw - W) * cx), int((fh - vis) / 2),
                int((H - vis) * cy)))


def zoom_filter(p, off=0.0):
    """Zblizenia na wybrany prostokat kadru w zadanym czasie (plynne wejscie i wyjscie)."""
    D = float(p["out"]) - float(p["in"])
    zs = []
    for z in p.get("zooms") or []:
        w = clamp(z.get("w"), 0.1, 1)
        s0, e0 = clamp(z.get("s"), 0, D), clamp(z.get("e"), 0, D)
        if w < 0.995 and e0 - s0 >= 0.1:
            zs.append((s0, e0, w, clamp(z.get("x"), 0, 1 - w), clamp(z.get("y"), 0, 1 - w), z.get("smooth", True)))
    if not zs:
        return None
    t = "(t+%.3f)" % off
    wn, xn, yn = [], [], []
    for s0, e0, w, x, y, smooth in zs:
        R = min(0.35, (e0 - s0) / 2) if smooth else 0.01
        r = "clip((%s-%.3f)/%.3f\\,0\\,1)*clip((%.3f-%s)/%.3f\\,0\\,1)" % (t, s0, R, e0, t, R)
        wn.append("%s*%.4f" % (r, 1 - w))
        xn.append("%s*%.4f" % (r, x))
        yn.append("%s*%.4f" % (r, y))
    WN = "max(0.1\\,1-(%s))" % "+".join(wn)
    # crop zna tylko rozmiar z pierwszej klatki, wiec szerokosc po skalowaniu liczona jest wprost
    sw, sh = "2*trunc(%d/(%s)/2)" % (W, WN), "2*trunc(%d/(%s)/2)" % (H, WN)
    return ("scale=w='%s':h='%s':eval=frame:flags=lanczos,crop=%d:%d:x='min((%s)*%s\\,%s-%d)':y='min((%s)*%s\\,%s-%d)'" % (
        sw, sh, W, H, "+".join(xn), sw, sw, W, "+".join(yn), sh, sh, H))


def build_cmd(p, out, frame_at=None):
    """Polecenie ffmpeg dla calego klipu albo (frame_at) dla jednej klatki podgladu."""
    a = float(p["in"])
    D = max(0.2, float(p["out"]) - a)
    ass = TMP / (p["id"] + ("_f" if frame_at is not None else "") + ".ass")
    TMP.mkdir(parents=True, exist_ok=True)
    ass.write_text(build_ass(p, frame_at or 0.0), "utf-8")
    rel = lambda q: os.path.relpath(q, BASE).replace("\\", "/")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    start = a + (frame_at or 0)
    cmd += ["-ss", "%.3f" % start, "-t", "%.3f" % (0.2 if frame_at is not None else D), "-i", p["src"]]
    zf = zoom_filter(p, frame_at or 0.0)
    fc = [layout_filter(p, 2 if zf else 1)]   # przy zblizeniach kadr liczony w 2160x3840, zeby nie tracic szczegolow zrodla
    last, n = "base", 1
    if zf:
        fc.append("[base]%s[bz]" % zf)
        last = "bz"
    ov = p.get("overlay") or {}
    if ov.get("file") and ov.get("on") and (ASSETS / ov["file"]).is_file():
        cmd += ["-loop", "1", "-i", str(ASSETS / ov["file"])]
        fc.append("[%d:v]scale=%d:-1[ovs];[%s][ovs]overlay=%d:%d:shortest=1[v1]" % (
            n, even(clamp(ov.get("w"), 0.02, 2) * W), last, int(clamp(ov.get("x"), -1, 1) * W),
            int(clamp(ov.get("y"), -1, 1) * H)))
        last, n = "v1", n + 1
    off = frame_at or 0.0
    for i, im in enumerate(p.get("images") or []):   # obrazki w wybranym czasie, np. wyglad dropu
        f = ASSETS / str(im.get("file") or "")
        s0, e0 = clamp(im.get("s"), 0, D) - off, clamp(im.get("e"), 0, D) - off
        if not im.get("file") or not f.is_file() or e0 - s0 < 0.05 or e0 <= 0:
            continue
        cmd += ["-loop", "1", "-t", "%.3f" % (0.2 if frame_at is not None else D), "-i", str(f)]
        fd = min(0.2, (e0 - s0) / 2)
        fade = ",fade=t=in:st=%.3f:d=%.3f:alpha=1,fade=t=out:st=%.3f:d=%.3f:alpha=1" % (s0, fd, e0 - fd, fd) \
            if im.get("fade", True) and frame_at is None else ""
        fc.append("[%d:v]scale=%d:-2,format=rgba%s[im%d];[%s][im%d]overlay=%d:%d:enable='between(t\\,%.3f\\,%.3f)'[vi%d]" % (
            n, even(clamp(im.get("w"), 0.03, 1.5) * W), fade, i, last, i, int(clamp(im.get("x"), -1, 1) * W),
            int(clamp(im.get("y"), -1, 1) * H), s0, e0, i))
        last, n = "vi%d" % i, n + 1
    tail = "subtitles=%s:fontsdir=%s,fps=30,format=yuv420p,setsar=1" % (rel(ass), rel(BASE / "fonts"))
    if frame_at is not None:
        fc.append("[%s]%s[v]" % (last, tail))
        return cmd + ["-filter_complex", ";".join(fc), "-map", "[v]", "-frames:v", "1", "-q:v", "3", str(out)]
    if p.get("fade") and D > 1.2:
        tail += ",fade=t=in:st=0:d=0.3,fade=t=out:st=%.2f:d=0.3" % (D - 0.3)
    fc.append("[%s]%s[v]" % (last, tail))
    mu = p.get("music") or {}
    has_music = bool(mu.get("file") and mu.get("on") and (ASSETS / mu["file"]).is_file())
    src_vol = clamp(p.get("src_vol"), 0, 2)
    src_audio = p.get("audio") and src_vol > 0
    if has_music:
        cmd += ["-stream_loop", "-1", "-i", str(ASSETS / mu["file"])]
        mi, n = n, n + 1
    af = ""
    if src_audio and has_music:
        fc.append("[0:a]volume=%.2f[a0];[%d:a]volume=%.2f[a1];[a0][a1]amix=inputs=2:duration=first:normalize=0"
                  % (src_vol, mi, clamp(mu.get("vol"), 0, 2)))
    elif src_audio:
        fc.append("[0:a]volume=%.2f" % src_vol)
    elif has_music:
        fc.append("[%d:a]volume=%.2f" % (mi, clamp(mu.get("vol"), 0, 2)))
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
        fc.append("[%d:a]anull" % n)
    if p.get("fade") and D > 1.2:
        af = ",afade=t=in:st=0:d=0.3,afade=t=out:st=%.2f:d=0.3" % (D - 0.3)
    fc[-1] += ",aresample=44100%s[a]" % af
    return cmd + ["-filter_complex", ";".join(fc), "-map", "[v]", "-map", "[a]", "-t", "%.3f" % D,
                  "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-profile:v", "high", "-c:a", "aac",
                  "-b:a", "192k", "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(out)]


# ---------------------------------------------------------------- aplikacja

class App:
    def __init__(self):
        for d in (DATA, SRC, ASSETS, TMP, OUT):
            d.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.file = DATA / "state.json"
        self.projects, self.templates, self.settings = [], [], {"model": "small", "out_dir": "", "last": ""}
        self.jobs, self.procs = {}, {}
        self.version, self.whisper, self._phone, self._phone_tls = "", None, None, None
        self.load()
        if not self.settings.get("phone_token"):
            self.settings["phone_token"] = secrets.token_urlsafe(9)

    def load(self):
        try:
            j = json.loads(self.file.read_text("utf-8"))
        except Exception:
            return
        self.templates = j.get("templates") or []
        self.settings.update(j.get("settings") or {})
        for raw in j.get("projects") or []:
            p = new_project()
            for k, v in raw.items():
                if isinstance(p.get(k), dict) and isinstance(v, dict):
                    p[k].update(v)
                else:
                    p[k] = v
            self.projects.append(p)

    def save(self):
        with self.lock:
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps({"projects": self.projects, "templates": self.templates,
                                       "settings": self.settings}, ensure_ascii=False), "utf-8")
            os.replace(tmp, self.file)

    def get(self, pid):
        return next((p for p in self.projects if p["id"] == pid), None)

    def out_dir(self):
        d = Path(self.settings.get("out_dir") or OUT)
        try:
            d.mkdir(parents=True, exist_ok=True)
            return d
        except Exception:
            return OUT

    def state(self):
        with self.lock:
            return {"projects": self.projects, "templates": [{"name": t["name"]} for t in self.templates],
                    "settings": dict({k: v for k, v in self.settings.items() if not k.startswith("phone_")},
                                     out_path=str(self.out_dir())), "jobs": self.jobs,
                    "version": self.version, "cap_styles": CAP_STYLES, "title_styles": TITLE_STYLES,
                    "deps": {"ffmpeg": bool(which("ffmpeg") and which("ffprobe"))}}

    # --- zadania w tle
    def job(self, pid, kind, fn):
        with self.lock:
            cur = self.jobs.get(pid)
            if cur and not cur.get("error") and not cur.get("done"):
                return {"error": "Ten projekt ma już zadanie w toku"}
            self.jobs[pid] = {"kind": kind, "pct": 0, "msg": ""}

        def work():
            try:
                res = fn(lambda pct, msg="": self.progress(pid, pct, msg))
                with self.lock:
                    self.jobs[pid] = {"kind": kind, "done": True, "msg": res or "", "at": time.time()}
                    p = self.get(pid)
                    if p:
                        p["srv"] += 1
            except Exception as e:
                with self.lock:
                    stopped = self.jobs.get(pid, {}).get("stop")
                    self.jobs[pid] = {"kind": kind, "error": "Przerwano" if stopped else str(e)[-400:]}
            self.procs.pop(pid, None)
            self.save()
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def progress(self, pid, pct, msg=""):
        with self.lock:
            j = self.jobs.get(pid)
            if j is None or j.get("stop"):
                raise RuntimeError("Przerwano")
            j["pct"], j["msg"] = round(pct, 1), msg

    def cancel(self, pid):
        with self.lock:
            j = self.jobs.get(pid)
            if j and not j.get("done") and not j.get("error"):
                j["stop"] = True
        pr = self.procs.get(pid)
        if pr:
            try:
                pr.kill()
            except Exception:
                pass
        return {"ok": True}

    def attach(self, p, path, name=None):
        info = probe(path)
        with self.lock:
            p.update(src=str(path), dur=info["dur"], w=info["w"], h=info["h"], audio=info["audio"],
                     clips=[], media=[], minfo={}, tl_sig=None)
            if name:
                p["name"] = name[:120]
            p["in"], p["out"] = 0.0, round(info["dur"], 2)   # caly wczytany film, przycinanie recznie

    def download(self, p, prog):
        try:
            import yt_dlp
        except Exception:
            raise RuntimeError("Brak yt-dlp. Uruchom start.bat, żeby doinstalować zależności.")

        def hook(d):
            if d.get("status") == "downloading":
                tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                prog(100.0 * d.get("downloaded_bytes", 0) / tot if tot else 0, "Pobieranie")
            elif d.get("status") == "finished":
                prog(99, "Łączenie obrazu z dźwiękiem")
        opts = {"format": "bv*[vcodec^=avc1][height<=1080]+ba[ext=m4a]/b[vcodec^=avc1][height<=1080]/bv*[height<=1080]+ba/b",
                "merge_output_format": "mp4", "outtmpl": str(SRC / (p["id"] + ".%(ext)s")), "progress_hooks": [hook],
                "noplaylist": True, "quiet": True, "no_warnings": True, "noprogress": True}
        prog(0, "Łączenie z serwisem")
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(p["url"], download=True)
        f = SRC / (p["id"] + ".mp4")
        if not f.is_file():
            got = sorted(SRC.glob(p["id"] + ".*"))
            if not got:
                raise RuntimeError("Pobieranie nie zwróciło pliku")
            f = got[0]
        self.attach(p, f, info.get("title") or "Film")
        return "Pobrano"

    def import_file(self, p, raw, name, prog):
        prog(5, "Sprawdzam plik")
        info = probe(raw)
        f = SRC / (p["id"] + ".mp4")
        if raw.suffix.lower() == ".mp4" and info["vcodec"] == "h264":
            os.replace(raw, f)
        else:
            prog(10, "Przygotowuję plik do podglądu")
            cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw), "-c:v", "libx264", "-preset",
                   "veryfast", "-crf", "18", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                   "-progress", "pipe:1", "-nostats", str(f)]
            self.ffmpeg(p["id"], cmd, info["dur"], prog, "Przygotowuję plik do podglądu")
            raw.unlink(missing_ok=True)
        self.attach(p, f, Path(name).stem)
        return "Wczytano"

    def sfx_file(self, name):
        """Efekty dzwiekowe generowane przez ffmpeg (bez praw autorskich), zapisywane raz w data/assets."""
        src = {
            "whoosh": "anoisesrc=d=0.55:c=pink:a=0.9,highpass=f=350,lowpass=f=5000,"
                      "afade=t=in:d=0.3:curve=exp,afade=t=out:st=0.3:d=0.25",
            "hit": "aevalsrc='0.95*sin(2*PI*(70-40*t)*t)*exp(-5*t)+0.25*sin(2*PI*140*t)*exp(-14*t)':d=0.8",
            "ching": "aevalsrc='(sin(2*PI*1568*t)+0.6*sin(2*PI*2093*t)+0.3*sin(2*PI*3136*t))*exp(-6*t)*0.35"
                     "+gte(t,0.11)*(sin(2*PI*2093*(t-0.11))+0.5*sin(2*PI*3136*(t-0.11)))*exp(-5*(t-0.11))*0.35':d=0.9",
        }.get(name)
        if not src:
            return None
        f = ASSETS / ("sfx_%s_v1.wav" % name)
        if not f.is_file():
            r = run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", src,
                     "-ac", "2", "-ar", "48000", str(f)], timeout=60)
            if r.returncode or not f.is_file():
                return None
        return f

    # --- montaz: os czasu z kawalkami (dzielenie, usuwanie, kolejnosc, predkosc, glosnosc, przejscia)
    @staticmethod
    def tl_plan(clips):
        """Polozenie kawalkow w gotowym montazu. Ta sama logika jest w panelu (planTl)."""
        out, acc = [], 0.0
        for i, c in enumerate(clips):
            d = max(0.05, (c["out"] - c["in"]) / c["speed"])
            T, xf = 0.0, False
            tr = c.get("tr") or {}
            if i and tr.get("type") in ("slide", "zoom", "flash"):
                T = clamp(tr.get("dur"), 0.1, 1.5)
                prev = out[-1]
                if d > T + 0.2 and prev["len"] - prev["T"] > T + 0.2:
                    xf = True
                else:
                    T = 0.0
            start = acc - T
            out.append({"start": start, "len": d, "T": T, "xf": xf})
            acc = start + d
        return out, acc

    @staticmethod
    def eff_sfx(tr, xf):
        s = tr.get("sfx") or "auto"
        if s == "auto":
            s = {"slide": "whoosh", "zoom": "whoosh", "flash": "hit"}.get(tr.get("type"), "none") if xf else "none"
        return s if tr.get("vol", 0.8) > 0 else "none"

    def tl_sig(self, clips):
        """Podpis tego, co naprawde widac i slychac: kawalki pociete bez przejscia skladaja sie z powrotem w jeden."""
        plan, _ = self.tl_plan(clips)
        m = []
        for i, c in enumerate(clips):
            tr = c.get("tr") or {}
            key = [c["file"], round(c["speed"], 3), round(c["vol"], 3), bool(c["mute"])]
            plain = i == 0 or (not plan[i]["xf"] and self.eff_sfx(tr, False) == "none")
            if i and plain and m and m[-1][0] == key and abs(m[-1][2] - c["in"]) < 0.01:
                m[-1][2] = c["out"]
                continue
            t = None if plain else [tr.get("type"), round(plan[i]["T"], 2), self.eff_sfx(tr, plan[i]["xf"]), round(tr.get("vol", 0.8), 2)]
            m.append([key, c["in"], c["out"], t])
        return json.dumps([[k, round(a, 2), round(b, 2), t] for k, a, b, t in m])

    def cur_layout(self, p):
        if p.get("clips") and p.get("tl_sig"):
            return p["clips"], self.tl_plan(p["clips"])[0]
        d = float(p.get("dur") or 0)
        return [{"file": p["src"], "in": 0.0, "out": d, "speed": 1.0}], [{"start": 0.0, "len": d, "T": 0.0, "xf": False}]

    @staticmethod
    def remap(old, new, t):
        oc, op = old
        f = st = None
        for i, c in enumerate(oc):
            nxt = op[i + 1]["T"] if i + 1 < len(op) else 0.0
            if t < op[i]["start"] + op[i]["len"] - nxt or i == len(oc) - 1:
                f, st = c["file"], c["in"] + max(0.0, t - op[i]["start"]) * c["speed"]
                break
        if f is None:
            return None
        nc, npl = new
        for i, c in enumerate(nc):
            if c["file"] == f and c["in"] - 0.01 <= st < c["out"]:
                return npl[i]["start"] + (st - c["in"]) / c["speed"]
        return None

    def remap_all(self, p, old, new, old_in):
        """Przenosi napisy z mowy i teksty na ekranie na nowy uklad kawalkow."""
        words = []
        for sg in p.get("segs") or []:
            for w in sg.get("words") or []:
                s0 = self.remap(old, new, w["s"])
                if s0 is None:
                    continue
                e0 = self.remap(old, new, max(w["s"], w["e"] - 0.001))
                if e0 is None or e0 < s0:
                    e0 = s0 + max(0.05, w["e"] - w["s"])
                words.append(dict(w, s=round(s0, 2), e=round(e0, 2)))
        words.sort(key=lambda w: w["s"])
        segs, cur = [], []
        for w in words:
            if cur and (w["s"] - cur[-1]["e"] > 1.0 or len(cur) >= 14 or re.search(r"[.!?…]$", cur[-1]["t"])):
                segs.append({"s": cur[0]["s"], "e": cur[-1]["e"], "words": cur})
                cur = []
            cur.append(w)
        if cur:
            segs.append({"s": cur[0]["s"], "e": cur[-1]["e"], "words": cur})
        def move(items):
            out = []
            for x in items or []:
                s0 = self.remap(old, new, old_in + float(x.get("s") or 0))
                ln = max(0.2, float(x.get("e") or 0) - float(x.get("s") or 0))
                if s0 is not None:
                    x = dict(x, s=round(s0, 2), e=round(s0 + ln, 2))
                out.append(x)
            return out
        return segs, move(p.get("texts")), move(p.get("zooms")), move(p.get("images"))

    def timeline(self, p, d):
        cur = self.jobs.get(p["id"])
        if cur and not cur.get("done") and not cur.get("error"):
            return {"error": "Poczekaj, aż skończy się bieżące zadanie"}
        if not p.get("src"):
            return {"error": "Najpierw wczytaj film"}
        with self.lock:
            if not p.get("media"):
                p["media"], p["minfo"] = [p["src"]], {p["src"]: probe(p["src"])}
        clips = []
        for c in d.get("clips") or []:
            f = c.get("file")
            if f not in p["media"]:
                return {"error": "Nieznany plik w montażu"}
            fd = float((p["minfo"].get(f) or {}).get("dur") or 0)
            a = clamp(c.get("in"), 0, max(0.0, fd - 0.1))
            b = clamp(c.get("out"), a + 0.1, fd)
            tr = c.get("tr") or {}
            clips.append({
                "id": re.sub(r"\W", "", str(c.get("id") or ""))[:12] or uuid.uuid4().hex[:8], "file": f,
                "name": str(c.get("name") or "")[:80], "in": round(a, 3), "out": round(b, 3),
                "speed": clamp(c.get("speed", 1), 0.25, 4), "vol": clamp(c.get("vol", 1), 0, 2), "mute": bool(c.get("mute")),
                "tr": {"type": tr.get("type") if tr.get("type") in TRANS else "cut",
                       "dur": round(clamp(tr.get("dur", 0.35), 0.1, 1.5), 2),
                       "sfx": tr.get("sfx") if tr.get("sfx") in SFX else "auto",
                       "vol": round(clamp(tr.get("vol", 0.8), 0, 2), 2)}})
        if not clips:
            if not d.get("reset"):
                return {"error": "Musi zostać co najmniej jeden kawałek"}
            return self.reset_tl(p, d)
        sig = self.tl_sig(clips)
        if sig == p.get("tl_sig") and Path(p["src"]).is_file():
            with self.lock:
                p["clips"] = clips   # np. samo dzielenie: obraz sie nie zmienia, nie trzeba skladac
            self.save()
            return {"ok": True, "rebuild": False}
        r = self.job(p["id"], "montage", lambda prog: self.build_tl(p, clips, sig, prog))
        return dict(r, rebuild=True)

    def reset_tl(self, p, d):
        orig = p["media"][0]
        info = p["minfo"][orig]
        new = ([{"file": orig, "in": 0.0, "out": info["dur"], "speed": 1.0}],
               [{"start": 0.0, "len": info["dur"], "T": 0.0, "xf": False}])
        with self.lock:
            old_src = p["src"]
            segs, texts, zooms, images = self.remap_all(p, self.cur_layout(p), new, float(p["in"]))
            a = clamp(d.get("in", 0), 0, max(0.0, info["dur"] - 0.2))
            b = clamp(d.get("out", info["dur"]), a + 0.2, info["dur"])
            p.update(src=orig, dur=info["dur"], w=info["w"], h=info["h"], audio=info["audio"], clips=[], tl_sig=None,
                     segs=segs, texts=[dict(x, s=round(x["s"] - a, 2), e=round(x["e"] - a, 2)) for x in texts],
                     zooms=[dict(x, s=round(x["s"] - a, 2), e=round(x["e"] - a, 2)) for x in zooms],
                     images=[dict(x, s=round(x["s"] - a, 2), e=round(x["e"] - a, 2)) for x in images],
                     tr=[segs[0]["s"], segs[-1]["e"]] if segs else None)
            p["in"], p["out"] = round(a, 2), round(b, 2)
            p["srv"] += 1
        self.drop_montage(p, old_src)
        self.save()
        return {"ok": True, "rebuild": False}

    def drop_montage(self, p, f):
        if f and f != p["src"] and f not in (p.get("media") or []) and Path(f).name.startswith(p["id"] + "_t"):
            Path(f).unlink(missing_ok=True)

    def build_tl(self, p, clips, sig, prog):
        info0 = p["minfo"][p["media"][0]]   # proporcje zawsze z pierwszego wczytanego filmu
        w0, h0 = even(info0["w"]), even(info0["h"])
        plan, total = self.tl_plan(clips)
        norm = ",fps=30,format=yuv420p,setsar=1,settb=AVTB"

        def atempo(sp):
            parts = []
            while sp > 2.0:
                parts.append("atempo=2.0")
                sp /= 2.0
            while sp < 0.5:
                parts.append("atempo=0.5")
                sp /= 0.5
            if abs(sp - 1) > 1e-3:
                parts.append("atempo=%.4f" % sp)
            return "".join("," + x for x in parts)

        cmd, fc = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"], []
        for i, c in enumerate(clips):
            info = p["minfo"][c["file"]]
            cmd += ["-ss", "%.3f" % c["in"], "-t", "%.3f" % (c["out"] - c["in"]), "-i", c["file"]]
            pts = "setpts=(PTS-STARTPTS)/%.4f" % c["speed"]
            if abs(info["w"] / info["h"] - w0 / h0) < 0.02:
                fc.append("[%d:v]scale=%d:%d,%s%s[v%d]" % (i, w0, h0, pts, norm, i))
            else:   # inne proporcje: caly obraz na rozmytej kopii
                fc.append("[%d:v]split[jb%d][jf%d];[jb%d]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
                          "boxblur=20:2,eq=brightness=-0.12[jg%d];[jf%d]scale=%d:%d:force_original_aspect_ratio=decrease[jh%d];"
                          "[jg%d][jh%d]overlay=(W-w)/2:(H-h)/2,%s%s[v%d]"
                          % (i, i, i, i, w0, h0, w0, h0, i, i, w0, h0, i, i, i, pts, norm, i))
            L = plan[i]["len"]
            if info.get("audio") and not c["mute"] and c["vol"] > 0:
                fc.append("[%d:a]aformat=sample_rates=48000:channel_layouts=stereo,asetpts=PTS-STARTPTS%s,volume=%.2f,"
                          "apad,atrim=0:%.3f[a%d]" % (i, atempo(c["speed"]), c["vol"], L, i))
            else:
                fc.append("anullsrc=r=48000:cl=stereo,atrim=0:%.3f[a%d]" % (L, i))
        n, cv, ca, sx = len(clips), "v0", "a0", []
        for i in range(1, n):
            pl, tr = plan[i], clips[i]["tr"]
            if pl["xf"]:
                xf = {"slide": "slideleft", "zoom": "zoomin", "flash": "fadewhite"}[tr["type"]]
                fc.append("[%s][v%d]xfade=transition=%s:duration=%.3f:offset=%.3f[xv%d]" % (cv, i, xf, pl["T"], pl["start"], i))
                fc.append("[%s][a%d]acrossfade=d=%.3f[xa%d]" % (ca, i, pl["T"], i))
            else:
                fc.append("[%s][%s][v%d][a%d]concat=n=2:v=1:a=1[xv%d][xa%d]" % (cv, ca, i, i, i, i))
            cv, ca = "xv%d" % i, "xa%d" % i
            name = self.eff_sfx(tr, pl["xf"])
            sf = self.sfx_file(name) if name != "none" else None
            if sf:
                T = pl["T"]
                at = pl["start"] - (min(0.2, T * 0.6) if pl["xf"] else 0.15) if name == "whoosh" else pl["start"] + T / 2
                at = max(0.0, at)
                cmd += ["-i", str(sf)]
                fc.append("[%d:a]volume=%.2f,adelay=%d|%d[s%d]" % (n + len(sx), tr["vol"], at * 1000, at * 1000, len(sx)))
                sx.append("[s%d]" % len(sx))
        if sx:
            fc.append("[%s]%samix=inputs=%d:duration=first:dropout_transition=0:normalize=0[a]" % (ca, "".join(sx), len(sx) + 1))
        else:
            fc.append("[%s]anull[a]" % ca)
        f = SRC / ("%s_t%d.mp4" % (p["id"], int(time.time() * 1000)))
        cmd += ["-filter_complex", ";".join(fc), "-map", "[%s]" % cv, "-map", "[a]", "-c:v", "libx264",
                "-preset", "veryfast", "-crf", "17", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                "-progress", "pipe:1", "-nostats", str(f)]
        try:
            self.ffmpeg(p["id"], cmd, total, prog, "Składam montaż")
            info = probe(f)
        except Exception:
            f.unlink(missing_ok=True)
            raise
        with self.lock:
            old_src = p["src"]
            segs, texts, zooms, images = self.remap_all(p, self.cur_layout(p), (clips, plan), float(p["in"]))
            p.update(src=str(f), dur=info["dur"], w=info["w"], h=info["h"], audio=True, clips=clips, tl_sig=sig,
                     segs=segs, texts=texts, zooms=zooms, images=images, tr=[0.0, round(info["dur"], 2)] if segs else None)
            p["in"], p["out"] = 0.0, round(info["dur"], 2)
        self.drop_montage(p, old_src)
        return "Montaż gotowy (%.1f s)" % info["dur"]

    def add_media(self, p, dst, name):
        try:
            info = probe(dst)
        except Exception as e:
            dst.unlink(missing_ok=True)
            return {"error": "Nie udało się odczytać pliku: " + str(e)[:200]}
        with self.lock:
            if not p.get("media"):
                p["media"], p["minfo"] = [p["src"]], {p["src"]: probe(p["src"])}
            p["media"].append(str(dst))
            p["minfo"][str(dst)] = info
        self.save()
        return {"ok": True, "file": str(dst), "name": Path(name).stem[:80], "dur": info["dur"],
                "w": info["w"], "h": info["h"], "audio": info["audio"]}

    def thumb(self, pid, m, a, b):
        p = self.get(pid)
        try:
            f = p["src"] if m == "src" else p["media"][int(m)]
            a, b = float(a), float(b)
        except Exception:
            return None
        if b - a < 0.05 or not Path(f).is_file():
            return None
        key = "th_%s_%d_%d.jpg" % (re.sub(r"\W", "", Path(f).stem)[-24:], int(a * 100), int(b * 100))
        out = TMP / key
        if not out.is_file():
            r = run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", "%.3f" % a, "-t", "%.3f" % (b - a),
                     "-i", f, "-vf", "fps=%.4f,scale=-2:56,tile=6x1" % (6.0 / (b - a)), "-frames:v", "1", "-q:v", "6",
                     str(out)], timeout=60)
            if r.returncode or not out.is_file():
                return None
        return out

    def ffmpeg(self, pid, cmd, dur, prog, msg):
        pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                              errors="replace", cwd=str(BASE), creationflags=NO_WINDOW)
        self.procs[pid] = pr
        err = []
        threading.Thread(target=lambda: err.append(pr.stderr.read()), daemon=True).start()
        for line in pr.stdout:
            if line.startswith("out_time_ms=") or line.startswith("out_time_us="):
                try:
                    prog(min(99.0, 100.0 * int(line.split("=")[1]) / 1e6 / max(dur, 0.1)), msg)
                except ValueError:
                    pass
                except RuntimeError:
                    pr.kill()
                    raise
        if pr.wait():
            time.sleep(0.1)
            raise RuntimeError("ffmpeg: " + ("".join(err).strip()[-300:] or "błąd"))

    def transcribe(self, p, prog):
        try:
            from faster_whisper import WhisperModel
        except Exception:
            raise RuntimeError("Brak faster-whisper. Uruchom start.bat, żeby doinstalować zależności.")
        a, b = float(p["in"]), float(p["out"])
        if not p.get("audio"):
            raise RuntimeError("Ten film nie ma dźwięku")
        wav = TMP / (p["id"] + ".wav")
        prog(3, "Wycinam dźwięk")
        r = run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", "%.3f" % a, "-t", "%.3f" % (b - a),
                 "-i", p["src"], "-vn", "-ac", "1", "-ar", "16000", str(wav)], timeout=600)
        if r.returncode:
            raise RuntimeError("Nie udało się wyciąć dźwięku: " + r.stderr.strip()[-200:])
        size = self.settings.get("model") or "small"
        if not self.whisper or self.whisper[0] != size:
            prog(8, "Wczytuję model mowy (pierwszy raz pobiera się z internetu)")
            self.whisper = (size, WhisperModel(size, device="cpu", compute_type="int8"))
        lang = p.get("lang") if p.get("lang") not in (None, "", "auto") else None
        it, _ = self.whisper[1].transcribe(str(wav), language=lang, word_timestamps=True, vad_filter=True)
        segs = []
        for sg in it:
            prog(min(98, 10 + 88 * sg.end / max(b - a, 0.1)), "Rozpoznaję mowę")
            ws = [{"s": round(a + w.start, 2), "e": round(a + w.end, 2), "t": w.word.strip()}
                  for w in (sg.words or []) if w.word.strip()]
            if ws:
                segs.append({"s": ws[0]["s"], "e": ws[-1]["e"], "words": ws})
        wav.unlink(missing_ok=True)
        with self.lock:
            p["segs"], p["tr"] = segs, [a, b]
        return "Rozpoznano %d słów" % sum(len(s["words"]) for s in segs)

    def export(self, p, prog):
        snap = json.loads(json.dumps(p))
        if not snap.get("src") or not Path(snap["src"]).is_file():
            raise RuntimeError("Brak pliku źródłowego")
        if snap["out"] - snap["in"] < 0.5:
            raise RuntimeError("Wybrany fragment jest za krótki")
        base = re.sub(r"[^\w\- ]+", "", snap["name"], flags=re.U).strip()[:60] or "klip"
        d = self.out_dir()
        n = 1
        while (d / ("%s_%d.mp4" % (base, n))).exists():
            n += 1
        out = d / ("%s_%d.mp4" % (base, n))
        self.ffmpeg(p["id"], build_cmd(snap, out), snap["out"] - snap["in"], prog, "Eksportuję")
        with self.lock:
            p["outputs"] = ([{"file": str(out), "name": out.name, "at": time.time()}] + (p.get("outputs") or []))[:20]
        return "Zapisano: " + out.name

    # --- API
    def post(self, path, d):
        pid = d.get("id")
        p = self.get(pid) if pid else None
        if path == "/api/new":
            url = (d.get("url") or "").strip()
            if not re.match(r"https?://", url):
                return {"error": "Wklej pełny link zaczynający się od https://"}
            p = new_project()
            p["url"], p["name"] = url, "Pobieranie…"
            with self.lock:
                self.projects.insert(0, p)
                self.settings["last"] = p["id"]
            self.save()
            self.job(p["id"], "download", lambda prog: self.download(p, prog))
            return {"ok": True, "id": p["id"]}
        if path == "/api/settings":
            with self.lock:
                for k in ("model", "out_dir", "last"):   # phone_token nie jest ustawiany z panelu
                    if k in d:
                        self.settings[k] = str(d[k])[:400]
            self.save()
            return {"ok": True}
        if path == "/api/template/delete":
            with self.lock:
                self.templates = [t for t in self.templates if t["name"] != d.get("name")]
            self.save()
            return {"ok": True}
        if path == "/api/update":
            return self.do_update()
        if path == "/api/open":
            return self.open_path(d)
        if path == "/api/qr":
            return self.phone_qr(d.get("file"), bool(d.get("share")))
        if not p:
            return {"error": "Nie znaleziono projektu"}
        if path == "/api/save":
            with self.lock:
                for k in EDITABLE:
                    if k in d.get("patch", {}):
                        v = d["patch"][k]
                        if isinstance(p.get(k), dict) and isinstance(v, dict):
                            keep = {x: p[k][x] for x in ("file", "name") if k in ("overlay", "music") and x in p[k]}
                            p[k].update(v)
                            p[k].update(keep)
                        else:
                            p[k] = v
                p["in"] = clamp(p["in"], 0, max(0, p["dur"] - 0.2))
                p["out"] = clamp(p["out"], p["in"] + 0.2, p["dur"] or p["in"] + 0.2)
            self.save()
            return {"ok": True}
        if path == "/api/delete":
            self.cancel(pid)
            with self.lock:
                self.projects.remove(p)
                self.jobs.pop(pid, None)
            for f in SRC.glob(pid + "*"):
                try:
                    f.unlink()
                except Exception:
                    pass
            self.save()
            return {"ok": True}
        if path == "/api/cancel":
            return self.cancel(pid)
        if path == "/api/clear":
            with self.lock:
                kind = d.get("kind")
                if kind in ("overlay", "music"):
                    p[kind]["file"] = ""
                    p["srv"] += 1
            self.save()
            return {"ok": True}
        if path == "/api/timeline":
            return self.timeline(p, d)
        if path == "/api/transcribe":
            return self.job(pid, "transcribe", lambda prog: self.transcribe(p, prog))
        if path == "/api/export":
            return self.job(pid, "export", lambda prog: self.export(p, prog))
        if path == "/api/template/save":
            name = (d.get("name") or "").strip()[:60]
            if not name:
                return {"error": "Podaj nazwę szablonu"}
            t = {"name": name}
            for k in TEMPLATE_KEYS:
                t[k] = json.loads(json.dumps(p[k]))
            if not d.get("with_title"):
                t["title"]["text"] = ""
            with self.lock:
                self.templates = [x for x in self.templates if x["name"] != name] + [t]
            self.save()
            return {"ok": True}
        if path == "/api/template/apply":
            t = next((x for x in self.templates if x["name"] == d.get("name")), None)
            if not t:
                return {"error": "Nie ma takiego szablonu"}
            with self.lock:
                for k in TEMPLATE_KEYS:
                    v = json.loads(json.dumps(t[k]))
                    if k == "title" and not v.get("text"):
                        v["text"] = p["title"].get("text", "")
                    if isinstance(p.get(k), dict):
                        p[k].update(v)
                    else:
                        p[k] = v
                p["srv"] += 1
            self.save()
            return {"ok": True}
        return {"error": "Nieznane polecenie"}

    def upload(self, q, rfile, length):
        kind, name = q.get("kind", ""), os.path.basename(q.get("name", "plik"))
        ext = Path(name).suffix.lower()
        ok = {"overlay": (".png", ".webp", ".jpg", ".jpeg"), "music": (".mp3", ".wav", ".m4a", ".ogg", ".aac", ".flac"),
              "video": (".mp4", ".mov", ".mkv", ".webm", ".ts", ".avi", ".m4v")}
        ok["media"] = ok["video"]
        ok["image"] = ok["overlay"]
        if kind not in ok or ext not in ok[kind]:
            return {"error": "Ten typ pliku nie jest obsługiwany: " + ext}
        if kind == "media":
            p = self.get(q.get("id"))
            if not p or not p.get("src"):
                return {"error": "Najpierw wczytaj film, do którego chcesz coś dołączyć"}
            dst = SRC / ("%s_m%s%s" % (p["id"], uuid.uuid4().hex[:8], ext))
        elif kind == "video":
            p = new_project()
            p["name"] = "Wczytywanie…"
            dst = SRC / (p["id"] + "_raw" + ext)
        else:
            p = self.get(q.get("id"))
            if not p:
                return {"error": "Nie znaleziono projektu"}
            dst = ASSETS / (uuid.uuid4().hex[:12] + ext)
        with open(dst, "wb") as fh:
            left = length
            while left > 0:
                chunk = rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                fh.write(chunk)
                left -= len(chunk)
        if kind == "media":
            return self.add_media(p, dst, name)
        if kind == "image":
            return {"ok": True, "file": dst.name, "name": Path(name).stem[:60]}
        with self.lock:
            if kind == "video":
                self.projects.insert(0, p)
                self.settings["last"] = p["id"]
            else:
                p[kind]["file"], p[kind]["on"] = dst.name, True
                if kind == "music":
                    p[kind]["name"] = name
                p["srv"] += 1
        self.save()
        if kind == "video":
            self.job(p["id"], "download", lambda prog: self.import_file(p, dst, name, prog))
        return {"ok": True, "id": p["id"]}

    def frame(self, pid, t):
        p = self.get(pid)
        if not p or not p.get("src"):
            return None
        snap = json.loads(json.dumps(p))
        out = TMP / (pid + "_frame.jpg")
        r = run(build_cmd(snap, out, frame_at=clamp(t, 0, max(0, snap["out"] - snap["in"] - 0.05))), timeout=60, cwd=BASE)
        return out if r.returncode == 0 and out.is_file() else None

    # --- gotowy klip na telefon (kod QR)
    def outputs(self):
        return [o for p in self.projects for o in p.get("outputs") or []]

    def phone_cert(self, ip):
        """Wlasny certyfikat dla adresu komputera w sieci domowej (potrzebny, zeby telefon pozwolil udostepniac plik)."""
        crt, key = DATA / "phone_cert.pem", DATA / "phone_key.pem"
        if crt.is_file() and key.is_file() and self.settings.get("phone_cert_ip") == ip:
            return crt, key
        import datetime
        import ipaddress
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
        k = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Kadr " + ip)])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=365))
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .sign(k, hashes.SHA256()))
        key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
        crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        self.settings["phone_cert_ip"] = ip
        self.save()
        if self._phone_tls:            # adres sie zmienil - serwer musi wstac z nowym certyfikatem
            self._phone_tls.shutdown()
            self._phone_tls.server_close()
            self._phone_tls = None
        return crt, key

    def phone_qr(self, file, share=False):
        o = next((o for o in self.outputs() if o["file"] == file and Path(o["file"]).is_file()), None)
        if not o:
            return {"error": "Nie znaleziono tego pliku. Wyeksportuj klip ponownie."}
        try:
            sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sk.connect(("8.8.8.8", 80))
            ip = sk.getsockname()[0]
            sk.close()
        except OSError:
            return {"error": "Komputer nie jest podłączony do sieci"}
        if not self._phone:
            try:
                self._phone = ThreadingHTTPServer(("0.0.0.0", PORT + 1), PhoneHandler)
                self._phone.daemon_threads = True
                threading.Thread(target=self._phone.serve_forever, daemon=True).start()
            except OSError as e:
                return {"error": "Nie udało się włączyć udostępniania w sieci: " + str(e)[:120]}
        url = "http://%s:%d/%s/?f=%s" % (ip, PORT + 1, self.settings["phone_token"], urllib.parse.quote(o["name"]))
        if share:
            try:
                crt, key = self.phone_cert(ip)
            except ImportError:
                return {"error": "Brakuje biblioteki do bezpiecznego połączenia. Zamknij Kadr i uruchom start.bat."}
            except Exception as e:
                return {"error": "Nie udało się przygotować bezpiecznego połączenia: " + str(e)[:120]}
            if not self._phone_tls:
                try:
                    srv = ThreadingHTTPServer(("0.0.0.0", PORT + 2), PhoneHandler)
                    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                    ctx.load_cert_chain(str(crt), str(key))
                    srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
                    srv.daemon_threads = True
                    threading.Thread(target=srv.serve_forever, daemon=True).start()
                    self._phone_tls = srv
                except OSError as e:
                    return {"error": "Nie udało się włączyć udostępniania w sieci: " + str(e)[:120]}
            url = "https://%s:%d/%s/?f=%s" % (ip, PORT + 2, self.settings["phone_token"],
                                              urllib.parse.quote(o["name"]))
        try:
            import io
            import segno
            buf = io.BytesIO()
            segno.make(url, error="m").save(buf, kind="svg", scale=6, border=2, dark="#000", light="#fff",
                                             xmldecl=False, svgns=True, nl=False, omitsize=True)
        except Exception:
            return {"error": "Brak biblioteki do kodów QR. Zamknij Kadr i uruchom start.bat, żeby ją doinstalować."}
        return {"ok": True, "svg": buf.getvalue().decode(), "url": url, "name": o["name"]}

    def open_path(self, d):
        target = self.out_dir()
        if d.get("file"):
            f = Path(d["file"])
            if f.is_file() and any(o["file"] == str(f) for p in self.projects for o in p.get("outputs") or []):
                target = f
        try:
            if os.name == "nt":
                if target.is_file():
                    subprocess.Popen(["explorer", "/select,", str(target)])
                else:
                    os.startfile(str(target))
            else:
                subprocess.Popen(["xdg-open", str(target if target.is_dir() else target.parent)])
        except Exception as e:
            return {"error": "Nie udało się otworzyć folderu: " + str(e)[:120]}
        return {"ok": True}

    def do_update(self):
        try:
            changed = update_now()
        except Exception as e:
            return {"error": "Nie udało się sprawdzić aktualizacji: " + str(e)[:200]}
        if not changed:
            return {"ok": True, "updated": False}
        self.restart = True

        def bye():
            time.sleep(1.2)
            try:
                import webview
                for w in list(webview.windows):
                    w.destroy()
            except Exception:
                pass
            self.quit.set()
        threading.Thread(target=bye, daemon=True).start()
        self.save()
        return {"ok": True, "updated": True}


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    app = None
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _file(self, f, ctype, download=None):
        size = f.stat().st_size
        a, b, code = 0, size - 1, 200
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                a = int(m.group(1))
                b = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:
                a = max(0, size - int(m.group(2)))
            if a > b or a >= size:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        if download:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8\'\'" + urllib.parse.quote(download))
        self.send_header("Content-Length", str(b - a + 1))
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (a, b, size))
        self.end_headers()
        try:
            with open(f, "rb") as fh:
                fh.seek(a)
                left = b - a + 1
                while left > 0:
                    chunk = fh.read(min(1 << 18, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionError, OSError):
            pass

    def _local(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        origin = self.headers.get("Origin") or ""
        return host in ("127.0.0.1", "localhost") and (not origin or origin in (
            "http://127.0.0.1:%d" % PORT, "http://localhost:%d" % PORT))

    def do_GET(self):
        if not self._local():
            return self._send(403, {"error": "odmowa"})
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        path = u.path
        types = {".mp4": "video/mp4", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                 ".webp": "image/webp", ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4",
                 ".ogg": "audio/ogg", ".aac": "audio/aac", ".flac": "audio/flac", ".ttf": "font/ttf",
                 ".webm": "video/webm", ".mkv": "video/x-matroska"}
        if path == "/":
            return self._send(200, (BASE / "panel.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/state":
            return self._send(200, self.app.state())
        if path == "/api/frame":
            f = self.app.frame(q.get("id"), q.get("t", 0))
            if f:
                return self._send(200, f.read_bytes(), "image/jpeg")
            return self._send(500, {"error": "Nie udało się wygenerować klatki"})
        if path == "/api/thumb":
            f = self.app.thumb(q.get("id"), q.get("m"), q.get("a"), q.get("b"))
            if f:
                return self._send(200, f.read_bytes(), "image/jpeg")
            return self._send(404, {"error": "brak miniatury"})
        m = re.fullmatch(r"/media/(src|asset|out|font)/([\w.\- %]+)", path)
        if m:
            kind, name = m.group(1), os.path.basename(urllib.parse.unquote(m.group(2)))
            f = None
            if kind == "src":
                p = self.app.get(name)
                f = Path(p["src"]) if p and p.get("src") else None
            elif kind == "asset":
                f = ASSETS / name
            elif kind == "font":
                f = BASE / "fonts" / name
            elif kind == "out":
                f = next((Path(o["file"]) for p in self.app.projects for o in p.get("outputs") or []
                          if o["name"] == name), None)
            if f and f.is_file():
                return self._file(f, types.get(f.suffix.lower(), "application/octet-stream"))
        self._send(404, {"error": "nie znaleziono"})

    def do_POST(self):
        if not self._local():
            return self._send(403, {"error": "odmowa"})
        u = urllib.parse.urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            if u.path == "/api/upload":
                return self._send(200, self.app.upload(dict(urllib.parse.parse_qsl(u.query)), self.rfile, n))
            d = json.loads(self.rfile.read(n) or b"{}")
            self._send(200, self.app.post(u.path, d))
        except Exception as e:
            self._send(200, {"error": str(e)[:300]})


PHONE_PAGE = """<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Kadr</title>
<style>body{margin:0;padding:20px;background:#111;color:#f5f5f7;font:17px/1.4 -apple-system,system-ui,sans-serif;text-align:center}
video{width:100%;max-width:340px;border-radius:14px;background:#000}
.b{display:block;width:100%;max-width:340px;margin:14px auto 0;padding:15px;border:0;border-radius:14px;background:#0a84ff;color:#fff;
text-decoration:none;font:inherit;font-weight:600;box-sizing:border-box}.b.s{background:#2c2c2e}.b:disabled{opacity:.5}
p{color:#98989d;font-size:14px;max-width:340px;margin:10px auto}</style></head><body>
<video src="v/__F__" controls playsinline preload="metadata"></video>
<button class="b" id="sh" hidden disabled>Przygotowuję film…</button>
<a class="b s" id="dl" href="v/__F__?dl=1" download="__N__">Pobierz film</a>
<p id="tip"></p><p>__N__</p>
<script>
const sh=document.getElementById('sh'),tip=document.getElementById('tip'),name=decodeURIComponent("__F__");let file=null;
tip.textContent='iPhone: po pobraniu otwórz plik i wybierz „Zachowaj wideo”, żeby trafił do Zdjęć.';
if(window.isSecureContext&&navigator.share&&navigator.canShare){
  sh.hidden=false;
  fetch('v/__F__').then(r=>r.blob()).then(b=>{file=new File([b],name,{type:'video/mp4'});
    if(!navigator.canShare({files:[file]}))throw 0;
    sh.disabled=false;sh.textContent='Otwórz w TikToku';
    tip.textContent='Po kliknięciu wybierz TikTok z listy aplikacji. Film otworzy się od razu w edytorze TikToka.';
  }).catch(()=>{sh.hidden=true});
  sh.onclick=()=>navigator.share({files:[file]}).catch(()=>{});
}
</script></body></html>"""


class PhoneHandler(Handler):
    """Serwer dla telefonu w domowej sieci: tylko odczyt wyeksportowanych klipow, dostep po tajnym adresie."""

    def do_POST(self):
        self._send(403, {"error": "tylko odczyt"})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        parts = u.path.strip("/").split("/")
        q = dict(urllib.parse.parse_qsl(u.query))
        if not parts or not secrets.compare_digest(parts[0], self.app.settings.get("phone_token") or "-"):
            return self._send(404, {"error": "nie znaleziono"})
        find = lambda name: next((Path(o["file"]) for o in self.app.outputs()
                                  if o["name"] == name and Path(o["file"]).is_file()), None)
        if len(parts) == 1 and find(q.get("f", "")):
            if not u.path.endswith("/"):
                return self._send(404, {"error": "nie znaleziono"})
            name = q["f"]
            html = PHONE_PAGE.replace("__F__", urllib.parse.quote(name)).replace(
                "__N__", name.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;"))
            return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        if len(parts) == 3 and parts[1] == "v":
            name = urllib.parse.unquote(parts[2])
            f = find(name)
            if f:
                return self._file(f, "video/mp4", download=name if q.get("dl") else None)
        self._send(404, {"error": "nie znaleziono"})


# ---------------------------------------------------------------- aktualizacje i okno

def git(*args, timeout=120):
    exe = which("git")
    if not exe:
        raise RuntimeError("brak programu git")
    r = run([exe, *args], cwd=BASE, timeout=timeout)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip()[-200:] or "git zwrócił błąd")
    return r.stdout.strip()


def current_version():
    try:
        return git("log", "-1", "--format=%h, %cd", "--date=format:%d.%m %H:%M", timeout=15)
    except Exception:
        return "nieznana"


def update_now():
    """Pobiera nowa wersje z GitHuba. Zwraca True, jesli cos sie zmienilo."""
    git("fetch", "-q", "origin", timeout=20)
    if git("rev-list", "--count", "HEAD..@{u}") == "0":
        return False
    git("pull", "--ff-only", "-q")
    req, mark = BASE / "requirements.txt", BASE / ".venv" / "req.txt"
    if mark.parent.exists() and (not mark.exists() or mark.read_bytes() != req.read_bytes()):
        r = run([sys.executable, "-m", "pip", "install", "-q", "-r", str(req)], timeout=900)
        if r.returncode == 0:
            shutil.copyfile(req, mark)
    return True


def relaunch():
    args = [a for a in sys.argv[1:] if a != "--restarted"]
    subprocess.Popen([sys.executable, str(BASE / "app.py"), *args, "--restarted"], cwd=str(BASE),
                     creationflags=NO_WINDOW)


def open_window(url):
    try:
        import webview
    except Exception:
        return False
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
    except Exception:
        pass
    webview.create_window("Kadr", url, width=1440, height=920, min_size=(1100, 700), maximized=True)
    try:
        webview.start(private_mode=False, storage_path=str(DATA / "webview"))
    except TypeError:
        webview.start()
    return True


def main():
    restarted = "--restarted" in sys.argv
    if not restarted and "--no-update" not in sys.argv:
        try:                       # cicha aktualizacja przy starcie
            if update_now():
                relaunch()
                return
        except Exception:
            pass
    app = App()
    Handler.app = app
    app.version = current_version()
    app.quit = threading.Event()
    app.restart = False
    url = "http://%s:%d" % (HOST, PORT)
    srv = None
    for _ in range(40 if restarted else 1):
        try:
            srv = ThreadingHTTPServer((HOST, PORT), Handler)
            break
        except OSError:
            time.sleep(0.5)
    if srv is None:                # aplikacja juz dziala - pokaz tylko okno
        if not open_window(url):
            webbrowser.open(url)
        return
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        if "--browser" in sys.argv or "--no-browser" in sys.argv or not open_window(url):
            if "--no-browser" not in sys.argv:
                webbrowser.open(url)
            app.quit.wait()
    except KeyboardInterrupt:
        pass
    finally:
        app.save()
        for pid in list(app.procs):
            app.cancel(pid)
        srv.server_close()
        if app.restart:
            relaunch()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        DATA.mkdir(parents=True, exist_ok=True)
        with open(DATA / "kadr.log", "a", encoding="utf-8") as fh:
            fh.write(traceback.format_exc())
        raise
