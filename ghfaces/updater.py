"""Checking GitHub for a newer GH Faces and installing it.

The only thing GH Faces ever asks the internet for: "what is the latest
version?" from GitHub. No photos, faces or names are sent. The automatic
check can be switched off in the Help menu; the Check for updates button
always works.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from . import config

API = f"https://api.github.com/repos/{config.GITHUB_REPO}/releases/latest"


def parse_version(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:4]) or (0,)


def _get(url: str, timeout: float = 15) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"GHFaces/{config.APP_VERSION}",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def clean_notes(text: str) -> str:
    """The release notes as plain text, without the download line meant for the web page."""
    lines = [ln for ln in text.splitlines() if "download GHFaces-Setup" not in ln]
    out = re.sub(r"[*_`#]+", "", "\n".join(lines)).strip()
    return out[:800]


def check(current: str = config.APP_VERSION) -> dict | None:
    """Return {"version", "url", "notes", "size"} if a newer installer exists."""
    data = json.loads(_get(API, timeout=10).decode("utf-8"))
    latest = str(data.get("tag_name", "")).lstrip("vV")
    if parse_version(latest) <= parse_version(current):
        return None
    for a in data.get("assets", []):
        name = a.get("name", "")
        url = a.get("browser_download_url", "")
        if name.lower().endswith(".exe") and url.startswith(f"https://github.com/{config.GITHUB_REPO}/"):
            return {"version": latest, "url": url, "notes": data.get("body", "") or "",
                    "size": int(a.get("size") or 0)}
    return None


def download(info: dict, progress=lambda done, total: None) -> Path:
    dest = Path(tempfile.gettempdir()) / f"GHFaces-Setup-{info['version']}.exe"
    req = urllib.request.Request(info["url"], headers={"User-Agent": f"GHFaces/{config.APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or info.get("size") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            progress(done, total)
    if info.get("size") and dest.stat().st_size != info["size"]:
        raise IOError("The download was incomplete. Please try again.")
    return dest


def run_installer(setup: Path) -> None:
    """Start the installer quietly; it reopens GH Faces when it's done."""
    if sys.platform != "win32":
        raise RuntimeError("Updates install on Windows only.")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(setup), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                     creationflags=flags, close_fds=True, cwd=os.path.dirname(setup))
