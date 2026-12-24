"""Frame pacing and frame timings.

FixedSteps runs the game at a fixed rate whatever the frame rate is: each frame it says how many steps of STEP seconds
are owed by the time that has passed (none, one or a few), and how far the picture is between the last two (see
session.LocalSession.view), so the game costs the same at 60 frames a second as at 240, and moves the same way.
FramePacer holds frames to an even rate: pygame's Clock.tick sleeps in whole milliseconds (so 120 frames a second
comes out as frames of 8 and 9 ms, unevenly), where FramePacer sleeps until just before each frame is due and waits
out the rest exactly. FrameTimes keeps how long each stage of the last frames took (the game, the picture's parts,
the HUD, putting it on the screen, the wait) and draws them over the picture (F3 in the game), so what is behind a
slow or stuttering frame can be seen rather than guessed at from the frame rate.
"""
import time
from collections import deque

import pygame

STEP_RATE = 60                  # game steps a second (the picture is drawn as often as the frame cap lets it)
STEP = 1.0 / STEP_RATE
MOST_STEPS = 4                  # the most steps run in one frame: a machine too slow to keep up plays slower instead
SPIN = 0.0015                   # the last this many seconds before a frame is due are waited out exactly, not slept
LATE = 0.001                    # a frame that starts later than this after it was due starts the count again
KEPT = 120                      # frames the timings are kept for (the averages and the worst are of these)
BAR_WIDTH = 90                  # pixels a bar of the overlay is for BAR_MS
BAR_MS = 16.7                   # ... milliseconds (a frame at 60 a second)
PANEL = (0, 0, 0, 170)
TEXT = (235, 235, 235)
SLOW = (255, 140, 90)           # a stage whose worst frame took more than SLOW_MS
SLOW_MS = 8.0
BAR = (110, 200, 255)


class FixedSteps:
    """The time the game owes: advance(elapsed) once a frame says how many steps to run now."""

    def __init__(self, step=STEP, most=MOST_STEPS):
        self.step = step
        self.most = most
        self.owed = 0.0                     # seconds passed that no step has been run for yet

    def advance(self, elapsed):
        """Add the seconds since the last frame; returns how many steps are owed now."""
        self.owed += max(0.0, elapsed)
        steps = int(self.owed / self.step)
        if steps > self.most:
            steps, self.owed = self.most, self.step * self.most      # (too far behind: let the rest go)
        self.owed -= steps * self.step
        return steps

    def hold(self):
        """The game is paused: owe nothing for this time."""
        self.owed = 0.0

    @property
    def blend(self):
        """How far (0 to 1) the time now is from the last step towards the next."""
        return min(1.0, self.owed / self.step)


class FramePacer:
    """Paces the game loop to `fps` frames a second; tick() is called once a frame, as pygame's Clock.tick."""

    def __init__(self, fps):
        self.period = 1.0 / fps
        self.due = time.perf_counter()      # when the last frame was due (or started, if it was far behind)
        self.start = self.due               # when the last frame really started
        self.recent = deque(maxlen=30)      # the last frames' lengths (seconds), for fps
        self.waited = 0.0                   # seconds the last tick waited
        self.waits = True                   # False: tick only measures (something else paces the frames: vsync)

    def tick(self):
        """Wait until the next frame is due, and return the seconds since the last one started."""
        began = time.perf_counter()
        due = self.due + self.period if self.waits else began
        if due - began > SPIN:
            time.sleep(due - began - SPIN)
        while time.perf_counter() < due:
            pass
        now = time.perf_counter()
        self.waited = now - began
        self.due = due if now - due < LATE else now             # (a late frame is not caught up on with short ones)
        elapsed, self.start = now - self.start, now
        self.recent.append(elapsed)
        return elapsed

    @property
    def fps(self):
        total = sum(self.recent)
        return len(self.recent) / total if total > 0 else 0.0


class FrameTimes:
    """How long each stage of the last KEPT frames took. A frame is begin(), then mark(stage) as each stage ends (the
    time since the last mark goes to that stage), or add(stage, seconds) for a stage timed elsewhere."""

    def __init__(self):
        self.frames = deque(maxlen=KEPT)    # {stage: seconds} of each frame kept
        self.order = []                     # the stages in the order they were first seen
        self.frame = {}
        self.then = time.perf_counter()

    def begin(self):
        """Start a frame (and keep the one before)."""
        if self.frame:
            self.frames.append(self.frame)
        self.frame = {}
        self.then = time.perf_counter()

    def mark(self, stage):
        now = time.perf_counter()
        self.add(stage, now - self.then)
        self.then = now

    def restart(self):
        """Count the time since the last mark towards no stage (it was timed with add)."""
        self.then = time.perf_counter()

    def add(self, stage, seconds):
        if stage not in self.order:
            self.order.append(stage)
        self.frame[stage] = self.frame.get(stage, 0.0) + seconds

    def rows(self):
        """(stage, average ms, worst ms) of each stage over the frames kept."""
        n = len(self.frames)
        if not n:
            return []
        return [(stage, sum(f.get(stage, 0.0) for f in self.frames) / n * 1000,
                 max(f.get(stage, 0.0) for f in self.frames) * 1000) for stage in self.order]

    def draw(self, picture, font, fps, notes=()):
        """The timings in a panel at the picture's top right: each stage's average and worst, with a bar, and the
        lines of `notes` (counts of things, say) under them."""
        rows = self.rows()
        line = font.get_linesize()
        left = font.size("x" * 23)[0] + 8                   # (where the bars start, after the numbers)
        panel = pygame.Surface((left + BAR_WIDTH + 6, line * (len(rows) + 2 + len(notes)) + 6), pygame.SRCALPHA)
        panel.fill(PANEL)
        panel.blit(font.render(f"{fps:5.0f} fps     avg   worst", True, TEXT), (4, 3))
        for i, (stage, average, worst) in enumerate(rows):
            y = 3 + line * (i + 1)
            color = SLOW if worst > SLOW_MS else TEXT
            panel.blit(font.render(f"{stage:<9}{average:6.2f}{worst:7.2f}", True, color), (4, y))
            width = max(1, round(BAR_WIDTH * min(1.0, average / BAR_MS)))
            pygame.draw.rect(panel, BAR, (left, y + 2, width, line - 4))
        total = sum(average for stage, average, _ in rows if stage != "wait")
        panel.blit(font.render(f"{'busy':<9}{total:6.2f} ms", True, TEXT), (4, 3 + line * (len(rows) + 1)))
        for i, note in enumerate(notes):
            panel.blit(font.render(note, True, TEXT), (4, 3 + line * (len(rows) + 2 + i)))
        picture.blit(panel, (picture.get_width() - panel.get_width() - 4, 4))
