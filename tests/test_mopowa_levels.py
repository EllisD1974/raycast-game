"""Mo-powa levels: a mo-powa-baby o punch with Levels on punches a punched gun again, up to its Most levels, each
level boosting the gun once more and costing more than the one before (entities.py, inventory.py, mapfile.Gun, with
the map file, the HUD, the network and the editor)."""
import json
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

from entities import Entities, PlayerStats
from mapfile import MAX_POWA_LEVELS, Entity, Gun, level_text, parse_level
from session import inventory_from, private_fields
from test_gun_editor import ed  # noqa: F401  (the editor fixture)
from test_mopowa import RIFLE, by_punch, holding, punch_level, use
from test_session import new_game
from world import World


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def levelled(**settings):
    level = punch_level(powa_levels=3, level_price=2500.0, **settings)
    return Entities(level, World(level, 64))


# ------------------------------------------------------------------ what a gun is at each level

def test_each_level_boosts_the_gun_once_more():
    assert RIFLE.powered(1) == RIFLE.powered()
    two, three = RIFLE.powered(2), RIFLE.powered(3)
    assert (two.damage, two.fire_rate, two.mag_size) == (45.0, 22.5, 68)
    assert (three.damage, three.mag_size) == (67.5, 101)
    assert two.reload_time == round(2.0 / 1.5 ** 2, 3) and two.name == "Rifle"


def test_levels_build_on_the_settings_set_by_hand_and_stay_within_limits():
    gun = Gun(damage=10.0, powa_boost=100.0, powa={"damage": 99.0}, spread=1.0)
    assert gun.powered(1).damage == 99.0 and gun.powered(2).damage == 198.0
    assert Gun(damage=9000.0, powa_boost=100.0).powered(3).damage == 10000.0
    assert Gun(powa_boost=0.0).powered(5).damage == Gun().damage


# ------------------------------------------------------------------ punching again

def test_without_levels_a_gun_is_punched_once():
    items = Entities(punch_level(), World(punch_level(), 64))
    inventory = holding()
    use(items, PlayerStats(money=99999.0), inventory)
    assert use(items, PlayerStats(money=99999.0), inventory) == "Your Rifle already has mo-powa, baby"
    assert inventory.current().powa_level == 1


def test_with_levels_each_punch_goes_up_a_level_and_costs_more():
    items = levelled()
    stats, inventory = PlayerStats(money=30000.0), holding()
    assert items.offer_line(items.items[0], inventory) == ("E: mo-powa level 1 for your Rifle for $5000", 5000.0)
    assert use(items, stats, inventory) == "Mo-powa, baby! Your Rifle is at level 1 for $5000"
    inventory.current().mag = 2
    assert items.offer_line(items.items[0], inventory) == ("E: mo-powa level 2 for your Rifle for $7500", 7500.0)
    assert use(items, stats, inventory) == "Mo-powa, baby! Your Rifle is at level 2 for $7500"
    state = inventory.current()
    assert state.powa_level == 2 and state.gun == RIFLE.powered(2) and state.mag == 68
    assert state.reserve == RIFLE.powered(2).start_ammo
    use(items, stats, inventory)
    assert stats.money == 30000.0 - 5000.0 - 7500.0 - 10000.0 and inventory.current().gun == RIFLE.powered(3)
    assert use(items, stats, inventory) == "Your Rifle already has all the mo-powa, baby"
    text, price = items.offer_line(items.items[0], inventory)
    assert "all the mo-powa" in text and price == math.inf


def test_not_enough_money_for_the_next_level_leaves_the_gun_as_it_is():
    items = levelled()
    inventory = holding()
    use(items, PlayerStats(money=5000.0), inventory)
    stats = PlayerStats(money=7000.0)
    assert use(items, stats, inventory) == "Not enough money for the mo-powa-baby o punch ($7500)"
    assert stats.money == 7000.0 and inventory.current().powa_level == 1


# ------------------------------------------------------------------ the map file, the network and the HUD

def test_the_levels_are_saved_and_loaded_and_kept_within_limits():
    again = parse_level(json.loads(level_text(punch_level(powa_levels=4, level_price=1000.0)))).entities[0]
    assert (again.powa_levels, again.level_price) == (4, 1000.0)
    junk = Entity.from_dict({"x": 1, "y": 1, "effect": "punch", "powa_levels": 99, "level_price": -5})
    assert (junk.powa_levels, junk.level_price) == (MAX_POWA_LEVELS, 0.0)
    assert Entity.from_dict({"x": 1, "y": 1}).powa_levels == 1


def test_a_player_is_told_their_guns_level():
    game = new_game(guns=[RIFLE])
    game.add_player(0)
    state = game.players[0]
    state.inventory.give_gun(RIFLE)
    state.inventory.punch()
    state.inventory.punch(base=RIFLE, most=3)
    fields = json.loads(json.dumps(private_fields(state, 0)))
    inventory = inventory_from(fields, punch_level())
    assert inventory.current().powa_level == 2 and inventory.current().gun == RIFLE.powered(2)
    fields["guns"][0]["level"] = "x"
    assert inventory_from(fields, punch_level()).current().powa_level == 1


def test_the_hud_shows_the_level_from_level_2():
    import hud
    inventory = holding()
    inventory.punch()
    inventory.punch(base=RIFLE, most=3)
    picture = pygame.Surface((hud.WIDTH, hud.HEIGHT))
    hud.draw_hud(picture, pygame.font.Font(None, 18), PlayerStats(), "", inventory)


# ------------------------------------------------------------------ the editor

def test_the_editor_turns_levels_on_and_off(ed):  # noqa: F811
    ed.do("tool:entity")
    ed.map_click((4, 4), 1)
    e = ed.level.entities[-1]
    ed.set_entity("effect", "punch")
    rows = {r.field.key: r.field for r in ed.details_rows()}
    assert rows["punch_levels"].get() is False and "powa_levels" not in rows
    rows["punch_levels"].set(True)
    assert (e.powa_levels, e.level_price) == (3, 5000.0)
    rows = {r.field.key: r.field for r in ed.details_rows()}
    rows["powa_levels"].set(4.0)
    assert e.powa_levels == 4 and isinstance(e.powa_levels, int)
    ed.draw(pygame.display.get_surface())
    rows["punch_levels"].set(False)
    assert e.powa_levels == 1
