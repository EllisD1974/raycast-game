"""The editor's Open button: showing the texture sheet in the atlas in another program, picked once per person."""
import json
import os
import shutil
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import atlas
import map_editor
import openwith
import sheets
from mapfile import Level, save_level

PAINTER = ("Painter", "C:/Programs/painter.exe")


@pytest.fixture
def ed(tmp_path, monkeypatch):
    """An editor remembering its settings in a file of the test's own, with one image editor 'installed'."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "maps").mkdir()
    shutil.copy(atlas.ATLAS_PATH, tmp_path / "assets" / "textures.png")
    monkeypatch.setattr(atlas, "ATLAS_PATH", str(tmp_path / "assets" / "textures.png"))
    monkeypatch.setattr(openwith, "known_editors", lambda: (PAINTER,))
    monkeypatch.setattr(openwith, "usable", lambda app: not app or app in (PAINTER[1], "D:/tools/pixels.exe"))
    opened = []
    monkeypatch.setattr(openwith, "open_file", lambda path, app="": opened.append((path, app)))
    pygame.init()
    pygame.display.set_mode((1600, 900), pygame.RESIZABLE)
    path = tmp_path / "maps" / "m.json"
    save_level(str(path), Level.blank(10, 8))
    editor = map_editor.Editor(str(path), str(tmp_path / "editor.json"))
    editor.opened = opened
    yield editor
    pygame.quit()


def click(editor, pos, button=1):
    editor.on_mouse_down(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=button))
    editor.on_mouse_up(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=pos, button=button))


def key(editor, k, char="", mod=0):
    editor.on_key(pygame.event.Event(pygame.KEYDOWN, key=k, mod=mod, unicode=char))


def saved(editor):
    with open(editor.settings, encoding="utf-8") as f:
        return json.load(f)


def test_open_shows_the_sheet_in_the_atlas_with_the_system_default_at_first(ed):
    assert ed.sheet_app == ""
    click(ed, ed.sheet_bar_rects()[3].center)                       # Open
    assert ed.opened == [(atlas.ATLAS_PATH, "")]
    sheet = sheets.create_sheet("Stone", sheets.MAP, ed.path)
    ed.reload_textures()
    ed.show_sheet(sheet.slot)
    ed.open_sheet()
    assert ed.opened[-1] == (sheet.path, "")


def test_picking_a_program_keeps_it_for_this_person(ed, tmp_path):
    click(ed, ed.sheet_bar_rects()[4].center)                       # ...
    assert ed.open_with is not None
    ed.draw(pygame.display.get_surface())
    click(ed, ed.open_with_rects()["app0"].center)                  # the image editor found here
    click(ed, ed.open_with_rects()["ok"].center)
    assert ed.open_with is None and ed.sheet_app == PAINTER[1]
    assert saved(ed)["sheet_app"] == PAINTER[1]
    assert saved(ed)["last_map"] == os.path.abspath(ed.path)       # (the other setting stays)
    ed.open_sheet()
    assert ed.opened[-1] == (atlas.ATLAS_PATH, PAINTER[1])
    again = map_editor.Editor(ed.path, ed.settings)                 # next time the editor starts
    assert again.sheet_app == PAINTER[1]


def test_right_click_on_open_picks_the_program_too(ed):
    click(ed, ed.sheet_bar_rects()[3].center, button=3)
    assert ed.open_with is not None and ed.opened == []


def test_any_program_can_be_typed_or_dropped(ed):
    ed.start_open_with()
    for char in "D:/tools/pixels.exe":
        key(ed, 0, char)
    key(ed, pygame.K_RETURN)
    assert ed.sheet_app == "D:/tools/pixels.exe"
    ed.start_open_with()
    ed.handle_event(pygame.event.Event(pygame.DROPFILE, file=PAINTER[1]))
    assert ed.open_with["app"] == PAINTER[1]
    click(ed, ed.open_with_rects()["default"].center)               # back to the system's choice
    key(ed, pygame.K_RETURN)
    assert ed.sheet_app == "" and saved(ed)["sheet_app"] == ""


def test_a_program_that_is_not_there_is_refused(ed):
    ed.start_open_with()
    for char in "Z:/nothing.exe":
        key(ed, 0, char)
    key(ed, pygame.K_RETURN)
    assert ed.open_with is not None and ed.open_with["error"] and ed.sheet_app == ""
    ed.draw(pygame.display.get_surface())
    key(ed, pygame.K_ESCAPE)
    assert ed.open_with is None and "sheet_app" not in saved(ed)


def test_without_a_settings_file_the_choice_lasts_the_session(tmp_path, monkeypatch):
    monkeypatch.setattr(openwith, "usable", lambda app: True)
    pygame.init()
    pygame.display.set_mode((1600, 900))
    editor = map_editor.Editor(str(tmp_path / "m.json"))
    editor.start_open_with()
    editor.open_with["app"] = "x.exe"
    editor.finish_open_with()
    assert editor.sheet_app == "x.exe" and not os.path.exists(tmp_path / "editor.json")
    pygame.quit()


def test_open_file_starts_the_program_with_the_file(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(openwith.subprocess, "Popen", lambda args: started.append(args))
    picture = tmp_path / "s.png"
    picture.write_bytes(b"png")
    openwith.open_file(str(picture), "C:/paint.exe")
    assert started == [["C:/paint.exe", str(picture)]]
    with pytest.raises(OSError):
        openwith.open_file(str(tmp_path / "gone.png"), "C:/paint.exe")
    assert openwith.app_name("") == "the system default"
    assert openwith.app_name("C:/Programs/GIMP/bin/gimp-2.10.exe") == "gimp-2.10"
