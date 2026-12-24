"""Tracers: the streak a raycast shot leaves from the gun to where it struck. No pygame.

A raycast shot (see projectiles.Projectiles.raycast) sends no bullet, so there is nothing to see fly; the game
reports a tracer for each shot instead, which every player keeps for a moment, fading, and the renderer draws as a
line in the world (hidden behind whatever stands in front of it, see draw_lines). Like particles, tracers only make
things look good and are worked out on each player's own machine.

    tracers.add(event)              (x0, y0, z0, x1, y1, z1, r, g, b, life, width): from the muzzle to the end
    tracers.update(dt)              age them, forgetting the ones that have faded
    tracers.lines()                 what the renderer draws: (x0, y0, z0, x1, y1, z1, (r, g, b), alpha, width)
"""
import math

import numpy as np
from numba import njit

MAX_TRACERS = 64                # the most kept at once; new ones are dropped beyond it
NEAR = 0.05                     # a line is cut where it comes closer to the camera than this (as sprites are)


def tracer_event(start, end, gun):
    """The tracer of one raycast shot of `gun` from `start` to `end` (each x, y, z), as the game reports it."""
    return (*start, *end, gun.tracer_r, gun.tracer_g, gun.tracer_b, gun.tracer_life, gun.tracer_width)


def valid_event(event):
    """Whether `event` (from the network) is a well formed tracer: 11 numbers."""
    return (isinstance(event, (list, tuple)) and len(event) == 11
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in event))


class Tracers:
    def __init__(self):
        self.live = []                  # [event, age]

    def add(self, event):
        if len(self.live) < MAX_TRACERS and event[9] > 0.0:
            self.live.append([tuple(event), 0.0])

    def update(self, dt):
        for tracer in self.live:
            tracer[1] += dt
        self.live = [t for t in self.live if t[1] < t[0][9]]

    def clear(self):
        self.live = []

    def lines(self):
        out = []
        for event, age in self.live:
            x0, y0, z0, x1, y1, z1, r, g, b, life, width = event
            out.append((x0, y0, z0, x1, y1, z1, (r, g, b), max(0.0, 1.0 - age / life), width))
        return out


def draw_lines(framebuffer, depth, lines, camera):
    """Draw each line (x0, y0, z0, x1, y1, z1, (r, g, b), alpha, width) into `framebuffer` ([x, y, rgb]), blended
    by its alpha and at full brightness, wherever it is nearer than what `depth` says is drawn there. `camera` is
    (x, y, eye z, dir x, dir y, pitch, horizon, focal) as the picture was drawn with (see Renderer.draw); the
    line is `width` pixels across, thinning with distance down to one pixel."""
    rows = [(x0, y0, z0, x1, y1, z1, color[0], color[1], color[2], alpha, width)
            for x0, y0, z0, x1, y1, z1, color, alpha, width in lines if alpha > 0.0]
    if not rows:
        return
    px, py, pz, dir_x, dir_y, pitch, horizon, focal = camera
    w, h = depth.shape
    mark = _MARKS.get((w, h))
    if mark is None:
        mark = _MARKS[(w, h)] = np.zeros((w, h), np.int32)
    _draw_lines(framebuffer, depth, mark, np.array(rows, np.float64), float(px), float(py), float(pz), float(dir_x),
                float(dir_y), math.cos(pitch), math.sin(pitch), float(horizon), float(focal))


_MARKS = {}                     # (w, h) -> which line last drew each pixel, so a line blends each of its pixels once


@njit(cache=True)
def _draw_lines(fb, zb, mark, lines, px, py, pz, dir_x, dir_y, cp, sp, horizon, focal):
    """draw_lines' work: `lines` is [n, 11] of (x0, y0, z0, x1, y1, z1, r, g, b, alpha, width)."""
    w, h = zb.shape
    mark[:, :] = 0
    for k in range(lines.shape[0]):
        ident = k + 1
        ends = np.empty((2, 3))
        for e in range(2):
            dx, dy, dz = lines[k, 3 * e] - px, lines[k, 3 * e + 1] - py, lines[k, 3 * e + 2] - pz
            ahead = dx * dir_x + dy * dir_y
            ends[e, 0] = -dx * dir_y + dy * dir_x                  # right
            ends[e, 1] = dz * cp - ahead * sp                      # up
            ends[e, 2] = ahead * cp + dz * sp                      # depth
        if ends[0, 2] < NEAR and ends[1, 2] < NEAR:
            continue
        if ends[0, 2] < NEAR:                                      # cut off where it goes behind the camera
            f = (NEAR - ends[0, 2]) / (ends[1, 2] - ends[0, 2])
            for c in range(3):
                ends[0, c] += (ends[1, c] - ends[0, c]) * f
        elif ends[1, 2] < NEAR:
            f = (NEAR - ends[1, 2]) / (ends[0, 2] - ends[1, 2])
            for c in range(3):
                ends[1, c] += (ends[0, c] - ends[1, c]) * f
        ax, ay = w / 2 + ends[0, 0] / ends[0, 2] * focal, horizon - ends[0, 1] / ends[0, 2] * focal
        bx, by = w / 2 + ends[1, 0] / ends[1, 2] * focal, horizon - ends[1, 1] / ends[1, 2] * focal
        inv_a, inv_b = 1.0 / ends[0, 2], 1.0 / ends[1, 2]
        steps = int(min(4.0 * (w + h), max(abs(bx - ax), abs(by - ay)))) + 2
        width = lines[k, 10]
        reach = int(math.ceil(max(0.5, width / 2)))
        alpha = min(1.0, lines[k, 9])
        r, g, b = lines[k, 6], lines[k, 7], lines[k, 8]
        for i in range(steps):
            t = i / (steps - 1)
            dist = 1.0 / ((1 - t) * inv_a + t * inv_b)         # (1 / depth is what runs straight across the screen)
            sx, sy = ax + (bx - ax) * t, ay + (by - ay) * t
            half = max(0.5, width / 2 * min(1.0, 2.0 / dist))
            limit = half * half + 0.25
            for ox in range(-reach, reach + 1):
                col = int(math.floor(sx + ox))
                if col < 0 or col >= w:
                    continue
                for oy in range(-reach, reach + 1):
                    if ox * ox + oy * oy > limit:
                        continue
                    row = int(math.floor(sy + oy))
                    if row < 0 or row >= h or mark[col, row] == ident or not dist < zb[col, row]:
                        continue
                    mark[col, row] = ident
                    for c, v in ((0, r), (1, g), (2, b)):
                        old = np.float32(fb[col, row, c])
                        fb[col, row, c] = np.uint8(old + (np.float32(v) - old) * np.float32(alpha))
