"""Hit zones (headshots): on a map with hit_zones on, where a bullet strikes a body counts: the head takes the gun's
head_mult times its damage, the legs its legs_mult (an enemy kind's own head_mult on top, and its head_kill_reward
for a kill by a shot to the head). The shooter is told of each hit, for the hit marker (projectiles.py, game.py,
zombies.py, mapfile.py, session.py, hud.py)."""
import json
import math
import os
import random
import sys
from dataclasses import replace
from types import SimpleNamespace

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import map_editor

from constants import HEAD_ZONE, LEGS_ZONE, PLAYER_HEIGHT
from game import Events, Game
from hud import HIT_MARKER_TIME, draw_hit_marker, hit_marker
from mapfile import AmmoType, Enemy, Gun, Level, MapSettings, level_text, parse_level
from projectiles import hit_zone, melee_strike
from session import ClientSession
from test_zombies import go_live, play, zombie_game
from world import World

DT = 1 / 60


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()
RIFLE = Gun(name="Rifle", damage=20.0, head_mult=3.0, legs_mult=0.5, raycast=True, tracer=False)


def two_player_game(hit_zones=True):
    level = Level.blank(12, 12)
    level.settings.hit_zones = hit_zones
    game = Game(level, World(level, 16), random.Random(1))
    for pid in (0, 1):
        game.add_player(pid)
    shooter, target = game.players[0].body, game.players[1].body
    shooter.x, shooter.y, shooter.angle = 3.0, 6.0, 0.0
    target.x, target.y = 6.0, 6.0
    shooter.z = target.z
    return game


def aim_at(game, share):
    """Player 0 looks at the height `share` of the way up player 1's body."""
    shooter, target = game.players[0].body, game.players[1].body
    start_z = shooter.eye_z - 0.03
    goal_z = target.z + PLAYER_HEIGHT * share
    shooter.pitch = math.atan2(goal_z - start_z, target.x - shooter.x)


def shoot(game, gun=RIFLE, share=0.5):
    aim_at(game, share)
    for start, end, hit in game.projectiles.raycast(game.world, game.players[0].body, gun, AmmoType(range=30.0),
                                                    game.targets(), 0):
        if hit is not None:
            game.strike(hit)
    return game.players[1].stats.health


# ------------------------------------------------------------------ zones

def test_a_body_is_split_into_head_body_and_legs_by_height():
    assert hit_zone(0.95, 0.0, 1.0) == "head"
    assert hit_zone(HEAD_ZONE, 0.0, 1.0) == "head"
    assert hit_zone(0.5, 0.0, 1.0) == "body"
    assert hit_zone(LEGS_ZONE - 0.01, 0.0, 1.0) == "legs"
    assert hit_zone(2.9, 2.0, 1.0) == "head"                # (measured from the feet)


def test_a_shot_to_the_head_body_or_legs_does_the_guns_multiple_of_its_damage():
    assert shoot(two_player_game(), share=0.85) == 100.0 - 60.0
    assert shoot(two_player_game(), share=0.5) == 100.0 - 20.0
    assert shoot(two_player_game(), share=0.1) == 100.0 - 10.0


def test_without_hit_zones_every_hit_does_the_guns_damage():
    assert shoot(two_player_game(hit_zones=False), share=0.85) == 80.0
    assert shoot(two_player_game(hit_zones=False), share=0.1) == 80.0


def test_a_flying_bullet_to_the_head_counts_too():
    game = two_player_game()
    aim_at(game, 0.85)
    game.projectiles.fire(game.players[0].body, replace(RIFLE, raycast=False), AmmoType(speed=20.0, range=30.0), 0)
    for _ in range(60):
        game.advance_world(DT)
    assert game.players[1].stats.health == 40.0


def test_a_melee_swing_strikes_no_zone():
    game = two_player_game()
    shooter = game.players[0].body
    game.players[1].body.x = shooter.x + 0.6
    hit = melee_strike(game.world, shooter, Gun(shot="melee", damage=30.0, head_mult=5.0), None, game.targets(), 0)
    assert hit.target == 1 and hit.zone == ""
    game.strike(hit)
    assert game.players[1].stats.health == 70.0


# ------------------------------------------------------------------ the shooter is told (the hit marker)

def test_the_shooter_hears_of_each_hit_its_zone_and_a_kill():
    game = two_player_game()
    shoot(game, share=0.85)
    assert game.take_dealt() == {0: [["head", False]]}
    game.players[1].stats.health = 10.0
    shoot(game, share=0.5)
    assert game.take_dealt() == {0: [["body", True]]}


def test_without_hit_zones_a_hit_is_still_told_with_no_zone():
    game = two_player_game(hit_zones=False)
    shoot(game, share=0.85)
    assert game.take_dealt() == {0: [["", False]]}


def test_a_step_hands_the_shooter_their_hits():
    game = two_player_game()
    shoot(game, share=0.85)
    events = game.tick({}, DT)
    assert events[0].hits == [["head", False]] and events[1].hits == []
    assert Events(hits=[["head", False]]).then(Events(hits=[["", True]])).hits == [["head", False], ["", True]]


def test_a_joiner_reads_its_hits_from_the_events_and_drops_junk():
    joiner = SimpleNamespace(owed=Events(), heard=[])
    ClientSession.apply_events(joiner, {"hits": [["head", True], ["neck", False], ["body", 1], "x", ["legs", False]]})
    assert joiner.owed.hits == [["head", True], ["legs", False]]


def test_the_hit_marker_shows_a_kill_over_a_headshot_over_a_hit_and_fades():
    assert hit_marker(None, [["body", False]], DT) == (HIT_MARKER_TIME, "hit")
    assert hit_marker(None, [["body", False], ["head", False]], DT) == (HIT_MARKER_TIME, "head")
    assert hit_marker(None, [["head", False], ["", True]], DT) == (HIT_MARKER_TIME, "kill")
    assert hit_marker((0.2, "kill"), [["body", False]], DT)[1] == "kill"
    assert hit_marker((0.1, "hit"), [], 0.05) == (0.05, "hit")
    assert hit_marker((0.01, "hit"), [], 0.05) is None
    picture = pygame.Surface((64, 36))
    draw_hit_marker(picture, (HIT_MARKER_TIME, "head"))
    assert picture.get_at((32 + 5, 18 + 5))[:3] == (255, 210, 60)
    draw_hit_marker(picture, None)                          # (nothing to draw)


# ------------------------------------------------------------------ zombies

def zombie_with(**kind):
    game = zombie_game(enemies=[Enemy(health=100, speed=0.0, hit_reward=10, kill_reward=60, **kind)],
                       zombie_count=[[1, 3]], drop_chance=0.0)
    game.level.settings.hit_zones = True
    go_live(game)
    play(game, 0.5)
    return game, next(iter(game.round.enemies.values()))


def test_an_enemy_kinds_head_mult_multiplies_a_shot_to_its_head():
    game, enemy = zombie_with(head_mult=0.5)
    assert game.round.hurt_target(("z", enemy.ident), 40, 0, None, "head") is False
    assert enemy.health == 80
    game.round.hurt_target(("z", enemy.ident), 40, 0, None, "body")
    assert enemy.health == 40


def test_a_kill_by_a_headshot_pays_the_head_kill_reward():
    game, enemy = zombie_with(head_kill_reward=150)
    money = game.players[0].stats.money
    assert game.round.hurt_target(("z", enemy.ident), 1000, 0, None, "head") is True
    assert game.players[0].stats.money == money + 150
    other = next(iter(game.round.enemies.values()), None)
    if other is not None:
        money = game.players[0].stats.money
        game.round.hurt_target(("z", other.ident), 1000, 0, None, "body")
        assert game.players[0].stats.money == money + 60


# ------------------------------------------------------------------ the map file

def test_hit_zones_and_the_multipliers_are_saved_and_loaded_and_bad_values_repaired():
    level = Level.blank(8, 8)
    level.settings.hit_zones = True
    level.guns.append(Gun(name="Rifle", head_mult=3.0, legs_mult=0.5))
    level.enemies.append(Enemy(head_mult=0.25, head_kill_reward=200))
    again = parse_level(json.loads(level_text(level)))
    assert again.settings.hit_zones is True
    gun = next(g for g in again.guns if g.name == "Rifle")
    assert (gun.head_mult, gun.legs_mult) == (3.0, 0.5)
    assert (again.enemies[-1].head_mult, again.enemies[-1].head_kill_reward) == (0.25, 200)
    assert MapSettings.from_dict({}).hit_zones is False
    assert Gun.from_dict({"head_mult": -4, "legs_mult": "x"}).head_mult == 0.0
    assert Gun.from_dict({"legs_mult": "x"}).legs_mult == Gun().legs_mult


# ------------------------------------------------------------------ the editor

def names(fields):
    return {f.key for f in fields}


def test_the_editor_shows_the_head_and_legs_settings_only_with_hit_zones_on(tmp_path):
    editor = map_editor.Editor(str(tmp_path / "m.json"))
    gun, enemy = Gun(name="Rifle"), Enemy()
    assert "hit_zones" in names(editor.rules_fields())
    assert not {"head_mult", "legs_mult"} & names(editor.gun_fields(gun))
    assert not {"head_mult", "head_kill_reward"} & names(editor.enemy_fields(enemy))
    editor.set_rule("hit_zones", True)
    assert editor.level.settings.hit_zones is True
    assert {"head_mult", "legs_mult"} <= names(editor.gun_fields(gun))
    assert "head_mult" not in names(editor.gun_fields(Gun(name="Knife", shot="melee")))
    assert {"head_mult", "head_kill_reward"} <= names(editor.enemy_fields(enemy))
    assert "headshots" in editor.rules_summary()
