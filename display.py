"""Apply a reversible resolution limit to a single emulator at the user's request."""

import re, threading

lock = threading.Lock()


def reduced(dim, dpi, limit):
    factor = min(1, limit / max(dim))
    if factor == 1:
        return dim, dpi
    return tuple(round(x * factor / 2) * 2 for x in dim), max(100, round(dpi * factor))


def read(cmd, run):
    sizes = run(*cmd, "shell", "wm", "size", limit=5)
    densities = run(*cmd, "shell", "wm", "density", limit=5)

    def parse(text, pattern):
        m = re.fullmatch(pattern, text.strip(), re.I)
        if not m:
            raise ValueError(
                "Configuration écran non reconnue. Aucune modification automatique."
            )
        return m.groups()

    w, h, x, y = parse(
        sizes, r"Physical size:\s*(\d+)x(\d+)(?:\s+Override size:\s*(\d+)x(\d+))?"
    )
    a, b = parse(
        densities, r"Physical density:\s*(\d+)(?:\s+Override density:\s*(\d+))?"
    )
    return ((int(w), int(h)), int(a)), ((int(x or w), int(y or h)), int(b or a))


def describe(base, actual):
    choices = {str(k): reduced(*base, k) for k in (1280, 960)}
    # Allow recovery from partial updates, but leave unrelated custom settings alone.
    known = actual[0] in [base[0], *(v[0] for v in choices.values())] and actual[1] in [
        base[1],
        *(v[1] for v in choices.values()),
    ]
    return dict(base=base, actual=actual, choices=choices, known=known)


def manage(d, target, run):
    with lock:

        def command():
            return target(d["name"], d["id"])

        base, current = read(command(), run)
        details = describe(base, current)
        if d["op"] == "display":
            return details
        if d.get("confirm") is not True or not details["known"]:
            raise ValueError(
                "Réglages personnalisés ou non confirmés. Opération annulée."
            )
        goal = base if d["preset"] == "reset" else details["choices"][d["preset"]]

        def apply(pair):
            size, density = pair
            run(
                *command(),
                "shell",
                "wm",
                "size",
                "reset" if size == base[0] else "%dx%d" % size,
                limit=8
            )
            run(
                *command(),
                "shell",
                "wm",
                "density",
                "reset" if density == base[1] else density,
                limit=8
            )
            if read(command(), run) != (base, pair):
                raise ValueError("Réglage non confirmé")

        if goal != current:
            try:
                apply(goal)
            except Exception:
                try:
                    apply(current)
                except Exception:
                    raise ValueError(
                        "Changement interrompu. Vérifie la résolution après reconnexion et rétablis la taille native si besoin."
                    ) from None
                raise ValueError(
                    "Changement refusé. Réglage précédent rétabli."
                ) from None
        return describe(base, goal)
