"""
Dashboard Launcher for 均值回归低吸 (mean_revert, Port 5003).
Usage: python mean_revert/start_dashboard.py
"""

import os
import sys

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import SERVER_HOST, SERVER_PORT
from web.app import app

if __name__ == "__main__":
    print("\n" + "=" * 65)
    print("  🚀 均值回归低吸 (mean_revert) Terminal")
    print(f"  🌐 Local URL: http://127.0.0.1:{SERVER_PORT}")
    print("=" * 65 + "\n")
    app.run(host=SERVER_HOST, port=SERVER_PORT, debug=False)
