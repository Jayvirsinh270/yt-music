import os
import shutil
import subprocess
import sys
import webbrowser
from threading import Timer

# Load .env file if present (optional — all settings have sensible defaults)
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv is optional; defaults still apply

from web_app import app


def _find_chromium_executable() -> str | None:
    """Locate a Chromium-based browser that supports --app / --start-fullscreen."""
    candidates = [
        "msedge",
        "chrome",
        "google-chrome",
        "chromium",
        "chromium-browser",
        "brave",
        "brave-browser",
    ]
    for name in candidates:
        path = shutil.which(name)
        if path:
            return path

    if sys.platform == "win32":
        win_paths = [
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        ]
        for path in win_paths:
            if os.path.isfile(path):
                return path
    return None


def _open_browser(url: str, fullscreen: bool = False) -> None:
    """Open Linus in the default browser, or in fullscreen app mode when requested."""
    if fullscreen:
        exe = _find_chromium_executable()
        if exe:
            try:
                subprocess.Popen(
                    [exe, f"--app={url}", "--start-fullscreen"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except OSError:
                pass
    webbrowser.open(url)


if __name__ == "__main__":
    # Default to 127.0.0.1 for local security; allow --lan flag or LINUS_HOST for network access
    host = os.environ.get("LINUS_HOST", "0.0.0.0" if "--lan" in sys.argv else "127.0.0.1")
    port = int(os.environ.get("LINUS_PORT", 5000))
    no_browser = "--no-browser" in sys.argv or os.environ.get("LINUS_NO_BROWSER") == "1"
    start_fullscreen = "--fullscreen" in sys.argv or os.environ.get("LINUS_FULLSCREEN") == "1"

    if not no_browser:
        target_url = f"http://127.0.0.1:{port}"
        Timer(1.0, lambda: _open_browser(target_url, fullscreen=start_fullscreen)).start()
    app.run(host=host, port=port, debug=False)