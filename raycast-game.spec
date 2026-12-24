# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe: builds the game and the map editor as two programs in one folder (dist/BOP/).

    uv run pyinstaller raycast-game.spec --noconfirm

dist/BOP/BOP.exe       the game          (BOP.exe --map maps/other.json, --host ..., --join ...)
dist/BOP/BOPEditor.exe the map editor    (its "Play" button starts BOP.exe next to it)

On Linux the same command makes dist/BOP/BOP and BOPEditor (no .exe), with libsteam_api.so in place
of steam_api64.dll. PyInstaller cannot cross-build: the Linux build is made on Linux (.github/workflows/build-linux.yml).

The folder carries the pictures in assets/ (textures.png, the global texture sheets, character.png and the enemies'
sprite sheets, and those baked from 3D models in assets/baked/ with their layouts), the sound effects (assets/sounds/*.wav; not their sfxr settings, which only make_sounds.py reads) and the maps (with their own texture sheets)
next to the programs' own files. The renderer's numba source files are
included too: numba compiles from them (and caches the result) when the program starts.

The version the programs show (version.py) is put in version.txt beside them: RAYCAST_VERSION when it is set (the Build
workflow and `uv run build` set it), otherwise the dev version worked out from the git tags.
"""
import glob
import os
import sys

root = os.path.abspath(SPECPATH)
sys.path.insert(0, root)
import version

build_version = os.environ.get("RAYCAST_VERSION") or version.dev_version()
version_file = os.path.join(root, "build", version.VERSION_FILE)
os.makedirs(os.path.dirname(version_file), exist_ok=True)
with open(version_file, "w", encoding="utf-8") as f:
    f.write(build_version + "\n")
print(f"Building version {build_version}")

datas = [
    (version_file, "."),
] + [(path, "assets") for path in glob.glob(os.path.join(root, "assets", "*.png"))]   # atlas, character, enemy sheets
datas += [(path, "assets") for path in glob.glob(os.path.join(root, "assets", "*.json"))]   # texture_sheets.json, sheet layouts
datas += [(path, os.path.join("assets", "baked")) for path in glob.glob(os.path.join(root, "assets", "baked", "*.png"))
          + glob.glob(os.path.join(root, "assets", "baked", "*.json"))]       # sheets baked from 3D models, their layouts
datas += [(path, os.path.join("assets", "sheets")) for path in glob.glob(os.path.join(root, "assets", "sheets", "*.png"))]
datas += [(path, os.path.join("assets", "sounds")) for path in glob.glob(os.path.join(root, "assets", "sounds", "*.wav"))]
datas += [(path, "maps") for path in glob.glob(os.path.join(root, "maps", "*.json"))]    # (not maps/tests: made for testing)
for folder in glob.glob(os.path.join(root, "maps", "*_textures")):                       # the maps' own texture sheets
    datas += [(path, os.path.join("maps", os.path.basename(folder))) for path in glob.glob(os.path.join(folder, "*"))]
for source in ("raykernel.py", "raypitch.py", "raylight.py"):     # numba reads these to compile and cache the renderer
    datas.append((os.path.join(root, source), "."))
binaries = []
steam_api = os.path.join(root, "steamworks", *({"win32": ("win64", "steam_api64.dll")}.get(sys.platform)
                                              or ("linux64", "libsteam_api.so")))   # for playing over Steam (steamworks/README.md)
if os.path.exists(steam_api):
    binaries.append((steam_api, "."))

analysis_options = dict(
    pathex=[root],
    datas=datas,
    binaries=binaries,
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[os.path.join(root, "packaging", "pyi_rth_numba.py")],
    excludes=["tkinter", "pytest", "matplotlib", "scipy", "pandas", "IPython"],
    noarchive=False,
)

game = Analysis([os.path.join(root, "main.py")], **analysis_options)
editor = Analysis([os.path.join(root, "map_editor.py")], **analysis_options)
MERGE((game, "main", "BOP"), (editor, "map_editor", "BOPEditor"))

game_pyz = PYZ(game.pure)
editor_pyz = PYZ(editor.pure)

game_exe = EXE(game_pyz, game.scripts, [], exclude_binaries=True, name="BOP", console=False, upx=False)
editor_exe = EXE(editor_pyz, editor.scripts, [], exclude_binaries=True, name="BOPEditor", console=False, upx=False)

COLLECT(game_exe, game.binaries, game.datas,
        editor_exe, editor.binaries, editor.datas,
        strip=False, upx=False, name="BOP")
