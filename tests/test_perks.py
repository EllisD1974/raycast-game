"""Perk dispensers: Juggernaut (more max health), Quick revive (reviving others faster, and getting back up alone)
Double tap (guns firing faster) and Fast hands (guns reloading faster), bought with the use key, lost on going down, shown on the HUD, set in the editor and told to joiners."""
import json
import math
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import hud
import physics
from entities import Entities, PlayerStats, give_perk, lose_perks
from game import Game, Inputs
from inventory import Inventory
from mapfile import Entity, Gun, Level, MapSettings, level_text, parse_level
from session import inventory_from, perks_from, private_fields
from test_gun_editor import ed  # noqa: F401  (the editor fixture)
from test_session import FIRST_CHARACTER, new_game
from test_zombies import DT, down, go_live, place, play, zombie_game
from world import World


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def dispenser_level(effect, **settings):
    level = Level.blank(12, 12)
    level.entities.append(Entity(4.5, 4.5, tile=12, effect=effect, mode="persistent", size=0.5,
                                 **{"price": 2500.0, "amount": 150.0, **settings}))
    return level


def running(level):
    return Entities(level, World(level, 64))


def by_it():
    return physics.Player(4.5, 5.0, 0.0)


def use(items, stats, who=1):
    return items.buy(by_it(), stats, Inventory(), who=who)


# ------------------------------------------------------------------ buying

def test_juggernaut_raises_max_health_and_health_once():
    items = running(dispenser_level("juggernaut"))
    stats = PlayerStats(health=60.0, money=3000.0)
    assert items.offer_line(items.offer(by_it(), 1), None, stats) == ("E: buy Juggernaut for $2500", 2500.0)
    assert use(items, stats) == "Got Juggernaut for $2500"
    assert (stats.max_health, stats.health, stats.money) == (250.0, 210.0, 500.0)
    assert stats.perks == {"juggernaut": 150.0}
    assert items.picked == [(1, items.items[0].entity)]                 # (a zombies trigger can hear of it)
    stats.money = 3000.0
    assert use(items, stats) == "You already have Juggernaut" and stats.max_health == 250.0
    assert items.offer_line(items.items[0], None, stats) == ("You have Juggernaut", math.inf)


def test_without_the_money_no_perk():
    items = running(dispenser_level("quick_revive"))
    stats = PlayerStats(money=100.0)
    assert use(items, stats) == "Not enough money for Quick revive ($2500)" and stats.perks == {}


def test_touching_a_dispenser_does_nothing():
    items = running(dispenser_level("juggernaut", price=0.0))
    stats = PlayerStats()
    assert items.touch(by_it(), stats, Inventory()) == [] and stats.perks == {}


def test_losing_perks_takes_the_extra_health_away():
    stats = PlayerStats()
    give_perk(stats, "juggernaut", 150.0)
    give_perk(stats, "quick_revive", 2.0)
    lose_perks(stats)
    assert stats.perks == {} and stats.max_health == 100.0 and stats.health == 100.0


def test_dispensers_survive_save_and_load():
    level = dispenser_level("quick_revive", amount=3.0)
    e = parse_level(json.loads(level_text(level))).entities[0]
    assert (e.effect, e.amount, e.price) == ("quick_revive", 3.0, 2500.0)


def test_an_old_self_revive_dispenser_loads_as_quick_revive():
    data = json.loads(level_text(dispenser_level("juggernaut")))
    data["entities"][0].update(effect="self_revive", amount=5.0)
    e = parse_level(data).entities[0]
    assert (e.effect, e.amount, e.price) == ("quick_revive", 2.0, 2500.0)


# ------------------------------------------------------------------ quick revive and dying

def test_outside_zombies_quick_revive_gets_you_up_at_once_where_you_are():
    game = new_game()
    game.add_player(0)
    state = game.players[0]
    give_perk(state.stats, "quick_revive", 2.0)
    body = state.body
    game.hurt(0, 10000)
    assert state.body is body and state.stats.health == 50.0 and state.stats.perks == {}
    game.hurt(0, 10000)                                             # (used up: this time they are knocked out)
    assert state.body is not body and state.stats.health == 100.0


def test_being_knocked_out_loses_perks():
    game = new_game()
    game.add_player(0)
    give_perk(game.players[0].stats, "juggernaut", 150.0)
    game.hurt(0, 10000)
    assert game.players[0].stats.perks == {} and game.players[0].stats.max_health == 100.0


def test_in_zombies_going_down_loses_perks():
    game = zombie_game(players=(0, 1))
    go_live(game)
    give_perk(game.players[1].stats, "juggernaut", 150.0)
    game.hurt(1, 10000)
    assert 1 in game.round.downed and game.players[1].stats.perks == {}
    assert game.players[1].stats.max_health == 100.0


def test_in_zombies_quick_revive_goes_down_alone_and_gets_back_up():
    game = zombie_game(revive_health=40.0, revive_time=1.0)
    go_live(game)
    give_perk(game.players[0].stats, "quick_revive", 2.0)
    game.hurt(0, 10000)
    assert 0 in game.round.downed and game.round.phase == "live"    # alone, but not game over
    assert game.round.view().revives[0][0] == 0                     # (reviving themselves)
    assert play(game, 1.5, until=lambda: 0 not in game.round.downed)
    assert game.players[0].alive and game.players[0].stats.health == 40.0 and game.players[0].stats.perks == {}
    game.hurt(0, 10000)                                             # (used up: alone, that is game over now)
    assert game.round.phase == "over"


def test_with_a_teammate_standing_quick_revive_just_goes_down():
    game = zombie_game(players=(0, 1))
    go_live(game)
    give_perk(game.players[1].stats, "quick_revive", 2.0)
    game.hurt(1, 10000)
    assert 1 in game.round.downed and 1 not in game.round.revives    # (waiting for the teammate, as usual)
    assert game.players[1].stats.perks == {}


def test_nobody_else_can_revive_a_player_reviving_themselves():
    game = zombie_game(players=(0, 1))
    go_live(game)
    game.hurt(0, 10000)                                             # (0 is down: 1 is the last one standing)
    give_perk(game.players[1].stats, "quick_revive", 2.0)
    game.hurt(1, 10000)
    assert game.round.revives[1][0] == 1 and game.round.phase == "live"


def test_quick_revive_revives_teammates_faster():
    game = zombie_game(players=(0, 1), revive_time=1.0)
    go_live(game)
    give_perk(game.players[0].stats, "quick_revive", 2.0)
    down(game, 1)
    place(game.players[1].body, 5.5, 5.5)
    place(game.players[0].body, 6.2, 5.5)
    play(game, 0.6, {0: Inputs(use=True)})                          # (half the map's revive time is enough)
    assert 1 not in game.round.downed and game.players[1].alive


def test_without_quick_revive_it_takes_the_whole_revive_time():
    game = zombie_game(players=(0, 1), revive_time=1.0)
    go_live(game)
    down(game, 1)
    place(game.players[1].body, 5.5, 5.5)
    place(game.players[0].body, 6.2, 5.5)
    play(game, 0.6, {0: Inputs(use=True)})
    assert 1 in game.round.downed


def shots_in(game, seconds):
    shots = 0
    for _ in range(round(seconds / DT)):
        shots += game.tick({0: Inputs(fire=True)}, DT)[0].fired
    return shots


def test_double_tap_fires_faster():
    gun = Gun(name="Rifle", mode="auto", fire_rate=5.0, mag_size=1000, start_ammo=0)
    plain, tapped = new_game(guns=[gun]), new_game(guns=[gun])
    for game in (plain, tapped):
        game.add_player(0)
        game.players[0].inventory.give_gun(gun)
    give_perk(tapped.players[0].stats, "double_tap", 2.0)
    plain_shots, tapped_shots = shots_in(plain, 2.0), shots_in(tapped, 2.0)
    assert plain_shots == 10 and tapped_shots >= 1.7 * plain_shots          # (frame steps round a little off)


def test_fast_hands_reloads_faster():
    gun = Gun(name="Rifle", mode="auto", fire_rate=5.0, mag_size=1, start_ammo=1000, reload_time=1.0)
    plain, quick = new_game(guns=[gun]), new_game(guns=[gun])
    for game in (plain, quick):
        game.add_player(0)
        game.players[0].inventory.give_gun(gun)
    give_perk(quick.players[0].stats, "fast_hands", 2.0)
    plain_shots, quick_shots = shots_in(plain, 4.0), shots_in(quick, 4.0)
    assert quick_shots >= 1.7 * plain_shots


def test_bomb_rounds_keep_juggernauts_health():
    level = Level.blank(12, 12)
    level.settings = MapSettings(mode="bomb")
    game = Game(level, World(level, 32), random.Random(1), character_tile=FIRST_CHARACTER)
    game.add_player(0)
    game.round.new_round()
    give_perk(game.players[0].stats, "juggernaut", 150.0)
    game.round.new_round()                                          # (lived through it: keeps what they have)
    assert game.players[0].stats.max_health == 250.0 and game.players[0].stats.health == 250.0


# ------------------------------------------------------------------ the HUD, the network and the editor

def test_the_hud_lists_the_perks():
    picture = pygame.Surface((hud.WIDTH, hud.HEIGHT))
    stats = PlayerStats()
    give_perk(stats, "juggernaut", 150.0)
    hud.draw_hud(picture, pygame.font.Font(None, 18), stats, "")


def test_a_player_is_told_their_perks_and_junk_is_dropped():
    game = new_game()
    game.add_player(0)
    give_perk(game.players[0].stats, "juggernaut", 150.0)
    fields = json.loads(json.dumps(private_fields(game.players[0], 0)))
    assert perks_from(fields) == {"juggernaut": 150.0}
    assert perks_from({"perks": {"juggernaut": "x", "flying": 1, "self_revive": True}}) == {} and perks_from({}) == {}
    inventory_from(fields, game.level)


def test_a_dispenser_has_no_mode_a_price_and_its_own_amount_row(ed):  # noqa: F811
    ed.do("tool:entity")
    ed.map_click((4, 4), 1)
    e = ed.level.entities[-1]
    ed.set_entity("effect", "juggernaut")
    rows = {r.field.key: r.field for r in ed.details_rows()}
    assert (e.mode, e.price, e.amount) == ("persistent", 2500.0, 150.0)
    assert "mode" not in rows and rows["amount"].label == "Max health +"
    ed.set_entity("effect", "quick_revive")
    rows = {r.field.key: r.field for r in ed.details_rows()}
    assert e.amount == 2.0 and rows["amount"].label == "Revive speed" and "mode" not in rows
    ed.set_entity("effect", "double_tap")
    rows = {r.field.key: r.field for r in ed.details_rows()}
    assert e.amount == 1.5 and rows["amount"].label == "Fire rate" and "mode" not in rows
    ed.set_entity("effect", "fast_hands")
    rows = {r.field.key: r.field for r in ed.details_rows()}
    assert e.amount == 2.0 and rows["amount"].label == "Reload speed" and "mode" not in rows
