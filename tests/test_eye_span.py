"""Regression: a camera drawn between two steps of the game is moved back toward where it was, but its floor is not.
Just past the edge between two floors at the same height (a roof on floor 2 walked into a room on floor 1), the cell
it was drawn in had no room on its floor, the renderer drew nothing, and for that one frame the last picture stayed
on screen with the sprites drawn over it as if no wall were there.
"""
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import main
import physics
from atlas import atlas_array, unpack_atlas
from mapfile import Level, grid_name
from world import World


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((64, 64))
    yield
    pygame.quit()


def roof_beside_room():
    """Floor 1's room in the east half, floor 2's roof (at the same height, open to the sky) in the west half."""
    level = Level.blank(12, 10, floors=3)
    for y in range(1, 9):
        for x in range(1, 11):
            level.set("ceil_h", x, y, 2.5)
            s = 1 if x >= 6 else 2
            level.set(grid_name("floor_h", s), x, y, 3.0)
            level.set(grid_name("ceil_h", s), x, y, 6.0 if s == 1 else 10.0)
    return World(level, 256)


def test_eye_span_keeps_a_floor_the_cell_has():
    world = roof_beside_room()
    assert world.eye_span(7.5, 4.5, 3.7, 1) == 1
    assert world.eye_span(3.5, 4.5, 3.7, 2) == 2
    assert world.eye_span(3.5, 4.5, 1.0, 0) == 0


def test_eye_span_falls_back_to_the_room_holding_the_eye():
    world = roof_beside_room()
    assert world.eye_span(5.95, 4.5, 3.7, 1) == 2         # (still on the roof's side, already on floor 1)
    assert world.eye_span(6.05, 4.5, 3.7, 2) == 1


@pytest.mark.parametrize("pitch", [0.0, 0.5])
def test_view_drawn_from_a_cell_without_the_cameras_floor(pitch):
    world = roof_beside_room()
    renderer = main.Renderer(atlas_array(unpack_atlas()))
    player = physics.Player(5.95, 4.5, 3.0, 0.0, span=1)
    player.pitch = pitch
    renderer.draw(world, player)
    assert (renderer.depth < 1e8).mean() > 0.5        # (nothing drawn leaves it at 1e9)
