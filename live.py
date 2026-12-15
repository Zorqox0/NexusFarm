from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import math, os, shutil, subprocess, threading, time

windows = {}
guard = threading.Lock()


def running(name, serial):
    with guard:
        p = windows.get((name, serial))
        if p is not None and p.poll() is not None:
            windows.pop((name, serial), None)
            return False
        return p is not None


def count():
    """Number of live scrcpy windows; forgets the ones that already exited."""
    with guard:
        for k in [k for k, p in windows.items() if p.poll() is not None]:
            windows.pop(k, None)
        return len(windows)


def stop(procs, wait=3.0):
    """Terminate, reap, then kill whatever ignored the request. No orphan."""
    procs = [p for p in procs if p is not None]
    for p in procs:
        if p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass
    deadline = time.monotonic() + wait
    for p in procs:
        try:
            p.wait(timeout=max(0.05, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            try:
                p.kill()
                p.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
        except OSError:
            pass


def cleanup():
    with guard:
        procs = list(windows.values())
        windows.clear()
    stop(procs)


def binary():
    path = shutil.which("scrcpy.exe")
    if not path:
        root = (
            Path(os.environ.get("LOCALAPPDATA", "."))
            / "Microsoft/WinGet/Links/scrcpy.exe"
        )
        if root.is_file():
            path = str(root)
    if not path:
        raise ValueError("scrcpy absent. Relance Installer.cmd.")
    return path


def layout(i, count, width, height):
    cols = min(count, max(1, math.ceil(math.sqrt(count * width / height * 1.8))))
    cw = width // cols
    ch = height // math.ceil(count / cols)
    h = max(120, min(ch - 56, int((cw - 18) * 2.12)))
    return (i % cols * cw + 10, i // cols * ch + 32, h)


def group(d, target, run, adb):
    items = d["items"]
    if not 1 <= len(items) <= 12 or len({x["id"] for x in items}) != len(items):
        raise ValueError("Sélectionne 1 à 12 appareils distincts.")
    operation = d["operation"]
    codes = {"home": 3, "back": 4, "apps": 187, "sleep": 223, "wake": 224}
    if operation not in (*codes, "live", "close"):
        raise ValueError("Commande inconnue")

    def one(pair):
        i, r = pair
        name, serial = r["name"], r["id"]
        try:
            if operation == "close":
                with guard:
                    p = windows.pop((name, serial), None)
                stop([p])
                return "Direct fermé"
            cmd = target(name, serial)
            if operation in codes:
                run(*cmd, "shell", "input", "keyevent", codes[operation])
                return "Envoyé"
            x, y, h = layout(
                i,
                len(items),
                max(640, min(12000, int(d["width"]))),
                max(480, min(8000, int(d["height"]))),
            )
            fps, pixels = {"eco": (20, 540), "detail": (60, 1440)}.get(
                d.get("quality"), (60, 1280) if len(items) == 1 else (30, 720)
            )
            args = [
                binary(),
                "--serial",
                serial,
                "--no-audio",
                "--window-title=NEXUS - " + name,
                f"--max-fps={fps}",
                f"--max-size={pixels}",
                "--window-height=" + str(h),
                "--window-x=" + str(x),
                "--window-y=" + str(y),
            ]
            with guard:
                old = windows.pop((name, serial), None)
            stop([old], wait=4)
            p = subprocess.Popen(args, env={**os.environ, "ADB": str(adb)})
            with guard:
                stale = windows.get((name, serial))
                windows[name, serial] = p
            if stale is not None and stale is not p:
                stop([stale])
            time.sleep(1)
            if p.poll() is not None:
                raise ValueError("Direct interrompu. Consulte la console.")
            return "Processus lancé"
        except Exception as e:
            return "Erreur · " + str(e)[:200]

    with ThreadPoolExecutor(max_workers=12) as pool:
        return {"results": list(pool.map(one, enumerate(items)))}
