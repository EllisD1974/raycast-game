"""Tracers: the line a raycast shot leaves from the gun to where it struck, played here and on every joiner."""
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pygame
import pytest

import net
import physics
from game import Game, Inputs
from mapfile import AmmoType, Gun, Level, load_level, save_level
from projectiles import Projectiles
from renderer import Renderer
from session import ClientSession, HostSession, LocalSession
from test_session import FIRST_CHARACTER, make_world, run
from tracers import Tracers, draw_lines, tracer_event, valid_event
from world import World

DT = 1 / 60
RAIL = Gun("Rail", ammo="Ray", raycast=True, tracer_r=255, tracer_g=0, tracer_b=0, tracer_life=0.5, tracer_width=3.0)


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((100, 100))
    yield
    pygame.quit()


def railgun_game(gun=RAIL):
    level = Level.blank(30, 12)
    level.set("walls", 20, 5, 1)
    level.guns = [gun]
    level.ammo_types = [AmmoType("Ray", range=50.0)]
    game = Game(level, World(level, 16), random.Random(1), character_tile=FIRST_CHARACTER)
    return game


def test_a_raycast_shot_reports_where_it_left_the_muzzle_and_where_it_ended():
    level = Level.blank(40, 12)
    level.set("walls", 10, 5, 1)
    world = World(level, 16)
    (start, end, hit), = Projectiles().raycast(world, physics.Player(2.5, 5.5, 0.0, angle=0.0), Gun(raycast=True),
                                               AmmoType(range=50.0))
    assert start[0] == pytest.approx(2.75) and 9.5 < end[0] < 10.0 and hit is not None
    (start, end, hit), = Projectiles().raycast(world, physics.Player(2.5, 2.5, 0.0, angle=0.0), Gun(raycast=True),
                                               AmmoType(range=5.0))
    assert end[0] == pytest.approx(7.75) and hit is None                       # out of range: a tracer, no hit


def test_firing_a_raycast_gun_leaves_a_tracer_that_fades_away():
    game = railgun_game()
    session = LocalSession(game)
    session.me.inventory.give_gun(game.level.guns[0])
    session.me.body.x, session.me.body.y, session.me.body.angle = 3.5, 5.5, 0.0
    session.step(Inputs(fire=True), DT)
    (x0, y0, z0, x1, y1, z1, color, alpha, width), = session.lines()
    assert x0 == pytest.approx(3.75) and 19.5 < x1 < 20.0 and color == (255, 0, 0) and alpha == 1.0 and width == 3.0
    for _ in range(round(0.25 / DT)):
        session.step(Inputs(), DT)
    assert 0.3 < session.lines()[0][7] < 0.7                                    # half way: half faded
    for _ in range(round(0.3 / DT)):
        session.step(Inputs(), DT)
    assert session.lines() == []


def test_a_gun_with_its_tracer_off_or_that_fires_bullets_leaves_none():
    for gun in (Gun("Rail", ammo="Ray", raycast=True, tracer=False), Gun("Pistol", ammo="Ray")):
        game = railgun_game(gun)
        session = LocalSession(game)
        session.me.inventory.give_gun(gun)
        session.step(Inputs(fire=True), DT)
        assert session.lines() == []


def test_a_joiner_sees_the_hosts_tracers():
    host = HostSession(railgun_game(), net.Host("pw", port=0))
    try:
        client = ClientSession(net.Client("127.0.0.1", host.host.port, "pw"), make_world, FIRST_CHARACTER)
        run([host, client], until=lambda: client.ready or client.ended)
        host.me.inventory.give_gun(RAIL)
        run([host, client], until=lambda: client.lines(), inputs={host: Inputs(fire=True)})
        (*_, color, alpha, width), = client.lines()[:1]
        assert color == (255, 0, 0) and width == 3.0
    finally:
        host.close()


def test_tracers_from_the_network_must_be_eleven_numbers():
    assert valid_event(tracer_event((0, 0, 0), (1, 1, 1), RAIL))
    assert not valid_event([1, 2, 3]) and not valid_event(["a"] * 11) and not valid_event([float("nan")] * 11)
    assert not valid_event([True] * 11)


def test_the_tracer_settings_are_saved_and_bad_values_repaired(tmp_path):
    level = Level.blank(8, 8)
    level.guns = [RAIL, Gun("Quiet", raycast=True, tracer=False)]
    save_level(str(tmp_path / "t.json"), level)
    assert load_level(str(tmp_path / "t.json")).guns == level.guns
    mended = Gun.from_dict({"tracer_r": 999, "tracer_life": -1, "tracer_width": 50})
    assert mended.tracer and mended.tracer_r == 255 and mended.tracer_life > 0 and mended.tracer_width == 8.0


def test_a_tracer_is_drawn_in_its_color_and_hidden_behind_walls():
    framebuffer = np.zeros((64, 36, 3), np.uint8)
    depth = np.full((64, 36), 100.0, np.float32)
    camera = (0.0, 0.0, 0.5, 1.0, 0.0, 0.0, 18.0, 32.0)       # looking along x from the origin, at eye height 0.5
    line = (1.0, -1.0, 0.5, 10.0, 1.0, 0.5, (255, 0, 0), 1.0, 1.0)  # across the view, level with the eye
    draw_lines(framebuffer, depth, [line], camera)
    red = framebuffer[..., 0] == 255
    assert red.sum() > 20 and (framebuffer[..., 1:] == 0).all()
    framebuffer[:] = 0
    depth[:] = 0.5                                              # a wall right in front of the camera
    draw_lines(framebuffer, depth, [line], camera)
    assert not framebuffer.any()
    behind = (-1.0, 0.0, 0.5, -10.0, 0.0, 0.5, (255, 0, 0), 1.0, 1.0)
    draw_lines(framebuffer, np.full((64, 36), 100.0, np.float32), [behind], camera)
    assert not framebuffer.any()                                # behind the camera: nothing


def test_the_renderer_draws_tracers_it_is_given():
    level = Level.blank(30, 12)
    world = World(level, 16)
    textures = np.zeros((16, 32, 32, 4), np.uint8)
    textures[..., 3] = 255
    renderer = Renderer(textures)
    player = physics.Player(3.5, 5.5, 0.0, angle=0.0)
    line = (4.0, 5.3, player.eye_z - 0.2, 20.0, 5.6, player.eye_z, (0, 255, 0), 1.0, 3.0)
    plain = pygame.surfarray.array3d(renderer.draw(world, player)).copy()
    traced = pygame.surfarray.array3d(renderer.draw(world, player, lines=[line]))
    assert ((traced[..., 1] == 255) & (plain[..., 1] != 255)).sum() > 50


def test_old_tracers_are_dropped_and_too_many_are_not_kept():
    tracers = Tracers()
    for _ in range(500):
        tracers.add(tracer_event((0, 0, 0), (1, 0, 0), RAIL))
    assert 0 < len(tracers.lines()) < 500
    tracers.update(1.0)
    assert tracers.lines() == []


def test_the_maps_bullets_setting_makes_every_bullet_gun_raycast_or_fly_but_never_a_projectile():
    from mapfile import MapSettings
    rail, pistol = Gun("Rail", raycast=True), Gun("Pistol")
    rocket, knife = Gun("Rocket", shot="projectile", raycast=True), Gun("Knife", shot="melee", raycast=True)
    each, every, none = MapSettings(), MapSettings(bullets="raycast"), MapSettings(bullets="fly")
    assert each.hitscan(rail) and not each.hitscan(pistol)                          # (by default: as the gun says)
    assert every.hitscan(pistol) and every.hitscan(Gun(shot="multi"))
    assert not none.hitscan(rail)
    assert not any(s.hitscan(g) for s in (each, every, none) for g in (rocket, knife))
    assert MapSettings.from_dict({"bullets": "raycast"}).bullets == "raycast"
    assert MapSettings.from_dict({"bullets": "lasers"}).bullets == "per_gun" == MapSettings.from_dict({}).bullets
    pistol = Gun("Pistol", ammo="Ray")                                              # in a game: no bullet flies,
    game = railgun_game(pistol)                                                     # it leaves a tracer
    game.level.settings.bullets = "raycast"
    session = LocalSession(game)
    session.me.inventory.give_gun(pistol)
    session.step(Inputs(fire=True), DT)
    assert session.lines() and game.projectiles.bullets == []
    rail = railgun_game()
    rail.level.settings.bullets = "fly"
    session = LocalSession(rail)
    session.me.inventory.give_gun(RAIL)
    session.step(Inputs(fire=True), DT)
    assert session.lines() == [] and rail.projectiles.bullets
