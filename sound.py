"""Sound effects: what the game plays, where, and how loud each ear hears it.

The game says what made a sound and where, as (name, x, y, z) events (Game.take_sounds()), the way it says which
lights to flash. Each player's machine works out how loud each one is in each ear from where they stand
(placement(), no pygame) and plays it (Audio, through pygame.mixer); a host passes the events on to its joiners.

    shot        a gun fires                         impact      a bullet or swing strikes a wall
    swing       a melee weapon swings               hit         a bullet or swing strikes a player or an enemy
    explosion   ammo explodes                       reload      a gun starts reloading
    pickup      an item is picked up or bought      buy         something is bought from the buy menu
    hurt        a player takes damage

A sound fades out with distance, to nothing at its reach (REACH), is panned to the ear on its side, and is muffled
when a wall, a floor or a ceiling is between it and the listener. The sounds are WAV files in assets/sounds/
named after the events (make_sounds.py makes the stock ones); one with no file is not played.
"""
import math
import os

SOUNDS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "sounds")
SOUND_NAMES = ("shot", "swing", "impact", "hit", "explosion", "reload", "pickup", "buy", "hurt")
REACH = {"shot": 40.0, "swing": 12.0, "impact": 20.0, "hit": 20.0, "explosion": 60.0, "reload": 12.0,
         "pickup": 10.0, "buy": 10.0, "hurt": 15.0}       # cells from the listener at which each is silent
DEFAULT_REACH = 20.0
MUFFLED = 0.35                  # how loud a sound is with something solid between it and the listener
PAN = 0.7                       # how much quieter the far ear hears a sound straight to one side
NEAR = 1.5                      # cells: closer than this a sound is panned less (your own shots are in the middle)
CLEAR_STEP = 0.25               # cells between the points checked along the line from a sound to the listener
CHANNELS = 32                   # sounds playing at once, at most
MAX_SAME = 4                    # times one sound plays at once, at most (a fast gun does not take every channel)
SAME_FRAME = 2                  # times one sound starts in one frame, at most (the loudest: a shotgun's pellets)


def placement(listener, angle, source, reach, world=None):
    """(left, right) volumes from 0 to 1 of a sound at `source` (x, y, z) heard at `listener` (x, y, z: the ear)
    facing `angle` (radians, 0 along +x, turning right toward +y), or None when it is out of reach. With `world`,
    something solid between them muffles it."""
    dx, dy, dz = source[0] - listener[0], source[1] - listener[1], source[2] - listener[2]
    distance = math.sqrt(dx * dx + dy * dy + dz * dz)
    if distance >= reach:
        return None
    loud = (1.0 - distance / reach) ** 2
    if world is not None and distance > CLEAR_STEP and not world.line_clear(listener, source, CLEAR_STEP):
        loud *= MUFFLED
    flat = math.hypot(dx, dy)
    side = 0.0
    if flat > 1e-6:                                     # how far to the right it is: 1 right, -1 left
        side = (dx * -math.sin(angle) + dy * math.cos(angle)) / flat * min(1.0, distance / NEAR)
    return loud * (1.0 - PAN * max(0.0, side)), loud * (1.0 - PAN * max(0.0, -side))


def loudest(events, listener, angle, world=None):
    """The events worth playing, as (name, left, right): those in reach, at most SAME_FRAME of each sound (the
    loudest of them)."""
    heard = {}
    for name, x, y, z in events:
        volumes = placement(listener, angle, (x, y, z), REACH.get(name, DEFAULT_REACH), world)
        if volumes is not None and max(volumes) > 0.0:
            heard.setdefault(name, []).append(volumes)
    out = []
    for name, volumes in heard.items():
        volumes.sort(key=max, reverse=True)
        out += [(name, left, right) for left, right in volumes[:SAME_FRAME]]
    return out


def valid_event(event):
    """True if `event` (from a host) is a sound event: [name, x, y, z]."""
    return (isinstance(event, list) and len(event) == 4 and isinstance(event[0], str)
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in event[1:]))


class Audio:
    """Plays the sound events around a listener through pygame.mixer. Without a sound device it stays silent."""

    def __init__(self, folder=SOUNDS_PATH):
        import pygame
        self.volume = 1.0                       # the master volume, 0 to 1
        self.effects = 1.0                      # the sound effects' volume, 0 to 1 (times the master)
        self.sounds = {}                        # name -> pygame Sound
        self.playing = {}                       # name -> the Channels it was last started on
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init()
            pygame.mixer.set_num_channels(CHANNELS)
        except pygame.error as e:
            print(f"No sound: {e}")
            self.mixer = None
            return
        self.mixer = pygame.mixer
        for name in SOUND_NAMES:
            path = os.path.join(folder, name + ".wav")
            if not os.path.exists(path):
                continue
            try:
                self.sounds[name] = pygame.mixer.Sound(path)
            except pygame.error as e:
                print(f"Could not load the sound {name}: {e}")

    def set_volume(self, volume, effects):
        self.volume = max(0.0, min(1.0, volume))
        self.effects = max(0.0, min(1.0, effects))

    def play(self, events, body, world=None):
        """Play the sound events (name, x, y, z) as heard by `body` (a Player: at its eye, facing its angle)."""
        gain = self.volume * self.effects
        if self.mixer is None or gain <= 0.0 or not events:
            return
        for name, left, right in loudest(events, (body.x, body.y, body.eye_z), body.angle, world):
            sound = self.sounds.get(name)
            if sound is None:
                continue
            channels = [c for c in self.playing.get(name, []) if c.get_busy() and c.get_sound() is sound]
            if len(channels) >= MAX_SAME:
                continue
            channel = sound.play()
            if channel is None:                 # (every channel is busy)
                continue
            channel.set_volume(left * gain, right * gain)
            self.playing[name] = channels + [channel]
