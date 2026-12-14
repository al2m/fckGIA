import hashlib
import json
import os
import urllib.request
from datetime import date
from pathlib import Path

CHECK_URL = "https://fuck-gia.vercel.app/api/version.json"
_CACHE_BASE = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".cache"))
STAMP_FILE = _CACHE_BASE / "sdamgia_app" / "last_check.txt"


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_for_update(current_exe: Path) -> dict | None:
    today = date.today().isoformat()
    if STAMP_FILE.exists() and STAMP_FILE.read_text().strip() == today:
        return None

    try:
        with urllib.request.urlopen(CHECK_URL, timeout=5) as r:
            info = json.loads(r.read().decode("utf-8"))
        STAMP_FILE.parent.mkdir(parents=True, exist_ok=True)
        STAMP_FILE.write_text(today)
    except Exception:
        return None

    remote_hash = info.get("sha256", "").lower()
    if not remote_hash or remote_hash == "put_actual_sha256_here":
        return None

    if file_sha256(current_exe) != remote_hash:
        return {"version": info.get("version", ""), "url": info.get("url", "")}
    return None
