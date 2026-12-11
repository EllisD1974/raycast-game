"""Sound effects: where the game makes them, how loud each ear hears them, a host passing them on, the volume
settings, and make_sounds.py's synthesizer."""
import json
import math
import os
import random
import sys
import wave

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
import pytest
from test_menu import SIZE, mouse
from test_session import DT, FIRST_CHARACTER, join, make_world, new_game, run

import make_sounds
import net
from game import Inputs
from mapfile import AmmoType, Gun
from menu import GameSettings, Menu
from physics import Player
from session import ClientSession, HostSession, LocalSession
from sound import MAX_SAME, MUFFLED, REACH, SAME_FRAME, SOUND_NAMES, Audio, loudest, placement, valid_event

EAR = (5.0, 5.0, 1.0)


class Walled:
    """A world where everything is behind a wall."""
    def line_clear(self, a, b, step=0.1):
        return False


# ------------------------------------------------------------------ how loud, and in which ear

def test_a_sound_fades_with_distance_to_nothing_at_its_reach():
    near = placement(EAR, 0.0, (6.0, 5.0, 1.0), 20.0)
    far = placement(EAR, 0.0, (15.0, 5.0, 1.0), 20.0)
    assert near[0] > far[0] > 0.0
    assert placement(EAR, 0.0, (25.0, 5.0, 1.0), 20.0) is None
    assert placement(EAR, 0.0, EAR, 20.0) == (1.0, 1.0)                 # right at the ear: full in both


def test_a_sound_to_one_side_is_louder_in_that_ear():
    # Facing +x (angle 0), +y is to the right.
    left, right = placement(EAR, 0.0, (5.0, 10.0, 1.0), 20.0)
    assert right > left > 0.0                                           # (the far ear still hears some)
    left, right = placement(EAR, 0.0, (5.0, 0.0, 1.0), 20.0)
    assert left > right
    left, right = placement(EAR, 0.0, (10.0, 5.0, 1.0), 20.0)
    assert left == pytest.approx(right)                                 # straight ahead: the middle
    left, right = placement(EAR, math.pi / 2, (10.0, 5.0, 1.0), 20.0)
    assert left > right                                                 # facing +y, +x is to the left


def test_a_sound_close_by_is_hardly_panned():
    left, right = placement(EAR, 0.0, (5.0, 5.3, 1.0), 20.0)
    assert right >= left > 0.8 * right


def test_a_wall_between_muffles_a_sound():
    clear = placement(EAR, 0.0, (10.0, 5.0, 1.0), 20.0)
    walled = placement(EAR, 0.0, (10.0, 5.0, 1.0), 20.0, Walled())
    assert walled[0] == pytest.approx(clear[0] * MUFFLED)


def test_only_the_loudest_of_one_sound_in_a_frame_are_played():
    pellets = [("impact", 6.0 + i, 5.0, 1.0) for i in range(8)] + [("shot", 5.0, 5.0, 1.0)]
    heard = loudest(pellets, EAR, 0.0)
    impacts = [h for h in heard if h[0] == "impact"]
    assert len(impacts) == SAME_FRAME and [h[0] for h in heard].count("shot") == 1
    assert impacts[0][1] == pytest.approx(placement(EAR, 0.0, (6.0, 5.0, 1.0), REACH["impact"])[0])     # the nearest
    assert loudest([("shot", 100.0, 5.0, 1.0)], EAR, 0.0) == []             # out of reach: not played at all


def test_sound_events_from_a_host_are_checked():
    assert valid_event(["shot", 1.0, 2, 3.5])
    for bad in (["shot", 1.0, 2.0], [3, 1.0, 2.0, 3.0], ["shot", "1", 2.0, 3.0], ["shot", True, 2.0, 3.0],
                ["shot", math.nan, 2.0, 3.0], ("shot", 1.0, 2.0, 3.0), "shot"):
        assert not valid_event(bad)


# ------------------------------------------------------------------ what makes a sound

def armed(game, gun):
    state = game.players[0]
    state.inventory.give_gun(gun)
    return state


def names(sounds):
    return [s[0] for s in sounds]


def test_firing_reloading_and_hitting_a_wall_make_sounds():
    pistol = Gun("Pistol", mag_size=2, start_ammo=10, fire_rate=20, reload_time=0.5)
    game = new_game(guns=[pistol])
    session = LocalSession(game)
    armed(game, pistol)
    session.step(Inputs(fire=True), DT)
    heard = names(session.take_sounds())
    assert heard.count("shot") == 1 and "reload" not in heard
    assert session.take_sounds() == []                                  # (taken: not heard twice)
    for _ in range(5):                                                  # (let go of the trigger, past the cooldown)
        session.step(Inputs(), DT)
    session.step(Inputs(fire=True), DT)                                 # the last round: it reloads by itself
    assert names(session.take_sounds()).count("reload") == 1
    for _ in range(120):                                                # the bullets fly into the walls
        session.step(Inputs(), DT)
    heard = names(session.take_sounds())
    assert "impact" in heard and "reload" not in heard                  # (a reload is heard once, as it starts)


def test_a_swing_explosion_and_damage_make_sounds():
    knife = Gun("Knife", shot="melee", fire_rate=2)
    game = new_game(guns=[knife])
    session = LocalSession(game)
    armed(game, knife)
    session.step(Inputs(fire=True), DT)
    assert "swing" in names(session.take_sounds()) and "shot" not in names(game.take_sounds())
    game.hurt(0, 10)
    session.step(Inputs(), DT)
    assert "hurt" in names(session.take_sounds())
    rocket = Gun("Rocket", ammo="Boom", mag_size=1, start_ammo=1)
    game.level.ammo_types = [AmmoType("Boom", explodes=True, blast_radius=2.0, blast_damage=1.0)]
    game.level.guns.append(rocket)
    armed(game, rocket)
    game.players[0].inventory.equip(1)
    session.step(Inputs(fire=True), DT)
    for _ in range(120):
        session.step(Inputs(), DT)
    assert "explosion" in names(session.take_sounds())


def test_sounds_are_made_where_they_happen():
    pistol = Gun("Pistol")
    game = new_game(guns=[pistol])
    LocalSession(game)
    body = armed(game, pistol).body
    game.tick({0: Inputs(fire=True)}, DT)
    shot = next(s for s in game.take_sounds() if s[0] == "shot")
    assert shot[1:] == pytest.approx((body.x, body.y, body.eye_z))


def test_a_joiner_hears_what_happens_on_the_host():
    pistol = Gun("Pistol", fire_rate=20)
    game = new_game(guns=[pistol])
    host = HostSession(game, net.Host("pw", port=0))
    try:
        client = join(host)
        armed(game, pistol)
        heard = []
        run([host, client], until=lambda: (heard.extend(client.take_sounds()) or "shot" in names(heard)),
            inputs={host: Inputs(fire=True)})
        assert "shot" in names(host.take_sounds())                      # the host hears its own shot too
        assert all(valid_event(list(s)) for s in heard)
    finally:
        host.close()


def test_a_joiner_ignores_bad_sound_events():
    client = ClientSession(None, make_world, FIRST_CHARACTER)
    client.apply_events({"sounds": [["shot", 1.0, 2.0, 3.0], ["shot", "x"], 5, ["hit", 1, 2, math.inf]]})
    assert client.take_sounds() == [("shot", 1.0, 2.0, 3.0)]
    client.apply_events({"sounds": "shot"})
    assert client.take_sounds() == []


# ------------------------------------------------------------------ playing them

class FakeChannel:
    def __init__(self, sound):
        self.sound, self.volume = sound, None

    def get_busy(self):
        return True

    def get_sound(self):
        return self.sound

    def set_volume(self, left, right):
        self.volume = (left, right)


class FakeSound:
    def __init__(self):
        self.channels = []

    def play(self):
        self.channels.append(FakeChannel(self))
        return self.channels[-1]


def fake_audio():
    audio = Audio.__new__(Audio)
    audio.volume = audio.effects = 1.0
    audio.mixer, audio.playing = object(), {}
    audio.sounds = {name: FakeSound() for name in SOUND_NAMES}
    return audio


def test_audio_plays_each_sound_at_its_volume_and_caps_how_many_play_at_once():
    audio = fake_audio()
    audio.set_volume(0.5, 0.5)
    listener = Player(5.0, 5.0, 0.0)
    audio.play([("shot", 5.0, 10.0, listener.eye_z)], listener)
    channel = audio.sounds["shot"].channels[0]
    expected = placement((5.0, 5.0, listener.eye_z), 0.0, (5.0, 10.0, listener.eye_z), REACH["shot"])
    assert channel.volume == pytest.approx((expected[0] * 0.25, expected[1] * 0.25))
    for _ in range(MAX_SAME * 2):
        audio.play([("shot", 5.0, 6.0, 1.0)], listener)
    assert len(audio.sounds["shot"].channels) == MAX_SAME               # (the others were still playing)
    audio.set_volume(0.0, 1.0)
    audio.play([("hit", 5.0, 6.0, 1.0)], listener)
    assert audio.sounds["hit"].channels == []                           # muted


def test_audio_without_a_sound_device_or_files_is_silent(tmp_path):
    audio = fake_audio()
    audio.mixer = None
    audio.play([("shot", 5.0, 5.0, 1.0)], Player(5.0, 5.0, 0.0))
    assert audio.sounds["shot"].channels == []
    audio = fake_audio()
    del audio.sounds["shot"]
    audio.play([("shot", 5.0, 5.0, 1.0)], Player(5.0, 5.0, 0.0))     # (no file for it: nothing, no error)


# ------------------------------------------------------------------ the volume settings

@pytest.fixture
def display():
    pygame.init()
    pygame.display.set_mode((1, 1))
    yield
    pygame.quit()


def test_the_volume_sliders_set_the_volumes(display):
    settings = GameSettings()
    menu = Menu(settings)
    menu.show()
    menu.go("settings")
    slider = next(i for i in menu.items(SIZE) if i.action == "slider:volume").rect
    start, end = menu.track(slider)
    mouse(menu, pygame.MOUSEBUTTONDOWN, (start, slider.centery))
    assert settings.volume == 0.0 and settings.effects_volume == 1.0 and settings.sensitivity == 1.0
    mouse(menu, pygame.MOUSEMOTION, ((start + end) // 2, slider.centery))
    assert mouse(menu, pygame.MOUSEBUTTONUP, ((start + end) // 2, slider.centery)) == "settings"
    assert settings.volume == pytest.approx(0.5, abs=0.05)
    assert any(i.label == f"Volume {round(settings.volume * 100)}%" for i in menu.items(SIZE))


def test_volumes_are_kept_and_held_to_the_range(tmp_path):
    path = str(tmp_path / "game.json")
    GameSettings(volume=0.3, effects_volume=0.6).save(path)
    loaded = GameSettings.load(path)
    assert (loaded.volume, loaded.effects_volume) == (0.3, 0.6)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"volume": 7, "effects_volume": -1}, f)
    loaded = GameSettings.load(path)
    assert (loaded.volume, loaded.effects_volume) == (1.0, 0.0)


# ------------------------------------------------------------------ make_sounds.py

def test_the_synthesizer_makes_the_same_sound_from_the_same_seed():
    settings = make_sounds.settings_of(make_sounds.STOCK["shot"])
    a = make_sounds.synthesize(settings, random.Random(1))
    b = make_sounds.synthesize(settings, random.Random(1))
    assert a == b and 0.05 < len(a) / make_sounds.RATE < 1.0
    assert max(abs(v) for v in a) > 0.1 and all(-1.0 <= v <= 1.0 for v in a)


@pytest.mark.parametrize("wave_type", [0, 1, 2, 3])
def test_every_wave_shape_makes_a_sound(wave_type):
    samples = make_sounds.synthesize(make_sounds.settings_of({"wave_type": wave_type, "p_env_sustain": 0.1,
                                                              "p_env_decay": 0.1}), random.Random(0))
    assert len(samples) > 100 and max(abs(v) for v in samples) > 0.05


def test_jsfxr_settings_are_read_and_anything_else_ignored():
    settings = make_sounds.settings_of({"oldParams": True, "wave_type": 3, "p_base_freq": 0.7, "sample_size": 8,
                                        "p_env_decay": "loud", "wave_type_extra": 1})
    assert settings["wave_type"] == 3 and settings["p_base_freq"] == 0.7
    assert settings["p_env_decay"] == make_sounds.DEFAULTS["p_env_decay"]
    assert make_sounds.settings_of({"wave_type": 9})["wave_type"] == make_sounds.SQUARE


def test_make_sounds_writes_the_stock_settings_and_renders_only_what_changed(tmp_path):
    make_sounds.main(str(tmp_path))
    for name in SOUND_NAMES:
        assert (tmp_path / f"{name}.json").exists()
        with wave.open(str(tmp_path / f"{name}.wav")) as f:
            assert (f.getnchannels(), f.getsampwidth(), f.getframerate()) == (1, 2, make_sounds.RATE)
    made_elsewhere = tmp_path / "shot.wav"
    made_elsewhere.write_bytes(b"not rendered here")
    os.utime(made_elsewhere, (os.path.getmtime(tmp_path / "shot.json") + 10,) * 2)
    make_sounds.main(str(tmp_path))
    assert made_elsewhere.read_bytes() == b"not rendered here"        # newer than its settings: left alone
    make_sounds.main(str(tmp_path), force=True)
    assert made_elsewhere.read_bytes() != b"not rendered here"
