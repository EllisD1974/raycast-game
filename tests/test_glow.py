"""Glow effects a gun or an item always has (Gun.glow, Entity.glow), not only once punched, and a gun's or item's own
Color (a hue shift or an RGB tint of its pictures, as a particle effect's): in the map, in the hands, in the first
person picture, in a joiner's view, in the map file and in the editor."""
import json
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pygame
import pytest

import hud
import map_editor
from entities import Entities, PlayerStats
from game import PlayerState, held_gun_sprites
from inventory import Inventory
from mapfile import DEFAULT_GLOW, MOPOWA_GLOW, Entity, Glow, Gun, Level, level_text, parse_level
from mopowa import TINT, halo_color, picture_color, then, tint_pixels
from particles import color_matrix
from physics import Player
from session import inventory_from, private_fields
from world import World

GREEN = Glow(name="Green", r=40, g=230, b=60, strength=0.8, size=0.1, self_light=0.5)
RED_HUE = {"color": "hue", "hue": -120.0}                          # (green turned red)


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def glow_level(gun_glow="Green", **item):
    level = Level.blank(12, 12)
    level.glows = [GREEN]
    level.guns = [Gun(name="Rifle", tile=16, held_tile=30, glow=gun_glow), Gun(name="Plain", tile=16)]
    level.entities = [Entity(4.5, 4.5, **{"tile": 12, "effect": "score", **item})]
    return level


def gun_tiles(color=(30, 200, 40)):
    tiles = [pygame.Surface((32, 32), pygame.SRCALPHA) for _ in range(20)]
    tiles[16].fill((*color, 255), pygame.Rect(4, 12, 24, 8))
    return tiles


# ------------------------------------------------------------------ which glow, which colors

def test_a_gun_has_its_own_glow_and_its_mo_powa_glow_takes_over_once_punched():
    level = glow_level()
    rifle, plain = level.guns
    assert level.glow_of(rifle) is GREEN and level.glow_of(plain) is None
    assert level.glow_of(rifle, powered=True) is MOPOWA_GLOW                    # (its powa_glow: the built-in)
    rifle.powa_glow = ""
    assert level.glow_of(rifle, powered=True) is GREEN                          # no mo-powa glow: its own stays
    rifle.glow = DEFAULT_GLOW
    assert level.glow_of(rifle) is MOPOWA_GLOW
    rifle.glow = "Gone"
    assert level.glow_of(rifle) is None


def test_an_item_has_its_own_glow_else_the_glow_of_the_gun_it_gives():
    level = glow_level()
    assert level.item_glow(level.entities[0]) is None
    assert level.item_glow(Entity(1, 1, effect="gun", gun="Rifle")) is GREEN
    assert level.item_glow(Entity(1, 1, effect="score", glow=DEFAULT_GLOW)) is MOPOWA_GLOW


def test_an_item_has_its_own_colors_else_those_of_the_gun_it_gives():
    level = glow_level()
    level.guns[0].color, level.guns[0].hue = "hue", 90.0
    pickup = Entity(1, 1, effect="gun", gun="Rifle")
    assert level.item_color(pickup) is level.guns[0]
    pickup.color = "rgb"
    assert level.item_color(pickup) is pickup
    assert level.item_color(level.entities[0]) is level.entities[0]


def test_a_color_is_a_hue_shift_or_an_rgb_tint_and_original_is_none():
    assert picture_color(Gun()) is None and picture_color(Gun(color="hue", hue=0.0)) is None
    assert picture_color(Gun(color="hue", hue=90.0)) == color_matrix(90.0)
    assert picture_color(Gun(color="rgb", tint_r=255, tint_g=0, tint_b=0)) == color_matrix(0.0, 255, 0, 0)
    r, g, b = tint_pixels(np.array([[30, 200, 40]]), then(picture_color(Gun(**RED_HUE)), None))[0]
    assert r > g and r > b                                                      # green turned red
    red_only = then(color_matrix(0.0, 255, 0, 0), TINT)                         # (the tint first, then the purple)
    assert tuple(tint_pixels(np.array([[0, 200, 0]]), red_only)[0]) == tuple(tint_pixels(np.array([[0, 0, 0]]), TINT)[0])


# ------------------------------------------------------------------ the look

def test_an_item_glows_with_a_halo_behind_it_and_keeps_what_it_carries():
    level = glow_level(glow="Green", wall="n")
    level.entities[0].tiles_across = 2
    items = Entities(level, World(level, 16))
    halo, item = items.sprites(-math.pi / 2)
    assert item[:6] == (4.5, 4.5, item[2], 0.4, 12, 0.0) and item[7] == 0.5 and item[8] is None
    assert halo[8] == halo_color(GREEN) and halo[3] > item[3]
    assert item[9:] == halo[9:] and len(item) == 11                             # (facing, then its tiles)


def test_an_item_is_drawn_in_its_own_colors_without_a_glow():
    level = glow_level(**RED_HUE)
    (item,) = Entities(level, World(level, 16)).sprites()
    assert item[8] == color_matrix(-120.0) and item[7] == 0.0
    level.entities[0].color = "original"
    (plain,) = Entities(level, World(level, 16)).sprites()
    assert len(plain) == 8


def test_a_gun_pickup_and_a_mystery_box_gun_glow_with_the_guns_glow():
    level = glow_level(effect="gun", gun="Rifle")
    assert len(Entities(level, World(level, 16)).sprites()) == 2


def test_a_held_gun_glows_and_is_recolored_without_being_punched():
    body, look = Player(5.0, 5.0, 0.0, math.pi / 2), -math.pi / 2
    gun = glow_level().guns[0]
    halo, held = held_gun_sprites(body, gun, look, glow=GREEN)
    assert held[8] is None and held[7] == 0.5 and halo[8] == halo_color(GREEN)
    gun.color, gun.hue = "hue", 45.0
    (recolored,) = held_gun_sprites(body, gun, look)
    assert recolored[8] == color_matrix(45.0)
    (punched,) = held_gun_sprites(body, gun.powered(), look, powered=True)
    assert punched[8] == then(color_matrix(45.0), TINT)                      # its colors, then purple


def test_the_first_person_picture_glows_and_is_recolored():
    tiles = gun_tiles()
    gun = Gun(tile=16, size=4.0)
    inventory = Inventory()
    state = inventory.give_gun(gun)
    plain, margin = hud.weapon_art(tiles, state)
    assert margin == 0
    art, margin = hud.weapon_art(tiles, state, glow=GREEN)
    assert margin > 0 and art.get_width() == plain.get_width() + 2 * margin
    assert art.get_at((margin // 2, art.get_height() // 2)).a > 0                   # the halo beside it
    gun.color, gun.hue = RED_HUE["color"], RED_HUE["hue"]
    art, margin = hud.weapon_art(tiles, state)
    r, g, b, _ = art.get_at((art.get_width() // 2, art.get_height() // 2))
    assert margin == 0 and r > g and r > b                                          # red, no halo
    hud.draw_hud(pygame.Surface((hud.WIDTH, hud.HEIGHT)), pygame.font.Font(None, 18), PlayerStats(), "", inventory,
                 tiles, level=glow_level())


def test_a_joiner_shows_a_guns_own_glow():
    level = glow_level()
    inventory = Inventory()
    inventory.give_gun(level.guns[0])
    fields = private_fields(PlayerState(Player(1, 1, 0), inventory=inventory), 0)
    assert inventory_from(fields, level).current().glow is GREEN


# ------------------------------------------------------------------ the map file and the editor

def test_glows_and_colors_are_saved_with_the_map():
    level = glow_level(glow="Green", color="rgb", tint_r=10)
    level.guns[0].color, level.guns[0].hue = "hue", 30.0
    loaded = parse_level(json.loads(level_text(level)))
    assert loaded.guns[0].glow == "Green" and loaded.guns[1].glow == ""
    assert (loaded.guns[0].color, loaded.guns[0].hue) == ("hue", 30.0) and loaded.guns[1].color == "original"
    assert loaded.entities[0].glow == "Green" and (loaded.entities[0].color, loaded.entities[0].tint_r) == ("rgb", 10)
    assert Gun.from_dict({"glow": 3}).glow == ""
    odd = Gun.from_dict({"color": "plaid", "hue": 999, "tint_g": -4})
    assert (odd.color, odd.hue, odd.tint_g) == ("original", 180.0, 0)


def test_the_editor_gives_guns_and_items_a_glow_and_colors(tmp_path):
    ed = map_editor.Editor(str(tmp_path / "m.json"))
    ed.level.glows = [Glow(name="Green")]
    ed.level.guns = [Gun(name="Rifle", glow="Green")]
    ed.level.entities = [Entity(2.5, 2.5, glow="Green")]
    gun_keys = [f.key for f in ed.gun_fields(ed.level.guns[0])]
    assert "color" in gun_keys and "hue" not in gun_keys
    assert next(f for f in ed.gun_fields(ed.level.guns[0]) if f.key == "glow").get() == "Green"
    ed.level.guns[0].color = "hue"
    assert "hue" in [f.key for f in ed.gun_fields(ed.level.guns[0])]
    ed.level.entities[0].color = "rgb"
    item_fields = ed.entity_fields(ed.level.entities[0])
    assert {"tint_r", "tint_g", "tint_b"} <= {f.key for f in item_fields}
    item_glow = next(f for f in item_fields if f.key == "glow")
    assert item_glow.get() == "Green" and item_glow.labels[""] == "None"
    pickup = Entity(1, 1, effect="gun", gun="Rifle")
    assert next(f for f in ed.entity_fields(pickup) if f.key == "color").labels["original"] == "The gun's"
    ed.effects_mode, ed.glow_selected = True, 0
    assert ed.glow_users(ed.level.glows[0]) == ["Rifle", "1 item"]
    ed.set_glow("name", "Lime")
    assert ed.level.guns[0].glow == "Lime" and ed.level.entities[0].glow == "Lime"
    ed.delete_glow()
    assert ed.level.guns[0].glow == "" and ed.level.entities[0].glow == ""
