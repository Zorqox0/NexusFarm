"""Installer for Windows. Never accepts SDK licences on the user's behalf."""

import hashlib, os, re, shutil, subprocess, sys, tempfile, urllib.request, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from server import sdk, manager, emu, adb, images, run
import live

BASE = "https://dl.google.com/android/repository/"


def tools_info(data):
    doc = ET.fromstring(data)
    for package in doc.iter():
        if package.get("path") != "cmdline-tools;latest":
            continue
        for archive in package.findall(".//{*}archive"):
            if archive.findtext("{*}host-os") != "windows":
                continue
            item = archive.find("{*}complete")
            url = item.findtext("{*}url")
            checksum = item.findtext("{*}checksum", "").strip().lower()
            if re.fullmatch(
                r"commandlinetools-win-[0-9]+_latest\.zip", url
            ) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", checksum):
                return url, checksum
    raise ValueError("Archive Windows stable non trouvée dans le catalogue Google.")


def tools():
    if manager.exists():
        return
    if manager.parents[1].exists():
        raise ValueError(
            "Dossier latest incomplet. Répare les Command-line Tools dans Android Studio."
        )
    sdk.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(BASE + "repository2-1.xml", timeout=40) as res:
        url, checksum = tools_info(res.read())
    with tempfile.TemporaryDirectory(dir=sdk) as folder:
        tmp = Path(folder)
        path = tmp / "tools.zip"
        print("Téléchargement Google", url, flush=True)
        with urllib.request.urlopen(BASE + url, timeout=120) as res, path.open(
            "wb"
        ) as out:
            shutil.copyfileobj(res, out)
        with path.open("rb") as src:
            digest = hashlib.file_digest(
                src, "sha256" if len(checksum) == 64 else "sha1"
            ).hexdigest()
        if digest != checksum:
            raise ValueError("Somme de contrôle incorrecte. Installation interrompue.")
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if not (tmp / name).resolve().is_relative_to(tmp.resolve()):
                    raise ValueError("Chemin incorrect")
            z.extractall(tmp)
        if not (tmp / "cmdline-tools/bin/avdmanager.bat").exists():
            raise ValueError("Structure Google inconnue")
        manager.parents[2].mkdir(exist_ok=True)
        (tmp / "cmdline-tools").rename(manager.parents[1])


def winget(name):
    if not shutil.which("winget"):
        raise ValueError(
            "Installe App Installer depuis le Microsoft Store puis relance Installer.cmd."
        )
    subprocess.run(
        ["winget", "install", "--exact", "--source", "winget", "--id", name], check=True
    )


def java():
    paths = [Path(os.getenv("JAVA_HOME", ""))]
    for base in (
        Path(os.environ["ProgramFiles"]),
        Path(os.environ["LOCALAPPDATA"]) / "Programs",
    ):
        paths.extend(sorted((base / "Microsoft").glob("jdk-21*"), reverse=True))
    for root in paths:
        if (root / "bin/java.exe").is_file():
            os.environ["JAVA_HOME"] = str(root.resolve())
            return True
    program = shutil.which("java.exe")
    if program:
        ver = subprocess.run([program, "-version"], capture_output=True, text=True)
        match = re.search(r'version "(\d+)', ver.stderr)
        if match and int(match.group(1)) >= 17:
            os.environ.pop("JAVA_HOME", None)
            return True
    return False


def main():
    if sys.platform != "win32":
        raise ValueError("Windows x64 requis.")
    if not java():
        winget("Microsoft.OpenJDK.21")
        if not java():
            raise ValueError(
                "Rouvre la session Windows puis relance Installer.cmd pour détecter Java."
            )
    try:
        live.binary()
    except ValueError:
        winget("Genymobile.scrcpy")
        live.binary()
    tools()
    install = manager.with_name("sdkmanager.bat")
    packages = []
    if not adb.exists():
        packages.append("platform-tools")
    if not emu.exists():
        packages.append("emulator")
    if not images():
        packages.append("system-images;android-35;google_apis;x86_64")
    if packages:
        print("Lis les licences Google et valide les composants souhaités.", flush=True)
        subprocess.run([str(install), "--sdk_root=" + str(sdk), *packages], check=True)
    if not (adb.exists() and emu.exists() and images()):
        raise ValueError("SDK incomplet. Vérifie les licences et la connexion.")
    if subprocess.run([str(emu), "-accel-check"]).returncode:
        print(
            "Vérifie SVM et Plateforme de l’hyperviseur Windows. Redémarrage possible."
        )
    if not run(emu, "-list-avds").strip():
        print("Création du premier appareil local Nexus_01")
        run(
            manager,
            "create",
            "avd",
            "-n",
            "Nexus_01",
            "-k",
            images()[0],
            "-d",
            "pixel_5",
        )
    subprocess.run([sys.executable, "server.py"], check=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Arrêt demandé.")
    except Exception as e:
        print("Installation interrompue :", e)
        print("Consulte LIRE-MOI.txt puis relance Installer.cmd.")
        sys.exit(1)
