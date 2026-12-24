"""The compiled versions of what runs most often (bullet flight, where a body stands, lines of sight) give what the
plain Python ones gave, and frames are paced and timed (frametime.py)."""
import math
import os
import random
import sys
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pygame
import pytest

import hud
import net
import physics
import projectiles
from frametime import STEP, FixedSteps, FramePacer, FrameTimes
from game import Events, Game, Inputs
from mapfile import BARRIER_SITES, Effect, Level, load_level
from particles import ParticleSystem
from session import ClientSession, HostSession, LocalSession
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


# ------------------------------------------------------------------ the game in fixed steps, drawn between them

def test_the_game_is_owed_a_step_for_each_step_of_time_and_no_more_than_a_few_at_once():
    steps = FixedSteps()
    assert steps.advance(STEP * 0.4) == 0 and steps.blend == pytest.approx(0.4)
    assert steps.advance(STEP * 0.8) == 1 and steps.blend == pytest.approx(0.2)
    assert steps.advance(STEP * 2.0) == 2 and steps.blend == pytest.approx(0.2)
    assert steps.advance(5.0) == steps.most and steps.blend == 0.0          # (far behind: the rest is let go)
    steps.advance(STEP * 0.5)
    steps.hold()                                                            # paused
    assert steps.advance(STEP * 0.5) == 0 and steps.blend == pytest.approx(0.5)


def test_what_was_asked_for_between_steps_goes_to_the_next_one():
    first = Inputs(forward=1, turn=0.1, tilt=0.02, jump=True, fire=True, equip=(2,), cycle=1)
    later = Inputs(strafe=1, turn=0.05, reload=True, equip=(0,), cycle=-1, sprint=True)
    both = first.then(later)
    assert (both.forward, both.strafe, both.sprint) == (0, 1, True)        # held: as the later frame has it
    assert both.turn == pytest.approx(0.15) and both.tilt == pytest.approx(0.02)
    assert both.jump and both.reload and both.fire                          # a press (a click) in either counts
    assert both.equip == (2, 0) and both.cycle == 0
    rest = both.held()
    assert (rest.strafe, rest.sprint, rest.fire, rest.turn, rest.jump, rest.equip) == (1, True, True, 0.0, False, ())
    assert Events(1, ["a"], 2.0).then(Events(2, ["b"], 0.5)) == Events(3, ["a", "b"], 2.5)


def test_the_picture_is_drawn_between_the_last_two_steps_and_everything_is_put_back():
    level = Level.blank(20, 8)
    level.start_x, level.start_y = 3.5, 4.5
    session = LocalSession(Game(level, World(level, 16), random.Random(1)))
    body = session.me.body
    for _ in range(30):
        session.step(Inputs(), STEP)
    session.remember()
    before = body.x
    session.step(Inputs(forward=1), STEP)
    after, angle, pitch = body.x, body.angle, body.pitch
    assert after > before
    with session.view(0.25, STEP, turn=0.3, tilt=0.1):
        assert body.x == pytest.approx(before + (after - before) * 0.25)
        assert body.angle == pytest.approx(angle + 0.3) and body.pitch == pytest.approx(pitch + 0.1)
    assert (body.x, body.angle, body.pitch) == (after, angle, pitch)
    session.remember()
    body.x = 15.5                                                           # sent across the map in one step
    with session.view(0.5, STEP):
        assert body.x == 15.5                                               # drawn where it is, not on the way


def test_particles_are_drawn_between_the_last_two_steps():
    particles = ParticleSystem([Effect("Drift", count=1, spread=0.0, speed=6.0, speed_var=0.0, life=5.0)])
    particles.play("Drift", 1.0, 1.0, 1.0, (1.0, 0.0, 0.0))
    particles.update(STEP)
    start, end = particles.before[0, 0], particles.pos[0, 0]
    assert end > start
    assert particles.sprite_arrays(0.5).x[0] == pytest.approx((start + end) / 2)
    assert particles.sprite_arrays().x[0] == pytest.approx(end)


def test_a_joiner_draws_the_others_as_far_behind_as_its_own_body():
    level = Level.blank(12, 8)
    game = Game(level, World(level, 16), random.Random(1))
    host = HostSession(game, net.Host("pw", port=0))
    client = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), lambda lv: World(lv, 16))
    try:
        for _ in range(300):
            host.step(Inputs(), STEP)
            client.step(Inputs(), STEP)
            if client.ready:
                break
        assert client.ready
        client.remember()
        client.step(Inputs(), STEP)
        now = client.game_time
        with client.view(0.25, STEP):
            assert client.game_time == pytest.approx(now - 0.75 * STEP)
        assert client.game_time == now
    finally:
        host.close()


def test_with_vsync_the_pacer_only_measures():
    pacer = FramePacer(30)
    pacer.waits = False
    pacer.tick()
    began = time.perf_counter()
    for _ in range(5):
        pacer.tick()
    assert time.perf_counter() - began < 0.02                   # (it would have waited 5 / 30 of a second)


# ------------------------------------------------------------------ the HUD

def test_text_is_made_once_and_kept():
    pygame.init()
    font = pygame.font.Font(None, 16)
    first = hud.rendered(font, "100", (255, 255, 255))
    assert hud.rendered(font, "100", (255, 255, 255)) is first
    assert hud.rendered(font, "100", (0, 0, 0)) is not first


def test_a_wash_over_the_picture_is_the_see_through_blend_it_replaces():
    pygame.init()
    rng = np.random.default_rng(1)
    picture = pygame.surfarray.make_surface(rng.integers(0, 256, (64, 36, 3)).astype(np.uint8))
    blended = picture.copy()
    veil = pygame.Surface(picture.get_size(), pygame.SRCALPHA)
    veil.fill((200, 30, 30, 120))
    blended.blit(veil, (0, 0))
    hud.wash(picture, (200, 30, 30), 120)
    difference = pygame.surfarray.array3d(picture).astype(int) - pygame.surfarray.array3d(blended)
    assert np.abs(difference).max() <= 1


# ------------------------------------------------------------------ lighting

def test_a_light_out_of_sight_leaves_the_picture_as_the_dark_alone_does():
    from raylight import apply_lights, build_visibility
    from renderer import Renderer
    level = Level.blank(30, 12)
    world = World(level, 16)
    renderer = Renderer(np.full((16, 32, 32, 4), 200, np.uint8))
    player = physics.Player(15.5, 6.0, 0.0, angle=0.0)
    renderer.draw(world, player)
    camera = (player.x, player.y, player.eye_z, 1.0, 0.0, 0.0, renderer.horizon(player), renderer.focal)
    behind = np.array([[9.5, 6.0, 0.5, 2.0, 2.0, 2.0, 3.0]])                # (behind the camera: none of it is seen)
    vis = np.zeros((1, *world.light_occluder.shape), np.float32)
    build_visibility(behind, world.light_occluder, vis)
    lit, dark = renderer.framebuffer.copy(), renderer.framebuffer.copy()
    apply_lights(lit, renderer.depth, *camera, behind, vis, world.light_occluder, 0.4, 12.0)
    apply_lights(dark, renderer.depth, *camera, behind[:0], vis[:0], world.light_occluder, 0.4, 12.0)
    assert np.array_equal(lit, dark)
    ahead = np.array([[18.5, 6.0, 0.5, 2.0, 2.0, 2.0, 3.0]])
    build_visibility(ahead, world.light_occluder, vis)
    apply_lights(lit, renderer.depth, *camera, ahead, vis, world.light_occluder, 0.4, 12.0)
    assert (lit.astype(int) > dark).sum() > 1000                            # (one ahead does light it)


def test_what_a_light_that_stays_put_sees_is_kept_until_a_door_moves():
    from lighting import LightSystem
    from mapfile import Light
    level = Level.blank(16, 10)
    level.lights, level.ambient = [Light("Lamp", radius=4.0)], 0.5
    world = World(level, 16)
    lights = LightSystem(level, world)
    lights.attach("lamp", "Lamp", 5.5, 5.5, 0.5)
    first = lights.prepare((4.5, 5.5, 0.5))
    kept = next(iter(lights.seen.values()))
    again = lights.prepare((4.5, 5.5, 0.5))
    assert next(iter(lights.seen.values())) is kept and np.array_equal(first.vis, again.vis)
    world.close_cells([(7, y) for y in range(1, 9)], 1)                     # a door shuts beside the lamp
    shut = lights.prepare((4.5, 5.5, 0.5))
    assert next(iter(lights.seen.values())) is not kept
    assert shut.vis[0, 5, 9] == 0.0 and first.vis[0, 5, 9] == 1.0           # it no longer sees past the door
    lights.attach("lamp", "Lamp", 3.5, 5.5, 0.5)                            # moved: the old place is forgotten
    lights.prepare((4.5, 5.5, 0.5))
    assert list(lights.seen) == [(3.5, 5.5, 4.0)]


def test_particles_of_effects_sharing_a_light_are_one_light_where_they_meet():
    from lighting import LightSystem
    from mapfile import Light
    level = Level.blank(16, 10)
    level.lights = [Light("Fire", radius=3.0)]
    world = World(level, 16)
    still = dict(spread=0.0, speed=0.0, speed_var=0.0, life=5.0, light="Fire")
    particles = ParticleSystem([Effect("Embers", count=3, **still), Effect("Flames", count=2, **still)], world,
                               random.Random(1))
    particles.play("Embers", 5.6, 5.6, 0.5)
    particles.play("Flames", 5.7, 5.7, 0.5)
    particles.play("Flames", 9.2, 5.2, 0.5)                                 # (far off: a light of its own)
    (x, y, _z, light, strength), (far_x, *_rest) = LightSystem(level, world).particle_lights(particles)
    assert light.name == "Fire" and (x, y) == pytest.approx((5.64, 5.64)) and far_x == pytest.approx(9.2)
    assert 0.0 < strength <= 1.0
