"""Enemies climbing walls where the map lets them (the site layer's CLIMB_SITE; pathing.py, zombies.ZombieRound.climb):
up the side of a building to a boarded window, tearing the boards off hanging at the top, then in."""
import json
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest
from test_session import FIRST_CHARACTER
from test_zombies import go_live, place, play, zombie_level

import map_editor
from game import Game
from mapfile import CLIMB_SITE, Attack, Barricade, Enemy, Level, level_text, parse_level
from pathing import STRAIGHT, Pathing
from world import World

LEDGE = 2.0                                     # how high the players' side is
WINDOW = (12, 5)                                # the boarded window in the wall between the two sides
FOOT = (13, 5)                                  # the cell outside it enemies climb up from


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1400, 860), pygame.RESIZABLE)
    yield
    pygame.quit()


def climb_level(climb=True, boards=3, **kwargs):
    """The zombie room with the players' side (x up to 12) LEDGE up, behind a wall at x = 12 with one boarded window at
    WINDOW at that height; enemies come in on the ground on the right, and (with `climb`) may climb up from FOOT."""
    level = zombie_level(**kwargs)
    for y in range(1, 11):
        for x in range(1, 19):
            level.set("ceil_h", x, y, 4.0)
            if x <= 12:
                level.set("floor_h", x, y, LEDGE)
        if (12, y) != WINDOW:
            level.set("walls", 12, y, 1)
    if climb:
        level.set("site", *FOOT, CLIMB_SITE)
    level.barricades = [Barricade(*WINDOW, boards=boards, repair_time=0.5, reward=10)] if boards else []
    return level


def climb_game(**kwargs):
    level = climb_level(**kwargs)
    game = Game(level, World(level, 32), random.Random(1), character_tile=FIRST_CHARACTER)
    game.add_player(0)
    return game


def test_a_climb_site_lets_climbing_bodies_up_a_wall_onto_a_floor_too_high_to_step_onto():
    world = World(climb_level(boards=0), 32).for_enemies()
    assert world.climb_on[0, FOOT[1], FOOT[0]] == 1
    paths = Pathing(world, 0.8, climbs=True)
    field = paths.field((0, 5, 5))
    assert field.reachable(0, 16, 5)
    assert paths.climbs_to((0, *FOOT), (0, *WINDOW))
    assert not paths.climbs_to((0, 14, 5), (0, *FOOT))
    # A cell climbed costs a cell more for each cell of height (a walk round is taken unless it is much longer).
    assert field.at(0, *FOOT) == field.at(0, *WINDOW) + STRAIGHT + round(LEDGE * STRAIGHT)
    assert not Pathing(world, 0.8).field((0, 5, 5)).reachable(0, 16, 5)        # (a body that does not climb)
    no_site = World(climb_level(climb=False, boards=0), 32).for_enemies()
    assert not Pathing(no_site, 0.8, climbs=True).field((0, 5, 5)).reachable(0, 16, 5)


def test_a_climb_goes_straight_up_never_round_a_corner():
    level = climb_level(boards=0)
    for y in range(4, 7):
        level.set("site", 13, y, CLIMB_SITE)
    paths = Pathing(World(level, 32).for_enemies(), 0.8, climbs=True)
    moves = dict(paths.moves[(0, 13, 4)])
    assert (0, 12, 5) not in moves                  # (a diagonal up to the window from beside it)
    assert dict(paths.moves[(0, 13, 5)])[(0, 12, 5)] > STRAIGHT


def test_no_room_to_climb_under_a_low_ceiling_is_no_way_up():
    level = climb_level(boards=0)
    level.set("ceil_h", *FOOT, LEDGE + 0.5)         # (the body cannot get its height up there)
    paths = Pathing(World(level, 32).for_enemies(), 0.8, climbs=True)
    assert not paths.climbs_to((0, *FOOT), (0, *WINDOW))


def test_enemies_climb_up_to_a_window_tear_its_boards_off_hanging_there_and_climb_in():
    game = climb_game(enemies=[Enemy(speed=3.0, break_rate=0.5, climb_speed=1.5, attacks=[Attack(damage=10)])],
                      zombie_count=[[1, 1]])
    me = game.players[0]
    place(me.body, 3.5, 5.5)
    me.body.z = LEDGE
    go_live(game)
    assert play(game, 2.0, until=lambda: game.round.enemies)
    enemy = next(iter(game.round.enemies.values()))
    assert play(game, 10.0, until=lambda: enemy.climb is not None)
    assert 0.0 < enemy.body.x - 13.0 < 0.5           # at the foot of the wall
    assert play(game, 5.0, until=lambda: game.round.boards[0] < 3)
    assert enemy.body.z == pytest.approx(LEDGE)      # up at the window, hanging on outside it ...
    assert enemy.body.x > 13.0 and enemy.climb is not None
    assert play(game, 3.0, until=lambda: game.round.boards[0] == 0)
    health = me.stats.health
    assert play(game, 10.0, until=lambda: me.stats.health < health)     # ... then in, and at the player
    assert enemy.body.x < 12.0 and enemy.body.z == pytest.approx(LEDGE) and enemy.climb is None


def test_a_kind_that_never_climbs_stays_below():
    game = climb_game(enemies=[Enemy(speed=3.0, climb_speed=0.0, attacks=[Attack(damage=10)])],
                      zombie_count=[[1, 1]], boards=0)
    place(game.players[0].body, 3.5, 5.5)
    go_live(game)
    play(game, 6.0)
    enemy = next(iter(game.round.enemies.values()))
    assert enemy.climb is None and enemy.body.z == pytest.approx(0.0) and enemy.body.x > 12.5


def test_without_a_climb_site_enemies_stay_below():
    game = climb_game(climb=False, enemies=[Enemy(speed=3.0, attacks=[Attack(damage=10)])],
                      zombie_count=[[1, 1]], boards=0)
    place(game.players[0].body, 3.5, 5.5)
    go_live(game)
    play(game, 6.0)
    enemy = next(iter(game.round.enemies.values()))
    assert enemy.body.z == pytest.approx(0.0) and enemy.body.x > 12.5


def test_climb_sites_and_climb_speed_are_saved_and_loaded():
    level = climb_level(enemies=[Enemy(climb_speed=2.5)])
    again = parse_level(json.loads(level_text(level)))
    assert again.get("site", *FOOT) == CLIMB_SITE and again.enemies[0].climb_speed == 2.5
    assert Enemy.from_dict({}).climb_speed == Enemy().climb_speed > 0
    assert Enemy.from_dict({"climb_speed": -3}).climb_speed == 0.0
    assert Level.blank(4, 4).get("site", 1, 1) == 0


def test_the_sites_layer_paints_climb_sites(tmp_path):
    ed = map_editor.Editor(str(tmp_path / "m.json"))
    ed.do("layer:site")
    while ed.brush_value() != CLIMB_SITE:
        ed.do("dir")
    ed.begin_edit()
    ed.paint_at(3, 3)
    assert ed.level.get("site", 3, 3) == CLIMB_SITE
    ed.do("dir")
    assert ed.brush_value() == 1                    # (R goes round to bomb site A again)
