"""Read selected process working sets and CPU time, and busiest GPU engine by PID."""

import ctypes, os, re, threading, time
from functools import lru_cache
from pathlib import Path
from ctypes import wintypes as w

lock = threading.Lock()
previous = {}
gpu = None
last = 0
cached = None
launched = {}


def track(name, proc):
    # Keep only handles to our own running launchers. Never infer names from port order.
    with lock:
        launched[name] = proc


def labels(parents):
    roots = {}
    for name, p in list(launched.items()):
        if p.poll() is not None:
            del launched[name]
        else:
            roots[p.pid] = name
    return {pid: roots.get(pid) or roots.get(parent) for pid, parent in parents.items()}


class Item(ctypes.Structure):
    _fields_ = [("name", w.LPWSTR), ("status", w.DWORD), ("value", ctypes.c_double)]


class GPU:
    def __init__(self):
        dll = ctypes.WinDLL("pdh")
        self.query = w.HANDLE()
        self.counter = w.HANDLE()
        self.close = dll.PdhCloseQuery
        self.collect = dll.PdhCollectQueryData
        self.array = dll.PdhGetFormattedCounterArrayW
        path = r"\GPU Engine(*)\Utilization Percentage"
        if dll.PdhOpenQueryW(None, 0, ctypes.byref(self.query)):
            raise OSError("PDH")
        if dll.PdhAddEnglishCounterW(self.query, path, 0, ctypes.byref(self.counter)):
            self.close(self.query)
            raise OSError("GPU Engine")
        self.ready = False

    def read(self):
        if self.collect(self.query):
            return {}
        if not self.ready:
            self.ready = True
            return {}
        size, count = w.DWORD(), w.DWORD()
        args = (self.counter, 0x200, ctypes.byref(size), ctypes.byref(count))
        for _ in range(2):
            self.array(*args, None)
            if not 0 < size.value <= 32 * 1024**2:
                return {}
            buf = ctypes.create_string_buffer(size.value)
            if self.array(*args, buf) == 0:
                rows = ctypes.cast(buf, ctypes.POINTER(Item))
                values = {}
                for i in range(count.value):
                    x = rows[i]
                    m = re.match(r"pid_(\d+)_", x.name or "")
                    if m and x.status in (0, 1) and x.value >= 0:
                        pid = int(m[1])
                        values[pid] = max(
                            values.get(pid, 0), min(100, round(x.value, 1))
                        )
                return values
        return {}


def cleanup():
    global gpu
    with lock:
        if gpu:
            gpu.close(gpu.query)
        gpu = None


def delta(rows, before, now, processors, engines):
    recent = {}
    result = []
    for pid, (exe, ram, birth, ticks) in rows.items():
        cpu = None
        if ticks is not None:
            recent[pid] = (birth, ticks, now)
            if pid in before:
                created, total, stamp = before[pid]
                if created == birth and now > stamp and ticks >= total:
                    cpu = min(
                        100,
                        round((ticks - total) / 100000 / (now - stamp) / processors, 1),
                    )
        result.append(dict(pid=pid, exe=exe, ram=ram, cpu=cpu, gpu=engines.get(pid)))
    return sorted(result, key=lambda r: -(r["ram"] or 0)), recent


def sample(sdk):
    global previous, gpu, last, cached
    if os.name != "nt":
        return dict(rows=[], note="Disponible sous Windows")
    with lock:
        now = time.monotonic()
        if cached and now - last < 1:
            return cached
        if now - last > 10:
            previous = {}
            if gpu:
                gpu.ready = False
        engines = {}
        try:
            if gpu is None:
                gpu = GPU()
            if gpu:
                engines = gpu.read()
        except (OSError, AttributeError, ValueError):
            if gpu:
                gpu.close(gpu.query)
            gpu = False
        snapshots, parents = _windows_memory(sdk)()
        rows, previous = delta(snapshots, previous, now, os.cpu_count() or 1, engines)
        avds = labels(parents)
        for row in rows:
            row["avd"] = avds.get(row["pid"])
        last = now
        cached = dict(rows=rows, note="" if gpu else "Compteurs GPU indisponibles")
        return cached


@lru_cache(maxsize=1)
def _windows_memory(sdk):
    from ctypes import wintypes as w
    from ctypes import sizeof, byref, POINTER, c_size_t

    class Process(ctypes.Structure):
        _fields_ = [
            ("size", w.DWORD),
            ("usage", w.DWORD),
            ("pid", w.DWORD),
            ("heap", c_size_t),
            ("moduleid", w.DWORD),
            ("threads", w.DWORD),
            ("parent", w.DWORD),
            ("priority", w.LONG),
            ("flags", w.DWORD),
            ("exe", w.WCHAR * 260),
        ]

    class Memory(ctypes.Structure):
        _fields_ = [
            ("size", w.DWORD),
            ("faults", w.DWORD),
            ("peak", c_size_t),
            ("resident", c_size_t),
            ("rest", c_size_t * 6),
        ]

    k = ctypes.WinDLL("kernel32")

    def fn(name, types, result=w.BOOL):
        f = getattr(k, name)
        f.argtypes = types
        f.restype = result
        return f

    snapshot = fn("CreateToolhelp32Snapshot", [w.DWORD, w.DWORD], w.HANDLE)
    first = fn("Process32FirstW", [w.HANDLE, POINTER(Process)])
    nxt = fn("Process32NextW", [w.HANDLE, POINTER(Process)])
    close = fn("CloseHandle", [w.HANDLE])
    openproc = fn("OpenProcess", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE)
    path = fn(
        "QueryFullProcessImageNameW", [w.HANDLE, w.DWORD, w.LPWSTR, POINTER(w.DWORD)]
    )
    read = fn("K32GetProcessMemoryInfo", [w.HANDLE, POINTER(Memory), w.DWORD])

    times = fn("GetProcessTimes", [w.HANDLE] + [POINTER(ctypes.c_ulonglong)] * 4)

    def sample():
        h = snapshot(2, 0)
        if not h or h == ctypes.c_void_p(-1).value:
            return {}, {}
        totals = {}
        parents = {}
        root = (sdk / "emulator").resolve()
        try:
            p = Process()
            p.size = sizeof(p)
            ok = first(h, byref(p))
            while ok:
                exe = p.exe.lower()
                group = (
                    "serverMB"
                    if p.pid == os.getpid()
                    else (
                        "mirrorMB"
                        if exe in ("scrcpy.exe", "adb.exe")
                        else (
                            "androidMB"
                            if exe == "emulator.exe" or exe.startswith("qemu-system-")
                            else None
                        )
                    )
                )
                if group:
                    handle = openproc(0x410, False, p.pid)
                    if handle:
                        try:
                            m = Memory()
                            m.size = sizeof(m)
                            buf = ctypes.create_unicode_buffer(2048)
                            size = w.DWORD(len(buf))
                            if group != "androidMB" or (
                                path(handle, 0, buf, byref(size))
                                and Path(buf.value).is_relative_to(root)
                            ):
                                ram = (
                                    round(m.resident / 2**20, 1)
                                    if read(handle, byref(m), sizeof(m))
                                    else None
                                )
                                t = [ctypes.c_ulonglong() for _ in range(4)]
                                ok_times = times(handle, *map(byref, t))
                                if group == "androidMB":
                                    parents[p.pid] = p.parent
                                totals[p.pid] = (
                                    exe,
                                    ram,
                                    t[0].value,
                                    t[2].value + t[3].value if ok_times else None,
                                )
                        finally:
                            close(handle)
                ok = nxt(h, byref(p))
        finally:
            close(h)
        return totals, parents

    return sample
