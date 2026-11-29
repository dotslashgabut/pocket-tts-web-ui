#!/bin/bash
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

PYTHON_CMD="python"
if [ -f "$SCRIPT_DIR/venv/bin/python" ]; then
    "$SCRIPT_DIR/venv/bin/python" -c "import sys; print(sys.executable)" >/dev/null 2>&1
    if [ $? -eq 0 ]; then
        echo "Using Virtual Environment..."
        PYTHON_CMD="$SCRIPT_DIR/venv/bin/python"
    fi
fi

echo "Starting Pocket TTS Web UI..."
# Opens the browser once the server is ready (set POCKET_TTS_NO_BROWSER=1 to disable)
"$PYTHON_CMD" "$SCRIPT_DIR/open_browser.py" http://localhost:8000 &
BROWSER_PID=$!

"$PYTHON_CMD" -m uvicorn app:app --host localhost --port 8000 --reload
EXIT_CODE=$?
kill "$BROWSER_PID" 2>/dev/null

if [ $EXIT_CODE -ne 0 ]; then
    echo
    echo "Failed to start the app. Make sure Python and the project dependencies are installed."
    exit 1
fi
