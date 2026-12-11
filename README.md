# Video Downloader

Paste a link, see what it is, pick a quality, download. A clean Windows app for saving videos and audio from YouTube, TikTok, Instagram, X, Facebook, Reddit, Vimeo and [1,000+ other sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md).

![Video Downloader](screenshot.png)

## Download

**[Get the latest VideoDownloader.exe from Releases](../../releases/latest)**. It's one file and there's nothing to install.

1. Download `VideoDownloader.exe` and double-click it.
2. On the first launch it downloads the video tools it needs (ffmpeg and Deno, about 140 MB). This happens only once.
3. Copy a video link and click back into the app. It previews the link by itself.

> **"Windows protected your PC"?** The app isn't code-signed yet, so Windows warns about it. Click **More info**, then **Run anyway**. If you'd rather not, you can run it from source (see below) and read every line first.

## Features

- **Preview before downloading:** thumbnail, title, channel, views, date and length, with an inline video preview where the site allows it.
- **Real quality choices with file sizes:** 4K, 2K, 1080p60, 720p and lower, or audio only as MP3 or M4A.
- **Download only a part:** set a start and end time, for example `1:20` to `2:05`.
- **English subtitles**, cover art and title details saved inside the file.
- **Playlists:** see every video and tick the ones you want.
- **Downloads list:** several at once, with speed, time left, cancel, retry, open file and show in folder.
- **History:** a searchable list of past downloads, with open, show in folder, download again and remove.
- **Auto paste:** copy a link anywhere and switch to the app. `Ctrl+V` and drag and drop work too.
- **Browser login** for private, age-restricted or members-only videos you can already watch.
- **Plain error messages**, for example "this video is DRM protected" or "close Chrome first".

## What it can't do

- **DRM streaming services:** Netflix, Disney+, Prime Video, Spotify and similar. Their videos are encrypted and this app doesn't try to break that.
- **Sudden site changes:** sites change their pages often. When one stops working, download the newest release, which carries the latest [yt-dlp](https://github.com/yt-dlp/yt-dlp).

## Use it responsibly

Only download videos you own, that are freely licensed, or that you have permission to save. Many sites' terms forbid downloading, and re-uploading other people's work can break copyright law. You are responsible for how you use this tool.

## Run from source

Needs Windows 10 or 11 and Python 3.10 or newer.

```
pip install -r requirements.txt
python VideoDownloader.pyw
```

Self check without the window, which previews, downloads a video and an MP3, then cancels one:

```
python VideoDownloader.pyw --test "https://www.youtube.com/watch?v=jNQXAC9IVRw"
```

Build the exe:

```
pip install pyinstaller pillow
python build.py
```

The exe lands in `dist\VideoDownloader.exe`.

## Where it keeps things

| What | Where |
|---|---|
| Settings and history | `%APPDATA%\VideoDownloader` |
| ffmpeg, ffprobe, Deno | `%LOCALAPPDATA%\VideoDownloader\bin` |
| Error log | `%APPDATA%\VideoDownloader\errors.log` |

## Built with

- [yt-dlp](https://github.com/yt-dlp/yt-dlp) (Unlicense) does all the downloading.
- [FFmpeg](https://ffmpeg.org) (GPL build by [gyan.dev](https://www.gyan.dev/ffmpeg/builds/)) joins, converts and cuts. It is downloaded on first launch, not shipped in the exe.
- [Deno](https://deno.com) (MIT) lets yt-dlp solve YouTube's checks.
- [pywebview](https://pywebview.flowrl.com) (BSD) provides the window.
- [Feather icons](https://feathericons.com) (MIT).

## License

MIT, see [LICENSE](LICENSE).
