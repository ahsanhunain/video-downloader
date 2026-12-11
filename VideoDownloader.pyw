"""Video Downloader: paste a link, preview it, download it.
A pywebview window (ui.html) on top of the yt-dlp library."""
import copy
import ctypes
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import uuid
import zipfile
from datetime import datetime
from urllib.parse import urlparse

import webview
import yt_dlp
from yt_dlp.utils import DownloadCancelled, parse_duration

APP_NAME = "Video Downloader"
HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "VideoDownloader")
CACHE_SECONDS = 20 * 60  # reuse preview data this long, then fetch fresh (site links expire)
TOOLS_DIR = os.path.join(os.environ.get("LOCALAPPDATA", DATA_DIR), "VideoDownloader", "bin")
# Downloaded once on first launch when the exe doesn't carry them: (zip url, files to take from it)
TOOL_DOWNLOADS = [
    ("https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip",
     ["ffmpeg.exe", "ffprobe.exe"]),
    ("https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip", ["deno.exe"]),
]

# Every user setting and its default, in one place
DEFAULTS = {
    "folder": os.path.join(os.path.expanduser("~"), "Downloads"),
    "quality": "best",          # best | a height like "1080" | mp3 | m4a
    "max_parallel": 2,
    "cookies_browser": "",      # "" | chrome | edge | firefox | brave
    "auto_paste": True,
    "embed_thumbnail": True,
    "embed_metadata": True,
    "sub_langs": "en.*",
    "mp3_bitrate": "192",
    "history_limit": 300,
}

PP_LABELS = [  # postprocessor name part -> what the user sees
    ("Merge", "Joining video and audio"),
    ("ExtractAudio", "Converting audio"),
    ("Thumbnail", "Adding cover art"),
    ("Subtitle", "Adding subtitles"),
    ("Metadata", "Adding title and details"),
]

FRIENDLY = [  # first match wins: error text part -> plain message
    ("Could not copy", "Close your browser fully, then try again. It locks its login data while open."),
    ("cookie", "Couldn't read your browser login. Close the browser fully, or turn off Browser login in Settings."),
    ("DRM", "This video is DRM protected, like Netflix or Spotify. It can't be downloaded."),
    ("Unsupported URL", "This site isn't supported, or the link isn't a video page."),
    ("Private video", "This video is private."),
    ("Sign in", "This site wants you signed in. Pick your browser under Settings, Browser login, then try again."),
    ("login", "This site wants you signed in. Pick your browser under Settings, Browser login, then try again."),
    ("Requested format is not available", "That quality isn't available for this video. Pick another one."),
    ("HTTP Error 404", "Video not found. Check the link."),
    ("HTTP Error 403", "The site blocked the download. Try again in a minute, or pick another quality."),
    ("HTTP Error 429", "The site says too many requests. Wait a few minutes and try again."),
    ("Unable to download webpage", "Couldn't reach the site. Check your internet connection."),
    ("getaddrinfo", "No internet connection."),
    ("No space left", "Your disk is full."),
    ("ffmpeg", "ffmpeg is missing, so video and audio can't be joined."),
]


# ---------- small helpers ----------

def setup_tools():
    """Bundled ffmpeg/deno first on PATH, winget's folders last (a fresh winget
    install is not on PATH for double-clicked apps until Windows restarts)."""
    winget = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
    late = []
    for pattern in (r"Gyan.FFmpeg*\*\bin", "DenoLand.Deno*"):
        late += sorted(glob.glob(os.path.join(winget, pattern)))[-1:]
    parts = [os.path.join(HERE, "bin"), TOOLS_DIR, os.environ.get("PATH", "")] + late
    os.environ["PATH"] = os.pathsep.join(p for p in parts if p)


def load_json(name, default):
    try:
        with open(os.path.join(DATA_DIR, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(name, data):
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, name)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)  # never leave a half-written file


def log_error(err):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(os.path.join(DATA_DIR, "errors.log"), "a", encoding="utf-8") as f:
            f.write(f"\n[{datetime.now():%Y-%m-%d %H:%M}] {err}\n{traceback.format_exc()}")
    except OSError:
        pass


def friendly(err):
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(err)).replace("ERROR: ", "")
    for key, nice in FRIENDLY:
        if key.lower() in msg.lower():
            return nice
    return msg.splitlines()[0][:220] if msg else "Something went wrong."


def read_clipboard():
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(13)  # CF_UNICODETEXT
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        try:
            return ctypes.wstring_at(ptr)[:4000] if ptr else ""
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def quality_label(h):
    return {4320: "8K", 2160: "4K", 1440: "2K"}.get(h, f"{h}p")


def describe_formats(info):
    """Quality choices with estimated sizes, and a playable preview link."""
    fmts = info.get("formats") or []
    dur = info.get("duration") or 0
    size = lambda f: f.get("filesize") or f.get("filesize_approx") or int((f.get("tbr") or 0) * 125 * dur)
    vids = [f for f in fmts if f.get("vcodec") != "none" and f.get("height")]
    auds = [f for f in fmts if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    best_audio = max([f for f in auds if f.get("ext") == "m4a"] or auds, key=lambda f: f.get("abr") or 0, default=None)
    audio_size = size(best_audio) if best_audio else 0

    options = []
    for h in sorted({f["height"] for f in vids}, reverse=True):
        at = [f for f in vids if f["height"] == h]
        at = [f for f in at if f.get("acodec") == "none"] or at  # "bv*+ba" takes video-only streams first
        h264 = [f for f in at if (f.get("vcodec") or "").startswith("avc")]
        direct = [f for f in (h264 or at) if f.get("protocol") in ("https", "http")]  # what yt-dlp downloads first
        pick = max(direct or h264 or at, key=lambda f: f.get("tbr") or 0)  # mirrors the h264-first sort used to download
        est = size(pick)
        if est and pick.get("acodec") in (None, "none"):
            est += audio_size
        fps = max((f.get("fps") or 0) for f in at)
        options.append({"id": str(h), "label": quality_label(h) + ("60" if fps >= 50 and h < 1440 else ""),
                        "size": est or None, "hd": h >= 720})
    if not options:
        options = [{"id": "best", "label": "Best", "size": None, "hd": False}]

    audio = {"mp3": int(dur * 192000 / 8) or None, "m4a": audio_size or (int(dur * 128000 / 8) or None)}

    progressive = [f for f in fmts if f.get("vcodec") not in (None, "none") and f.get("acodec") not in (None, "none")
                   and f.get("protocol") in ("https", "http") and f.get("ext") == "mp4"]
    height = lambda f: f.get("height") or 0
    pv = min((f for f in progressive if height(f) >= 360), key=height, default=None) or \
        max(progressive, key=height, default=None)
    return options, audio, (pv or {}).get("url")


def parse_time(text):
    text = str(text or "").strip()
    if not text:
        return None
    value = parse_duration(text)
    if value is None or value < 0:
        raise ValueError(f"'{text}' isn't a time. Use something like 1:30")
    return value


def build_opts(job, settings):
    """yt-dlp options from the same flags the command line takes, so behaviour matches the CLI exactly."""
    q = job["quality"]
    args = ["--no-playlist", "--no-mtime", "-P", job["folder"], "-o", "%(title).150B [%(id)s].%(ext)s"]
    if q in ("mp3", "m4a"):
        args += ["-f", "ba/b", "-x", "--audio-format", q]
        if q == "mp3":
            args += ["--audio-quality", f"{settings['mp3_bitrate']}K"]
    else:
        limit = "" if q == "best" else f"[height<={q}]"
        args += ["-f", f"bv*{limit}+ba/b{limit}/b", "-S", "res,vcodec:h264,acodec:m4a", "--merge-output-format", "mp4"]
        if job["subtitles"]:
            args += ["--embed-subs", "--write-auto-subs", "--sub-langs", settings["sub_langs"]]
    if job["start"] is not None or job["end"] is not None:
        args += ["--download-sections", f"*{job['start'] or 0}-{job['end'] if job['end'] is not None else 'inf'}",
                 "--force-keyframes-at-cuts"]
    if settings["embed_thumbnail"]:
        args.append("--embed-thumbnail")
    if settings["embed_metadata"]:
        args.append("--embed-metadata")
    if settings["cookies_browser"]:
        args += ["--cookies-from-browser", settings["cookies_browser"]]
    opts = yt_dlp.parse_options(args + [job["url"]]).ydl_opts
    opts.update(quiet=True, no_warnings=True, noprogress=True)
    return opts


# ---------- the API the page calls ----------

class Api:
    def __init__(self):
        self._window = None
        self._jobs = {}
        self._cache = {}
        self._lock = threading.Lock()
        self._slots = threading.Condition()
        self._active = 0
        self._settings = {**DEFAULTS, **load_json("settings.json", {})}
        self._history = load_json("history.json", [])

    # settings and system
    def get_settings(self):
        return self._settings

    def save_settings(self, changes):
        for key, value in (changes or {}).items():
            if key not in DEFAULTS or type(value) is not type(DEFAULTS[key]):
                continue
            if key == "folder" and not os.path.isdir(value):
                continue
            if key == "max_parallel":
                value = min(max(value, 1), 6)
            self._settings[key] = value
        save_json("settings.json", self._settings)
        with self._slots:
            self._slots.notify_all()  # more parallel slots may be free now
        return self._settings

    def pick_folder(self):
        chosen = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=self._settings["folder"])
        return self.save_settings({"folder": chosen[0]}) if chosen else None

    def read_clipboard(self):
        try:
            return read_clipboard()
        except OSError:
            return ""

    def open_path(self, path):
        if path and os.path.exists(path):
            os.startfile(path)
            return True
        return False

    def show_in_folder(self, path):
        if path and os.path.exists(path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        elif os.path.isdir(self._settings["folder"]):
            os.startfile(self._settings["folder"])

    def open_folder(self):
        os.makedirs(self._settings["folder"], exist_ok=True)
        os.startfile(self._settings["folder"])

    def about(self):
        return {"ytdlp": yt_dlp.version.__version__, "ffmpeg": bool(shutil.which("ffmpeg")),
                "ffprobe": bool(shutil.which("ffprobe")), "deno": bool(shutil.which("deno")), "data": DATA_DIR}

    # first-launch tools
    def tools_ready(self):
        return all(shutil.which(n) for n in ("ffmpeg", "ffprobe", "deno"))

    def install_tools(self):
        """Download ffmpeg, ffprobe and deno once. Reports progress to window.onSetup(pct, text)."""
        report = lambda pct, text: self._window and self._window.run_js(
            f"window.onSetup && window.onSetup({json.dumps(pct)}, {json.dumps(text)})")
        try:
            os.makedirs(TOOLS_DIR, exist_ok=True)
            for n, (url, names) in enumerate(TOOL_DOWNLOADS):
                if all(os.path.isfile(os.path.join(TOOLS_DIR, name)) for name in names):
                    continue
                archive = os.path.join(TOOLS_DIR, "download.zip")
                with urllib.request.urlopen(url, timeout=60) as resp, open(archive, "wb") as out:
                    total, got, last = int(resp.headers.get("Content-Length") or 0), 0, 0
                    while chunk := resp.read(1 << 20):
                        out.write(chunk)
                        got += len(chunk)
                        if time.time() - last > 0.2:
                            last = time.time()
                            part = got / total if total else 0
                            report((n + part) * 100 / len(TOOL_DOWNLOADS),
                                   f"Downloading {', '.join(names)}  {got / 1e6:.0f} / {total / 1e6:.0f} MB")
                report((n + 1) * 100 / len(TOOL_DOWNLOADS), "Unpacking...")
                with zipfile.ZipFile(archive) as z:
                    for name in names:
                        member = next(m for m in z.namelist() if m.replace("\\", "/").split("/")[-1] == name)
                        with z.open(member) as src, open(os.path.join(TOOLS_DIR, name + ".tmp"), "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        os.replace(os.path.join(TOOLS_DIR, name + ".tmp"), os.path.join(TOOLS_DIR, name))
                os.remove(archive)
            return {"ok": self.tools_ready()}
        except Exception as e:
            log_error(e)
            return {"error": friendly(e)}

    # history
    def get_history(self):
        return [{**h, "exists": os.path.exists(h.get("path", ""))} for h in self._history]

    def remove_history(self, entry_id):
        with self._lock:
            self._history = [h for h in self._history if h["id"] != entry_id]
            save_json("history.json", self._history)

    def clear_history(self):
        with self._lock:
            self._history = []
            save_json("history.json", self._history)

    def _add_history(self, job):
        entry = {"id": job["id"], "title": job["title"] or os.path.basename(job["path"]), "thumb": job["thumb"],
                 "path": job["path"], "size": job.get("size"), "site": job["site"], "label": job["label"],
                 "url": job["url"], "date": datetime.now().isoformat(timespec="minutes")}
        with self._lock:
            self._history.insert(0, entry)
            del self._history[self._settings["history_limit"]:]
            save_json("history.json", self._history)

    # preview
    def fetch_info(self, url):
        url = str(url or "").strip()
        if not url.startswith(("http://", "https://")):
            return {"error": "That doesn't look like a link. It should start with http:// or https://"}
        opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "extract_flat": "in_playlist"}
        if self._settings["cookies_browser"]:
            opts["cookiesfrombrowser"] = (self._settings["cookies_browser"],)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                raw = ydl.extract_info(url, download=False)
            info = yt_dlp.YoutubeDL.sanitize_info(raw)
        except Exception as e:
            log_error(e)
            return {"error": friendly(e)}

        page = info.get("webpage_url") or url
        site = (urlparse(page).netloc or "").removeprefix("www.").removeprefix("m.")
        if info.get("_type") == "playlist":
            entries = []
            for e in info.get("entries") or []:
                link = e and (e.get("webpage_url") or e.get("url"))
                if link and link.startswith("http"):
                    thumbs = e.get("thumbnails") or []
                    entries.append({"url": link, "title": e.get("title") or link, "duration": e.get("duration"),
                                    "thumb": e.get("thumbnail") or (thumbs[-1]["url"] if thumbs else None)})
            thumbs = info.get("thumbnails") or []
            return {"kind": "playlist", "title": info.get("title") or "Playlist", "site": site,
                    "uploader": info.get("uploader") or info.get("channel") or "", "entries": entries[:1000],
                    "thumbnail": (thumbs[-1]["url"] if thumbs else None) or next((e["thumb"] for e in entries if e["thumb"]), None)}

        stamp = (time.time(), yt_dlp.YoutubeDL.sanitize_info(raw, remove_private_keys=True))
        self._cache[url] = self._cache[page] = stamp
        options, audio, preview = describe_formats(info)
        subs = {**(info.get("subtitles") or {}), **(info.get("automatic_captions") or {})}
        return {"kind": "video", "url": page, "site": site, "title": info.get("title") or "Untitled",
                "uploader": info.get("uploader") or info.get("channel") or "", "duration": info.get("duration"),
                "views": info.get("view_count"), "date": info.get("upload_date"), "thumbnail": info.get("thumbnail"),
                "live": bool(info.get("is_live")), "has_subs": any(k.startswith("en") for k in subs),
                "options": options, "audio": audio, "preview": preview}

    # downloads
    def start_download(self, req):
        req = req or {}
        q = str(req.get("quality", "best"))
        url = str(req.get("url", "")).strip()
        if not (q.isdigit() or q in ("best", "mp3", "m4a")):
            return {"error": "Unknown quality."}
        if not url.startswith(("http://", "https://")):
            return {"error": "That doesn't look like a link."}
        try:
            start, end = parse_time(req.get("start")), parse_time(req.get("end"))
        except ValueError as e:
            return {"error": str(e)}
        if start is not None and end is not None and end <= start:
            return {"error": "The trim end must be after the start."}
        job = {"id": uuid.uuid4().hex[:10], "url": url, "quality": q, "subtitles": bool(req.get("subtitles")),
               "start": start, "end": end, "folder": self._settings["folder"],
               "title": str(req.get("title") or "")[:300], "thumb": req.get("thumb"),
               "site": str(req.get("site") or "")[:60], "label": str(req.get("label") or "")[:40],
               "status": "queued", "stage": "Waiting", "progress": 0, "speed": None, "eta": None,
               "total": None, "size": None, "path": None, "error": None, "_cancel": False, "_last": 0}
        self._jobs[job["id"]] = job
        self._emit(job)
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return {"id": job["id"]}

    def cancel(self, job_id):
        job = self._jobs.get(job_id)
        if job:
            job["_cancel"] = True
            with self._slots:
                self._slots.notify_all()

    def _run(self, job):
        with self._slots:
            while self._active >= self._settings["max_parallel"] and not job["_cancel"]:
                self._slots.wait()
            if job["_cancel"]:
                return self._set(job, status="cancelled", stage="Cancelled")
            self._active += 1
        try:
            os.makedirs(job["folder"], exist_ok=True)
            self._set(job, status="downloading", stage="Starting", progress=None)
            path = self._download(job)
            size = os.path.getsize(path) if os.path.exists(path) else None
            self._set(job, status="done", stage="Done", progress=100, path=path, size=size)
            self._add_history(job)
        except DownloadCancelled:
            self._remove_parts(job)
            self._set(job, status="cancelled", stage="Cancelled")
        except Exception as e:
            log_error(e)
            self._set(job, status="error", stage="Failed", error=friendly(e))
        finally:
            with self._slots:
                self._active -= 1
                self._slots.notify_all()

    def _download(self, job):
        opts = build_opts(job, self._settings)
        opts["progress_hooks"] = [lambda d: self._on_progress(job, d)]
        opts["postprocessor_hooks"] = [lambda d: self._on_post(job, d)]
        cached = self._cache.get(job["url"])
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = None
            if cached and time.time() - cached[0] < CACHE_SECONDS:
                try:  # skip asking the site again: same as yt-dlp's --load-info-json
                    info = ydl.process_ie_result(copy.deepcopy(cached[1]), download=True)
                except DownloadCancelled:
                    raise
                except Exception:
                    info = None  # links expired or similar: fetch fresh below
            if info is None:
                info = ydl.extract_info(job["url"], download=True)
            done = (info.get("requested_downloads") or [{}])[0]
            return done.get("filepath") or ydl.prepare_filename(info)

    def _on_progress(self, job, d):
        if job["_cancel"]:
            raise DownloadCancelled()
        job["_vid"] = d.get("info_dict", {}).get("id")
        if d["status"] != "downloading":
            return
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if total:
            pct = min(d.get("downloaded_bytes", 0) * 100 / total, 100)
        elif d.get("fragment_count"):
            pct = (d.get("fragment_index") or 0) * 100 / d["fragment_count"]
        else:
            pct = None
        audio_part = d.get("info_dict", {}).get("vcodec") == "none" and job["quality"] not in ("mp3", "m4a")
        stage = "Downloading audio" if audio_part else "Downloading"
        self._set(job, throttle=True, status="downloading", stage=stage, progress=pct,
                  speed=d.get("speed"), eta=d.get("eta"), total=total)

    def _on_post(self, job, d):
        if job["_cancel"]:
            raise DownloadCancelled()
        if d["status"] == "started":
            name = d.get("postprocessor", "")
            label = next((text for key, text in PP_LABELS if key in name), None)
            if label:
                self._set(job, status="processing", stage=label, progress=None, speed=None, eta=None)

    def _remove_parts(self, job):
        """Delete leftovers of a cancelled download, never a finished file."""
        vid = job.get("_vid")
        if not vid:
            return
        for path in glob.glob(os.path.join(glob.escape(job["folder"]), "*" + glob.escape(f"[{vid}]") + "*")):
            name = os.path.basename(path)
            if name.endswith((".part", ".ytdl")) or ".part-Frag" in name or re.search(r"\.f[\w-]+\.\w+$", name) \
                    or re.search(r"\.temp\.\w+$", name):
                try:
                    os.remove(path)
                except OSError:
                    pass

    def _set(self, job, throttle=False, **changes):
        job.update(changes)
        now = time.time()
        if throttle and now - job["_last"] < 0.2:
            return
        job["_last"] = now
        self._emit(job)

    def _emit(self, job):
        if self._window:
            public = {k: v for k, v in job.items() if not k.startswith("_")}
            self._window.run_js(f"window.onJob && window.onJob({json.dumps(public)})")


# ---------- self check and start ----------

def self_test(api, url):
    """python VideoDownloader.pyw --test URL : preview, download low video + mp3, cancel one. No window."""
    api._add_history = lambda job: None
    api._settings = {**api._settings, "folder": tempfile.mkdtemp(prefix="vd-test-")}

    def wait(job_id, timeout=300):
        job = api._jobs[job_id]
        end = time.time() + timeout
        while job["status"] in ("queued", "downloading", "processing") and time.time() < end:
            time.sleep(0.3)
        return job

    try:
        if not api.tools_ready():
            print("tools missing, installing:", api.install_tools())
        assert api.tools_ready(), "tools not installed"
        info = api.fetch_info(url)
        assert "error" not in info, info
        assert info["options"], "no qualities found"
        print("preview OK:", info["title"], [o["label"] for o in info["options"]], "preview video:", bool(info["preview"]))
        for q in (info["options"][-1]["id"], "mp3"):
            job = wait(api.start_download({"url": url, "quality": q, "title": info["title"]})["id"])
            assert job["status"] == "done", job["error"]
            assert os.path.getsize(job["path"]) > 0, "empty file"
            print("download OK:", q, os.path.basename(job["path"]), job["size"], "bytes")
        job_id = api.start_download({"url": url, "quality": info["options"][0]["id"]})["id"]
        api.cancel(job_id)
        assert wait(job_id)["status"] == "cancelled", "cancel failed"
        print("cancel OK")
        assert "error" in api.fetch_info("not a link")
        print("ALL OK")
    finally:
        shutil.rmtree(api._settings["folder"], ignore_errors=True)


def main():
    setup_tools()
    api = Api()
    if len(sys.argv) == 3 and sys.argv[1] == "--test":
        if getattr(sys, "frozen", False):  # the windowed exe has no console: write to a file instead
            os.makedirs(DATA_DIR, exist_ok=True)
            sys.stdout = sys.stderr = open(os.path.join(DATA_DIR, "selftest.log"), "w", encoding="utf-8")
        try:
            return self_test(api, sys.argv[2])
        except Exception:
            traceback.print_exc()
            sys.exit(1)
    api._window = webview.create_window(APP_NAME, os.path.join(HERE, "ui.html"), js_api=api, width=1120,
                                        height=800, min_size=(900, 640), background_color="#0b0c0f")
    webview.start()


if __name__ == "__main__":
    main()
