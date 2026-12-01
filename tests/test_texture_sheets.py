"""Texture sheets: more pictures of tiles besides textures.png, global or one map's own (sheets.py), made in the editor."""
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
import sheets
from mapfile import Gun, Level, parse_level, save_level

REAL_ATLAS = atlas.ATLAS_PATH                                # the user's file: only ever read


@pytest.fixture
def assets(tmp_path, monkeypatch):
    """A private assets folder holding a copy of textures.png, and a maps folder beside it."""
    folder = tmp_path / "assets"
    folder.mkdir()
    (tmp_path / "maps").mkdir()
    shutil.copy(REAL_ATLAS, folder / "textures.png")
    monkeypatch.setattr(atlas, "ATLAS_PATH", str(folder / "textures.png"))
    monkeypatch.setattr(map_editor, "MAP_PATH", str(tmp_path / "maps" / "map.json"))
    pygame.init()
    pygame.display.set_mode((1600, 900), pygame.RESIZABLE)
    yield tmp_path
    pygame.quit()


def picture(path, color, size=(64, 32)):
    image = pygame.Surface(size, pygame.SRCALPHA)
    image.fill(color)
    pygame.image.save(image, str(path))
    return str(path)


def key(editor, k, char=""):
    editor.on_key(pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode=char))


def type_text(editor, text):
    for char in text:
        key(editor, 0, char)


def test_the_main_sheet_is_global_in_slot_0(assets):
    (main,) = sheets.global_sheets()
    assert (main.name, main.slot, main.scope, main.path) == ("Main", 0, sheets.GLOBAL, atlas.ATLAS_PATH)
    assert main.main and main.label() == "Main (global)"
    assert sheets.sheets_for(str(assets / "maps" / "a.json")) == [main]


def test_the_list_in_the_repository_marks_the_main_sheet_global():
    with open(os.path.join(os.path.dirname(REAL_ATLAS), sheets.LIST_FILE), encoding="utf-8") as f:
        listed = json.load(f)["sheets"]
    assert {"name": "Main", "file": "textures.png", "slot": 0, "scope": "global"} in listed


def test_a_map_sheet_goes_next_to_the_map_and_takes_the_next_slot(assets):
    map_path = str(assets / "maps" / "castle.json")
    sheet = sheets.create_sheet("Stone", sheets.MAP, map_path, picture(assets / "stone.png", (10, 20, 30, 255)))
    assert (sheet.slot, sheet.scope, sheet.first) == (1, sheets.MAP, 256)
    assert sheet.path == str(assets / "maps" / "castle_textures" / "stone.png")
    assert pygame.image.load(sheet.path).get_size() == sheets.SHEET_SIZE
    assert [s.name for s in sheets.sheets_for(map_path)] == ["Main", "Stone"]
    assert sheets.sheets_for(str(assets / "maps" / "other.json"))[-1].name == "Main"     # (only castle has it)
    with open(sheets.map_list_path(map_path), encoding="utf-8") as f:
        assert json.load(f)["sheets"] == [{"name": "Stone", "file": "stone.png", "slot": 1, "scope": "map"}]


def test_the_atlas_puts_each_sheet_in_its_slot(assets):
    map_path = str(assets / "maps" / "castle.json")
    sheets.create_sheet("Stone", sheets.MAP, map_path, picture(assets / "stone.png", (10, 20, 30, 255)))
    tiles = atlas.unpack_atlas(sheets.composed_png(map_path))
    assert len(tiles) == 2 * sheets.SHEET_TILES
    assert tuple(tiles[256].get_at((5, 5))) == (10, 20, 30, 255)    # its first two tiles: the picture
    assert tuple(tiles[257].get_at((5, 5))) == (10, 20, 30, 255)
    assert tiles[258].get_at((5, 5)) == (255, 0, 255, 255)          # the rest of it: the unused tiles' checker
    assert tiles[258].get_at((20, 5)) == (0, 0, 0, 255)
    main = atlas.unpack_atlas(atlas.ATLAS_PATH)
    assert tiles[3].get_at((7, 7)) == main[3].get_at((7, 7))        # the main sheet's tiles keep their ids


def test_a_global_sheet_keeps_clear_of_every_maps_slots(assets):
    one, two = str(assets / "maps" / "one.json"), str(assets / "maps" / "two.json")
    sheets.create_sheet("Ones", sheets.MAP, one)
    sheets.create_sheet("More ones", sheets.MAP, one)                 # slots 1 and 2 in map one
    assert sheets.create_sheet("Twos", sheets.MAP, two).slot == 1     # (maps never draw each other's sheets)
    shared = sheets.create_sheet("Shared", sheets.GLOBAL, two)
    assert shared.slot == 3
    assert shared.path == os.path.join(os.path.dirname(atlas.ATLAS_PATH), "sheets", "shared.png")
    assert [s.name for s in sheets.sheets_for(one)] == ["Main", "Ones", "More ones", "Shared"]
    assert sheets.create_sheet("Next", sheets.MAP, one).slot == 4
    with open(sheets.global_list_path(), encoding="utf-8") as f:
        listed = json.load(f)["sheets"]
    assert listed[0] == {"name": "Main", "file": "textures.png", "slot": 0, "scope": "global"}
    assert listed[1] == {"name": "Shared", "file": "sheets/shared.png", "slot": 3, "scope": "global"}


def test_names_must_be_given_and_new(assets):
    map_path = str(assets / "maps" / "a.json")
    with pytest.raises(sheets.SheetError):
        sheets.create_sheet("  ", sheets.MAP, map_path)
    with pytest.raises(sheets.SheetError):
        sheets.create_sheet("main", sheets.MAP, map_path)
    sheet = sheets.create_sheet("Wood", sheets.MAP, map_path)
    sheets.rename_sheet(sheet, "Planks", map_path)
    assert [s.name for s in sheets.map_sheets(map_path)] == ["Planks"]


def test_a_sheet_can_change_between_global_and_one_map(assets):
    one, two = str(assets / "maps" / "one.json"), str(assets / "maps" / "two.json")
    sheet = sheets.create_sheet("Wood", sheets.MAP, one, picture(assets / "w.png", (90, 60, 30, 255)))
    made_global = sheets.set_scope(sheet, sheets.GLOBAL, one)
    assert made_global.scope == sheets.GLOBAL and made_global.slot == 1 and os.path.exists(made_global.path)
    assert not os.path.exists(sheet.path) and sheets.map_sheets(one) == []
    assert [s.name for s in sheets.sheets_for(two)] == ["Main", "Wood"]
    back = sheets.set_scope(made_global, sheets.MAP, two)
    assert [s.name for s in sheets.sheets_for(one)] == ["Main"]
    assert [s.name for s in sheets.sheets_for(two)] == ["Main", "Wood"]
    assert tuple(pygame.image.load(back.path).get_at((1, 1))) == (90, 60, 30, 255)


def test_a_map_sheet_cannot_become_global_over_another_maps_slot(assets):
    one, two = str(assets / "maps" / "one.json"), str(assets / "maps" / "two.json")
    sheet = sheets.create_sheet("Ones", sheets.MAP, one)
    sheets.create_sheet("Twos", sheets.MAP, two)                      # also slot 1
    with pytest.raises(sheets.SheetError):
        sheets.set_scope(sheet, sheets.GLOBAL, one)


def test_the_main_sheet_stays_global_and_listed(assets):
    main = sheets.global_sheets()[0]
    with pytest.raises(sheets.SheetError):
        sheets.set_scope(main, sheets.MAP, str(assets / "maps" / "a.json"))
    with pytest.raises(sheets.SheetError):
        sheets.remove_sheet(main, str(assets / "maps" / "a.json"))


def test_removing_a_sheet_keeps_its_picture(assets):
    map_path = str(assets / "maps" / "a.json")
    sheet = sheets.create_sheet("Wood", sheets.MAP, map_path)
    sheets.remove_sheet(sheet, map_path)
    assert sheets.map_sheets(map_path) == [] and os.path.exists(sheet.path)


def test_tiles_on_later_sheets_survive_saving_and_loading(assets):
    level = Level.blank(6, 6)
    level.grids["walls"][2][2] = 300
    level.guns.append(Gun(name="Laser", tile=290, held_tile=300))
    path = str(assets / "maps" / "a.json")
    save_level(path, level)
    with open(path, encoding="utf-8") as f:
        loaded = parse_level(json.load(f))
    assert loaded.grids["walls"][2][2] == 300
    assert (loaded.guns[0].tile, loaded.guns[0].held_tile) == (290, 300)


# ------------------------------------------------------------------ the editor

@pytest.fixture
def ed(assets):
    path = assets / "maps" / "m.json"
    save_level(str(path), Level.blank(12, 10))
    editor = map_editor.Editor(str(path))
    return editor


def test_the_editor_makes_a_sheet_and_shows_it(ed, assets):
    assert ed.sheet_bar_click(ed.sheet_bar_rects()[1].center)      # New
    assert ed.sheet_dialog["scope"] == sheets.MAP                   # (this map's own unless asked)
    for _ in range(len(ed.sheet_dialog["name"])):
        key(ed, pygame.K_BACKSPACE)
    type_text(ed, "Bricks")
    key(ed, pygame.K_TAB)                                           # every map
    key(ed, pygame.K_RETURN)
    assert ed.sheet_dialog is None
    assert [s.label() for s in ed.sheets] == ["Main (global)", "Bricks (global)"]
    assert ed.sheet_slot == 1 and len(ed.tiles) == 2 * sheets.SHEET_TILES
    assert os.path.exists(os.path.join(os.path.dirname(atlas.ATLAS_PATH), "sheets", "bricks.png"))


def test_clicking_a_tile_on_another_sheet_paints_its_map_id(ed, assets):
    sheets.create_sheet("Stone", sheets.MAP, ed.path, picture(assets / "s.png", (200, 10, 10, 255)))
    ed.reload_textures()
    ed.show_sheet(1)
    rect = ed.atlas_rect()
    at = (rect.x + 32 + 5, rect.y + 5)                              # its second tile
    assert ed.tile_index_at(at) == 257
    ed.on_mouse_down(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=at, button=1))
    ed.on_mouse_up(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=at, button=1))
    assert ed.selection == {257} and ed.primary_id() == 258
    ed.layer, ed.tool = "walls", "paint"
    ed.paint_at(3, 3)
    assert ed.level.grids["walls"][3][3] == 258
    assert tuple(ed.tile_surface(257).get_at((2, 2)))[:3] == (200, 10, 10)


def test_the_sheet_list_switches_the_atlas(ed, assets):
    sheets.create_sheet("Stone", sheets.MAP, ed.path, picture(assets / "s.png", (1, 200, 1, 255)))
    ed.reload_textures()
    listing = ed.sheet_bar_rects()[0]
    ed.on_mouse_down(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=listing.center, button=1))
    assert ed.sheet_menu_open
    stone = next(rect for rect, _label, slot in ed.sheet_menu_items() if slot == 1)
    ed.on_mouse_down(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=stone.center, button=1))
    assert not ed.sheet_menu_open and ed.sheet_slot == 1
    assert tuple(ed.atlas_img.get_at((3, 3)))[:3] == (1, 200, 1)
    ed.draw(pygame.display.get_surface())                           # (draws, with the list closed or open)
    ed.sheet_menu_open = True
    ed.draw(pygame.display.get_surface())


def test_dropping_a_png_starts_a_sheet_from_it(ed, assets):
    source = picture(assets / "Lava rocks.png", (250, 120, 0, 255))
    ed.handle_event(pygame.event.Event(pygame.DROPFILE, file=source))
    assert ed.sheet_dialog["name"] == "Lava rocks" and ed.sheet_dialog["source"] == source
    ed.draw(pygame.display.get_surface())
    ed.sheet_dialog_click(ed.sheet_dialog_rects()["ok"].center)
    (made,) = sheets.map_sheets(ed.path)
    assert made.name == "Lava rocks" and ed.sheet_slot == made.slot
    assert tuple(ed.tiles[made.first].get_at((1, 1))) == (250, 120, 0, 255)


def test_the_edit_dialog_renames_changes_scope_and_removes(ed):
    sheets.create_sheet("Wood", sheets.MAP, ed.path)
    ed.reload_textures()
    ed.show_sheet(1)
    ed.sheet_bar_click(ed.sheet_bar_rects()[2].center)              # Edit
    key(ed, pygame.K_BACKSPACE)
    key(ed, pygame.K_BACKSPACE)
    type_text(ed, "rk")
    ed.sheet_dialog_click(ed.sheet_dialog_rects()[sheets.GLOBAL].center)
    ed.draw(pygame.display.get_surface())
    key(ed, pygame.K_RETURN)
    assert [s.label() for s in ed.sheets] == ["Main (global)", "Work (global)"]
    ed.start_sheet_dialog(ed.shown_sheet())
    remove = ed.sheet_dialog_rects()["remove"].center
    ed.sheet_dialog_click(remove)
    assert ed.sheet_dialog is not None                              # (asks first)
    ed.sheet_dialog_click(remove)
    assert ed.sheet_dialog is None and [s.name for s in ed.sheets] == ["Main"] and ed.sheet_slot == 0


def test_the_main_sheet_cannot_be_made_a_map_sheet_in_the_dialog(ed):
    ed.start_sheet_dialog(ed.shown_sheet())
    assert "remove" not in ed.sheet_dialog_rects()
    key(ed, pygame.K_TAB)
    assert ed.sheet_dialog["scope"] == sheets.GLOBAL and ed.sheet_dialog["error"]


def test_opening_another_map_loads_its_sheets(ed, assets):
    other = str(assets / "maps" / "other.json")
    save_level(other, Level.blank(8, 8))
    sheets.create_sheet("Theirs", sheets.MAP, other)
    ed.switch_to(other)
    assert [s.name for s in ed.sheets] == ["Main", "Theirs"]
    ed.show_sheet(1)
    ed.switch_to(str(assets / "maps" / "m.json"))
    assert [s.name for s in ed.sheets] == ["Main"] and ed.sheet_slot == 0


def test_the_editor_notices_a_sheet_changing_on_disk(ed, assets):
    sheet = sheets.create_sheet("Stone", sheets.MAP, ed.path)
    ed.watch_textures(now=1e12)                                     # (the list file changed: reloads)
    assert len(ed.tiles) == 2 * sheets.SHEET_TILES
    picture(sheet.path, (5, 6, 7, 255), sheets.SHEET_SIZE)
    stat = os.stat(sheet.path)
    os.utime(sheet.path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    ed.watch_textures(now=2e12)
    assert tuple(ed.tiles[sheet.first].get_at((1, 1))) == (5, 6, 7, 255)


def test_the_game_draws_a_map_with_its_sheets_and_watches_them(assets):
    import main
    map_path = str(assets / "maps" / "castle.json")
    save_level(map_path, Level.blank(6, 6))
    sheet = sheets.create_sheet("Stone", sheets.MAP, map_path, picture(assets / "s.png", (9, 99, 199, 255)))
    graphics = main.Graphics()
    png = graphics.load_map(map_path)                               # (what joiners are sent)
    assert len(graphics.tiles) == 2 * sheets.SHEET_TILES and graphics.character_tile == 2 * sheets.SHEET_TILES
    assert tuple(atlas.unpack_atlas(png)[sheet.first].get_at((3, 3))) == (9, 99, 199, 255)
    assert sheet.path in main.map_watcher(map_path).paths


def test_see_through_pixels_keep_their_color_and_alpha(assets):
    image = pygame.image.load(atlas.ATLAS_PATH).convert_alpha()
    image.fill((200, 100, 50, 90), (0, 0, 32, 32))                  # tile 0: glass
    pygame.image.save(image, atlas.ATLAS_PATH)
    map_path = str(assets / "maps" / "a.json")
    sheet = sheets.create_sheet("Glass", sheets.MAP, map_path, picture(assets / "g.png", (10, 220, 240, 60)))
    tiles = atlas.unpack_atlas(sheets.composed_png(map_path))
    assert tuple(tiles[0].get_at((4, 4))) == (200, 100, 50, 90)
    assert tuple(tiles[sheet.first].get_at((4, 4))) == (10, 220, 240, 60)


def test_a_new_sheet_shows_the_unused_tiles_checker_of_textures_png(assets):
    from make_atlas import missing
    sheet = sheets.create_sheet("Blank", sheets.MAP, str(assets / "maps" / "a.json"))
    tiles = atlas.slice_tiles(pygame.image.load(sheet.path).convert_alpha())
    checker = pygame.image.tobytes(missing().convert_alpha(), "RGBA")
    assert len(tiles) == sheets.SHEET_TILES
    assert all(pygame.image.tobytes(tile, "RGBA") == checker for tile in tiles)
    unused = atlas.unpack_atlas(REAL_ATLAS)[9]                      # (one of textures.png's unused tiles)
    assert pygame.image.tobytes(unused, "RGBA") == checker


def test_a_sheet_from_a_picture_keeps_its_see_through_pixels(assets):
    see_through = picture(assets / "fence.png", (0, 0, 0, 0), (40, 32))     # one tile and a bit of the next
    sheet = sheets.create_sheet("Fence", sheets.MAP, str(assets / "maps" / "a.json"), see_through)
    tiles = atlas.slice_tiles(pygame.image.load(sheet.path).convert_alpha())
    assert tiles[0].get_at((5, 5)).a == 0 and tiles[1].get_at((20, 5)).a == 0     # (the tiles it reaches)
    assert tiles[2].get_at((5, 5)) == (255, 0, 255, 255) and tiles[16].get_at((5, 5)) == (255, 0, 255, 255)
