"""Mo-powa levels: a mo-powa-baby o punch with levels (Entity.punch_levels) punches a punched gun again, once for
each level, each with its own price, boost, tint and glow (entities.py, inventory.py, mapfile.PunchLevel and
Gun.powered, mopowa.py, with the map file, the HUD, the network and the editor)."""
import json
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import net
from entities import Entities, PlayerStats
from game import held_gun_sprites
from mapfile import (DEFAULT_GLOW, LEVEL_TINTS, MAX_POWA_LEVELS, MOPOWA_GLOW, Entity, Glow, Gun, PunchLevel,
                     level_text, parse_level)
from mopowa import TINT, held_glow, powa_tint, tint_matrix, TINT_MIX
from physics import Player
from session import ClientSession, HostSession, inventory_from, private_fields
from test_gun_editor import ed  # noqa: F401  (the editor fixture)
from test_mopowa import RIFLE, by_punch, holding, punch_level, use
from test_session import FIRST_CHARACTER, make_world, new_game, run
from world import World

ORANGE, RED = (255, 150, 40), (230, 40, 50)
STEPS = [PunchLevel(price=8000.0, boost=100.0, tint_r=255, tint_g=150, tint_b=40, glow="Fire"),
         PunchLevel(price=12000.0, boost=50.0, tint_r=230, tint_g=40, tint_b=50)]
FIRE = Glow(name="Fire", r=255, g=120, b=0)


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def levelled_level():
    level = punch_level(punch_levels=[PunchLevel(**vars(p)) for p in STEPS])
    level.glows = [FIRE]
    return level


def levelled():
    level = levelled_level()
    return Entities(level, World(level, 64))


# ------------------------------------------------------------------ what a gun is at each level

def test_each_level_boosts_the_gun_by_its_own_boost_on_top_of_the_last():
    assert RIFLE.powered(()) == RIFLE.powered()
    two, three = RIFLE.powered((100.0,)), RIFLE.powered((100.0, 50.0))
    assert (two.damage, two.fire_rate, two.mag_size) == (60.0, 30.0, 90)
    assert (three.damage, three.mag_size) == (90.0, 135)
    assert two.reload_time == round(2.0 / 1.5 / 2.0, 3) and two.name == "Rifle"


def test_levels_build_on_the_settings_set_by_hand_and_stay_within_limits():
    gun = Gun(damage=10.0, powa_boost=100.0, powa={"damage": 99.0})
    assert gun.powered().damage == 99.0 and gun.powered((100.0,)).damage == 198.0
    assert Gun(damage=9000.0).powered((100.0, 100.0)).damage == 10000.0
    assert Gun(powa_boost=0.0).powered((0.0, 0.0)).damage == Gun().damage


# ------------------------------------------------------------------ punching again

def test_without_levels_a_gun_is_punched_once():
    items = Entities(punch_level(), World(punch_level(), 64))
    inventory = holding()
    use(items, PlayerStats(money=99999.0), inventory)
    assert use(items, PlayerStats(money=99999.0), inventory) == "Your Rifle already has mo-powa, baby"
    assert inventory.current().powa_level == 1


def test_each_level_costs_its_own_price_and_gives_its_own_boost_and_look():
    items = levelled()
    stats, inventory = PlayerStats(money=30000.0), holding()
    assert items.offer_line(items.items[0], inventory) == ("E: mo-powa level 1 for your Rifle for $5000", 5000.0)
    assert use(items, stats, inventory) == "Mo-powa, baby! Your Rifle is at level 1 for $5000"
    state = inventory.current()
    assert (state.powa_tint, state.glow) == (None, MOPOWA_GLOW)
    state.mag = 2
    assert items.offer_line(items.items[0], inventory) == ("E: mo-powa level 2 for your Rifle for $8000", 8000.0)
    assert use(items, stats, inventory) == "Mo-powa, baby! Your Rifle is at level 2 for $8000"
    assert state.powa_level == 2 and state.gun == RIFLE.powered((100.0,)) and state.mag == 90
    assert state.reserve == RIFLE.powered((100.0,)).start_ammo
    assert (state.powa_tint, state.powa_glow, state.glow) == (ORANGE, "Fire", FIRE)
    use(items, stats, inventory)
    assert stats.money == 30000.0 - 5000.0 - 8000.0 - 12000.0 and state.gun == RIFLE.powered((100.0, 50.0))
    assert (state.powa_tint, state.powa_glow, state.glow) == (RED, "Fire", FIRE)        # (no glow: keeps the last)
    assert use(items, stats, inventory) == "Your Rifle already has all the mo-powa, baby"
    text, price = items.offer_line(items.items[0], inventory)
    assert "all the mo-powa" in text and price == math.inf


def test_not_enough_money_for_the_next_level_leaves_the_gun_as_it_is():
    items = levelled()
    inventory = holding()
    use(items, PlayerStats(money=5000.0), inventory)
    stats = PlayerStats(money=7000.0)
    assert use(items, stats, inventory) == "Not enough money for the mo-powa-baby o punch ($8000)"
    assert stats.money == 7000.0 and inventory.current().powa_level == 1


# ------------------------------------------------------------------ how a levelled gun looks

def test_a_levelled_gun_turns_toward_its_levels_tint_and_glows_with_its_glow():
    assert powa_tint(None) == TINT and powa_tint(ORANGE) == tint_matrix(ORANGE, TINT_MIX)
    items = levelled()
    inventory = holding()
    use(items, PlayerStats(money=99999.0), inventory)
    use(items, PlayerStats(money=99999.0), inventory)
    state = inventory.current()
    assert held_glow(items_level(), state) == FIRE
    body = Player(2.0, 2.0, 0.0)
    sprites = held_gun_sprites(body, state.gun, 0.0, powered=True, glow=FIRE, tint=state.powa_tint)
    assert sprites[-1][8] == powa_tint(ORANGE) and sprites[-1][8] != TINT


def items_level():
    return levelled_level()


# ------------------------------------------------------------------ the map file, the network and the HUD

def test_the_levels_are_saved_and_loaded_and_kept_within_limits():
    again = parse_level(json.loads(level_text(levelled_level()))).entities[0]
    assert again.punch_levels == STEPS
    junk = Entity.from_dict({"x": 1, "y": 1, "effect": "punch", "punch_levels": [
        {"price": -5, "boost": 99999, "tint_r": 300, "glow": 3}, "x"] + [{}] * 20})
    assert junk.punch_levels[0] == PunchLevel(price=0.0, boost=1000.0, tint_r=255, glow="")
    assert len(junk.punch_levels) == MAX_POWA_LEVELS - 1
    assert Entity.from_dict({"x": 1, "y": 1}).punch_levels == []


def test_a_map_saved_with_the_older_levels_gets_a_level_for_each():
    old = Entity.from_dict({"x": 1, "y": 1, "effect": "punch", "price": 5000, "powa_levels": 3,
                            "level_price": 2500})
    assert [(p.price, p.boost, p.tint) for p in old.punch_levels] == [(7500.0, 50.0, LEVEL_TINTS[0]),
                                                                       (10000.0, 50.0, LEVEL_TINTS[1])]


def test_a_prefabs_levels_are_copied_not_shared():
    level = levelled_level()
    prefab = level.entities[0].clone(name="Machine")
    level.prefabs = [prefab]
    level.entities = [Entity(2.5, 2.5, prefab="Machine")]
    level.apply_prefabs()
    assert level.entities[0].punch_levels == prefab.punch_levels
    assert level.entities[0].punch_levels[0] is not prefab.punch_levels[0]
    assert level.copy().entities[0].punch_levels[0] is not level.entities[0].punch_levels[0]


def test_a_player_is_told_their_guns_levels_and_junk_is_dropped():
    level = levelled_level()
    game = new_game(guns=[RIFLE])
    game.add_player(0)
    state = game.players[0]
    state.inventory.give_gun(RIFLE)
    state.inventory.punch()
    state.inventory.punch(FIRE, RIFLE, STEPS[0])
    fields = json.loads(json.dumps(private_fields(state, 0)))
    told = inventory_from(fields, level).current()
    assert (told.powa_level, told.gun, told.powa_tint, told.glow) == (2, RIFLE.powered((100.0,)), ORANGE, FIRE)
    fields["guns"][0].update(boosts="x", tint=[1, 2], glow=5)
    junk = inventory_from(fields, level).current()
    assert junk.powa_level == 1 and junk.powa_tint is None and junk.powa_glow == ""


def test_the_hud_shows_the_level_and_draws_the_tinted_gun():
    import hud
    inventory = holding()
    inventory.punch()
    inventory.punch(FIRE, RIFLE, STEPS[0])
    picture = pygame.Surface((hud.WIDTH, hud.HEIGHT))
    hud.draw_hud(picture, pygame.font.Font(None, 18), PlayerStats(), "", inventory, level=levelled_level())


def test_a_joiner_sees_the_hosts_gun_in_its_levels_tint():
    game = new_game(guns=[RIFLE])
    game.level.glows = [FIRE]
    host = HostSession(game, net.Host("pw", port=0))
    client = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), make_world, FIRST_CHARACTER)
    try:
        run([host, client], until=lambda: client.ready)
        inventory = host.game.players[0].inventory
        inventory.give_gun(RIFLE)
        inventory.punch()
        run([host, client], until=lambda: 0 in client.powered)
        assert client.looks[0] == (None, "")
        inventory.punch(FIRE, RIFLE, STEPS[0])
        run([host, client], until=lambda: client.looks.get(0) == (ORANGE, "Fire"))
        assert any(len(s) > 8 and s[8] == powa_tint(ORANGE) for s in client.sprites())
    finally:
        host.close()
        client.close()


# ------------------------------------------------------------------ the editor

def test_the_editor_turns_levels_on_and_sets_each_level(ed):  # noqa: F811
    ed.do("tool:entity")
    ed.map_click((4, 4), 1)
    e = ed.level.entities[-1]
    ed.set_entity("effect", "punch")
    rows = {r.field.key: r.field for r in ed.details_rows()}
    assert rows["punch_on"].get() is False and "level0" not in rows
    rows["punch_on"].set(True)
    assert [(p.price, p.boost, p.tint) for p in e.punch_levels] == [(10000.0, 50.0, LEVEL_TINTS[0]),
                                                                     (15000.0, 50.0, LEVEL_TINTS[1])]
    rows = {r.field.key: r.field for r in ed.details_rows()}
    rows["level1_price"].set(20000.0)
    rows["level0_tint_g"].set(14.6)
    rows["level0_glow"].set(DEFAULT_GLOW)
    assert e.punch_levels[1].price == 20000.0 and e.punch_levels[0].tint_g == 15
    assert e.punch_levels[0].glow == DEFAULT_GLOW
    rows["add_level"].action()
    assert len(e.punch_levels) == 3 and e.punch_levels[2].tint == LEVEL_TINTS[2]
    ed.draw(pygame.display.get_surface())
    rows = {r.field.key: r.field for r in ed.details_rows()}
    rows["level0"].action()                                         # (its header's remove button)
    assert [p.price for p in e.punch_levels] == [20000.0, 20000.0]
    ed.do("undo")
    e = ed.level.entities[-1]                                       # (undo brings back a copy of the map)
    assert len(e.punch_levels) == 3
    {r.field.key: r.field for r in ed.details_rows()}["punch_on"].set(False)
    assert e.punch_levels == []


# ------------------------------------------------------------------ a last level that repeats

def test_a_repeating_last_level_covers_every_level_after_it():
    level = levelled_level()
    level.entities[0].punch_repeat = True
    items = Entities(level, World(level, 64))
    stats, inventory = PlayerStats(money=1e6), holding()
    for _ in range(3):
        use(items, stats, inventory)
    assert items.offer_line(items.items[0], inventory) == ("E: mo-powa level 4 for your Rifle for $12000", 12000.0)
    assert use(items, stats, inventory) == "Mo-powa, baby! Your Rifle is at level 4 for $12000"
    use(items, stats, inventory)
    state = inventory.current()
    assert state.powa_level == 5 and state.powa_boosts == (100.0, 50.0, 50.0, 50.0)
    assert state.gun == RIFLE.powered((100.0, 50.0, 50.0, 50.0)) and state.powa_tint == RED
    assert stats.money == 1e6 - 5000.0 - 8000.0 - 12000.0 * 3


def test_a_repeating_level_stops_at_the_highest_level():
    from entities import punch_level as next_level
    from mapfile import MAX_REPEAT_LEVEL
    machine = levelled_level().entities[0]
    machine.punch_repeat = True
    inventory = holding()
    inventory.punch()
    inventory.current().powa_boosts = (0.0,) * (MAX_REPEAT_LEVEL - 2)
    assert next_level(machine, inventory.current()) == MAX_REPEAT_LEVEL
    inventory.current().powa_boosts += (0.0,)
    assert next_level(machine, inventory.current()) is None


def test_repeat_is_saved_and_the_editor_sets_it(ed):  # noqa: F811
    level = levelled_level()
    level.entities[0].punch_repeat = True
    assert parse_level(json.loads(level_text(level))).entities[0].punch_repeat is True
    ed.do("tool:entity")
    ed.map_click((4, 4), 1)
    e = ed.level.entities[-1]
    ed.set_entity("effect", "punch")
    assert "punch_repeat" not in {r.field.key for r in ed.details_rows()}
    {r.field.key: r.field for r in ed.details_rows()}["punch_on"].set(True)
    {r.field.key: r.field for r in ed.details_rows()}["punch_repeat"].set(True)
    rows = {r.field.key: r.field for r in ed.details_rows()}
    assert e.punch_repeat and rows["level1"].label == "Level 3 and up" and rows["level0"].label == "Level 2"
    ed.draw(pygame.display.get_surface())
    rows["punch_on"].set(False)
    assert e.punch_levels == [] and not e.punch_repeat


def test_with_levels_each_price_row_sits_under_its_own_levels_header(ed):  # noqa: F811
    ed.do("tool:entity")
    ed.map_click((4, 4), 1)
    e = ed.level.entities[-1]
    ed.set_entity("effect", "punch")
    keys = [r.field.key for r in ed.details_rows()]
    assert keys.count("price") == 1 and "level_first" not in keys
    {r.field.key: r.field for r in ed.details_rows()}["punch_on"].set(True)
    {r.field.key: r.field for r in ed.details_rows()}["punch_repeat"].set(True)
    keys = [r.field.key for r in ed.details_rows()]
    assert keys.count("price") == 1
    assert keys.index("punch_on") < keys.index("level_first") < keys.index("price") < keys.index("level0")
    {r.field.key: r.field for r in ed.details_rows()}["level1_price"].set(10000.0)
    {r.field.key: r.field for r in ed.details_rows()}["price"].set(2000.0)
    assert e.price == 2000.0 and [p.price for p in e.punch_levels] == [10000.0, 10000.0]


# ------------------------------------------------------------------ a gun whose damage is its explosion

def test_mo_powa_boosts_the_blast_damage_of_a_gun_that_explodes():
    from mapfile import AmmoType
    from projectiles import Projectiles, blast_of
    raygun = Gun(name="Raygun", damage=0.0, ammo="Ray", powa_boost=50.0)
    ray = AmmoType(name="Ray", explodes=True, blast_radius=3.0, blast_damage=20.0)
    assert blast_of(raygun, ray) is ray and blast_of(raygun, AmmoType()) is None
    assert blast_of(raygun.powered(), ray).blast_damage == 30.0
    assert blast_of(raygun.powered((50.0,) * 10), ray).blast_damage == pytest.approx(20.0 * 1.5 ** 11, rel=1e-3)
    assert blast_of(Gun(blast_mult=2.0), ray).blast_damage == 40.0 and ray.blast_damage == 20.0
    shots = Projectiles()
    shots.fire_one(Player(2.0, 2.0, 0.0), raygun.powered((100.0,)), ray)
    assert shots.bullets[-1].blast.blast_damage == 60.0
    again = Gun.from_dict({"blast_mult": 5000})
    assert again.blast_mult == 1000.0 and Gun.from_dict({}).blast_mult == 1.0


def test_the_gun_editor_shows_blast_damage_for_a_gun_whose_ammo_explodes(ed):  # noqa: F811
    from mapfile import AmmoType
    from test_gun_editor import add_gun
    gun = add_gun(ed)
    keys = [r.field.key for r in ed.details_rows()]
    assert "blast_mult" not in keys and "powa.blast_mult" not in keys
    ed.level.ammo_types = [AmmoType(name="Ray", explodes=True, blast_damage=20.0)]
    gun.ammo = "Ray"
    keys = [r.field.key for r in ed.details_rows()]
    assert "blast_mult" in keys and "powa.blast_mult" in keys
