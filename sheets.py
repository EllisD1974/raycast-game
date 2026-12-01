"""Texture sheets: the pictures of 32x32 tiles that walls, floors, items and everything else are drawn with.

The main sheet is assets/textures.png. More sheets can be made in the map editor, each with a name and marked
either global or for one map:
  global    every map can use it. Its picture is in assets/sheets/ and it is listed in assets/texture_sheets.json,
            which also lists the main sheet (always global).
  map       only the map it was made for uses it. Its picture is in the <map name>_textures folder next to the map
            file, and it is listed in that folder's sheets.json.

A sheet holds up to SHEET_TILES tiles (16 x 16, 512 x 512 pixels; a smaller picture leaves the rest empty, a bigger
one is cut to that). A new sheet's tiles show the magenta/black "missing texture" checker, as textures.png's unused
ones do, until they are drawn on. Each sheet has a slot, which fixes its tiles' ids for good: slot s holds the atlas indices
s * SHEET_TILES up to s * SHEET_TILES + SHEET_TILES - 1 (map ids one more), so making, renaming or removing one sheet
never moves another's tiles. The main sheet is slot 0. A map sheet in the slot of a global sheet takes its place in
that map.

The sheets a map is drawn with are put together into one atlas picture, each in its slot's band of rows (compose),
and that is what the game, the renderer and the players who join a game use, as they used textures.png alone.
"""
import io
import json
import os
import re
from dataclasses import dataclass

import pygame

import atlas
from make_atlas import missing
from constants import ATLAS_COLUMNS, MAX_SHEETS, MAX_TILE, SHEET_TILES, TILE  # noqa: F401 (MAX_TILE: for importers)

SHEET_ROWS = SHEET_TILES // ATLAS_COLUMNS       # rows of tiles in a sheet
SHEET_SIZE = (ATLAS_COLUMNS * TILE, SHEET_ROWS * TILE)     # a sheet's picture in pixels (512 x 512)
MAX_SHEET_NAME = 24                             # characters in a sheet's name
GLOBAL, MAP = "global", "map"                   # where a sheet can be used: every map, or one map
SCOPE_LABELS = {GLOBAL: "global", MAP: "this map"}
LIST_FILE = "texture_sheets.json"               # in assets/: the global sheets
MAP_LIST_FILE = "sheets.json"                   # in a map's <name>_textures folder: its own sheets
GLOBAL_FOLDER = "sheets"                        # in assets/: the global sheets' pictures (not the main sheet's)
MAIN_NAME = "Main"


class SheetError(ValueError):
    """Why a sheet cannot be made or changed (said to the person editing)."""


@dataclass
class Sheet:
    name: str
    file: str                   # its picture, relative to `folder`
    slot: int
    scope: str                  # GLOBAL or MAP
    folder: str = ""            # the folder its list file is in (not saved)

    @property
    def path(self):
        return os.path.join(self.folder, self.file)

    @property
    def first(self):
        """The atlas index of the sheet's first tile (its map id is one more)."""
        return self.slot * SHEET_TILES

    @property
    def main(self):
        return self.slot == 0

    def label(self):
        return f"{self.name} ({SCOPE_LABELS[self.scope]})"

    def to_dict(self):
        return {"name": self.name, "file": self.file.replace(os.sep, "/"), "slot": self.slot, "scope": self.scope}


def slot_of(index):
    """The slot of the sheet that holds atlas index `index`."""
    return max(0, index) // SHEET_TILES


# ------------------------------------------------------------------ where things are

def assets_folder():
    return os.path.dirname(atlas.ATLAS_PATH)    # (read each time: tests point it somewhere else)


def global_list_path():
    return os.path.join(assets_folder(), LIST_FILE)


def map_folder(map_path):
    """The folder of a map's own sheets: <map name>_textures next to the map file."""
    stem = os.path.splitext(os.path.basename(map_path))[0]
    return os.path.join(os.path.dirname(os.path.abspath(map_path)), stem + "_textures")


def map_list_path(map_path):
    return os.path.join(map_folder(map_path), MAP_LIST_FILE)


# ------------------------------------------------------------------ reading and writing the lists

def read_list(path, scope):
    """The sheets listed in the file at `path`, marked `scope`. A file that is missing or cannot be read lists none;
    entries that make no sense, or repeat a slot, are left out."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    entries = data.get("sheets", []) if isinstance(data, dict) else []
    folder, sheets, slots = os.path.dirname(path), [], set()
    for entry in entries if isinstance(entries, list) else []:
        try:
            name = str(entry.get("name", "")).strip()[:MAX_SHEET_NAME]
            file = str(entry["file"]).replace("/", os.sep)
            slot = int(entry["slot"])
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if not file or os.path.isabs(file) or not 0 <= slot < MAX_SHEETS or slot in slots:
            continue
        slots.add(slot)
        sheets.append(Sheet(name or os.path.splitext(os.path.basename(file))[0], file, slot, scope, folder))
    return sheets


def write_list(path, sheets):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = "{\n  \"sheets\": [\n" + ",\n".join("    " + json.dumps(s.to_dict()) for s in
                                               sorted(sheets, key=lambda s: s.slot)) + "\n  ]\n}\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def main_sheet():
    return Sheet(MAIN_NAME, os.path.basename(atlas.ATLAS_PATH), 0, GLOBAL, assets_folder())


def global_sheets():
    """The global sheets, by slot. The main sheet (textures.png, slot 0) is always the first, and always global."""
    listed = read_list(global_list_path(), GLOBAL)
    main = main_sheet()
    for sheet in listed:
        if sheet.slot == 0:
            main.name = sheet.name              # (its name may be changed; its picture and scope may not)
    return [main] + sorted((s for s in listed if s.slot != 0), key=lambda s: s.slot)


def map_sheets(map_path):
    """The sheets of the map at `map_path` (none without a path), by slot. None of them can take the main sheet's."""
    if not map_path:
        return []
    return sorted((s for s in read_list(map_list_path(map_path), MAP) if s.slot != 0), key=lambda s: s.slot)


def sheets_for(map_path):
    """Every sheet the map at `map_path` is drawn with, by slot: the global ones, and its own (which take the place of
    a global one in the same slot)."""
    by_slot = {s.slot: s for s in global_sheets()}
    by_slot.update({s.slot: s for s in map_sheets(map_path)})
    return [by_slot[slot] for slot in sorted(by_slot)]


def watched_files(map_path):
    """Every file the textures of the map at `map_path` are read from: the lists and the sheets' pictures."""
    files = [global_list_path()] + ([map_list_path(map_path)] if map_path else [])
    return files + [s.path for s in sheets_for(map_path)]


# ------------------------------------------------------------------ the atlas

def _load(path):
    picture = pygame.image.load(path)
    return picture.convert_alpha() if pygame.display.get_surface() else picture.convert(32, pygame.SRCALPHA)


def compose(sheets):
    """One atlas picture holding every sheet in its slot's band of rows (bands with no sheet are empty, as is what a
    sheet does not fill). The main sheet must be readable; another that is not is left empty."""
    height = (max(s.slot for s in sheets) + 1) * SHEET_SIZE[1] if sheets else SHEET_SIZE[1]
    picture = pygame.Surface((SHEET_SIZE[0], height), pygame.SRCALPHA)
    picture.fill((0, 0, 0, 0))
    for sheet in sheets:
        try:
            image = _load(sheet.path)
        except (pygame.error, OSError, FileNotFoundError):
            if sheet.main:
                raise
            print(f"texture sheet {sheet.name!r} could not be read from {sheet.path}: left empty")
            continue
        band = pygame.Rect(0, sheet.slot * SHEET_SIZE[1], *SHEET_SIZE)
        picture.set_clip(band)
        picture.blit(image, band.topleft)
        picture.set_clip(None)
    return picture


def composed_png(map_path):
    """The atlas for the map at `map_path` (see compose), as PNG bytes: what Graphics.load and joiners take."""
    out = io.BytesIO()
    pygame.image.save(compose(sheets_for(map_path)), out, "atlas.png")
    return out.getvalue()


# ------------------------------------------------------------------ making and changing sheets

def _other_map_lists(folders, skip=None):
    """The list files of every map's sheets in `folders` (but the one at `skip`)."""
    found = set()
    for folder in folders:
        try:
            entries = os.listdir(folder)
        except OSError:
            continue
        for entry in entries:
            path = os.path.join(folder, entry, MAP_LIST_FILE)
            if entry.endswith("_textures") and os.path.isfile(path):
                found.add(os.path.normcase(os.path.abspath(path)))
    if skip:
        found.discard(os.path.normcase(os.path.abspath(skip)))
    return sorted(found)


def used_slots(scope, map_path, map_folders=()):
    """The slots a new sheet of `scope` must not take. A global sheet keeps clear of every global sheet and every map's
    own (those of the maps in `map_folders` and this one), so no map has two sheets in one slot; a map sheet only of
    the global ones and the map's own."""
    used = {s.slot for s in global_sheets()} | {s.slot for s in map_sheets(map_path)}
    if scope == GLOBAL:
        used |= _slots_elsewhere(map_path, map_folders)
    return used


def free_slot(scope, map_path, map_folders=()):
    used = used_slots(scope, map_path, map_folders)
    slot = next((s for s in range(1, MAX_SHEETS) if s not in used), None)
    if slot is None:
        raise SheetError(f"There is no room for another sheet (at most {MAX_SHEETS - 1} besides the main one)")
    return slot


def check_name(name, map_path, skip=None):
    """The name, tidied; raises SheetError if it is empty or another sheet of the map already has it."""
    name = name.strip()[:MAX_SHEET_NAME]
    if not name:
        raise SheetError("Type a name for the sheet")
    if any(s.name.lower() == name.lower() and (skip is None or s.slot != skip.slot)
           for s in sheets_for(map_path)):
        raise SheetError(f"There is already a sheet called {name}")
    return name


def _file_name(name, folder):
    """A file name for a sheet called `name` that no file in `folder` has yet."""
    stem = re.sub(r"[^a-z0-9_-]+", "_", name.lower()).strip("_") or "sheet"
    file, n = stem + ".png", 2
    while os.path.exists(os.path.join(folder, file)):
        file, n = f"{stem}_{n}.png", n + 1
    return file


def _list_for(scope, map_path):
    if scope == GLOBAL:
        return global_list_path(), global_sheets()
    if not map_path:
        raise SheetError("Save the map first: its own sheets are kept next to it")
    return map_list_path(map_path), map_sheets(map_path)


def _save_list(scope, map_path, sheets):
    path, _ = _list_for(scope, map_path)
    write_list(path, sheets)


def create_sheet(name, scope, map_path, source=None, map_folders=()):
    """Make a sheet called `name`, global or for the map at `map_path`: every tile the magenta/black "missing texture"
    checker, or a copy of the picture at `source` (cut to a sheet's size, the tiles it does not reach the checker). Returns the new Sheet; raises SheetError (or pygame.error / OSError for a
    picture that cannot be read or written)."""
    name = check_name(name, map_path)
    list_path, sheets = _list_for(scope, map_path)
    slot = free_slot(scope, map_path, map_folders)
    picture = unused_sheet()
    if source:
        image = _load(source)
        if image.get_width() < TILE or image.get_height() < TILE:
            raise SheetError(f"{os.path.basename(source)} is smaller than one {TILE}x{TILE} tile")
        covered = (-(-image.get_width() // TILE) * TILE, -(-image.get_height() // TILE) * TILE)  # (whole tiles)
        picture.fill((0, 0, 0, 0), ((0, 0), covered))   # (the picture's own see-through pixels stay see-through)
        picture.blit(image, (0, 0))
    folder = os.path.dirname(list_path) if scope == MAP else os.path.join(assets_folder(), GLOBAL_FOLDER)
    os.makedirs(folder, exist_ok=True)
    file = _file_name(name, folder)
    pygame.image.save(picture, os.path.join(folder, file))
    sheet = Sheet(name, os.path.relpath(os.path.join(folder, file), os.path.dirname(list_path)), slot, scope,
                  os.path.dirname(list_path))
    _save_list(scope, map_path, sheets + [sheet])
    return sheet


def unused_sheet():
    """A sheet's picture with every tile the magenta/black checker textures.png shows in its unused slots."""
    picture = pygame.Surface(SHEET_SIZE, pygame.SRCALPHA)
    tile = missing()
    for y in range(0, SHEET_SIZE[1], TILE):
        for x in range(0, SHEET_SIZE[0], TILE):
            picture.blit(tile, (x, y))
    return picture


def _find(sheet, sheets):
    return next((s for s in sheets if s.slot == sheet.slot), None)


def rename_sheet(sheet, name, map_path):
    name = check_name(name, map_path, skip=sheet)
    _, sheets = _list_for(sheet.scope, map_path)
    listed = _find(sheet, sheets)
    if listed is None:
        raise SheetError(f"{sheet.name} is no longer listed")
    listed.name = sheet.name = name
    _save_list(sheet.scope, map_path, sheets)
    return sheet


def set_scope(sheet, scope, map_path, map_folders=()):
    """Make a sheet global or the map's own, moving its picture to the other folder. Its slot (so its tiles' ids)
    stays, so this is refused when that slot is taken where it is going. The main sheet is always global."""
    if scope == sheet.scope:
        return sheet
    if sheet.main:
        raise SheetError("The main sheet is always global")
    if scope == GLOBAL:
        if any(s.slot == sheet.slot for s in global_sheets()):
            raise SheetError(f"A global sheet is already in slot {sheet.slot}")
        if sheet.slot in _slots_elsewhere(map_path, map_folders):
            raise SheetError(f"Another map has a sheet in slot {sheet.slot}: {sheet.name} cannot become global")
    elif any(s.slot == sheet.slot for s in map_sheets(map_path)):
        raise SheetError(f"This map already has a sheet in slot {sheet.slot}")
    _, old_sheets = _list_for(sheet.scope, map_path)
    new_path, new_sheets = _list_for(scope, map_path)
    folder = os.path.dirname(new_path) if scope == MAP else os.path.join(assets_folder(), GLOBAL_FOLDER)
    os.makedirs(folder, exist_ok=True)
    file = _file_name(os.path.splitext(os.path.basename(sheet.file))[0], folder)
    target = os.path.join(folder, file)
    os.replace(sheet.path, target)
    moved = Sheet(sheet.name, os.path.relpath(target, os.path.dirname(new_path)), sheet.slot, scope,
                  os.path.dirname(new_path))
    _save_list(scope, map_path, new_sheets + [moved])
    _save_list(sheet.scope, map_path, [s for s in old_sheets if s.slot != sheet.slot])
    return moved


def _slots_elsewhere(map_path, map_folders):
    folders = set(map_folders) | ({os.path.dirname(os.path.abspath(map_path))} if map_path else set())
    skip = map_list_path(map_path) if map_path else None
    return {s.slot for path in _other_map_lists(folders, skip) for s in read_list(path, MAP)}


def remove_sheet(sheet, map_path):
    """Take a sheet off its list (its picture stays on disk). Its tiles show as empty where they were used."""
    if sheet.main:
        raise SheetError("The main sheet cannot be removed")
    _, sheets = _list_for(sheet.scope, map_path)
    _save_list(sheet.scope, map_path, [s for s in sheets if s.slot != sheet.slot])
