"""The mo-powa-baby o punch: punching the gun in the hands with the use key, what a punched gun becomes, how it looks,
its settings in the editor's Guns section, and joiners seeing it."""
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
import net
import physics
from entities import Entities, PlayerStats
from game import held_gun_sprites
from inventory import Inventory
from mapfile import MOPOWA_GLOW, Entity, Gun, Level, level_text, parse_level
from mopowa import TINT, halo_color, tint_pixels
from physics import Player
from renderer import color_rows
from session import ClientSession, HostSession, inventory_from, private_fields
from test_gun_editor import add_gun, click, ed, row  # noqa: F401  (the editor fixture)
from test_session import FIRST_CHARACTER, make_world, new_game, run
from world import World

SIDE, END = 30, 31
RIFLE = Gun(name="Rifle", damage=20.0, fire_rate=10.0, mode="auto", mag_size=30, start_ammo=90, reload_time=2.0,
            spread=3.0, held_tile=SIDE, held_end_tile=END)


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def punch_level(**settings):
    level = Level.blank(12, 12)
    level.guns = [RIFLE]
    level.entities.append(Entity(4.5, 4.5, tile=12, effect="punch", mode="persistent", size=0.5,
                                 **{"price": 5000.0, **settings}))
    return level


def by_punch():
    return physics.Player(4.5, 5.0, 0.0)


def holding(gun=RIFLE):
    inventory = Inventory()
    inventory.give_gun(gun)
    return inventory


def use(items, stats, inventory, who=1):
    return items.buy(by_punch(), stats, inventory, who=who)


# ------------------------------------------------------------------ what a punched gun is

def test_a_punched_gun_is_boosted_by_its_boost_and_keeps_its_name():
    gun = RIFLE.powered()
    assert gun.name == "Rifle"
    assert (gun.damage, gun.fire_rate, gun.mag_size, gun.start_ammo) == (30.0, 15.0, 45, 135)
    assert (gun.reload_time, gun.spread) == (round(2.0 / 1.5, 3), 2.0)            # (these come down)
    assert RIFLE.damage == 20.0                                                     # the map's gun is left alone


def test_settings_set_by_hand_win_over_the_boost_and_a_zero_boost_changes_nothing():
    gun = Gun(damage=10.0, powa_boost=100.0, powa={"damage": 99.0})
    assert gun.powered().damage == 99.0 and gun.powered().fire_rate == gun.fire_rate * 2
    plain = Gun(powa_boost=0.0)
    assert all(getattr(plain.powered(), s) == getattr(plain, s) for s in ("damage", "fire_rate", "mag_size"))


def test_mo_powa_pictures_replace_the_guns_own():
    gun = Gun(tile=16, held_tile=SIDE, held_end_tile=END, powa_tile=50, powa_held_tile=51).powered()
    assert (gun.tile, gun.held_tile, gun.held_end_tile) == (50, 51, END)
    assert gun.powa_picture(50) and gun.powa_picture(51) and not gun.powa_picture(END)


def test_mo_powa_settings_survive_save_and_load_and_bad_ones_are_dropped():
    level = Level.blank(6, 6)
    level.guns = [Gun(name="G", powa_boost=80.0, powa={"damage": 50.0, "mag_size": 40}, powa_tile=7, powa_glow="")]
    gun = parse_level(json.loads(level_text(level))).guns[0]
    assert (gun.powa_boost, gun.powa, gun.powa_tile) == (80.0, {"damage": 50.0, "mag_size": 40}, 7)
    assert not gun.powa_glow
    gun = Gun.from_dict({"powa_boost": -5, "powa": {"damage": "x", "name": 3, "mag_size": 5000.7, "spread": True}})
    assert gun.powa_boost == 0.0 and gun.powa == {"mag_size": 1000}
    assert Gun.from_dict({}).powa == {} and Gun.from_dict({}).powa_boost == 50.0 and Gun.from_dict({}).powa_glow == "*"


# ------------------------------------------------------------------ punching

def test_punching_makes_the_gun_in_hand_powered_with_a_full_magazine():
    inventory = holding()
    inventory.current().mag, inventory.ammo[""] = 3, 10
    state = inventory.punch()
    assert state.powered and state.gun.damage == 30.0
    assert state.mag == 45 and state.reserve == 135
    assert inventory.punch() is None                                                # once is all
    assert Inventory().punch() is None                                              # nothing in hand


def test_the_use_key_pays_and_punches_the_gun_in_hand():
    items = Entities(punch_level(), World(punch_level(), 64))
    stats, inventory = PlayerStats(money=6000.0), holding()
    assert items.offer_line(items.offer(by_punch(), 1), inventory) == ("E: mo-powa-baby o punch your Rifle for $5000",
                                                                       5000.0)
    assert use(items, stats, inventory) == "Mo-powa, baby! Your Rifle is punched for $5000"
    assert stats.money == 1000.0 and inventory.current().powered
    assert items.picked == [(1, items.items[0].entity)]                            # (a zombies trigger can hear of it)
    assert use(items, PlayerStats(money=6000.0), inventory) == "Your Rifle already has mo-powa, baby"
    text, price = items.offer_line(items.items[0], inventory)
    assert "already" in text and price == math.inf                                 # (dim)


def test_no_money_or_no_gun_punches_nothing():
    items = Entities(punch_level(), World(punch_level(), 64))
    stats, inventory = PlayerStats(money=100.0), holding()
    assert "Not enough money" in use(items, stats, inventory)
    assert stats.money == 100.0 and not inventory.current().powered
    assert use(items, PlayerStats(money=6000.0), Inventory()) == "Hold the gun to punch with mo-powa"
    assert items.offer_line(items.items[0], Inventory())[1] == math.inf


def test_touching_a_punch_does_nothing():
    items = Entities(punch_level(price=0.0), World(punch_level(), 64))
    inventory = holding()
    assert items.touch(by_punch(), PlayerStats(), inventory) == [] and not inventory.current().powered


def test_a_punched_gun_fires_with_its_boosted_settings():
    inventory = holding()
    inventory.punch()
    fired = inventory.update(1 / 60, True)
    assert fired[0].damage == 30.0 and inventory.current().cooldown == pytest.approx(1 / 15)


# ------------------------------------------------------------------ the look

def test_tinting_turns_even_black_purple():
    black, grey = tint_pixels(np.array([[0, 0, 0]])), tint_pixels(np.array([[128, 128, 128]]))
    for r, g, b in (black[0], grey[0]):
        assert b > g and r > g                                                      # purple
    assert len(TINT) == 12 and color_rows(TINT) == TINT
    assert color_rows((1, 0, 0, 0, 1, 0, 0, 0, 1)) == (1, 0, 0, 0.0, 0, 1, 0, 0.0, 0, 0, 1, 0.0)


def test_a_punched_held_gun_is_purple_glowing_with_a_halo_drawn_first():
    body, look = Player(5.0, 5.0, 0.0, math.pi / 2), -math.pi / 2
    plain = held_gun_sprites(body, RIFLE, look)
    assert len(plain) == 1 and len(plain[0]) == 6
    halo, gun = held_gun_sprites(body, RIFLE.powered(), look, powered=True, glow=MOPOWA_GLOW)
    assert gun[:6] == plain[0] and gun[8] == TINT and gun[7] > 0.0
    assert halo[8] == halo_color(MOPOWA_GLOW) and halo[3] > gun[3] and halo[6] < 1.0
    assert halo[1] < gun[1]                                     # further along the viewer's look (north): drawn first


def test_a_mo_powa_held_picture_is_not_tinted_and_no_glow_means_no_halo():
    body, look = Player(5.0, 5.0, 0.0, 0.0), -math.pi / 2
    gun = Gun(held_tile=SIDE, powa_held_tile=40, powa_held_end_tile=41, powa_glow="").powered()
    (sprite,) = held_gun_sprites(body, gun, look, powered=True)
    assert sprite[4] in (40, 41) and sprite[8] is None and sprite[7] == 0.0


def test_the_first_person_picture_is_purple_with_a_glow_around_it():
    tiles = [pygame.Surface((32, 32), pygame.SRCALPHA) for _ in range(20)]
    tiles[16].fill((0, 0, 0, 255), pygame.Rect(4, 12, 24, 8))
    inventory = holding(Gun(tile=16, size=4.0))
    plain, margin = hud.weapon_art(tiles, inventory.current())
    assert margin == 0
    inventory.punch(MOPOWA_GLOW)
    art, margin = hud.weapon_art(tiles, inventory.current())
    assert margin > 0 and art.get_width() == plain.get_width() + 2 * margin
    r, g, b, _ = art.get_at((art.get_width() // 2, art.get_height() // 2))
    assert b > g and r > g                                                          # the black gun, purple
    assert art.get_at((margin // 2, art.get_height() // 2)).a > 0                   # the glow beside it
    picture = pygame.Surface((hud.WIDTH, hud.HEIGHT))
    hud.draw_weapon(picture, tiles, inventory.current(), 0.5)


# ------------------------------------------------------------------ the editor

def test_the_guns_section_has_a_mo_powa_section_shown_from_the_boost(ed):  # noqa: F811
    gun = add_gun(ed)
    assert row(ed, "powa.damage").field.get() == gun.damage * 1.5
    assert "boost" in row(ed, "powa.damage").field.label
    row(ed, "powa_boost").field.set(100.0)
    assert row(ed, "powa.damage").field.get() == gun.damage * 2
    row(ed, "powa.damage").field.set(77.0)
    assert gun.powa == {"damage": 77.0} and "set" in row(ed, "powa.damage").field.label
    click(ed, row(ed, "powa_reset").rect.center)
    assert gun.powa == {}
    ed.do("undo")
    assert ed.level.guns[-1].powa == {"damage": 77.0}


def test_the_atlas_sets_the_mo_powa_pictures_and_none_reads_as_its_own_purple(ed):  # noqa: F811
    gun = add_gun(ed)
    assert row(ed, "powa_tile").field.text() == "own, purple"
    click(ed, row(ed, "powa_tile").value.center)
    ed.atlas_drag = ((5, 0), (5, 0))
    ed.finish_atlas_drag()
    assert gun.powa_tile == 5 and gun.tile == Gun().tile


def test_a_punch_item_has_no_mode_and_costs_something(ed):  # noqa: F811
    ed.do("tool:entity")
    ed.map_click((4, 4), 1)
    e = ed.level.entities[-1]
    ed.set_entity("effect", "punch")
    assert e.effect == "punch" and e.mode == "persistent" and e.price == 5000.0
    assert "mode" not in [r.field.key for r in ed.details_rows()]


# ------------------------------------------------------------------ over the network

def test_a_player_is_told_their_gun_is_punched():
    level = punch_level()
    game = new_game(guns=[RIFLE])
    game.add_player(0)
    state = game.players[0]
    state.inventory.give_gun(RIFLE)
    state.inventory.punch()
    inventory = inventory_from(json.loads(json.dumps(private_fields(state, 0))), level)
    assert inventory.current().powered and inventory.current().gun.damage == 30.0


def test_a_joiner_sees_the_hosts_gun_punched():
    host = HostSession(new_game(guns=[RIFLE]), net.Host("pw", port=0))
    client = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), make_world, FIRST_CHARACTER)
    try:
        run([host, client], until=lambda: client.ready)
        host.game.players[0].inventory.give_gun(RIFLE)
        run([host, client], until=lambda: any(s[4] in (SIDE, END) for s in client.sprites()))
        assert 0 not in client.powered
        host.game.players[0].inventory.punch()
        run([host, client], until=lambda: 0 in client.powered)
        assert any(len(s) > 8 and s[8] == TINT for s in client.sprites())
    finally:
        host.close()
        client.close()
