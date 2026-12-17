"""Essai d'endurance en lecture seule : veille/reprise, reconnexions, scrcpy orphelins.

Aucun démarrage, arrêt, redémarrage ADB ni envoi de touche : on observe seulement.
Usage : endurance.py [--minutes 60] [--every 10]
"""

import argparse, csv, io, os, statistics, subprocess, sys, time
from datetime import datetime
from pathlib import Path

WATCH = ("scrcpy.exe", "adb.exe", "qemu-system-x86_64.exe", "emulator.exe")
COLUMNS = (
    "horodatage", "echantillon", "inventaire_ms", "cpu_pct", "ram_utilisee_go",
    "ram_totale_go", "ram_libre_go", "disque_libre_go", "scrcpy", "adb",
    "emulateurs", "appareil", "serie", "etat", "direct", "evenement",
)


def parse_tasklist(text, names=WATCH):
    """Lignes CSV de tasklist -> {nom: [pid, ...]}. Ignore le message « aucune tâche »."""
    found = {n: [] for n in names}
    for row in csv.reader(io.StringIO(text)):
        if len(row) > 1 and row[0].lower() in found and row[1].strip().isdigit():
            found[row[0].lower()].append(int(row[1]))
    return found


def processes():
    if os.name != "nt":
        return None
    try:
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout.decode("mbcs", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_tasklist(out)


def gap(previous, now, every):
    """Durée de veille suspectée (s) si l'écart réel dépasse 3 intervalles, sinon 0."""
    elapsed = now - previous
    return elapsed - every if elapsed > 3 * every else 0


class Reconnects:
    """Suit, par appareil, la sortie de l'état ready et le délai de retour."""

    def __init__(self):
        self.ready, self.lost, self.delays = {}, {}, []

    def update(self, states, now):
        events = []
        for name, state in states.items():
            was = self.ready.get(name)
            if state == "ready":
                if name in self.lost:
                    delay = now - self.lost.pop(name)
                    self.delays.append((name, delay))
                    events.append("%s reconnecté en %.0f s" % (name, delay))
                self.ready[name] = True
            elif was:
                self.ready[name] = False
                self.lost[name] = now
                events.append("%s a quitté ready (%s)" % (name, state))
        for name in [n for n, ok in self.ready.items() if ok and n not in states]:
            self.ready[name] = False
            self.lost[name] = now
            events.append("%s a disparu de l'inventaire" % name)
        return events


def orphans(procs, ready):
    """PIDs scrcpy en excès par rapport aux appareils prêts (liste vide si rien)."""
    pids = (procs or {}).get("scrcpy.exe", [])
    return pids if len(pids) > ready else []


def num(v, digits=1):
    if v is None:
        return ""
    return str(round(v, digits) if digits else round(v)).replace(".", ",")


def p95(values):
    s = sorted(values)
    return s[min(len(s) - 1, round(0.95 * (len(s) - 1)))]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Essai d'endurance NEXUS FARM (lecture seule)")
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--every", type=float, default=10)
    a = ap.parse_args(argv)
    every = max(1.0, a.every)

    try:
        from server import inventory, metrics, adb
    except Exception as e:
        print("Impossible de charger server.py :", e)
        return 1
    if not adb.is_file() or not (adb.parent.parent / "emulator/emulator.exe").is_file():
        print("SDK Android introuvable (", adb.parent.parent, "). Lance Installer.cmd puis réessaie.")
        return 1

    folder = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "NexusFarm"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / datetime.now().strftime("endurance-%Y%m%d-%H%M.csv")
    if os.name != "nt":
        print("Hors Windows : comptage des processus ignoré.")
    print("NEXUS FARM / Endurance %.4g min, échantillon toutes les %.4g s" % (a.minutes, every))
    print("Lecture seule. Ctrl+C pour arrêter. CSV :", path)

    inv_ms, cpus, free_ram, sleeps, errors = [], [], [], [], 0
    track, suspects, flagged, seen = Reconnects(), set(), 0, set()
    metrics()  # amorce la mesure CPU
    start = time.time()
    end = start + a.minutes * 60
    previous = None
    count = 0
    f = open(path, "w", encoding="utf-8-sig", newline="")
    out = csv.writer(f, delimiter=";")
    out.writerow(COLUMNS)
    try:
        while True:
            now = time.time()
            events = []
            if previous is not None:
                slept = gap(previous, now, every)
                if slept:
                    sleeps.append(slept)
                    events.append("veille/reprise suspectée (%.0f s)" % slept)
            previous = now
            count += 1
            t = time.perf_counter()
            try:
                rows, issues = inventory()
                fresh = True
            except Exception as e:
                rows, errors, fresh = [], errors + 1, False
                events.append("inventaire en échec : %s" % str(e)[:120])
            ms = (time.perf_counter() - t) * 1000
            inv_ms.append(ms)
            m = metrics() or {}
            if "cpu" in m:
                cpus.append(m["cpu"])
            free = m["total"] - m["ram"] if "total" in m and "ram" in m else None
            if free is not None:
                free_ram.append(free)
            procs = processes()
            states = {r["name"]: r["state"] for r in rows}
            seen.update(states)
            if fresh:  # un inventaire en échec ne vaut pas déconnexion
                events += track.update(states, time.time())
            ready = sum(s == "ready" for s in states.values())
            extra = orphans(procs, ready)
            if extra:
                flagged += 1
                if flagged >= 2:  # deux échantillons de suite : pas un simple démarrage
                    suspects.update(extra)
                events.append("scrcpy en excès : %d pour %d prêt(s)" % (len(extra), ready))
            else:
                flagged = 0
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            n = lambda k: len(procs[k]) if procs else ""
            base = [
                stamp, count, num(ms, 0), num(m.get("cpu"), 0), num(m.get("ram")),
                num(m.get("total")), num(free), num(m.get("disk")), n("scrcpy.exe"),
                n("adb.exe"),
                len(procs["qemu-system-x86_64.exe"]) + len(procs["emulator.exe"]) if procs else "",
            ]
            note = " | ".join(events)
            for r in rows or [None]:
                out.writerow(base + (
                    [r["name"], r["serial"], r["state"], int(bool(r.get("direct"))), note]
                    if r else ["", "", "", "", note]
                ))
            f.flush()
            print(
                "[%s] #%d inventaire %d ms | CPU %s%% | RAM libre %s Go | prêts %d/%d | scrcpy %s adb %s émulateurs %s%s"
                % (stamp[11:], count, ms, m.get("cpu", "?"), num(free) or "?", ready,
                   len(rows), base[8] if procs else "-", base[9] if procs else "-",
                   base[10] if procs else "-", ("  > " + note) if note else "")
            )
            wait = previous + every - time.time()
            if time.time() + max(wait, 0) > end:
                break
            if wait > 0:
                time.sleep(wait)
    except KeyboardInterrupt:
        print("\nArrêt demandé, résumé en cours.")
    finally:
        f.close()

    never = sorted(track.lost)
    delays = [d for _, d in track.delays]
    print("\n=== Résumé endurance ===")
    print("Durée : %s min, %d échantillon(s), %d appareil(s) vus" % (num((time.time() - start) / 60), count, len(seen)))
    if inv_ms:
        print("Inventaire : moyenne %.0f ms, p95 %.0f ms, max %.0f ms, %d échec(s)"
              % (statistics.mean(inv_ms), p95(inv_ms), max(inv_ms), errors))
    print("CPU : moyenne %s %%, max %s %%" % (num(statistics.mean(cpus), 0), max(cpus)) if cpus else "CPU : non mesuré")
    print("RAM libre minimale : %s Go" % num(min(free_ram)) if free_ram else "RAM : non mesurée")
    print("Veilles/reprises suspectées : %d%s" % (
        len(sleeps), " (" + ", ".join("%.0f s" % s for s in sleeps) + ")" if sleeps else ""))
    if delays:
        print("Reconnexions : %d, délai min %.0f s, moyen %.0f s, max %.0f s"
              % (len(delays), min(delays), statistics.mean(delays), max(delays)))
    else:
        print("Reconnexions : aucune déconnexion observée")
    if never:
        print("Appareils jamais revenus en ready :", ", ".join(never))
    if os.name != "nt":
        print("Processus scrcpy : non vérifiés hors Windows")
    elif suspects:
        print("Processus scrcpy potentiellement orphelins : PID", ", ".join(map(str, sorted(suspects))))
    else:
        print("Processus scrcpy orphelins : aucun")
    print("CSV :", path)
    if count and errors == count:
        print("Inventaire : aucun appel réussi pendant l'essai")
    ok = not never and not suspects and not (count and errors == count)
    print("Résultat :", "OK" if ok else "ANOMALIES À VÉRIFIER")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
