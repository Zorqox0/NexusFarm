import languages, sys, desktop
import display, telemetry, streaming
import live, publish, engine, time, shutil
import tempfile, ctypes, os, secrets, subprocess, json, webbrowser, re, threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sdk = Path(
    os.getenv("ANDROID_HOME")
    or os.getenv("ANDROID_SDK_ROOT")
    or Path(os.getenv("LOCALAPPDATA", ".")) / "Android/Sdk"
)
adb = sdk / "platform-tools/adb.exe"
emu = sdk / "emulator/emulator.exe"
manager = sdk / "cmdline-tools/latest/bin/avdmanager.bat"
jbr = (
    Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    / "Android/Android Studio/jbr"
)
if (jbr / "bin/java.exe").exists():
    os.environ["JAVA_HOME"] = str(jbr)
os.environ.setdefault("ANDROID_HOME", str(sdk))
key = secrets.token_hex(24)
page = (
    Path(__file__)
    .with_name("NexusFarm.html")
    .read_bytes()
    .replace(b"const token = ''", ("const token = '" + key + "'").encode())
)
english = languages.translate(page.decode()).replace('lang="fr"', 'lang="en"').encode()
extras = Path(__file__).with_name("workspace.js").read_bytes()
page = page.replace(b"/*WORKSPACE*/", extras)
english = english.replace(b"/*WORKSPACE*/", extras)
lock = threading.Lock()
pending = {}
guard = engine.ConnectionGuard()
catalog = (0, [])
capture_slots = threading.BoundedSemaphore(2)
PNG = bytes.fromhex("89504e470d0a1a0a")
hidden = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
avds = None  # (expires, avd dir mtime or None, names)
listed = None  # (monotonic time, rows, issues, stats) of the last inventory
LIST_REUSE = 1.0


def installed_images():
    global catalog
    now = time.monotonic()
    if now >= catalog[0]:
        catalog = (now + 60, images())
    return catalog[1]


def avd_home():
    if os.getenv("ANDROID_AVD_HOME"):
        return Path(os.environ["ANDROID_AVD_HOME"])
    if os.getenv("ANDROID_USER_HOME"):
        return Path(os.environ["ANDROID_USER_HOME"]) / "avd"
    if os.getenv("ANDROID_SDK_HOME"):
        return Path(os.environ["ANDROID_SDK_HOME"]) / ".android/avd"
    return Path(os.getenv("USERPROFILE") or Path.home()) / ".android/avd"


def avd_names(force=False):
    """emulator -list-avds, re-run only when the AVD folder changes or after 60 s."""
    global avds
    try:
        stamp = avd_home().stat().st_mtime_ns
    except OSError:
        stamp = None
    now = time.monotonic()
    cached = avds
    if force or cached is None or now >= cached[0] or stamp != cached[1]:
        names = [
            n
            for n in run(emu, "-list-avds", limit=8).splitlines()
            if re.fullmatch(r"[A-Za-z0-9_.-]+", n)
        ]
        avds = cached = (now + 60, stamp, names)
    return list(cached[2])


def run(*args, raw=False, limit=25):
    r = subprocess.run(
        list(map(str, args)),
        input=b"no\n",
        capture_output=True,
        timeout=180 if "install" in args else limit,
        creationflags=hidden,
    )
    if r.returncode:
        raise ValueError(
            (r.stderr or r.stdout).decode(errors="replace")[-350:]
            or "Commande Android refusée"
        )
    return r.stdout if raw else r.stdout.decode(errors="replace").strip()


def images():
    return [
        ";".join(p.parent.relative_to(sdk).parts)
        for p in sdk.glob("system-images/android-*/**/x86_64/system.img")
        if re.fullmatch(
            r"system-images;android-[0-9]+;[a-zA-Z0-9_]+;x86_64",
            ";".join(p.parent.relative_to(sdk).parts),
        )
    ]


def probe(serial, *args):
    try:
        return run(adb, "-s", serial, *args, limit=4)
    except subprocess.TimeoutExpired:
        raise ValueError("ADB ne répond pas")


def inventory(force=False):
    global listed
    if not (adb.exists() and emu.exists()):
        raise ValueError(
            "SDK introuvable. Vérifie Android Emulator et Platform-Tools dans "
            + str(sdk)
        )
    names = avd_names(force)
    rows, issues = engine.inventory(
        names, run(adb, "devices", "-l", limit=8), probe, pending
    )
    guard.reconcile(rows)
    for r in rows:
        r["direct"] = live.running(r["name"], r["id"])
    listed = (time.monotonic(), rows, issues, None)
    return rows, issues


def remember(stats):
    global listed
    if listed:
        listed = listed[:3] + (stats,)


def recent():
    """Last inventory if it is under LIST_REUSE seconds old, with live directs."""
    snap = listed
    if not snap or not 0 <= time.monotonic() - snap[0] < LIST_REUSE:
        return None
    rows = [dict(r, direct=live.running(r["name"], r["id"])) for r in snap[1]]
    return rows, snap[2], snap[3]


def invalidate(serial=None, names=False):
    """Forget cached views after anything that changes devices."""
    global listed, avds
    listed = None
    if names:
        avds = None
    if serial is not None:
        engine.forget(serial)


def devices():
    rows, issues = inventory()
    for issue in issues:
        print("ADB", issue["serial"], issue["state"])
    return rows


def diagnose():
    def check(*args):
        try:
            return run(*args, limit=8)[:900]
        except (OSError, ValueError, subprocess.TimeoutExpired) as e:
            return str(e)[:360]

    global catalog
    try:
        mirror = live.binary()
    except ValueError as e:
        mirror = str(e)
    found = images()
    catalog = (time.monotonic() + 60, found)
    return {
        "version": "0.6",
        "sdk": str(sdk),
        "adb": check(adb, "version"),
        "emulator": check(emu, "-accel-check"),
        "avdmanager": manager.is_file(),
        "scrcpy": mirror,
        "images": found,
        "ports": engine.parse_adb(check(adb, "devices")),
    }


last_cpu = None
memory_probe = None


def own_memory():
    """Working set of this server in MB (Windows only), None if unavailable."""
    global memory_probe
    if memory_probe is False or os.name != "nt":
        return None
    try:
        if memory_probe is None:

            class Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            kernel = ctypes.windll.kernel32
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            fn = kernel.K32GetProcessMemoryInfo
            fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
            fn.restype = ctypes.c_int
            memory_probe = (Counters, fn, kernel.GetCurrentProcess())
        Counters, fn, me = memory_probe
        c = Counters()
        c.cb = ctypes.sizeof(c)
        if fn(me, ctypes.byref(c), c.cb):
            return round(c.WorkingSetSize / 2**20, 1)
    except (AttributeError, OSError, ValueError):
        memory_probe = False
    return None


def metrics():
    global last_cpu
    if os.name != "nt":
        return {}
    kernel = ctypes.windll.kernel32
    idle, k, u = [ctypes.c_ulonglong() for _ in range(3)]
    result = {}
    if kernel.GetSystemTimes(*map(ctypes.byref, (idle, k, u))):
        total = k.value + u.value
        if last_cpu and total > last_cpu[0]:
            result["cpu"] = max(
                0,
                min(
                    100,
                    round(
                        100 * (1 - (idle.value - last_cpu[1]) / (total - last_cpu[0]))
                    ),
                ),
            )
        last_cpu = total, idle.value
    mem = (ctypes.c_ulonglong * 8)()
    mem[0] = ctypes.sizeof(mem)
    if kernel.GlobalMemoryStatusEx(ctypes.byref(mem)):
        result.update(
            ram=round((mem[1] - mem[2]) / 2**30, 1), total=round(mem[1] / 2**30, 1)
        )
    result["disk"] = round(shutil.disk_usage(Path.home()).free / 2**30, 1)
    result["directs"] = live.count()
    mem = own_memory()
    if mem is not None:
        result["mem"] = mem
    return result


def target(n, serial, fresh=False):
    """Pin shell/exec-out to a transport. The console command requires a serial."""
    if not isinstance(serial, str) or not re.fullmatch("emulator-[0-9]+", serial):
        raise ValueError("Identifiant invalide")
    cmd = [adb, "-s", serial]
    try:
        state, tid = engine.transports(run(adb, "devices", "-l", limit=5)).get(
            serial, ("", "")
        )
        if state != "device" or run(*cmd, "emu", "avd", "name", limit=5).splitlines()[
            :1
        ] != [n]:
            raise ValueError(
                "Port ADB réattribué ou indisponible. Actualise la grille."
            )
        if fresh:
            return cmd
        if not tid:
            raise ValueError(
                "Identifiant de transport absent. Mets à jour Platform-Tools."
            )
        return [adb, "-t", tid]
    except Exception:
        engine.forget(serial)
        raise


def action(d):
    op = d["op"]
    if op in ("rotate", "reboot", "paste"):
        cmd = target(d["name"], d["id"])
        if op == "rotate":
            v = d["rotation"]
            if v not in ("free", "0", "1", "2", "3"):
                raise ValueError("Invalid rotation")
            run(
                *cmd,
                "shell",
                "wm",
                "user-rotation",
                *(["free"] if v == "free" else ["lock", v])
            )
        elif op == "reboot":
            if d.get("confirm") is not True:
                raise ValueError("Confirmation requise")
            run(*cmd, "reboot")
            invalidate(d["id"])
        else:
            value = d["text"]
            if not re.fullmatch(r"[a-zA-Z0-9 .,_@+:/=-]{1,256}", value):
                raise ValueError("ASCII only (1–256)")
            run(*cmd, "shell", "input", "text", value.replace(" ", "%s"))
        return {}
    if op == "processes":
        return telemetry.sample(sdk)
    if op in ("display", "setDisplay"):
        return display.manage(d, target, run)
    if op == "info":
        cmd = target(d["name"], d["id"])
        props = dict(
            re.findall(
                r"^\[([^\]]+)\]: \[(.*?)\]\s*$",
                run(*cmd, "shell", "getprop", limit=8),
                re.M,
            )
        )
        fields = {
            "Version Android": "ro.build.version.release",
            "API": "ro.build.version.sdk",
            "Modèle": "ro.product.model",
            "Architecture": "ro.product.cpu.abi",
            "Correctif de sécurité": "ro.build.version.security_patch",
        }
        data = {label: props.get(prop) or "—" for label, prop in fields.items()}
        for label, what in (("Taille de l’écran", "size"), ("Densité", "density")):
            try:
                data[label] = (
                    run(*cmd, "shell", "wm", what, limit=5)
                    .splitlines()[-1]
                    .split(":")[-1]
                    .strip()
                )
            except (ValueError, IndexError, OSError, subprocess.TimeoutExpired):
                data[label] = "—"
        return data
    if op == "settings":
        return engine.load()
    if op == "save":
        return engine.save(d["settings"])
    if op == "diagnose":
        return diagnose()
    if op == "reconnect":
        with lock:
            engine.forget()
            invalidate()
            try:
                if d.get("restart") is True:
                    run(adb, "kill-server")
                    run(adb, "start-server")
                run(adb, "reconnect", "offline")
            finally:
                engine.forget()
                invalidate()
        return {}
    if op == "channels":
        return {"channels": publish.channels(d["secret"])}
    if op == "schedule":
        return publish.schedule(d)
    if op == "group":
        return live.group(d, target, run, adb)
    if op in ("screen", "key", "gesture", "apk"):
        try:
            return device_action(op, d)
        except Exception as e:
            # Any failure on a device drops its short-lived identity mapping.
            if str(e) != "Captures occupées" and isinstance(d.get("id"), str):
                engine.forget(d["id"])
            raise
    return fleet_action(op, d)


def device_action(op, d):
    if op == "screen":
        if not capture_slots.acquire(timeout=1):
            raise ValueError("Captures occupées")
        try:
            cmd = target(d["name"], d["id"])
            data = run(*cmd, "exec-out", "screencap", "-p", raw=True, limit=8)
        finally:
            capture_slots.release()
        if not data.startswith(PNG):
            raise ValueError("Écran en attente")
        return data
    cmd = target(d["name"], d["id"])
    if op == "apk":
        receipt = run(*cmd, "install", d["path"])
        if "Success" not in receipt:
            raise ValueError(receipt or "Installation non confirmée")
    elif op == "key":
        keycode = int(d["code"])
        if (
            keycode not in (3, 4, 187, 26, 66, 67, 19, 20, 21, 22, 62)
            and not 7 <= keycode <= 16
            and not 29 <= keycode <= 54
        ):
            raise ValueError("Touche non prise en charge")
        run(*cmd, "shell", "input", "keyevent", keycode)
    else:
        points = [int(v) for v in d["points"]]
        if len(points) != 4 or any(v < 0 or v > 16384 for v in points):
            raise ValueError("Coordonnées invalides")
        duration = max(50, min(2000, int(d["ms"])))
        if (
            duration < 350
            and abs(points[0] - points[2]) + abs(points[1] - points[3]) < 10
        ):
            run(*cmd, "shell", "input", "tap", *points[:2])
        else:
            run(*cmd, "shell", "input", "swipe", *points, duration)
    return {}


def fleet_action(op, d):
    global catalog
    with lock:
        force = op == "list" and d.get("force") is True
        if force:
            catalog = (0, [])
            engine.forget()
            invalidate(names=True)
        # A list asked again within LIST_REUSE seconds reuses the same scan.
        snap = recent() if op == "list" else None
        if snap:
            rows, issues, stats = snap
            stats = dict(stats or metrics(), directs=live.count())
        else:
            try:
                rows, issues = inventory(force)
            except (ValueError, OSError, subprocess.TimeoutExpired) as e:
                if op == "list":
                    return dict(rows=[], images=[], stats=metrics(), problem=str(e))
                raise
            stats = None
        if op == "list":
            if stats is None:
                stats = metrics()
                if listed and listed[1] is rows:
                    remember(stats)
            return dict(
                rows=rows,
                issues=issues,
                stats=stats,
                images=installed_images() if manager.exists() else [],
            )
        n = d.get("name", "")
        if op == "create":
            if not re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,35}", n) or any(
                x["name"].lower() == n.lower() for x in rows
            ):
                raise ValueError(
                    "Choisis un nom unique commençant par une lettre, sans espace."
                )
            if not manager.exists() or (
                d["image"] not in installed_images() and d["image"] not in images()
            ):
                raise ValueError("Image ou avdmanager absent")
            invalidate(names=True)
            try:
                run(
                    manager,
                    "create",
                    "avd",
                    "-n",
                    n,
                    "-k",
                    d["image"],
                    "-d",
                    "pixel_5",
                    limit=120,
                )
            finally:
                invalidate(names=True)
            if n not in avd_names(force=True):
                raise ValueError(
                    "La création n’a pas été confirmée par Android. Vérifie Java et le SDK."
                )
            return {}
        row = next((x for x in rows if x["name"] == n), None)
        if not row:
            raise ValueError("Appareil introuvable")
        if op == "start" and not row["id"] and not row["boot"]:
            ram = int(d.get("ram", 2048))
            cores = int(d.get("cores", 2))
            if ram not in (2048, 3072, 4096, 6144) or cores not in (1, 2, 4):
                raise ValueError("Configuration invalide")
            proc = subprocess.Popen(
                [
                    str(emu),
                    "-avd",
                    n,
                    "-memory",
                    str(ram),
                    "-cores",
                    str(cores),
                    "-no-audio",
                    "-no-boot-anim",
                    *(["-no-snapshot-load"] if d.get("cold") is True else []),
                ]
            )
            telemetry.track(n, proc)
            pending[n] = (proc, time.monotonic())
            invalidate()
            return {}
        if op == "start":
            raise ValueError("Appareil déjà lancé ou en attente de connexion.")
        if not row["id"] or row["id"] != d.get("id"):
            raise ValueError("Appareil indisponible")
        if op == "stop":
            # Destructive: always ask adb again, never trust a cached mapping.
            cmd = target(n, row["id"], fresh=True)
            try:
                run(*cmd, "emu", "kill")
            finally:
                invalidate(row["id"])
            guard.last.pop(n, None)
            return {}
    raise ValueError("Action inconnue")


class Handler(BaseHTTPRequestHandler):
    # Keep-alive: the page polls constantly, one TCP connection is enough.
    protocol_version = "HTTP/1.1"
    timeout = 60  # idle keep-alive sockets are closed instead of holding a thread

    def log_request(self, code="-", size="-"):
        if str(code) not in ("200", "400"):
            super().log_request(code, size)

    def send(self, data, kind="application/json", status=200, close=False):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        if close:
            self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def refuse(self, status):
        """Small explicit error with Content-Length; always ends the connection."""
        self.send(b"", "text/plain", status, close=True)

    def do_GET(self):
        if self.headers.get("Host") == host and self.path == "/":
            try:
                lang = engine.load()["language"]
            except ValueError:
                lang = "auto"
            self.send(
                (
                    english
                    if languages.language(lang, self.headers.get("Accept-Language", ""))
                    == "en"
                    else page
                ),
                "text/html; charset=utf-8",
            )
        else:
            self.refuse(404)

    def do_POST(self):
        if (
            self.headers.get("Host") != host
            or self.headers.get("Origin") != "http://" + host
            or self.headers.get("X-Key") != key
            or self.path not in ("/api", "/apk", "/push")
        ):
            return self.refuse(403)
        drained = False
        try:
            size = int(self.headers["Content-Length"])
            if self.path in ("/apk", "/push"):
                if not 0 < size <= 512 * 1024**2:
                    raise ValueError("Limite de 512 Mo par APK")
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "package.apk"
                    with path.open("wb") as out:
                        while size:
                            chunk = self.rfile.read(min(size, 1024**2))
                            if not chunk:
                                raise ValueError("Transfert interrompu")
                            out.write(chunk)
                            size -= len(chunk)
                    drained = True
                    if self.path == "/push":
                        name = self.headers["X-Filename"]
                        if not re.fullmatch(
                            r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,110}", name
                        ):
                            raise ValueError("Invalid filename")
                        cmd = target(self.headers["X-Device"], self.headers["X-Serial"])
                        dest = (
                            "/sdcard/Download/nexus_"
                            + secrets.token_hex(3)
                            + "_"
                            + name
                        )
                        run(*cmd, "push", path, dest, limit=180)
                        return self.send(json.dumps(dict(path=dest)).encode())
                    result = action(
                        dict(
                            op="apk",
                            name=self.headers["X-Device"],
                            id=self.headers["X-Serial"],
                            path=path,
                        )
                    )
            else:
                if not 0 < size <= 262144:
                    raise ValueError("Requête invalide")
                raw = self.rfile.read(size)
                drained = len(raw) == size
                body = json.loads(raw)
                if body["op"] == "apk":
                    raise ValueError("Transfert attendu")
                if body["op"] == "video":
                    return streaming.serve(self, body, target, run, hidden)
                result = action(body)
                if isinstance(result,dict) and self.headers.get("X-Lang") == "en":
                    if body["op"] == "info":
                        result = {languages.translate(k): v for k, v in result.items()}
                    if body["op"] == "group":
                        result["results"] = list(
                            map(languages.translate, result["results"])
                        )
                    for k in ("problem", "note"):
                        if k in result:
                            result[k] = languages.translate(result[k])
            if isinstance(result, bytes):
                self.send(result, "image/png")
            else:
                self.send(json.dumps(result, separators=(",", ":")).encode())
        except Exception as e:
            # An unread body would corrupt the next keep-alive request: close.
            self.send(
                json.dumps(
                    {
                        "error": (
                            languages.translate(str(e))
                            if self.headers.get("X-Lang") == "en"
                            else str(e)
                        )
                    }
                ).encode(),
                status=400,
                close=not drained,
            )


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    host = "127.0.0.1:" + str(server.server_port)
    print("NEXUS FARM 0.6   http://" + host + "   Ctrl+C pour quitter")
    try:
        if "--desktop" in sys.argv:
            desktop.run(server, "http://" + host)
        else:
            webbrowser.open("http://" + host)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        streaming.cleanup()
        telemetry.cleanup()
        live.cleanup()
        server.server_close()
