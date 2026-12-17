"""Desktop window via the installed Edge application runtime."""

import os, subprocess, threading, ctypes
from pathlib import Path


def run(server, url):
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        exe = Path(os.environ.get(base, "")) / "Microsoft/Edge/Application/msedge.exe"
        if exe.is_file():
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                profile = Path(os.environ["LOCALAPPDATA"]) / "NexusFarm" / "EdgeApp"
                subprocess.run(
                    [
                        str(exe),
                        "--app=" + url,
                        "--user-data-dir=" + str(profile),
                        "--no-first-run",
                        "--disable-background-mode",
                        "--window-size=1440,940",
                    ],
                    check=True,
                )
            finally:
                server.shutdown()
            return
    raise RuntimeError("Microsoft Edge required")
