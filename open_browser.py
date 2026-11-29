"""Open the web UI in the default browser once the server is ready.

Runs alongside the server (started by run_app.bat / run_app.sh, or by app.py)
and only uses the standard library, so it starts instantly. It waits until
/api/status responds, which happens after the model has finished loading.
Set POCKET_TTS_NO_BROWSER=1 to disable.
"""
import os
import sys
import time
import urllib.request
import webbrowser

DEFAULT_URL = "http://localhost:8000"
TIMEOUT_SECONDS = 15 * 60  # first start may download the model
POLL_INTERVAL_SECONDS = 1.0


def open_browser_when_ready(url: str = DEFAULT_URL, timeout: float = TIMEOUT_SECONDS) -> bool:
    if os.environ.get("POCKET_TTS_NO_BROWSER", "0") == "1":
        return False

    status_url = url.rstrip("/") + "/api/status"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(status_url, timeout=2) as response:
                if response.status == 200:
                    print(f"Opening {url} in your browser...")
                    webbrowser.open(url)
                    return True
        except OSError:
            pass
        time.sleep(POLL_INTERVAL_SECONDS)

    print(f"Server did not start within {int(timeout)} seconds; not opening the browser.")
    return False


if __name__ == "__main__":
    open_browser_when_ready(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL)
