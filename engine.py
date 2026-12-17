"""State reconciliation and atomic local preferences for NEXUS FARM."""

import json, os, re, threading, tempfile, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

home = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "NexusFarm"
settings = home / "preferences-v3.json"
prefs_lock = threading.RLock()
valid_name = re.compile(r"[A-Za-z0-9_.-]{1,128}")
choices = {
    "language": ("auto", "fr", "en"),
    "theme": ("dark", "light", "amoled"),
    "accent": ("#66efcb", "#78b7ff", "#c4a4ff", "#ffbd77"),
    "motion": (True, False),
    "sidebar": (True, False),
    "autoRepair": (True, False),
    "tier": ("smart", "ultra", "eco", "balanced", "pro"),
    "ram": (2048, 3072, 4096, 6144),
    "cores": (2, 1, 4),
    "interval": (6, 1, 3, 12, 30),
    "adaptive": (True, False),
    "hostProfile": ("auto", "16", "standard"),
    "video": (True, False),
    "background": (True, False),
    "view": ("grid", "list"),
    "quality": ("auto", "eco", "detail"),
    "size": ("normal", "small", "large"),
}


def clean(data):
    if not isinstance(data, dict):
        raise ValueError("Préférences incorrectes")
    out = {}
    for k, options in choices.items():
        v = data.get(k, options[0])
        if type(v) != type(options[0]) or v not in options:
            raise ValueError("Valeur incorrecte pour " + k)
        out[k] = v
    if not isinstance(data.get("pins", []), list) or not isinstance(
        data.get("aliases", {}), dict
    ):
        raise ValueError("Format des favoris incorrect")
    out["pins"] = sorted(
        set(
            x
            for x in data.get("pins", [])
            if isinstance(x, str) and valid_name.fullmatch(x)
        )
    )[:128]
    out["aliases"] = {
        k: v.strip()[:32]
        for k, v in data.get("aliases", {}).items()
        if valid_name.fullmatch(k) and isinstance(v, str) and v.strip()
    }
    profiles = data.get("profiles", {})
    if not isinstance(profiles, dict) or len(profiles) > 128:
        raise ValueError("Profils incorrects")
    out["profiles"] = {}
    for name, item in profiles.items():
        if not valid_name.fullmatch(name) or not isinstance(item, dict):
            raise ValueError("Profil incorrect")
        ram, cores, mode = item.get("ram"), item.get("cores"), item.get("mode")
        if (
            type(ram) != int
            or type(cores) != int
            or ram not in (0, *choices["ram"])
            or cores not in (0, *choices["cores"])
            or mode not in ("auto", "eco", "png", "off")
        ):
            raise ValueError("Ressources incorrectes")
        out["profiles"][name] = dict(ram=ram, cores=cores, mode=mode)
    groups = data.get("groups", {})
    if not isinstance(groups, dict) or len(groups) > 60:
        raise ValueError("Invalid groups")

    def names(xs):
        if (
            not isinstance(xs, list)
            or len(xs) > 256
            or not all(isinstance(n, str) and valid_name.fullmatch(n) for n in xs)
        ):
            raise ValueError("Invalid devices")
        return list(dict.fromkeys(xs))

    out["groups"] = {
        k: names(v)
        for k, v in groups.items()
        if isinstance(k, str) and 0 < len(k.strip()) <= 36
    }
    out["order"] = names(data.get("order", []))
    return out


def load():
    with prefs_lock:
        if not settings.is_file():
            return clean({})
        try:
            return clean(json.loads(settings.read_text(encoding="utf-8")))
        except (ValueError, TypeError, AttributeError, OSError) as exc:
            raise ValueError(
                "Préférences illisibles. Vérifie " + str(settings)
            ) from exc


def save(data):
    data = clean(data)
    with prefs_lock:
        # Never overwrite an unreadable user profile with UI defaults.
        if settings.exists():
            load()
        settings.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", dir=settings.parent, encoding="utf-8", delete=False
        ) as f:
            json.dump(data, f, ensure_ascii=False)
        try:
            os.replace(f.name, settings)
        finally:
            Path(f.name).unlink(missing_ok=True)
    return data


def parse_adb(raw):
    return re.findall(r"^(emulator-[0-9]+)[ \t]+(\S+)", raw, re.M)


pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="nexus-probe")
cache_lock = threading.Lock()
# Boot state is reusable only for the same transport AND a fresh AVD name.
known = {}


def transports(raw):
    result = {}
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) >= 2 and re.fullmatch("emulator-[0-9]+", parts[0]):
            tid = next(
                (x[13:] for x in parts[2:] if re.fullmatch(r"transport_id:[0-9]+", x)),
                "",
            )
            result[parts[0]] = (parts[1], tid)
    return result


def forget(serial=None):
    with cache_lock:
        if serial is None:
            known.clear()
        else:
            known.pop(serial, None)


def inventory(names, raw, probe, pending):
    active = {}
    warnings = []
    ports = transports(raw)
    pairs = parse_adb(raw)
    with cache_lock:
        for serial, hit in list(known.items()):
            if ports.get(serial) != ("device", hit[0]) or not hit[0]:
                known.pop(serial, None)

    def inspect(pair):
        serial, status = pair
        tid = ports[serial][1]
        try:
            name = probe(serial, "emu", "avd", "name").splitlines()[0].strip()
        except (OSError, ValueError, IndexError):
            name = ""
        with cache_lock:
            hit = known.pop(serial, None)
        booted = bool(
            tid and hit and hit[:2] == (tid, name) and time.monotonic() - hit[2] < 12
        )
        if status == "device" and name in names:
            if booted:
                status = "ready"
            else:
                try:
                    status = (
                        "ready"
                        if probe(
                            serial, "shell", "getprop", "sys.boot_completed"
                        ).strip()
                        == "1"
                        else "starting"
                    )
                except (OSError, ValueError):
                    status = "checking"
            if status == "ready" and tid:
                with cache_lock:
                    known[serial] = (tid, name, hit[2] if booted else time.monotonic())
        return name, serial, status

    if pairs:
        for name, serial, status in pool.map(inspect, pairs):
            mapped = name in names and name not in active
            if not mapped or status not in ("ready", "starting"):
                warnings.append(
                    dict(
                        serial=serial,
                        state=status if status != "device" else "unmapped",
                        name=name if mapped else "",
                    )
                )
            if mapped:
                active[name] = (serial, status)
    rows = []
    for n in names:
        serial, status = active.get(n, ("", "stopped"))
        code = None
        if n in pending:
            proc, started = pending[n]
            if serial:
                pending.pop(n, None)
            else:
                code = proc.poll()
                if code is None:
                    status = (
                        "waiting" if time.monotonic() - started > 100 else "starting"
                    )
                elif code:
                    status = "failed"
                else:
                    pending.pop(n, None)
        rows.append(
            dict(
                name=n,
                serial=serial,
                transport=ports.get(serial, ("", ""))[1],
                id=serial if status == "ready" else "",
                state=status,
                code=code,
                boot=status not in ("stopped", "failed", "ready"),
            )
        )
    return rows, warnings


class ConnectionGuard:
    """Hold recently seen names briefly without ever reusing a stale port."""

    def __init__(self, grace=15):
        self.grace = grace
        self.last = {}

    def reconcile(self, rows, now=None):
        now = time.monotonic() if now is None else now
        for row in rows:
            name = row["name"]
            if row["serial"]:
                self.last[name] = now
            elif (
                row["state"] == "stopped"
                and now - self.last.get(name, float("-inf")) < self.grace
            ):
                row.update(state="reconnecting", id="", boot=True)
        self.last = {name: t for name, t in self.last.items() if now - t < self.grace}
