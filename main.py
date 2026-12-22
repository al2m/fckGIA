import subprocess
import sys
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import uvicorn

from parser import parse_sdamgia
from closed_parser import parse_closed_sdamgia
from updater import check_for_update

app = FastAPI(title="SdamGIA Parser")
HTML_PATH = Path(__file__).resolve().parent / "templates" / "index.html"
_UPDATE_INFO = check_for_update(Path(sys.executable))


class ParseReq(BaseModel):
    url: str


class ClosedParseReq(BaseModel):
    url: str
    cookies: str


@app.get("/", response_class=HTMLResponse)
def index():
    return HTML_PATH.read_text(encoding="utf-8")


@app.get("/api/update")
def api_update():
    if _UPDATE_INFO:
        return {"has_update": True, **_UPDATE_INFO}
    return {"has_update": False}


@app.get("/api/browser-status")
def api_browser_status():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            exe = Path(p.chromium.executable_path)
            return {"installed": exe.exists()}
    except Exception:
        return {"installed": False}


@app.post("/api/install-browser")
def api_install_browser():
    res = subprocess.run(
        [sys.executable, "-m", "playwright", "install", "chromium"],
        capture_output=True,
        text=True,
    )
    if res.returncode == 0:
        return {"ok": True}
    return {"ok": False, "error": (res.stderr or res.stdout or "Ошибка установки").strip()}


@app.post("/api/parse")
def api_parse(req: ParseReq):
    return parse_sdamgia(req.url)


@app.post("/api/parse-closed")
def api_parse_closed(req: ClosedParseReq):
    return parse_closed_sdamgia(req.url, req.cookies)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8765)
