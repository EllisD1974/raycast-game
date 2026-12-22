"""Compiling the renderer before the game needs it.

The renderer's kernels (raykernel, raylight, raytilt) are compiled by numba the first time each is called. On the first
start that takes about 20 seconds; later starts load them from numba's cache in a second or two. warm_up() calls every
one of them once, on a tiny lit room drawn level and tilted, with the same kinds of argument the game uses, so the game
never stops to compile. main.prepare() runs it in the background behind a "Preparing..." screen.
"""
import numpy as np

from lighting import LightSystem
from mapfile import Level, Light
from physics import spawn_at
from renderer import Renderer
from world import World

TILES = 4


def warm_up():
    """Compile (or load from the cache) everything the renderer draws with."""
    level = Level.blank(6, 6)
    level.lights, level.ambient = [Light("Lamp", radius=3.0)], 0.5
    world = World(level, TILES)
    textures = np.full((TILES, 32, 32, 4), 128, np.uint8)
    renderer = Renderer(textures)
    player = spawn_at(world, 2.5, 2.5, 0, 0.0)
    lighting = LightSystem(level, world).prepare((2.5, 2.5, player.eye_z))
    sprite = (4.0, 2.5, float(player.z), 0.5, 1)
    for pitch in (0.0, 0.5):                    # level: the column renderer; tilted: raytilt
        player.pitch = pitch
        renderer.draw(world, player, [sprite], lighting)
