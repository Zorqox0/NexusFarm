"""Contrôles en lecture seule sur le SDK installé et les émulateurs démarrés."""

import os, sys, shutil, time
from server import sdk, adb, emu, manager, run, images, devices, action, metrics


def test(name, fn):
    try:
        value = fn()
        print("[OK]", name, "-", value)
    except Exception as e:
        print("[A VERIFIER]", name, "-", e)


def check(path):
    if not path or not path.is_file():
        raise ValueError(str(path) + " introuvable")
    return path


def inspect_screen(row):
    png = action(dict(op="screen", **row))
    return "PNG %d x %d" % (
        int.from_bytes(png[16:20], "big"),
        int.from_bytes(png[20:24], "big"),
    )


def inspect_devices():
    rows = devices()
    for r in rows:
        print("  ", r["name"], r["serial"], r["state"])
        if r["id"]:
            test("Capture en mémoire", lambda: inspect_screen(r))
    if not rows:
        return "Aucun AVD. Crée un premier appareil."
    return str(len(rows)) + " appareil(s)"


print("NEXUS FARM / Diagnostic local", sys.version.split()[0])
print("SDK", sdk)
metrics()
test("ADB", lambda: run(check(adb), "version").splitlines()[0])
test("Emulator", lambda: check(emu))
test("Accélération", lambda: run(emu, "-accel-check"))
test("Création", lambda: check(manager))
test(
    "Profil Pixel 5",
    lambda: next(
        x for x in run(manager, "list", "device").splitlines() if "pixel_5" in x
    ),
)
print("Images x86_64 installées", images() or "aucune")
test("Inventaire", inspect_devices)
time.sleep(0.5)
print("Mesures Windows", metrics() or "indisponibles")

import live

test("Direct scrcpy", live.binary)
