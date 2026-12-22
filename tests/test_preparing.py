"""The "Preparing..." screen shown while the renderer compiles, and the warm-up that compiles it."""
import os
import sys
import threading

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest

import main
import warmup


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    pygame.display.set_mode((1, 1))
    yield
    pygame.quit()


@pytest.fixture
def screen():
    s = main.Screen("test", (640, 360))
    yield s
    s.window.destroy()


def test_the_screen_shows_until_the_work_is_done(screen):
    release, frames = threading.Event(), []

    def events():
        frames.append(1)
        if len(frames) == 3:
            release.set()               # the work finishes only once the screen has been drawn a few times
        return []

    assert main.prepare(screen, pygame.time.Clock(), events=events, work=lambda: release.wait(5))
    assert len(frames) >= 3


def test_closing_the_window_while_preparing_quits(screen):
    release = threading.Event()
    try:
        closed = main.prepare(screen, pygame.time.Clock(), events=lambda: [pygame.event.Event(pygame.QUIT)],
                              work=lambda: release.wait(5))
        assert closed is False
    finally:
        release.set()


def test_work_that_fails_does_not_stop_the_game_starting(screen, capsys):
    def broken():
        raise RuntimeError("no compiler")

    assert main.prepare(screen, pygame.time.Clock(), events=lambda: [], work=broken)
    assert "no compiler" in capsys.readouterr().err


def test_the_warm_up_draws_without_a_window():
    warmup.warm_up()                    # (compiles, or loads from numba's cache, every kernel the renderer calls)
