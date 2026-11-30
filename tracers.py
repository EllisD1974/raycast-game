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
    w, h = depth.shape
    px, py, pz, dir_x, dir_y, pitch, horizon, focal = camera
    cp, sp = math.cos(pitch), math.sin(pitch)

    def to_camera(x, y, z):
        dx, dy, dz = x - px, y - py, z - pz
        ahead = dx * dir_x + dy * dir_y
        return -dx * dir_y + dy * dir_x, dz * cp - ahead * sp, ahead * cp + dz * sp     # right, up, depth

    for x0, y0, z0, x1, y1, z1, color, alpha, width in lines:
        if alpha <= 0.0:
            continue
        a, b = np.array(to_camera(x0, y0, z0)), np.array(to_camera(x1, y1, z1))
        if a[2] < NEAR and b[2] < NEAR:
            continue
        if a[2] < NEAR:                                 # cut off where it goes behind the camera
            a = a + (b - a) * (NEAR - a[2]) / (b[2] - a[2])
        elif b[2] < NEAR:
            b = b + (a - b) * (NEAR - b[2]) / (a[2] - b[2])
        sa = (w / 2 + a[0] / a[2] * focal, horizon - a[1] / a[2] * focal)
        sb = (w / 2 + b[0] / b[2] * focal, horizon - b[1] / b[2] * focal)
        steps = int(min(4 * (w + h), max(abs(sb[0] - sa[0]), abs(sb[1] - sa[1])))) + 2
        t = np.linspace(0.0, 1.0, steps)
        inv = (1 - t) / a[2] + t / b[2]                 # (1 / depth is what runs straight across the screen)
        dist = 1.0 / inv
        sx = sa[0] + (sb[0] - sa[0]) * t
        sy = sa[1] + (sb[1] - sa[1]) * t
        half = np.maximum(0.5, width / 2 * np.minimum(1.0, 2.0 / dist))
        reach = int(math.ceil(max(0.5, width / 2)))
        cols, rows, near = [], [], []
        for ox in range(-reach, reach + 1):
            for oy in range(-reach, reach + 1):
                inside = ox * ox + oy * oy <= half * half + 0.25
                cols.append(np.floor(sx + ox).astype(np.int64)[inside])
                rows.append(np.floor(sy + oy).astype(np.int64)[inside])
                near.append(dist[inside])
        cols, rows, near = np.concatenate(cols), np.concatenate(rows), np.concatenate(near)
        keep = (cols >= 0) & (cols < w) & (rows >= 0) & (rows < h)
        cols, rows, near = cols[keep], rows[keep], near[keep]
        keep = near < depth[cols, rows]
        cols, rows = cols[keep], rows[keep]
        if not len(cols):
            continue
        cols, rows = np.unique(np.stack([cols, rows]), axis=1)     # (each pixel once, so it blends once)
        pixels = framebuffer[cols, rows].astype(np.float32)
        framebuffer[cols, rows] = (pixels + (np.array(color, np.float32) - pixels) * min(1.0, alpha)).astype(np.uint8)
