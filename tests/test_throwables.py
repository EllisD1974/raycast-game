"""Throwables: grenades, smokes, flashes, molotovs and snowballs. How they are thrown (strength, angle and weight), what
they do hitting players and walls (bounce or go off), the timer, what they leave going off (a blast, smoke, fire, a
flash), carrying them and the throw keys, handing them out, and how the clouds and blindness reach a joiner."""
import json
import math
import os
import random
import sys
import time
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import net
from commands import run_command
from entities import Entities
from game import Game, Inputs
from inventory import Inventory
from mapfile import BuyItem, Effect, Entity, Level, StartItem, Throwable, import_things, level_text, parse_level
from session import ClientSession, HostSession, LocalSession, private_fields
from throwables import BLIND_FADE, Cloud, blind_strength, blinding, smoke_between, throw_arc, veil
from world import World

DT = 1 / 60
FRAG = Throwable(name="Frag", size=0.1, fuse=1.5, explodes=True, blast_radius=3.0, blast_damage=60.0)
SMOKE = Throwable(name="Smoke", size=0.1, fuse=0.5, explodes=False, cloud="smoke", cloud_radius=2.0, cloud_time=10.0,
                  cloud_tile=3)
FIRE = Throwable(name="Molotov", size=0.1, fuse=0.0, on_world="explode", on_player="explode", explodes=False,
                 cloud="fire", cloud_radius=1.5, cloud_time=6.0, cloud_damage=20.0, cloud_tile=3)
FLASH = Throwable(name="Flash", size=0.1, fuse=0.5, explodes=False, blind_time=4.0, blind_radius=10.0)
SNOWBALL = Throwable(name="Snowball", size=0.1, weight=0.3, fuse=0.0, on_player="explode", on_world="explode",
                     explodes=False, damage=15.0, max_carry=10)


def game_with(*throwables, friendly_fire=True):
    level = Level.blank(16, 16)
    level.throwables = list(throwables)
    level.settings.friendly_fire = friendly_fire
    game = Game(level, World(level, 16), random.Random(1))
    for pid in (0, 1):
        game.add_player(pid)
    game.players[0].body.x, game.players[0].body.y, game.players[0].body.angle = 3.0, 8.0, 0.0
    game.players[1].body.x, game.players[1].body.y = 14.0, 1.5      # far away by default
    return game


def throw(game, thrown, pitch=0.0, pid=0, seconds=None):
    """Throw one `thrown` and run the world until it went off (or for `seconds`)."""
    body = game.players[pid].body
    body.pitch = pitch
    game.projectiles.throw(body, thrown, pid, game.players[pid].team)
    for _ in range(int((seconds or 12.0) / DT)):
        game.advance_world(DT)
        if not game.projectiles.bullets and seconds is None:
            return


def run(game, seconds):
    for _ in range(int(seconds / DT)):
        game.advance_world(DT)


# ------------------------------------------------------------------ how it is thrown

def test_weight_makes_it_leave_slower_and_fall_faster():
    light, heavy = Throwable(weight=0.25), Throwable(weight=4.0)
    assert light.speed == pytest.approx(2 * Throwable().speed) and heavy.speed == pytest.approx(Throwable().speed / 2)
    assert light.gravity < Throwable().gravity < heavy.gravity
    assert throw_arc(light)[1][0] > throw_arc(Throwable())[1][0] > throw_arc(heavy)[1][0]   # (where each goes off)


def test_it_is_thrown_along_the_aim_tipped_up_by_its_throw_angle():
    game = game_with(FRAG)
    game.projectiles.throw(game.players[0].body, replace(FRAG, throw_lift=30.0), 0)
    (g,) = game.projectiles.bullets
    assert math.degrees(math.atan2(g.vz, g.vx)) == pytest.approx(30.0)
    assert math.hypot(g.vx, g.vz) == pytest.approx(FRAG.speed) and g.vy == pytest.approx(0.0, abs=1e-9)


def test_it_falls_bounces_and_comes_to_rest_on_the_floor():
    game = game_with(FRAG)
    game.projectiles.throw(game.players[0].body, replace(FRAG, fuse=8.0), 0)
    lowest = math.inf
    for _ in range(int(6.0 / DT)):
        game.advance_world(DT)
        lowest = min(lowest, game.projectiles.bullets[0].z)
    (g,) = game.projectiles.bullets
    assert g.rolling and g.z - g.size / 2 == pytest.approx(0.0, abs=0.01)     # resting on the floor
    assert lowest >= g.size / 2 - 0.01                                        # never through it


def test_with_no_timer_it_goes_off_once_it_lies_still():
    game = game_with(FRAG)
    game.projectiles.throw(game.players[0].body, replace(FRAG, fuse=0.0), 0)
    t = 0.0
    while game.projectiles.bullets and t < 20.0:
        game.advance_world(DT)
        t += DT
    assert 1.0 < t < 10.0


# ------------------------------------------------------------------ hitting things

def test_it_bounces_back_off_a_wall_or_goes_off_on_it():
    bouncy = replace(FRAG, throw_lift=0.0, weight=0.1, fuse=8.0, bounce=0.5)
    game = game_with(bouncy)
    game.players[0].body.x = 13.0                       # the wall at x = 15 is 2 cells ahead
    game.projectiles.throw(game.players[0].body, bouncy, 0)
    run(game, 0.4)
    (g,) = game.projectiles.bullets
    assert g.vx < 0.0 and g.x < 15.0
    game = game_with(SNOWBALL)
    game.players[0].body.x = 13.0
    throw(game, SNOWBALL, seconds=0.5)
    assert not game.projectiles.bullets                 # (it went off on the wall)


def test_bouncing_off_a_player_hurts_them_once_but_never_the_thrower():
    ball = replace(SNOWBALL, on_player="bounce", on_world="bounce", fuse=5.0, throw_lift=0.0)
    game = game_with(ball)
    game.players[1].body.x, game.players[1].body.y = 4.5, 8.0      # right in front of the thrower
    game.projectiles.throw(game.players[0].body, ball, 0)
    run(game, 0.4)
    (g,) = game.projectiles.bullets
    assert g.vx < 0.0                                   # (off them, back the way it came)
    assert game.players[1].stats.health == 100.0 - 15.0
    assert game.players[0].stats.health == 100.0


def test_a_snowball_goes_off_on_the_player_it_hits():
    game = game_with(SNOWBALL)
    game.players[1].body.x, game.players[1].body.y = 6.0, 8.0
    throw(game, replace(SNOWBALL, throw_lift=0.0))
    assert game.players[1].stats.health == 100.0 - 15.0 and not game.projectiles.bullets


def test_hit_damage_spares_teammates_without_friendly_fire():
    game = game_with(SNOWBALL, friendly_fire=False)
    game.level.settings.mode = "coop"
    game.players[0].team = game.players[1].team = 1
    game.players[1].body.x, game.players[1].body.y = 6.0, 8.0
    throw(game, replace(SNOWBALL, throw_lift=0.0))
    assert game.players[1].stats.health == 100.0


# ------------------------------------------------------------------ going off

def test_a_frag_explodes_when_its_timer_runs_out_hurting_who_is_near():
    game = game_with(FRAG)
    game.projectiles.throw(game.players[0].body, FRAG, 0)
    run(game, 1.4)
    assert game.projectiles.bullets
    game.players[1].body.x, game.players[1].body.y = game.projectiles.bullets[0].x + 1.0, 8.0
    run(game, 0.2)
    assert not game.projectiles.bullets and game.players[1].stats.health < 100.0


def test_smoke_leaves_a_cloud_that_hides_what_is_behind_it_and_then_goes():
    game = game_with(SMOKE)
    throw(game, SMOKE)
    (cloud,) = game.clouds
    assert cloud.kind == "smoke" and cloud.z == pytest.approx(0.0, abs=0.01) and cloud.owner == 0
    run(game, 2.0)                                      # (it grows to its full size)
    behind, in_front = (cloud.x + 4.0, cloud.y, 0.5), (cloud.x - 4.0, cloud.y, 0.5)
    assert smoke_between(game.clouds, in_front, behind)
    assert not smoke_between(game.clouds, in_front, (cloud.x - 3.0, cloud.y + 3.0, 0.5))
    assert veil(game.clouds, (cloud.x, cloud.y, 0.5))[3] > 0.8      # standing in it: smoke is all there is to see
    assert veil(game.clouds, in_front) is None
    run(game, 9.0)
    assert not game.clouds


def test_smoke_hides_the_names_of_players_behind_it():
    game = game_with(SMOKE)
    game.players[1].body.x, game.players[1].body.y = 12.0, 8.0
    eye = (3.0, 8.0, 0.5)
    assert [label[3] for label in game.labels(0, looking_from=eye)] == ["Player 2"]
    game.clouds = [Cloud(1, "smoke", 8.0, 8.0, 0.0, 2.0, 10.0, 8.0)]
    assert game.labels(0, looking_from=eye) == []


def test_a_molotov_bursts_into_fire_where_it_lands_that_hurts_for_the_thrower():
    game = game_with(FIRE)
    throw(game, FIRE)
    (cloud,) = game.clouds
    assert cloud.kind == "fire" and 3.5 < cloud.x < 15.0
    victim = game.players[1]
    victim.body.x, victim.body.y = cloud.x, cloud.y
    run(game, 2.0)
    assert victim.stats.health == pytest.approx(100.0 - 40.0, abs=10.0)
    victim.stats.health, game.level.settings.kill_score = 1.0, 5
    run(game, 1.0)
    assert game.players[0].stats.score > 0              # (it knocked them out: the thrower's)


def test_fire_spares_teammates_without_friendly_fire():
    game = game_with(FIRE, friendly_fire=False)
    game.level.settings.mode = "coop"
    game.players[0].team = game.players[1].team = 1
    game.clouds = [Cloud(1, "fire", 14.0, 1.5, 0.0, 1.5, 6.0, 6.0, damage=20.0, owner=0)]
    run(game, 1.0)
    assert game.players[1].stats.health == 100.0


def test_a_flash_blinds_who_looks_at_it_more_than_who_looks_away():
    game = game_with(FLASH)
    looking, away = game.players[0], game.players[1]
    away.body.x, away.body.y, away.body.angle = 3.0, 9.0, math.pi        # beside the thrower, facing back
    throw(game, FLASH)
    assert looking.blind > 1.0 and 0.0 < away.blind < looking.blind
    assert blind_strength(looking.blind) == 1.0


def test_a_flash_behind_a_wall_blinds_nobody():
    game = game_with(FLASH)
    game.world.close_cells([(8, y) for y in range(16)], 1)      # a wall across the room
    game.players[1].body.x, game.players[1].body.y, game.players[1].body.angle = 12.0, 8.0, math.pi
    game.blind(FLASH, 10.0, 8.0, 0.5)                   # on the far side of it from the thrower
    assert game.players[0].blind == 0.0 and game.players[1].blind > 0.0


def test_blinding_falls_off_with_distance_and_turning_away():
    straight = blinding(4.0, 10.0, 2.0, 0.0, 0.5, (0.0, 0.0, 0.5), 0.0, 0.0)
    aside = blinding(4.0, 10.0, 2.0, 0.0, 0.5, (0.0, 0.0, 0.5), math.pi / 2, 0.0)
    behind = blinding(4.0, 10.0, 2.0, 0.0, 0.5, (0.0, 0.0, 0.5), math.pi, 0.0)
    far = blinding(4.0, 10.0, 8.0, 0.0, 0.5, (0.0, 0.0, 0.5), 0.0, 0.0)
    assert straight > aside > behind > 0.0 and straight > far > 0.0
    assert blinding(4.0, 10.0, 11.0, 0.0, 0.5, (0.0, 0.0, 0.5), 0.0, 0.0) == 0.0
    assert blind_strength(BLIND_FADE / 2) == pytest.approx(0.5)


# ------------------------------------------------------------------ carrying and the keys

def test_how_many_are_carried_is_what_can_be_thrown_up_to_the_most_carried():
    inventory = Inventory()
    assert inventory.add_throwable(FRAG, 5) == 3 and inventory.throwables == {"Frag": 3}
    assert inventory.add_throwable(FRAG, 1) == 0
    assert inventory.take_throwable(0.5) == "Frag" and inventory.throwables == {"Frag": 2}
    assert inventory.take_throwable(0.5) == ""          # (not again until the delay is over)
    inventory.update(0.6, False)
    assert inventory.take_throwable(0.5) == "Frag"
    inventory.update(0.6, False)
    inventory.take_throwable(0.5)
    assert inventory.throwables == {} and inventory.selected_throwable() == ""


def test_q_throws_the_chosen_one_and_t_chooses_the_next():
    game = game_with(FRAG, SMOKE)
    inventory = game.players[0].inventory
    inventory.add_throwable(FRAG, 2)
    inventory.add_throwable(SMOKE, 1)
    game.tick({0: Inputs(next_throwable=True)}, DT)
    assert inventory.selected_throwable() == "Smoke"
    game.tick({0: Inputs(throw=True)}, DT)
    assert [b.thrown.name for b in game.projectiles.bullets] == ["Smoke"]
    assert inventory.throwables == {"Frag": 2} and inventory.selected_throwable() == "Frag"     # (none left: the next)


def test_nothing_carried_throws_nothing():
    game = game_with(FRAG)
    game.tick({0: Inputs(throw=True)}, DT)
    assert not game.projectiles.bullets


def test_the_throw_keys_go_over_the_network():
    back = Inputs.from_dict(Inputs(throw=True, next_throwable=True).to_dict())
    assert back.throw and back.next_throwable
    assert not Inputs.from_dict({}).throw


def test_items_the_starting_loadout_and_the_buy_menu_hand_them_out():
    game = game_with(FRAG)
    game.level.settings.start_items = [StartItem("throwable", "Frag", 2)]
    game.respawn(game.players[0])
    assert game.players[0].inventory.throwables == {"Frag": 2}
    game.level.settings.buy_menu, game.level.settings.buy_cost = True, "free"
    game.level.settings.buy_items = [BuyItem(kind="throwable", item="Frag", amount=1)]
    assert game.buy(0, 0).startswith("Bought") and game.players[0].inventory.throwables == {"Frag": 3}
    assert game.buy(0, 0) == "You cannot carry more Frag"
    game.level.entities = [Entity(1.5, 1.5, effect="throwable", item="Frag", amount=2)]
    items = Entities(game.level, game.world)
    inventory = Inventory()
    Entities._apply(game.level.entities[0], game.players[1].stats, inventory, {}, items.throwables)
    assert inventory.throwables == {"Frag": 2}


def test_give_hands_out_a_throwable():
    game = game_with(FRAG)
    assert run_command(game, 0, "/give frag") == "You have 3 Frag"
    game.players[0].inventory.throwables = {}
    assert run_command(game, 0, "/give frag 1") == "You have 1 Frag"


# ------------------------------------------------------------------ map file and network

def test_throwables_are_saved_and_loaded():
    level = Level.blank(6, 6)
    level.throwables = [replace(FIRE, cloud_effect="flames", explosion_effects=("splash",), weight=0.6,
                                throw_lift=20.0, max_carry=2)]
    loaded = parse_level(json.loads(level_text(level)), "test")
    assert loaded.throwables == level.throwables and loaded.copy().throwables == level.throwables
    assert Throwable.from_dict({"on_player": "stick", "weight": 70}).on_player == "bounce"
    assert Throwable.from_dict({"weight": 70}).weight == 10.0


def test_importing_a_throwable_brings_the_effects_it_uses():
    source = Level.blank(5, 5)
    source.effects = [Effect(name="Boom")]
    source.throwables = [replace(FRAG, trail="Boom")]
    level = Level.blank(5, 5)
    import_things(level, source, {("throwables", "Frag")})
    assert [t.name for t in level.throwables] == ["Frag"] and [e.name for e in level.effects] == ["Boom"]


def test_clouds_go_to_a_joiner_and_junk_is_ignored():
    cloud = Cloud(4, "fire", 1.5, 2.5, 0.0, 1.5, 6.0, 3.25, 40, (255, 120, 30), "flames", 20.0, 0)
    back = Cloud.from_list(cloud.to_list())
    assert (back.ident, back.kind, back.x, back.y, back.radius, back.left, back.tile, back.color, back.effect) == (
        4, "fire", 1.5, 2.5, 1.5, 3.25, 40, (255, 120, 30), "flames")
    assert Cloud.from_list([4, "lava", 1, 2, 0, 1, 6, 3, 40, [1, 2, 3], ""]) is None
    assert Cloud.from_list("junk") is None


def test_a_player_is_told_what_they_carry_and_how_long_they_are_blinded():
    game = game_with(FLASH)
    state = game.players[0]
    state.blind = 2.5
    state.inventory.add_throwable(FLASH, 2)
    fields = private_fields(state, 0)
    assert fields["blind"] == 2.5 and fields["throwables"] == {"Flash": 2} and fields["throwable"] == "Flash"


def test_clouds_are_drawn_as_puffs():
    game = game_with(SMOKE)
    session = LocalSession(game)
    game.clouds = [Cloud(1, "smoke", 5.0, 5.0, 0.0, 2.0, 10.0, 8.0, tile=3, effect="")]
    puffs = [s for s in session.sprites() if s[4] == 3]
    assert len(puffs) >= 8 and all(0.0 < s[6] <= 1.0 for s in puffs)
    game.clouds[0].tile = -1
    assert not [s for s in session.sprites() if s[4] == 3]


def test_a_joiner_sees_the_clouds_its_throwables_and_is_blinded():
    game = game_with(SMOKE)
    game.remove_player(1)                               # (the joiner comes in as player 1)
    host = HostSession(game, net.Host("pw", port=0))
    try:
        client = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), lambda level: World(level, 16))

        def until(done):
            end = time.monotonic() + 3.0
            while time.monotonic() < end:
                host.step(Inputs(), DT)
                client.step(Inputs(), DT)
                if done():
                    return
                time.sleep(0.005)
            raise AssertionError("timed out")

        until(lambda: client.ready)
        game.clouds = [Cloud(7, "smoke", 5.0, 5.0, 0.0, 2.0, 10.0, 9.0, tile=3)]
        game.players[client.id].blind = 3.0
        game.players[client.id].inventory.add_throwable(SMOKE, 2)
        until(lambda: client.clouds() and client.me.blind > 2.0 and client.me.inventory.throwables)
        assert client.clouds()[0].ident == 7 and client.me.inventory.throwables == {"Smoke": 2}
        assert [s for s in client.sprites() if s[4] == 3]
    finally:
        host.close()
