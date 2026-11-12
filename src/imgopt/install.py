"""--install: install or upgrade the tools via MacPorts (svgo via npm)."""

import re
import subprocess

from imgopt.report import warn
from imgopt.tools import which

PORTS = ["oxipng", "pngquant", "jpegoptim", "libjpeg-turbo", "gifsicle", "libjxl", "libavif", "webp"]
# binary, purpose (checked after installing)
TOOLS = [
    ("oxipng", "PNG"), ("pngquant", "PNG-lossy"), ("jpegtran", "JPEG"),
    ("jpegoptim", "JPEG-lossy-fallback"), ("cjpegli", "JPEG-lossy"), ("gifsicle", "GIF"),
    ("svgo", "SVG"), ("avifenc", "AVIF"), ("cwebp", "WebP"), ("gif2webp", "GIF-to-WebP"),
    ("cjxl", "JPEG-XL"),
]


def install() -> bool:
    port = which("port")
    if port is None:
        warn("MacPorts not found. Install it from https://www.macports.org/install.php first.")
        return False
    installed = subprocess.run([port, "-q", "installed", "mozjpeg"], capture_output=True, text=True).stdout
    if "active" in installed:
        warn("mozjpeg is installed and conflicts with libjpeg-turbo (needed by libjxl).")
        warn("Remove it with: sudo port uninstall mozjpeg   then re-run --install.")
        return False

    # npm: use whatever npm is already there; otherwise the newest npmNN port
    ports = list(PORTS)
    if npm := which("npm"):
        print(f"==> npm already installed ({npm}), not installing an npm port")
    elif npm_port := _newest_npm_port(port):
        ports.append(npm_port)

    print(f"==> sudo port -N install {' '.join(ports)}", flush=True)
    if subprocess.run(["sudo", port, "-N", "install", *ports]).returncode != 0:
        warn("port install failed")
        return False
    print("==> upgrading outdated ports among them (if any)", flush=True)
    subprocess.run(["sudo", port, "-N", "upgrade", *ports], stderr=subprocess.DEVNULL)
    which.cache_clear()

    print("==> sudo npm install -g svgo", flush=True)
    if npm := which("npm"):
        if subprocess.run(["sudo", npm, "install", "-g", "svgo"]).returncode != 0:
            warn("svgo install failed (SVG will be skipped)")
    else:
        warn("npm not found after install; SVG will be skipped")
    which.cache_clear()

    print("\n==> tool check")
    missing = False
    for name, purpose in TOOLS:
        found = which(name) is not None
        missing |= not found
        print(f"  {'ok     ' if found else 'MISSING'}  {name:<10} {purpose}")
    if missing:
        warn("some tools missing; matching formats/options will be skipped")
    return True


def _newest_npm_port(port: str) -> str | None:
    out = subprocess.run([port, "-q", "list", "npm[0-9]*"], capture_output=True, text=True).stdout
    names = {m.group(0) for m in re.finditer(r"^npm\d+\b", out, re.MULTILINE)}
    return max(names, key=lambda n: int(n[3:]), default=None)
