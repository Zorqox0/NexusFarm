import os, ctypes, json, re
from pathlib import Path

terms = json.loads(Path(__file__).with_name("english.json").read_text(encoding="utf-8"))
pattern = re.compile(
    r"(?<!\w)(?:"
    + "|".join(map(re.escape, sorted(terms, key=len, reverse=True)))
    + r")(?!\w)"
)


def translate(s):
    return pattern.sub(lambda m: terms[m[0]], s)


def language(pref, accept):
    if pref != "auto":
        return pref
    if os.name == "nt":
        return (
            "fr"
            if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 1023 == 12
            else "en"
        )
    return "en" if accept.startswith("en") else "fr"
