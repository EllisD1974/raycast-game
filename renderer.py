"""Draws the world from a player's point of view. Shared by the game and the editor's 3D preview."""
import math
import time

import numpy as np
import pygame

from atlas import ensure_rgba
from constants import ATLAS_COLUMNS, FOG_DIST, FOV_DEG, HEIGHT, MAX_DEPTH, WIDTH
from raykernel import draw_sprites, render_scene_depth
from particles import IDENTITY, color_rows
from raylight import apply_lights, sprite_light
from raytilt import TiltScratch, render_scene_tilt
from tracers import draw_lines

BACKGROUND = np.array((18, 18, 26), np.uint8)       # shown only where the view distance ends
SHEAR_PITCH = math.radians(5)                       # a view tilted less than this is drawn by the faster column renderer


class Renderer:
    def __init__(self, textures):
        self.textures = ensure_rgba(textures)       # uint8 array [tile, y, x, rgba]
        self.framebuffer = np.zeros((WIDTH, HEIGHT, 3), np.uint8)    # indexed [x, y, rgb]
        self.surface = pygame.Surface((WIDTH, HEIGHT))
        self.depth = np.zeros((WIDTH, HEIGHT), np.float32)           # distance of what is drawn in each pixel
        self.zoom = 1.0
        self.set_zoom(1.0)
        self.tilt_scratch = TiltScratch()                            # the tilted renderer's buffers, kept
        self.timings = {}                                            # seconds each part of the last picture took

    def set_zoom(self, zoom):
        """Magnify the view `zoom` times (looking down a gun's scope): a narrower field of view drawn on the same
        picture. 1 is the normal view."""
        self.zoom = zoom
        self.half_fov_tan = math.tan(math.radians(FOV_DEG) / 2) / zoom
        self.focal = (WIDTH / 2) / self.half_fov_tan                 # focal length in pixels

    def horizon(self, player):
        """Screen row of the horizon: where the level ground meets the sky. Looking up moves it down the
        screen and looking down moves it up."""
        return HEIGHT / 2 + math.tan(player.pitch) * self.focal

    def project(self, player, x, y, z):
        """(column, row, depth) where the world point (x, y, z) lands in the picture drawn from `player` (the same
        camera draw() uses, sheared or rotated), or None if it is behind the camera."""
        dir_x, dir_y = math.cos(player.angle), math.sin(player.angle)
        if abs(player.pitch) < SHEAR_PITCH:
            pitch, horizon = 0.0, self.horizon(player)
        else:
            pitch, horizon = player.pitch, HEIGHT / 2
        cp, sp = math.cos(pitch), math.sin(pitch)
        dx, dy, dz = x - player.x, y - player.y, z - player.eye_z
        ahead = dx * dir_x + dy * dir_y
        depth = ahead * cp + dz * sp
        if depth < 0.05:
            return None
        right, up = -dx * dir_y + dy * dir_x, dz * cp - ahead * sp
        return WIDTH / 2 + right / depth * self.focal, horizon - up / depth * self.focal, depth

    def draw(self, world, player, sprites=(), lighting=None, lines=(), particles=None, crowd=None):
        """Render the view from `player` and return the WIDTH x HEIGHT picture. `sprites` are
        (x, y, z, size, tile[, spin[, alpha[, glow[, color[, facing[, (across, down)[, width]]]]]]]) items drawn as
        flat pictures that face the player, or with a facing (map angle) hung flat on a wall facing that way (color
        None: its own colors, or see color_rows; facing None: faces the player). (across, down) makes the picture that
        many atlas tiles, `tile` being the top left one (see raykernel.draw_sprites); `width` (above 0, for one with a
        facing) makes it that wide whatever its height, its picture stretched to fit. The world's railings (rails.py)
        are drawn among them.
        `lighting` (lighting.Lighting, or None for a map with no lights and full ambient) lights the picture.
        `particles` (particles.Sprites, or None) are more sprites that face the player, given as arrays (the
        particles: hundreds of them, so no tuple each), drawn soft: one right in front of the camera fades out (see
        raykernel.draw_sprites).
        `crowd` (particles.Sprites, or None) are sprites given the same way that are drawn as `sprites` are, after
        them: the enemies (zombies.enemy_arrays).
        `lines` are tracers, (x0, y0, z0, x1, y1, z1, (r, g, b), alpha, width), drawn over the sprites at full
        brightness where nothing nearer stands (see tracers.draw_lines).

        A view within SHEAR_PITCH of level is drawn a column at a time (fast), with the horizon moved up or down
        the screen: a shear, which near level looks the same as tilting. A view tilted further is drawn as a true
        rotation, a line at a time through the vanishing point (raytilt.py), so looking well up and down is right."""
        clock = time.perf_counter()
        timings = self.timings = {}

        def done(part):
            nonlocal clock
            now = time.perf_counter()
            timings[part] = now - clock
            clock = now

        dir_x, dir_y = math.cos(player.angle), math.sin(player.angle)
        span = world.eye_span(player.x, player.y, player.eye_z, player.span)
        scene = (world.floor_plane, world.ceil_plane, world.span_on, world.wall_on, world.pane_tex,
                 world.pane_top, world.pane_floor, world.wall_tex, world.wall_sides, world.floor_tex, world.ceil_tex)
        if abs(player.pitch) < SHEAR_PITCH:
            pitch, horizon = 0.0, self.horizon(player)  # (lighting and sprites: a level camera with the horizon moved)
            render_scene_depth(
                self.framebuffer, self.depth, player.x, player.y, player.eye_z, span, dir_x, dir_y,
                -dir_y * self.half_fov_tan, dir_x * self.half_fov_tan,   # camera plane: right vector
                horizon, self.focal, *scene, self.textures, MAX_DEPTH, FOG_DIST, BACKGROUND)
        else:
            pitch, horizon = player.pitch, HEIGHT / 2
            render_scene_tilt(
                self.framebuffer, self.depth, player.x, player.y, player.eye_z, span, dir_x, dir_y,
                player.pitch, self.focal, *scene, self.textures, MAX_DEPTH, FOG_DIST, BACKGROUND, self.tilt_scratch)
        done("scene")
        ambient = 1.0
        if lighting is not None:
            ambient = lighting.ambient
            apply_lights(self.framebuffer, self.depth, player.x, player.y, player.eye_z, dir_x, dir_y, pitch, horizon,
                         self.focal, lighting.lights, lighting.vis, lighting.occluder, ambient, FOG_DIST)
            done("lights")
        rails = getattr(world, "rails", None)
        if rails is not None and rails.sprites:         # (thin walls: railings, see rails.py)
            sprites = list(sprites) + rails.sprites
        if sprites or particles is not None or crowd is not None:
            self._draw_sprites(player, dir_x, dir_y, pitch, horizon, sprites, particles, lighting, ambient, crowd)
            done("sprites")
        if lines:
            draw_lines(self.framebuffer, self.depth, lines,
                       (player.x, player.y, player.eye_z, dir_x, dir_y, pitch, horizon, self.focal))
            done("tracers")
        pygame.surfarray.blit_array(self.surface, self.framebuffer)
        done("copy")
        return self.surface

    def _draw_sprites(self, player, dir_x, dir_y, pitch, horizon, sprites, particles, lighting, ambient, crowd=None):
        """Pack the sprites (tuples, see draw), the crowd and the particles (arrays) together, farthest first, and draw
        them."""
        n = len(sprites)
        cols = np.array([tuple(s[:8]) + (0.0, 1.0, 0.0)[len(s) - 5:] for s in sprites], np.float64).reshape(-1, 8)
        colors = np.array([color_rows(s[8] if len(s) > 8 and s[8] is not None else IDENTITY)
                           for s in sprites], np.float64).reshape(-1, 3, 4)
        faces = np.array([s[9] if len(s) > 9 and s[9] is not None else math.nan for s in sprites], np.float64)
        spans = np.array([s[10] if len(s) > 10 else (1, 1) for s in sprites], np.int64).reshape(-1, 2)
        wides = np.array([s[11] if len(s) > 11 else 0.0 for s in sprites], np.float64)
        soft = np.zeros(n, np.bool_)
        for more_of, is_soft in ((crowd, False), (particles, True)):
            if more_of is None:
                continue
            m = len(more_of.x)
            more = np.zeros((m, 8), np.float64)
            more[:, 0], more[:, 1], more[:, 2], more[:, 3] = more_of.x, more_of.y, more_of.z, more_of.size
            more[:, 4], more[:, 6], more[:, 7] = more_of.tile, more_of.alpha, more_of.glow
            cols = np.concatenate([cols, more])
            colors = np.concatenate([colors, more_of.colors])
            faces = np.concatenate([faces, np.full(m, math.nan)])
            spans = np.concatenate([spans, np.ones((m, 2), np.int64)])
            wides = np.concatenate([wides, np.zeros(m)])
            soft = np.concatenate([soft, np.full(m, is_soft)])
        if not len(cols):
            return
        # (a stable sort: sprites as far away as each other keep the order they were given in)
        order = np.argsort(-((cols[:, 0] - player.x) ** 2 + (cols[:, 1] - player.y) ** 2), kind="stable")
        cols, colors, faces, soft = cols[order], np.ascontiguousarray(colors[order]), faces[order], soft[order]
        wides = wides[order]
        spans = np.maximum(spans[order], 1)
        xs, ys, zs, sizes = (np.ascontiguousarray(cols[:, i]) for i in range(4))
        lit = np.zeros((len(cols), 3), np.float64)
        if lighting is not None:
            sprite_light(xs, ys, zs, sizes, lighting.lights, lighting.vis, lighting.occluder, lit)
        draw_sprites(self.framebuffer, self.depth, player.x, player.y, player.eye_z, dir_x, dir_y,
                     pitch, horizon, self.focal, xs, ys, zs, sizes,
                     np.clip(cols[:, 4], 0, len(self.textures) - 1).astype(np.int64),
                     np.ascontiguousarray(cols[:, 5]), faces, np.ascontiguousarray(cols[:, 6]), lit,
                     np.ascontiguousarray(cols[:, 7]), colors, ambient, self.textures, MAX_DEPTH, FOG_DIST,
                     np.ascontiguousarray(spans[:, 0]), np.ascontiguousarray(spans[:, 1]), ATLAS_COLUMNS, soft,
                     np.ascontiguousarray(wides))


def fit_rect(window_size, logical=(WIDTH, HEIGHT)):
    """The largest rectangle with the picture's aspect ratio that fits the window, centerd in it."""
    window_w, window_h = window_size
    scale = min(window_w / logical[0], window_h / logical[1])
    w = max(1, min(window_w, round(logical[0] * scale)))        # round, not truncate: 16:9 in a 1009-high
    h = max(1, min(window_h, round(logical[1] * scale)))        # window must still fill all 1009 rows
    return pygame.Rect((window_w - w) // 2, (window_h - h) // 2, w, h)
