"""Opening a file (a texture sheet) in another program: the one the person picked, or the system's own choice.

The map editor's Open button uses this; which program to use is the person's own setting (see map_editor's
editor settings), chosen from the image editors found here (known_editors) or any program's path.
"""
import functools
import glob
import os
import shutil
import subprocess
import sys

# (name, places it is installed) per platform; a place may be a glob pattern or, on Linux, a command on the PATH
WINDOWS_EDITORS = (
    ("Paint", (r"%WINDIR%\System32\mspaint.exe",)),
    ("Paint.NET", (r"%ProgramFiles%\paint.net\paintdotnet.exe", r"%LOCALAPPDATA%\Programs\paint.net\paintdotnet.exe")),
    ("GIMP", (r"%ProgramFiles%\GIMP*\bin\gimp-*.exe", r"%LOCALAPPDATA%\Programs\GIMP*\bin\gimp-*.exe")),
    ("Krita", (r"%ProgramFiles%\Krita*\bin\krita.exe",)),
    ("Aseprite", (r"%ProgramFiles%\Aseprite\Aseprite.exe",
                  r"%ProgramFiles(x86)%\Steam\steamapps\common\Aseprite\Aseprite.exe")),
    ("Photoshop", (r"%ProgramFiles%\Adobe\Adobe Photoshop*\Photoshop.exe",)),
)
MAC_EDITORS = (
    ("Preview", ("/System/Applications/Preview.app", "/Applications/Preview.app")),
    ("GIMP", ("/Applications/GIMP*.app",)),
    ("Krita", ("/Applications/krita.app", "/Applications/Krita.app")),
    ("Aseprite", ("/Applications/Aseprite.app",)),
    ("Pixelmator Pro", ("/Applications/Pixelmator Pro.app",)),
    ("Photoshop", ("/Applications/Adobe Photoshop*/Adobe Photoshop*.app",)),
)
WINDOWS_APP_PATHS = {"Paint": "mspaint.exe", "Paint.NET": "paintdotnet.exe", "Krita": "krita.exe",
                     "Aseprite": "Aseprite.exe", "Photoshop": "Photoshop.exe"}     # their names in Windows' App Paths
LINUX_EDITORS = (("GIMP", ("gimp",)), ("Krita", ("krita",)), ("Aseprite", ("aseprite",)), ("Pinta", ("pinta",)))


@functools.lru_cache(maxsize=None)
def known_editors():
    """[(name, path)] of the image editors installed here (from a short list of well-known ones), looked for once."""
    found = []
    if sys.platform == "win32":
        table = WINDOWS_EDITORS
    elif sys.platform == "darwin":
        table = MAC_EDITORS
    else:
        table = LINUX_EDITORS
    for name, places in table:
        registered = sys.platform == "win32" and app_path(WINDOWS_APP_PATHS.get(name, ""))
        if registered:                                      # (installed anywhere, such as another drive)
            found.append((name, registered))
            continue
        for place in places:
            if sys.platform.startswith("linux"):
                hits = [shutil.which(place)] if shutil.which(place) else []
            else:
                pattern = os.path.expandvars(place)
                hits = sorted(glob.glob(pattern)) if "%" not in pattern else []     # (a variable not set here)
            if hits:
                found.append((name, hits[-1]))              # (the newest version, when there are several)
                break
    return tuple(found)


def app_path(exe):
    """Where Windows' App Paths (the registry) says the program `exe` is installed, or ""."""
    if not exe:
        return ""
    import winreg
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as key:
                path = os.path.expandvars(str(winreg.QueryValue(key, None))).strip('"')
        except OSError:
            continue
        if os.path.isfile(path):
            return path
    return ""


def app_name(app):
    """What to call the program at `app` ("" is the system's choice)."""
    if not app:
        return "the system default"
    known = {os.path.normcase(path): name for name, path in known_editors()}
    if os.path.normcase(app) in known:
        return known[os.path.normcase(app)]
    return os.path.splitext(os.path.basename(app.rstrip("/\\")))[0] or app


def usable(app):
    """True if `app` names a program that is there ("" is the system's choice, always usable)."""
    return not app or os.path.exists(app) or bool(shutil.which(app))


def open_file(path, app=""):
    """Open the file at `path` in the program at `app`, or as the system opens such files. Returns at once (the
    program carries on by itself); raises OSError if it cannot be started."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"{os.path.basename(path)} is not there")
    if app:
        if sys.platform == "darwin" and app.endswith(".app"):
            subprocess.Popen(["open", "-a", app, path])
        else:
            subprocess.Popen([app, path])
    elif sys.platform == "win32":
        os.startfile(path)                                  # noqa: S606 (what Explorer would open it with)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
