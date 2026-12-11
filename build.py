"""Build dist/VideoDownloader.exe, one file.
ffmpeg and deno are not inside it: the app downloads them on first launch (see TOOL_DOWNLOADS).
Run:  python build.py"""
import os
import subprocess
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ICON = os.path.join(HERE, "icon.ico")


def make_icon():
    s = 512
    grad = Image.new("RGBA", (s, s))
    top, bottom = (255, 90, 54), (255, 156, 63)
    for y in range(s):
        t = y / s
        ImageDraw.Draw(grad).line([(0, y), (s, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    mask = Image.new("L", (s, s))
    ImageDraw.Draw(mask).rounded_rectangle([16, 16, s - 16, s - 16], radius=120, fill=255)
    icon = Image.new("RGBA", (s, s))
    icon.paste(grad, mask=mask)
    d = ImageDraw.Draw(icon)
    w = 44  # stroke width: down arrow over a tray, same as the in-app logo
    d.line([(256, 110), (256, 300)], fill="white", width=w)
    d.line([(160, 215), (256, 311), (352, 215)], fill="white", width=w, joint="curve")
    d.line([(130, 300), (130, 385), (382, 385), (382, 300)], fill="white", width=w, joint="curve")
    for x, y in [(256, 110), (160, 215), (352, 215), (130, 300), (382, 300)]:
        d.ellipse([x - w // 2, y - w // 2, x + w // 2, y + w // 2], fill="white")
    icon.save(ICON, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def main():
    make_icon()
    sep = os.pathsep
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onefile",
                    "--name", "VideoDownloader", "--icon", ICON,
                    "--add-data", f"{os.path.join(HERE, 'ui.html')}{sep}.",
                    "--collect-all", "yt_dlp_ejs",
                    "--distpath", os.path.join(HERE, "dist"), "--workpath", os.path.join(HERE, "build"),
                    "--specpath", os.path.join(HERE, "build"),
                    os.path.join(HERE, "VideoDownloader.pyw")], check=True)
    exe = os.path.join(HERE, "dist", "VideoDownloader.exe")
    print("Built:", exe, f"{os.path.getsize(exe) / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
