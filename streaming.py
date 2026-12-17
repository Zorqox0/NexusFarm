"""Local Android screenrecord → Annex B access units → WebCodecs. No disk recording."""

import re, select, struct, subprocess, threading, time
from contextlib import suppress

START = re.compile(rb"\x00\x00(?:\x00)?\x01")
MAX = 4 * 1024 * 1024
lock = threading.Lock()
streams = {}
profiles = {
    "ultra": (360, 480000),
    "eco": (480, 850000),
    "balanced": (720, 1900000),
    "pro": (1080, 4300000),
    "focus": (960, 3000000),
    "light": (640, 1400000),
    "mini": (480, 750000),
}


def dimensions(raw, limit):
    found = re.findall(r"(\d+)x(\d+)", raw)
    if not found:
        raise ValueError("Taille d’écran inconnue")
    w, h = map(int, found[-1])
    factor = min(1, limit / max(w, h))
    return "%dx%d" % tuple(max(16, round(x * factor / 16) * 16) for x in (w, h))


def units(source):
    """Split at picture boundaries, preserving multi-slice frames and SPS/PPS."""
    data = bytearray()
    scan = 0
    start = None
    picture = False
    key = False
    while True:
        chunk = source.read(65536)
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > MAX:
            raise ValueError("Trame H.264 trop grande")
        while True:
            m = START.search(data, scan)
            if not m:
                scan = max(scan, len(data) - 3)
                break
            pos = m.end()
            if len(data) < pos + 2:
                scan = m.start()
                break
            kind = data[pos] & 31
            if start is None:
                start = m.start()
            if picture and (
                kind in (6, 7, 8, 9) or (kind in (1, 5) and data[pos + 1] & 128)
            ):
                out = bytes(data[start : m.start()])
                yield key, out
                del data[: m.start()]
                pos -= m.start()
                start = 0
                picture = key = False
            if kind in (1, 5):
                picture = True
                key = key or kind == 5
            scan = pos + 1
    if picture:
        yield key, bytes(data[start:])


def stop(proc):
    with suppress(OSError, subprocess.TimeoutExpired):
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=2)


def cleanup():
    with lock:
        running = list(streams.values())
    for proc in running:
        stop(proc)


def watch(sock, proc, done):
    # A static Android screen can block the pipe indefinitely.
    until = time.monotonic() + 180
    try:
        while not done.is_set() and time.monotonic() < until:
            if select.select([sock], [], [], 0.4)[0]:
                break
    except (OSError, ValueError):
        pass
    if not done.is_set():
        stop(proc)


def serve(handler, d, target, run, hidden):
    name = d["name"]
    limit, rate = profiles[d["mode"]]
    cmd = target(name, d["id"])
    if d.get("transport") and cmd[-1] != d["transport"]:
        raise ValueError("Transport modifié, actualise la grille")
    size = dimensions(run(*cmd, "shell", "wm", "size", limit=4), limit)
    with lock:
        if name in streams:
            stop(streams[name])
        elif len(streams) >= 2:
            raise ValueError("Deux flux déjà ouverts")
        proc = subprocess.Popen(
            [
                *map(str, cmd),
                "exec-out",
                "screenrecord",
                "--output-format=h264",
                "--size",
                size,
                "--bit-rate",
                str(rate),
                "--time-limit",
                "170",
                "-",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            creationflags=hidden,
        )
        streams[name] = proc
    done = threading.Event()
    handler.close_connection = True
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "application/octet-stream")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.connection.settimeout(6)
        threading.Thread(
            target=watch, args=(handler.connection, proc, done), daemon=True
        ).start()
        for key, data in units(proc.stdout):
            handler.wfile.write(
                struct.pack(">IBd", len(data), key, time.time() * 1000) + data
            )
    except (OSError, ValueError):
        pass
    finally:
        done.set()
        stop(proc)
        proc.stdout.close()
        with lock:
            if streams.get(name) is proc:
                del streams[name]
