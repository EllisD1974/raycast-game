"""The editor's throwables, listed in the Guns section under the guns and ammo types: adding, editing, renaming and
deleting them, the side view of the throw, and handing them out with items, the starting loadout and the buy menu."""
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import map_editor
from mapfile import BuyItem, Effect, Entity, Gun, Level, Light, StartItem


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


@pytest.fixture
def ed(tmp_path):
    editor = map_editor.Editor(str(tmp_path / "m.json"))
    editor.level = Level.blank(10, 10)
    editor.level.start_x = editor.level.start_y = 1.5
    editor.show_legend = False
    editor.draw(pygame.display.get_surface())
    return editor


def click(ed, pos, button=1):
    ed.on_mouse_down(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=button))
    ed.on_mouse_up(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=pos, button=button))


def keys(ed):
    return [r.field.key for r in ed.details_rows()]


def add_throwable(ed):
    if not ed.guns_mode:
        ed.do("guns")
    click(ed, ed.throwable_rows()[1].center)
    ed.draw(pygame.display.get_surface())
    return ed.level.throwables[-1]


def test_they_are_listed_in_the_guns_section_under_the_ammo_types(ed):
    ed.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_g, mod=0, unicode="g"))
    assert ed.guns_mode
    first = add_throwable(ed)
    second = add_throwable(ed)
    assert (first.name, second.name) == ("Grenade", "Grenade 2") and ed.selected_throwable() is second
    rows, _add = ed.throwable_rows()
    assert rows[0][0].top > ed.ammo_rows()[1].bottom    # (below the ammo types' Add button)
    click(ed, rows[0][0].center)
    assert ed.selected_throwable() is first
    ed.draw(pygame.display.get_surface())               # (the list and the side view of the throw)
    card = ed.guns_card_rect()
    assert card.h == 230
    ed.level.guns = [Gun(name="Pistol")]
    click(ed, ed.gun_rows()[0][0][0].center)            # choosing a gun lets go of the throwable
    assert ed.selected_gun() is not None and ed.selected_throwable() is None
    click(ed, ed.throwable_rows()[0][1][0].center)      # (one more gun: the list moved down)
    assert ed.selected_throwable() is second and ed.selected_gun() is None
    ed.do("guns")                                       # (back to the map: nothing of the section is selected)
    assert ed.selected_throwable() is None


def test_its_rows_follow_what_it_does(ed):
    t = add_throwable(ed)
    shown = keys(ed)
    for key in ("name", "tile", "max_carry", "throw_strength", "throw_lift", "weight", "speed", "gravity",
                "on_player", "on_world", "bounce", "damage", "fuse", "explodes", "blast_radius", "cloud",
                "blind_time", "trail", "explosion_effects.0", "throw_sound", "explosion_sound"):
        assert key in shown, key
    assert "cloud_radius" not in shown and "blind_radius" not in shown
    ed.set_throwable("on_player", "explode")
    ed.set_throwable("on_world", "explode")
    ed.set_throwable("explodes", False)
    ed.set_throwable("cloud", "fire")
    ed.set_throwable("blind_time", 2.0)
    shown = keys(ed)
    assert "bounce" not in shown and "blast_radius" not in shown
    assert {"cloud_radius", "cloud_damage", "cloud_tile", "blind_radius"} <= set(shown)
    ed.set_throwable("weight", 4.0)
    speed = next(r for r in ed.details_rows() if r.field.key == "speed")
    assert speed.field.text() == f"{t.speed:.3g} cells/s" == "4.5 cells/s"
    ed.set_throwable("fuse", 0.0)
    fuse = next(r for r in ed.details_rows() if r.field.key == "fuse")
    assert fuse.field.text() == "No timer"
    ed.draw(pygame.display.get_surface())


def test_an_atlas_click_sets_the_picture_last_clicked_in_the_pane(ed):
    t = add_throwable(ed)
    ed.pick_throwable_tile(7)
    assert t.tile == 7
    ed.tile_target = "icon_tile"
    ed.pick_throwable_tile(9)
    assert t.icon_tile == 9 and t.icon == 9


def test_renaming_keeps_what_hands_it_out_and_deleting_lets_go(ed):
    t = add_throwable(ed)
    rules = ed.level.settings
    rules.start_items = [StartItem("throwable", "Grenade", 2)]
    rules.buy_items = [BuyItem(kind="throwable", item="Grenade")]
    ed.level.entities = [Entity(1.5, 1.5, effect="throwable", item="Grenade")]
    ed.set_throwable("name", "Frag")
    assert (rules.start_items[0].name, rules.buy_items[0].item, ed.level.entities[0].item) == ("Frag",) * 3
    assert ed.throwable_users(t) == ["1 item", "starting loadout", "buy menu"]
    ed.delete_selected()
    assert ed.level.throwables == [] and rules.start_items == [] and rules.buy_items == []
    assert ed.level.entities[0].item == ""
    ed.do("undo")
    assert [x.name for x in ed.level.throwables] == ["Frag"]


def test_its_effects_and_lights_follow_renames_and_deletes(ed):
    ed.level.effects = [Effect(name="Boom")]
    ed.level.lights = [Light(name="Glow")]
    t = add_throwable(ed)
    ed.set_throwable("trail", "Boom")
    ed.set_throwable_name("explosion_effects", 0, "Boom")
    ed.set_throwable("light", "Glow")
    ed.do("effects")
    ed.effect_selected = 0
    ed.set_effect("name", "Bang")
    assert ed.level.throwables[0].trail == "Bang" and ed.level.throwables[0].explosion_effects == ("Bang",)
    ed.delete_effect()
    assert ed.level.throwables[0].trail == "" and ed.level.throwables[0].explosion_effects == ()
    ed.do("lights")
    ed.light_selected = 0
    ed.delete_light()
    assert t.light == ""


def test_an_item_the_loadout_and_the_buy_menu_can_give_one(ed):
    add_throwable(ed)
    ed.do("guns")                                       # (back to the map)
    ed.level.entities = [Entity(1.5, 1.5)]
    ed.selected = 0
    ed.set_entity("effect", "throwable")
    ed.set_entity("item", "Grenade")
    assert "item" in keys(ed) and ed.level.entities[0].item == "Grenade"
    ed.do("mapsettings")
    ed.add_start_item("throwable:Grenade")
    ed.add_buy_choice("throwable:Grenade")
    assert ed.level.settings.start_items[-1] == StartItem("throwable", "Grenade", 1.0)
    assert ed.level.settings.buy_items[-1].kind == "throwable" and ed.level.settings.buy_items[-1].item == "Grenade"
    ed.draw(pygame.display.get_surface())
