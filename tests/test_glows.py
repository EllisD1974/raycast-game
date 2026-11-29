"""Glow effects: made in the editor's Effects section (under the particle effects), saved with the map, chosen as a
gun's Mo-powa glow, and drawn round a punched gun in the hands and in the world."""
import json
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import hud
import physics
from entities import Entities, PlayerStats
from game import held_gun_sprites
from inventory import Inventory
from mapfile import (DEFAULT_GLOW, MOPOWA_GLOW, Entity, Glow, Gun, Level, import_things, level_text, parse_level)
from mopowa import HALO_ALPHA, halo_color
from physics import Player
from session import inventory_from, private_fields
from test_gun_editor import add_gun, choose, click, ed, row  # noqa: F401  (the editor fixture)
from test_session import new_game
from world import World

GREEN = Glow(name="Green", r=0, g=255, b=0, strength=1.0, size=0.25, self_light=0.2)
RIFLE = Gun(name="Rifle", tile=16, held_tile=30, powa_glow="Green")


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def glow_level():
    level = Level.blank(12, 12)
    level.glows = [GREEN]
    level.guns = [RIFLE]
    return level


# ------------------------------------------------------------------ the map file

def test_glows_survive_save_and_load_and_bad_values_are_clamped():
    level = parse_level(json.loads(level_text(glow_level())))
    assert level.glows == [GREEN] and level.guns[0].powa_glow == "Green"
    glow = Glow.from_dict({"name": " ", "r": 999, "strength": -1, "size": 5, "pulse": "fast"})
    assert (glow.name, glow.r, glow.strength, glow.size, glow.pulse) == ("Glow", 255, 0.0, 1.0, 0.0)


def test_a_gun_names_its_glow_the_built_in_one_or_none_and_older_files_said_yes_or_no():
    level = glow_level()
    assert level.glow_for(RIFLE) is GREEN
    assert level.glow_for(Gun()) is MOPOWA_GLOW and Gun().powa_glow == DEFAULT_GLOW
    assert level.glow_for(Gun(powa_glow="")) is None and level.glow_for(Gun(powa_glow="Gone")) is None
    assert Gun.from_dict({"powa_glow": True}).powa_glow == DEFAULT_GLOW
    assert Gun.from_dict({"powa_glow": False}).powa_glow == ""


def test_a_level_copy_does_not_share_its_glows():
    level = glow_level()
    copy = level.copy()
    copy.glows[0].r = 9
    assert level.glows[0].r == 0


def test_importing_a_gun_brings_its_glow():
    level = Level.blank(8, 8)
    import_things(level, glow_level(), {("guns", "Rifle")})
    assert [g.name for g in level.glows] == ["Green"]
    import_things(level, glow_level(), {("glows", "Green")}, taken="copy")      # (the same: not copied again)
    assert len(level.glows) == 1


def test_a_pulsing_glow_fades_and_comes_back():
    glow = Glow(pulse=1.0, pulse_amount=0.5)
    assert glow.fade(0.0) == pytest.approx(1.0) and glow.fade(0.5) == pytest.approx(0.5)
    assert Glow().fade(0.5) == 1.0                                              # (steady)


# ------------------------------------------------------------------ in the game

def test_the_punch_gives_the_gun_its_glow():
    level = glow_level()
    level.entities.append(Entity(4.5, 4.5, effect="punch", mode="persistent", price=0.0))
    items = Entities(level, World(level, 64))
    inventory = Inventory()
    inventory.give_gun(RIFLE)
    items.buy(physics.Player(4.5, 5.0, 0.0), PlayerStats(), inventory, who=1)
    assert inventory.current().powered and inventory.current().glow is GREEN


def test_the_held_gun_glows_in_its_glows_color_size_and_strength():
    body, look = Player(5.0, 5.0, 0.0, math.pi / 2), -math.pi / 2
    halo, gun = held_gun_sprites(body, RIFLE.powered(), look, powered=True, glow=GREEN)
    assert halo[8] == halo_color(GREEN) and halo[6] == pytest.approx(HALO_ALPHA)
    assert halo[3] == pytest.approx(gun[3] * 1.5) and gun[7] == 0.2
    (alone,) = held_gun_sprites(body, RIFLE.powered(), look, powered=True, glow=None)   # (no glow: no halo)
    assert alone[7] == 0.0


def test_a_pulsing_held_glow_fades():
    body, look = Player(5.0, 5.0, 0.0, math.pi / 2), -math.pi / 2
    pulsing = Glow(strength=1.0, pulse=1.0, pulse_amount=1.0)
    bright = held_gun_sprites(body, RIFLE.powered(), look, powered=True, glow=pulsing, clock=0.0)
    faded = held_gun_sprites(body, RIFLE.powered(), look, powered=True, glow=pulsing, clock=0.5)
    assert bright[0][6] == pytest.approx(HALO_ALPHA) and len(faded) == 1          # (faded right out: no halo)


def test_the_first_person_glow_has_the_glows_color():
    tiles = [pygame.Surface((32, 32), pygame.SRCALPHA) for _ in range(20)]
    tiles[16].fill((0, 0, 0, 255), pygame.Rect(4, 12, 24, 8))
    inventory = Inventory()
    inventory.give_gun(RIFLE)
    inventory.punch(GREEN)
    art, margin = hud.weapon_art(tiles, inventory.current())
    r, g, b, a = art.get_at((margin // 2, art.get_height() // 2))
    assert a > 0 and g > r and g > b                                            # green round the (purple) gun
    inventory.current().glow = None
    assert hud.weapon_art(tiles, inventory.current())[1] == 0


def test_a_player_is_told_their_punched_guns_glow():
    level = glow_level()
    game = new_game(guns=[RIFLE])
    game.level.glows = [GREEN]
    game.add_player(0)
    game.players[0].inventory.give_gun(RIFLE)
    game.players[0].inventory.punch(GREEN)
    inventory = inventory_from(json.loads(json.dumps(private_fields(game.players[0], 0))), level)
    assert inventory.current().glow == GREEN


# ------------------------------------------------------------------ the editor

def open_effects(ed):  # noqa: F811
    if not ed.effects_mode:
        ed.do("effects")


def test_the_effects_section_lists_glows_and_adds_one(ed):  # noqa: F811
    open_effects(ed)
    rows, add = ed.glow_rows()
    assert rows == [] and add.top > ed.effect_rows()[1].bottom                 # under the particle effects
    click(ed, add.center)
    assert [g.name for g in ed.level.glows] == ["Glow"] and ed.selected_glow() is ed.level.glows[0]
    assert ed.selected_effect() is None
    assert [r.field.key for r in ed.details_rows()][:4] == ["name", "r", "g", "b"]
    ed.draw(pygame.display.get_surface())                                       # (the list and the preview draw)
    row(ed, "pulse").field.set(2.0)
    assert "pulse_amount" in [r.field.key for r in ed.details_rows()]
    ed.draw(pygame.display.get_surface())
    click(ed, ed.glow_rows()[1].center)
    assert [g.name for g in ed.level.glows] == ["Glow", "Glow 2"]
    ed.do("undo")
    assert len(ed.level.glows) == 1


def test_a_gun_picks_its_mo_powa_glow_and_renaming_or_deleting_the_glow_follows(ed):  # noqa: F811
    open_effects(ed)
    click(ed, ed.glow_rows()[1].center)
    gun = add_gun(ed)
    assert gun.powa_glow == DEFAULT_GLOW and row(ed, "powa_glow").field.text() == "Built-in purple"
    choose(ed, "powa_glow", "Glow")
    assert ed.level.guns[0].powa_glow == "Glow"
    ed.do("effects")
    ed.glow_selected = 0
    ed.set_glow("name", "Shiny")
    assert ed.level.guns[0].powa_glow == "Shiny"
    ed.delete_selected()
    assert ed.level.glows == [] and ed.level.guns[0].powa_glow == ""
