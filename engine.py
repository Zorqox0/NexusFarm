"""State reconciliation and atomic local preferences for NEXUS FARM."""

import json, os, re, threading, tempfile, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

home = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "NexusFarm"
settings = home / "preferences-v3.json"
prefs_lock = threading.RLock()
valid_name = re.compile(r"[A-Za-z0-9_.-]{1,128}")
choices = {
    "ram": (2048, 3072, 4096, 6144),
    "cores": (2, 1, 4),
    "interval": (6, 1, 3, 12, 30),
    "adaptive": (True, False),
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
# serial -> (adb status, avd name, boot completed, probed at). Only real probes fill it.
known = {}
# serial -> (avd name, verified at): identities confirmed by a real adb answer.
seen = {}
IDENTITY_AGE = 12.0


def confirm(serial, name, now=None):
    with cache_lock:
        seen[serial] = (name, time.monotonic() if now is None else now)


def verified(name, serial, ttl=3.0):
    """True only if adb itself named this serial very recently."""
    with cache_lock:
        hit = seen.get(serial)
    return (
        hit is not None
        and hit[0] == name
        and 0 <= time.monotonic() - hit[1] <= ttl
    )


def forget(serial=None):
    with cache_lock:
        if serial is None:
            known.clear()
            seen.clear()
        else:
            known.pop(serial, None)
            seen.pop(serial, None)


def inventory(names, raw, probe, pending):
    """Keep unknown transports separate. Never guess which AVD owns a port."""
    active = {}
    warnings = []
    pairs = parse_adb(raw)
    present = dict(pairs)
    with cache_lock:
        # A transport that vanished or changed state loses everything we knew.
        for serial in [s for s, v in known.items() if present.get(s) != v[0]]:
            known.pop(serial, None)
            seen.pop(serial, None)
        for serial in [s for s in seen if present.get(s) != "device"]:
            seen.pop(serial, None)

    def inspect(pair):
        serial, status = pair
        now = time.monotonic()
        with cache_lock:
            hit = known.get(serial)
        if hit and hit[0] == status and now - hit[3] < IDENTITY_AGE:
            name, booted = hit[1], hit[2]
        else:
            try:
                name = probe(serial, "emu", "avd", "name").splitlines()[0].strip()
            except (OSError, ValueError, IndexError):
                name = ""
            booted = bool(hit and hit[1] == name and hit[0] == status and hit[2])
            if name:
                with cache_lock:
                    known[serial] = (status, name, booted, now)
                    if status == "device":
                        seen[serial] = (name, now)
            else:
                forget(serial)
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
                if status == "ready":
                    with cache_lock:
                        hit = known.get(serial)
                        if hit and hit[1] == name:
                            known[serial] = hit[:2] + (True,) + hit[3:]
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
