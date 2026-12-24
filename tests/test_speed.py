"""The compiled versions of what runs most often (bullet flight, where a body stands, lines of sight) give what the
plain Python ones gave, and frames are paced and timed (frametime.py)."""
import math
import os
import random
import sys
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import physics
import projectiles
from frametime import FramePacer, FrameTimes
from mapfile import BARRIER_SITES, Level, load_level
from world import World

MAPS = ("maps/map.json", "maps/not_totem.json")


def worlds():
    """Real maps as players, enemies and a team see them, and a room cut by a team 1 barrier."""
    out = []
    for name in MAPS:
        world = World(load_level(name), 64)
        out += [world, world.for_enemies(), world.for_team(1)]
    level = Level.blank(12, 8)
    for y in range(1, 7):
        level.set("site", 5, y, next(v for v, team in BARRIER_SITES.items() if team == 1))
    world = World(level, 64)
    return out + [world, world.for_team(1), world.for_team(2)]


def open_spots(world):
    h, w = world.barrier.shape
    return [(x + 0.5, y + 0.5) for y in range(h) for x in range(w) if world.point_open(x + 0.5, y + 0.5, 0.5)]


class PythonOnly:
    """A world whose own point_open is the only thing asked (so travel takes the plain Python way)."""

    def __init__(self, world):
        self.point_open = world.point_open

    def open_arrays(self):
        return None


def test_a_bullet_flies_and_strikes_as_the_python_flight_does():
    rng = random.Random(5)
    for world in worlds()[:3]:
        spots = open_spots(world)
        targets = [(i, *rng.choice(spots), 0.0, 0.8) for i in range(5)] + \
            [(("z", i), *[c + rng.uniform(-0.4, 0.4) for c in rng.choice(spots)], 0.0, rng.uniform(0.5, 1.4),
              rng.uniform(0.15, 0.5)) for i in range(30)]
        for _ in range(300):
            start = (*rng.choice(spots), rng.uniform(0.2, 0.8))
            a, p = rng.uniform(0, math.tau), rng.uniform(-0.4, 0.4)
            heading = (math.cos(a) * math.cos(p), math.sin(a) * math.cos(p), math.sin(p))
            distance, owner = rng.uniform(0.5, 30), rng.choice([None, 0, 3, ("z", 7)])
            assert projectiles.travel(world, *start, heading, distance, targets, owner) == \
                projectiles.travel(PythonOnly(world), *start, heading, distance, targets, owner)


def test_a_bullet_does_not_strike_whoever_fired_it():
    world = World(Level.blank(12, 8), 64)
    targets = projectiles.Targets([(1, 5.5, 4.0, 0.0, 0.8), (2, 8.5, 4.0, 0.0, 0.8)])
    _, struck = projectiles.travel(world, 3.0, 4.0, 0.5, (1.0, 0.0, 0.0), 10.0, targets, owner=1)
    assert struck[1] == 2
    _, struck = projectiles.travel(world, 3.0, 4.0, 0.5, (1.0, 0.0, 0.0), 10.0, targets, owner=None)
    assert struck[1] == 1


def test_where_a_body_stands_and_whether_it_fits_are_as_before():
    rng = random.Random(3)

    def fits_slowly(world, x, y, z, span, grounded, height):
        for ox, oy in physics.CORNERS:
            s = world.span_at_slowly(x + ox, y + oy, z, span, grounded)
            if s < 0:
                return False
            floor = world.floor_of(s, x + ox, y + oy)
            if floor - z > physics.STEP_HEIGHT + physics.EPS:
                return False
            if world.ceil_of(s, x + ox, y + oy) - max(z, floor) < height:
                return False
        return True

    for world in worlds():
        h, w = world.barrier.shape
        for _ in range(1500):
            x, y = rng.uniform(-0.5, w + 0.5), rng.uniform(-0.5, h + 0.5)
            z = rng.choice([0.0, rng.uniform(-0.3, 3.0)])
            span, grounded = rng.choice([None, 0, 1, 2]), rng.random() < 0.6
            assert world.span_at(x, y, z, span, grounded) == world.span_at_slowly(x, y, z, span, grounded)
            height = rng.choice([0.8, 0.55, 1.2])
            if 0 <= x < w and 0 <= y < h:
                assert physics.can_stand(world, x, y, z, span, grounded, height) == \
                    fits_slowly(world, x, y, z, span, grounded, height)


def test_a_line_of_sight_is_as_before_and_a_replaced_point_open_is_still_asked():
    rng = random.Random(8)
    for world in worlds()[:3]:
        spots = open_spots(world)
        for _ in range(300):
            a, b = (*rng.choice(spots), rng.uniform(0.1, 1.5)), (*rng.choice(spots), rng.uniform(0.1, 1.5))
            assert world.line_clear(a, b) == World.line_clear(PythonOnly(world), a, b)
    world = World(Level.blank(12, 8), 64)
    assert world.line_clear((2.5, 4.0, 0.5), (8.5, 4.0, 0.5))
    world.point_open = lambda x, y, z: x < 4.5                  # (as the tests of cover do)
    assert not world.line_clear((2.5, 4.0, 0.5), (8.5, 4.0, 0.5))


def test_frames_are_paced_evenly():
    pygame.init()                                               # (as in the game: the timer at its finest)
    pacer = FramePacer(100)
    pacer.tick()
    lengths = sorted(pacer.tick() for _ in range(40))
    assert lengths[len(lengths) // 2] == pytest.approx(0.01, abs=0.001)     # (the machine may hold up a few)
    assert lengths[0] > 0.0085                                  # never a short frame
    assert pacer.fps == pytest.approx(100, rel=0.15)
    time.sleep(0.05)                                            # a slow frame ...
    assert pacer.tick() >= 0.05
    assert pacer.tick() > 0.0085                                # ... is not caught up on with short ones


def test_frame_times_keep_each_stage_and_draw_them():
    times = FrameTimes()
    for _ in range(3):
        times.begin()
        times.add("game", 0.002)
        times.add("scene", 0.004)
    times.begin()
    (game, game_avg, game_worst), (scene, scene_avg, _) = times.rows()
    assert (game, scene) == ("game", "scene")
    assert game_avg == pytest.approx(2.0) and game_worst == pytest.approx(2.0) and scene_avg == pytest.approx(4.0)
    pygame.init()
    picture = pygame.Surface((640, 360))
    picture.fill((255, 255, 255))
    times.draw(picture, pygame.font.Font(None, 16), 120.0)
    assert picture.get_at((630, 10)) != (255, 255, 255, 255)    # the panel, at the top right
    assert picture.get_at((10, 10)) == (255, 255, 255, 255)     # (and not over the money, at the top left)
