"""Compiling the renderer before the game needs it.

The renderer's kernels (raykernel, raylight, raytilt) are compiled by numba the first time each is called. On the first
start that takes about 20 seconds; later starts load them from numba's cache in a second or two. warm_up() calls every
one of them once, on a tiny lit room drawn level and tilted, with the same kinds of argument the game uses, so the game
never stops to compile. prepare() runs it in the background behind a "Preparing..." screen (the game's and the map
editor's).
"""
import sys
import threading
import time
import traceback

import numpy as np
import pygame

from lighting import LightSystem
from mapfile import Effect, Level, Light
from menu import DIM, TEXT
from particles import ParticleSystem
from pathing import Pathing
from physics import can_stand, spawn_at
from projectiles import travel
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
    line = (2.5, 2.5, 0.4, 4.5, 2.5, 0.4, (255, 220, 120), 1.0, 2.0)     # a tracer (tracers.draw_lines)
    particles = ParticleSystem([Effect("Puff", count=2, collide=True)], world)     # (their step, and their sprites)
    particles.play("Puff", 3.5, 2.5, 0.5)
    particles.update(0.01)
    paths = Pathing(world.for_enemies())                        # (the enemies' graph and a way across it)
    paths.next_place(paths.field((0, 4, 4)), (0, 2, 2))
    travel(world, 2.5, 2.5, 0.5, (1.0, 0.0, 0.0), 2.0, [(1, 3.5, 2.5, 0.0, 0.8)])     # (a bullet's flight)
    can_stand(world, 2.5, 2.5, float(player.z), 0)              # (where a body stands, and if it fits)
    world.line_clear((2.5, 2.5, 0.5), (4.5, 2.5, 0.5))          # (a line of sight)
    for pitch in (0.0, 0.5):                    # level: the column renderer; tilted: raytilt
        player.pitch = pitch
        renderer.draw(world, player, [sprite], lighting, [line], particles.sprite_arrays())


def prepare(frame, clock, background, events=None, work=warm_up):
    """Show "Preparing..." while `work` (compiling the renderer: about 20 seconds on the first start, a second or two
    once numba has it cached) runs in the background, so the window keeps answering. `frame(draw)` puts one picture
    on the window: it hands draw() a surface the size of the window to draw the screen on, then shows it. Returns
    False if the window was closed meanwhile."""
    done = threading.Event()
    failed = []

    def run():
        try:
            work()
        except Exception:                           # (shown once the screen is gone; the first picture will fail too)
            failed.append(traceback.format_exc())
        done.set()

    threading.Thread(target=run, daemon=True).start()
    title_font, note_font = pygame.font.Font(None, 56), pygame.font.Font(None, 26)
    events = events or pygame.event.get                 # (tests hand in their own)
    started = time.monotonic()

    def draw(surface):
        surface.fill(background)
        dots = "." * (1 + int(time.monotonic() - started) % 3)
        title = title_font.render(f"Preparing{dots}", True, TEXT)
        note = note_font.render("Getting the renderer ready - the first start takes about 20 seconds", True, DIM)
        middle = surface.get_rect().center
        surface.blit(title, title.get_rect(midleft=(middle[0] - title_font.size("Preparing...")[0] // 2,
                                                    middle[1] - 20)))     # (the word stays put as the dots change)
        surface.blit(note, note.get_rect(center=(middle[0], middle[1] + 24)))

    while not done.is_set():
        clock.tick(30)
        for event in events():
            if event.type in (pygame.QUIT, pygame.WINDOWCLOSE):
                return False
        frame(draw)
    if failed:
        print(failed[0], file=sys.stderr)
    return True
