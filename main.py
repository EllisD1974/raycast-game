"""BOP: a raycaster with textured walls, floors, ceilings, stairs, ramps and variable heights.

Run:  python make_atlas.py   (once: creates assets/textures.png, the 32x32 texture map)
      python make_sounds.py  (once: creates the sound effects in assets/sounds/)
      python main.py         the home screen: host a game (pick a map, a password and the most players), join one
                             (the host's IP address, port and password), or change the settings; then, in the game:
          mouse            look around (left/right turns, up/down tilts the view, up to 45 degrees)
          WASD / arrows    move (the left/right arrows turn too); hold SHIFT to sprint, CTRL to crouch
          SPACE jump, TAB let go of / take back the mouse, F11 fullscreen
          ESC the menu: resume, settings (mouse sensitivity, volume, fullscreen, vsync), host settings (the host can
                        move everyone to another map) and exit
          B   the buy menu, on maps whose settings have one: click an entry to buy it
          E   (hold) plant the bomb in a bomb site, or defuse it; G throws the bomb (bomb defusal)
          Q   throw one of the chosen throwable (a grenade, a snowball...), T choose the next one carried
          F   ready / not ready, in a lobby map (hosting, or changing to, a map whose settings name one: the game
              starts on that map once everyone has been ready for 10 seconds)
          Y   chat to everyone, U chat to your team (to everyone on maps without teams): type, Enter sends, Esc
              forgets it. A line starting with / is a command (the host's, or playing alone): /help, /give,
              /heal, /god, /speed, /pos, /tp, and in zombies /round, /spawn, /powerup (see commands.py); the
              options show under it and Tab completes them. / on its own opens the chat with a command started
      The game opens maximized and can be resized; the picture keeps its aspect ratio.
      python main.py --map other.json   (play that map straight away, as the map editor's Play does)
Multiplayer (one player hosts, the others join with the password):
      python main.py --host PASSWORD [--port 7777] [--bind 0.0.0.0]
      python main.py --join ADDRESS PASSWORD [--port 7777]
  or over Steam (Steam running and logged in):
      python main.py --steam-host PASSWORD          (prints the SteamID the others join)
      python main.py --steam-join STEAMID PASSWORD
Edit the map with:  python map_editor.py
Debug: python main.py --snapshot out.png [--at X Y ANGLE_RADIANS [--span 0|1]] [--pitch DEGREES]
       (render one frame without a window; --span N stands on floor N, counting from 0)

The first start compiles the renderer with numba (about 20 seconds, behind a "Preparing..." screen); later starts use a
cache.
"""
import gc
import math
import os
import sys
import time
import warnings
from dataclasses import replace

import pygame
from pygame._sdl2 import sdl2, video

import net
import steamnet
from atlas import ATLAS_PATH, atlas_array, transparent_tiles, unpack_atlas
from buymenu import BuyMenu
from chat import ChatInput
from commands import suggestions
from character import character_tiles, choose_players, sheet_tiles
from constants import FPS_CAP, GAME_NAME, HEIGHT, MOUSE_SENSITIVITY, TURN_SPEED, WIDTH
from frametime import STEP, FixedSteps, FramePacer, FrameTimes
from game import NO_TEAM, Events, Game, Inputs, eye, next_watch
from hud import (KICK_DECAY, draw_blind, draw_chat, draw_doors, draw_downed, draw_hud, draw_hurt, draw_interact,
                 draw_names, draw_offer, draw_rebuild, draw_round, draw_scope, draw_smoke, hurt_flash, scope_zoom)
from home import Home
from mapfile import KOTH_NAMES, MAP_PATH, TEAM_TITLES, load_or_default
from menu import DIM, GameSettings, Menu
from physics import look
from renderer import BACKGROUND, Renderer, fit_rect  # noqa: F401  (re-exported: main.Renderer etc.)
from session import ClientSession, HostSession, LocalSession
from sound import Audio
from throwables import veil
from sheets import composed_png, watched_files
from version import label as version_label
import warmup
from watch import FileWatcher
from window import maximize
from world import World

JOIN_TIMEOUT = 15.0                            # seconds to wait for the host's map after joining
STEAM_JOIN_TIMEOUT = 40.0                      # the same over Steam (finding a route through its relays comes first)
HOME_BACKDROP = (18, 20, 28)                   # behind the home screen
CROSSHAIR = (255, 255, 255)
CROSSHAIR_OUTLINE = (0, 0, 0)


# ------------------------------------------------------------------ putting the picture on the window

def crosshair_bars(center, arm, thickness):
    """The two bars of a + centerd on `center`. `arm` is how far each reaches from the center, in pixels."""
    cx, cy = center
    half = thickness // 2
    return (pygame.Rect(cx - arm, cy - half, 2 * arm + 1, thickness),       # horizontal
            pygame.Rect(cx - half, cy - arm, thickness, 2 * arm + 1))       # vertical


def crosshair_size(rect):
    """(arm, thickness) of the crosshair over a picture shown in `rect`: thin however big the window is."""
    return max(6, rect.height // 60), max(1, rect.height // 450)


def draw_crosshair(surface, center, arm, thickness):
    """A thin + centerd on `center`: white with a one pixel dark outline so it shows on any
    background. `arm` is how far each bar reaches from the center, in pixels."""
    bars = crosshair_bars(center, arm, thickness)
    for bar in bars:
        pygame.draw.rect(surface, CROSSHAIR_OUTLINE, bar.inflate(2, 2))
    for bar in bars:
        pygame.draw.rect(surface, CROSSHAIR, bar)


def present(screen, frame, crosshair=True):
    """Scale the picture up to the window (keeping its aspect ratio, black bars around it) and
    draw the crosshair at screen resolution, so it stays thin however big the window is."""
    screen.fill((0, 0, 0))
    rect = fit_rect(screen.get_size())
    pygame.transform.scale(frame, rect.size, screen.subsurface(rect))
    if crosshair:
        draw_crosshair(screen, rect.center, *crosshair_size(rect))


class Screen:
    """The game's window, and putting each picture on it.

    The picture is handed to the graphics card, which stretches it to the window (keeping its aspect ratio,
    black bars around it) and draws the crosshair over it at the window's resolution. Where no GPU renderer
    can be made (some drivers, some remote desktops), the window's own surface is used instead and
    present() scales the picture on the CPU, which looks the same but is slower in a big window."""

    def __init__(self, title, size, vsync=False):
        self.window = pygame.Window(title, size, resizable=True)
        self.fullscreen = False
        self.vsync = False                          # the picture waits for the screen's refresh to be shown
        self.gpu = self.texture = None
        self.set_vsync(vsync)

    def set_vsync(self, on):
        """Wait (or not) for the screen's refresh to show each picture: made again with the graphics card's renderer
        (the window's own surface, without one, never waits). Waiting, the frames come as the screen refreshes."""
        try:                                        # (the graphics card's renderer if there is one)
            self.gpu = self.texture = None
            self.gpu = video.Renderer(self.window, vsync=bool(on))
            self.texture = video.Texture(self.gpu, (WIDTH, HEIGHT), streaming=True)
            self.vsync = bool(on)
        except (pygame.error, sdl2.error):
            self.gpu = self.texture = None
            self.vsync = False

    @property
    def title(self):
        return self.window.title

    @title.setter
    def title(self, text):
        if text != self.window.title:
            self.window.title = text

    def toggle_fullscreen(self):
        """Fill the whole screen, or go back to a window."""
        self.fullscreen = not self.fullscreen
        if self.fullscreen:
            self.window.set_fullscreen(desktop=True)
        else:
            self.window.set_windowed()

    def show(self, frame, overlay=None):
        """Put `frame` (a WIDTH x HEIGHT surface) on the window, with the crosshair, or with `overlay` (a surface the
        size of the window, with alpha: the menu) over it instead."""
        if self.gpu is None:
            window = self.window.get_surface()
            present(window, frame, crosshair=overlay is None)
            if overlay is not None:
                window.blit(overlay, (0, 0))
            self.window.flip()
            return
        rect = fit_rect(self.window.size)
        self.texture.update(frame)
        self.gpu.draw_color = (0, 0, 0, 255)
        self.gpu.clear()
        self.texture.draw(dstrect=rect)
        if overlay is not None:
            video.Texture.from_surface(self.gpu, overlay).draw()        # (blended by its alpha)
            self.gpu.present()
            return
        bars = crosshair_bars(rect.center, *crosshair_size(rect))
        self.gpu.draw_color = (*CROSSHAIR_OUTLINE, 255)
        for bar in bars:
            self.gpu.fill_rect(bar.inflate(2, 2))
        self.gpu.draw_color = (*CROSSHAIR, 255)
        for bar in bars:
            self.gpu.fill_rect(bar)
        self.gpu.present()


# ------------------------------------------------------------------ input

class MouseLook:
    """Captures the mouse and turns its movement into looking around.

    While captured the cursor is hidden and held in the window, and movement is reported without
    limit (so you can keep turning). Mouse movement is in screen pixels, so how far the view turns
    for a given hand movement does not depend on the window size.

    `window` is the pygame.Window to hold the mouse in; without one it is the window pygame.display opened."""

    def __init__(self, window=None, sensitivity=MOUSE_SENSITIVITY):
        self.window = window
        self.sensitivity = sensitivity          # radians per pixel of mouse movement (Settings can change it)
        self.captured = False
        self.dx = 0
        self.dy = 0

    def set_captured(self, captured):
        self.captured = captured
        if self.window is not None:
            self.window.grab_mouse = captured
        else:
            pygame.event.set_grab(captured)
        pygame.mouse.set_visible(not captured)
        try:
            with warnings.catch_warnings():         # (pygame warns about relative mode without display.set_mode,
                warnings.simplefilter("ignore", DeprecationWarning)     # but it works with a pygame.Window)
                pygame.mouse.set_relative_mode(captured)
        except pygame.error:                        # some drivers have no relative mouse mode
            pass
        pygame.mouse.get_rel()                      # forget movement from before the change
        self.dx = self.dy = 0

    def handle_event(self, event):
        if event.type == pygame.MOUSEMOTION and self.captured:
            self.dx += event.rel[0]
            self.dy += event.rel[1]
        elif event.type == pygame.MOUSEBUTTONDOWN and not self.captured:
            self.set_captured(True)                 # click back into the game
        elif event.type == pygame.WINDOWFOCUSLOST and self.captured:
            self.set_captured(False)                # let go when the window is switched away from

    def take(self, zoom=1.0):
        """(turn, tilt) in radians for the movement since the last call: mouse right turns right,
        mouse up tilts the view up. Looking down a scope that magnifies `zoom` times turns that much slower, so the
        view moves across the screen as far as it would unzoomed."""
        speed = self.sensitivity / zoom
        turn, tilt = self.dx * speed, -self.dy * speed
        self.dx = self.dy = 0
        return turn, tilt


def read_movement(keys):
    """(forward, strafe, turn, sprint) for the pressed keys, as given by pygame.key.get_pressed().

    forward, strafe and turn are -1, 0 or 1. Sprint is Shift (either one); the physics only
    sprints while a movement key is held too, so Shift on its own does nothing."""
    forward = int(keys[pygame.K_w] or keys[pygame.K_UP]) - int(keys[pygame.K_s] or keys[pygame.K_DOWN])
    strafe = int(keys[pygame.K_d]) - int(keys[pygame.K_a])
    turn = int(keys[pygame.K_RIGHT]) - int(keys[pygame.K_LEFT])
    sprint = bool(keys[pygame.K_LSHIFT] or keys[pygame.K_RSHIFT])
    return forward, strafe, turn, sprint


def read_crouch(keys):
    """Whether either Ctrl key is held (crouch)."""
    return bool(keys[pygame.K_LCTRL] or keys[pygame.K_RCTRL])


def arg_values(flag, count):
    """Values following a command line flag, or None if the flag is absent."""
    if flag not in sys.argv:
        return None
    i = sys.argv.index(flag)
    return sys.argv[i + 1:i + 1 + count]


class Graphics:
    """What the picture is drawn from: the atlas's tiles, the character pictures after them, and the renderer
    built on all of those. It is empty until load() is given an atlas (a path or PNG bytes)."""

    def __init__(self):
        self.tiles = []
        self.character_tile = 0
        self.see_through = None
        self.renderer = None
        self.players = "classic"                    # the players' sprites, from the next load (character.choose_players)

    def load(self, atlas):
        choose_players(self.players)                # (the players' pictures and the tiles after them change with it)
        tiles = unpack_atlas(atlas)
        textures = atlas_array(tiles + character_tiles() + sheet_tiles())   # the character pictures follow the atlas's
                                                                            # tiles, then the enemies' sprite sheets
        self.tiles, self.character_tile = tiles, len(tiles)
        self.see_through = transparent_tiles(textures)[:len(tiles)]   # tiles with alpha make see-through walls
        self.renderer = Renderer(textures)

    def load_map(self, map_path):
        """Load the textures the map at `map_path` is drawn with (the main sheet, the global ones and its own: see
        sheets.py), and return them as the PNG joiners are sent."""
        png = composed_png(map_path)
        self.load(png)
        return png

    def make_world(self, level):
        if self.renderer is None:
            raise ValueError("no textures: the host sent none and textures.png is missing here")
        return World(level, len(self.tiles), self.see_through)


def client_session(address, port, password, graphics, name="", steam=False):
    """A session joining the host at address:port. It is ready once the host has sent its map, textures and first
    snapshot: step it until session.ready (or session.ended, with the reason it failed). The host's textures
    replace whatever `graphics` had loaded, so the joiner needs no map or textures of its own. With `steam`, the
    address is the host's SteamID (and there is no port). Raises OSError if Steam cannot be used."""
    def use_atlas(png):
        try:
            graphics.load(png)
        except pygame.error as e:
            raise ValueError(f"textures: {e}")
        return graphics.character_tile

    client = steamnet.SteamClient(address, password) if steam else net.Client(address, port, password)
    return ClientSession(client, graphics.make_world, graphics.character_tile, use_atlas, name)


def join(address, password, port, graphics, name="", steam=False):
    """--join (--steam-join): connect to a host and wait for the game; exits with a message if that fails."""
    try:
        session = client_session(address, port, password, graphics, name, steam)
    except OSError as e:
        sys.exit(f"cannot use Steam: {e}")
    print(f"Joining {address} on Steam..." if steam else f"Joining {address}:{port}...")
    give_up = time.monotonic() + (STEAM_JOIN_TIMEOUT if steam else JOIN_TIMEOUT)
    while not session.ready and not session.ended:
        pygame.event.pump()
        session.step(Inputs(), 0.0)
        if time.monotonic() > give_up:
            session.close()
            sys.exit("the host did not send the game")
        time.sleep(0.01)
    if session.ended:
        sys.exit(f"could not join: {session.ended}")
    return session


def lobby_path(map_path):
    """The path of the lobby map the map at `map_path` names (MapSettings.lobby_map, in the same folder), or None
    when it names none, or one that is missing or is that map itself."""
    try:
        name = load_or_default(map_path).settings.lobby_map
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not name:
        return None
    here = os.path.abspath(map_path)
    path = os.path.join(os.path.dirname(here), name)
    return path if os.path.isfile(path) and os.path.normcase(path) != os.path.normcase(here) else None


def start_host(graphics, map_path, password, port=net.DEFAULT_PORT, bind="0.0.0.0", max_players=8, name="", steam=False):
    """A HostSession playing the map at `map_path`, letting in up to max_players - 1 others who know `password`
    (over Steam with `steam`: they join with our SteamID). When the map names a lobby map, everyone starts there
    instead (see lobby.py; play() moves them to `map_path` once they are all ready). Raises if the map or the
    textures cannot be read, or nothing can listen on the port (or Steam cannot be used)."""
    lobby = lobby_path(map_path)
    png = graphics.load_map(lobby or map_path)          # (back to our own textures after having joined someone)
    level = load_or_default(lobby or map_path)
    game = Game(level, graphics.make_world(level), character_tile=graphics.character_tile, lobby=lobby is not None)
    max_clients = max(1, max_players - 1)
    host = steamnet.SteamHost(password, max_clients) if steam else net.Host(password, port, bind, max_clients)
    return HostSession(game, host, png, name)           # joiners draw with the host's textures


def map_watcher(map_path):
    """A FileWatcher on the map file and every file its textures are read from."""
    return FileWatcher([map_path] + watched_files(map_path))


def reload_game(session, graphics, map_path, lobby=False):
    """Read the map and textures again and carry on in them (a host tells its joiners). With another map's path,
    that changes the map for everyone (the host's Change map, or the game starting after the lobby). With `lobby`
    it is played as a lobby map (see lobby.py). Raises if either cannot be read, leaving the game as it was."""
    level = load_or_default(map_path)
    png = graphics.load_map(map_path)
    session.reload(level, graphics.make_world(level), graphics.character_tile, png, lobby)


def change_map(session, graphics, map_path):
    """Move everyone to the map at `map_path` (the host's Change map): to its lobby map first when it names one (see
    lobby.py). Returns (the path of the map now played, the map to start once everyone in its lobby is ready, or
    None). Raises as reload_game does, leaving the game as it was."""
    lobby = lobby_path(map_path)
    reload_game(session, graphics, lobby or map_path, lobby=lobby is not None)
    return (lobby, map_path) if lobby else (map_path, None)


def apply_settings(settings, screen, mouse=None, audio=None, graphics=None):
    """Use the player's settings (changed in a menu) and keep them for next time. The players' sprites change when the
    textures are next made (a map loading)."""
    if graphics is not None:
        graphics.players = settings.player_sprites
    if mouse is not None:
        mouse.sensitivity = MOUSE_SENSITIVITY * settings.sensitivity
    if audio is not None:
        audio.set_volume(settings.volume, settings.effects_volume)
    if settings.fullscreen != screen.fullscreen:
        screen.toggle_fullscreen()
    if settings.vsync != screen.vsync:
        screen.set_vsync(settings.vsync)
    settings.save()


def prepare(screen, clock, events=None, work=warmup.warm_up):
    """Show "Preparing..." while the renderer compiles (see warmup.prepare). Returns False if the window was closed."""
    backdrop = pygame.Surface((WIDTH, HEIGHT))
    backdrop.fill(HOME_BACKDROP)

    def frame(draw):
        overlay = pygame.Surface(screen.window.size, pygame.SRCALPHA)
        draw(overlay)
        screen.show(backdrop, overlay)

    return warmup.prepare(frame, clock, HOME_BACKDROP, events, work)


def home_screen(screen, clock, graphics, settings, note="", events=None):
    """Show the home screen until the player starts a game. Returns (session, map path) - the path is None for a
    joiner - or None to quit. `note` is shown first (why the last game ended)."""
    home = Home(settings, os.path.dirname(MAP_PATH), steam=steamnet.default_network)
    if note:
        home.say(note[:60], warn=True)
    backdrop = pygame.Surface((WIDTH, HEIGHT))
    backdrop.fill(HOME_BACKDROP)
    joining, give_up = None, 0.0
    screen.title = f"{GAME_NAME} {version_label()}"
    version_font = pygame.font.Font(None, 22)
    events = events or pygame.event.get                 # (tests hand in their own)
    while True:
        clock.tick(60)
        for event in events():
            if event.type in (pygame.QUIT, pygame.WINDOWCLOSE):
                if joining:
                    joining.close()
                return None
            if event.type == pygame.KEYDOWN and event.key == pygame.K_F11:
                screen.toggle_fullscreen()
                settings.fullscreen = screen.fullscreen
                settings.save()
                continue
            action = home.handle(event, screen.window.size)
            if action == "exit":
                return None
            if action == "settings":
                apply_settings(settings, screen, graphics=graphics)
            elif action == "solo":
                settings.save()
                try:
                    level = load_or_default(home.map_path())
                    graphics.load_map(home.map_path())
                except (OSError, ValueError, KeyError, TypeError, pygame.error) as e:
                    home.say(f"Could not open the map: {e}"[:60], warn=True)
                else:
                    game = Game(level, graphics.make_world(level), character_tile=graphics.character_tile)
                    return LocalSession(game, settings.name), home.map_path()
            elif action == "host":
                settings.save()
                steam = home.network == "steam"
                try:
                    session = start_host(graphics, home.map_path(), home.host_password, max_players=settings.max_players,
                                         name=settings.name, steam=steam)
                except (OSError, ValueError, KeyError, TypeError, pygame.error) as e:
                    home.say(f"Could not host: {e}"[:60], warn=True)
                else:
                    where = f"on Steam as {session.host.steam_id}" if steam else f"on port {session.host.port}"
                    print(f"Hosting {os.path.basename(home.map_path())} {where} for up to {settings.max_players} players")
                    return session, home.map_path()
            elif action == "join":
                steam = home.network == "steam"
                try:
                    joining = client_session(home.join_steam_id if steam else home.join_address, home.port(),
                                             home.join_password, graphics, settings.name, steam)
                except OSError as e:
                    home.say(f"Could not join: {e}"[:60], warn=True)
                else:
                    give_up = time.monotonic() + (STEAM_JOIN_TIMEOUT if steam else JOIN_TIMEOUT)
                    home.go("connecting")
            elif action == "cancel":
                if joining:
                    joining.close()
                joining = None
                home.go("join")
        if joining:
            joining.step(Inputs(), 0.0)
            if joining.ready:
                return joining, None
            if joining.ended or time.monotonic() > give_up:
                reason = joining.ended or "the host did not send the game"
                joining.close()
                joining = None
                home.go("join")
                home.say(f"Could not join: {reason}"[:60], warn=True)
        overlay = pygame.Surface(screen.window.size, pygame.SRCALPHA)
        overlay.fill(HOME_BACKDROP)                     # (the whole window, not just the picture's 16:9 part)
        home.draw(overlay, pygame.mouse.get_pos(), shade=False)
        shown = version_font.render(version_label(), True, DIM)
        overlay.blit(shown, shown.get_rect(bottomright=(overlay.get_width() - 10, overlay.get_height() - 8)))
        screen.show(backdrop, overlay)


def quiet_collector():
    """Keep Python's garbage collector from stopping the game for long: everything loaded so far (the map, the
    textures, the code) is collected once and then set aside where its passes never look again. Without this a pass
    now and then goes through every object in the game, and the frame it lands in stutters."""
    gc.collect()
    gc.freeze()


def loud_collector():
    """Undo quiet_collector."""
    gc.unfreeze()


def play(screen, clock, graphics, settings, session, map_path, from_home=False, audio=None):
    """Play `session` until it ends. Returns (quit, why): quit is True when the whole program should close (the
    window was closed, or Exit was picked in a game not started from the home screen); why says why the game
    ended, if not by the player's choice (the host left, the connection dropped). `audio` (an Audio) plays the
    game's sounds; without it the game is silent."""
    if audio is not None:
        audio.set_volume(settings.volume, settings.effects_volume)
    lobby_for = None                             # while a lobby map is played: the map to start once all are ready
    if getattr(getattr(session, "game", None), "lobby", False):
        lobby_for, map_path = map_path, lobby_path(map_path) or map_path
    watcher = map_watcher(map_path) if map_path else None                  # a joiner is sent new maps instead
    kick = 0.0                                   # 1 right after a shot, fading to 0 (the gun's recoil)
    hurt = 0.0                                   # the red flash after being hurt, 1 fading to 0
    font = pygame.font.Font(None, 22)
    name_font = pygame.font.Font(None, 18)
    big_font = pygame.font.Font(None, 30)           # bomb defusal: the timer, the score and the round's result
    message, message_left = "", 0.0
    mouse = MouseLook(screen.window, MOUSE_SENSITIVITY * settings.sensitivity)
    menu = Menu(settings, is_host=isinstance(session, HostSession), map_path=map_path,
                players=lambda: len(session.game.players) if hasattr(session, "game") else 1,
                leave_label="Leave game" if from_home else "Exit game")
    buy = BuyMenu(settings, lambda: session.level, lambda: session.me.stats, lambda: graphics.tiles,
                  lambda: session.me.team)
    mouse.set_captured(True)
    print("Compiling the renderer (first run only; later runs use the cache)...")
    jump_pressed = reload_pressed = drop_pressed = ready_pressed = throw_pressed = next_pressed = False
    equips, cycle, buys = [], 0, []
    watching_id, watch_step = None, 0            # out of a round (or respawning): who we watch, and clicks to move on
    loads = getattr(session, "loads", 0)
    zoom = 1.0                                   # how many times the view is magnified (looking down a gun's scope)
    typing = None                                # the chat line being typed (a ChatInput), while Y or U is open
    running, quit_all, why = True, False, None
    pacer, times = FramePacer(FPS_CAP), FrameTimes()   # (even frames; F3 shows how long each part of them takes)
    steps = FixedSteps()                         # the game runs in steps of STEP seconds, the picture between them
    held = Inputs()                              # what was asked for in the frames since the last step
    times_font = None
    quiet_collector()
    while running:
        pacer.waits = not screen.vsync              # (with vsync the screen's refresh paces the frames)
        elapsed = pacer.tick()
        times.begin()
        times.add("wait", pacer.waited)
        dt = min(elapsed, 0.05)
        for event in pygame.event.get():
            if event.type in (pygame.QUIT, pygame.WINDOWCLOSE):
                running, quit_all = False, True
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_F3:
                times_font = None if times_font else pygame.font.SysFont("consolas,couriernew,monospace", 13)
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_F11:
                screen.toggle_fullscreen()
                settings.fullscreen = screen.fullscreen
                settings.save()
            elif menu.open:                                     # the menu takes every other key and click
                action = menu.handle(event, screen.window.size)
                if action == "resume":
                    menu.hide()
                    mouse.set_captured(True)
                elif action == "exit":
                    running, quit_all = False, not from_home    # (from the home screen: back to it)
                elif action == "settings":
                    apply_settings(settings, screen, mouse, audio, graphics)
                elif action and action.startswith("map:"):
                    try:
                        played, starts = change_map(session, graphics, action[4:])     # everyone moves (to its lobby)
                    except (OSError, ValueError, KeyError, TypeError, pygame.error) as e:
                        menu.say(f"Could not load it: {e}"[:60], warn=True)
                    else:
                        map_path = menu.map_path = played
                        lobby_for = starts
                        watcher = map_watcher(map_path)                 # live reload follows the new map
                        message = f"Map changed to {os.path.basename(action[4:])}"
                        message_left = 3.0
                        if starts:
                            message += " - in the lobby until everyone is ready"
                        menu.hide()
                        mouse.set_captured(True)
            elif buy.open:                                      # the buy menu takes every other key and click
                action = buy.handle(event, screen.window.size)
                if action == "close":
                    buy.hide()
                    mouse.set_captured(True)
                elif action and action.startswith("buy:"):
                    buys.append(int(action[4:]))                # bought in the next step, by the game
            elif typing is not None:                            # the chat line being typed takes every other key
                if event.type != pygame.KEYDOWN:
                    mouse.handle_event(event)
                elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    session.say(typing.text, typing.team_only)
                    typing = None
                elif event.key == pygame.K_ESCAPE:
                    typing = None
                elif event.key == pygame.K_BACKSPACE:
                    typing.erase()
                elif event.key == pygame.K_TAB:                 # complete a command (again: the next option)
                    shown = suggestions(typing.base, session.level, session.player_names())
                    typing.complete([c for c, _ in shown if c is not None])
                elif ((event.key == pygame.K_v and event.mod & pygame.KMOD_CTRL)
                      or (event.key == pygame.K_INSERT and event.mod & pygame.KMOD_SHIFT)):
                    try:
                        typing.type(pygame.scrap.get_text() or "")
                    except pygame.error:
                        pass
                elif getattr(event, "unicode", ""):
                    typing.type(event.unicode)
            elif event.type == pygame.KEYDOWN and event.key in (pygame.K_y, pygame.K_u):
                typing = ChatInput(team_only=event.key == pygame.K_u)     # Y says it to everyone, U to the team
            elif event.type == pygame.KEYDOWN and (getattr(event, "unicode", "") == "/"
                                                   or event.key == pygame.K_KP_DIVIDE):
                typing = ChatInput()                            # / starts a command straight away
                typing.type("/")
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                menu.show()                                     # Esc opens the menu and lets go of the mouse
                mouse.set_captured(False)
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_b and session.level.settings.buy_menu:
                view = session.round_view()
                if view is not None and not view.can_buy:
                    message, message_left = "The buy time is over", 1.5
                else:
                    buy.show()                                  # B opens the buy menu and lets go of the mouse
                    mouse.set_captured(False)
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_g:
                drop_pressed = True                             # drop the bomb
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_q:
                throw_pressed = True                            # throw a grenade
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_t:
                next_pressed = True                             # choose the next throwable
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_f:
                ready_pressed = True                            # ready / not ready (in a lobby)
            elif (event.type == pygame.MOUSEBUTTONDOWN and event.button in (1, 3) and mouse.captured
                  and session.round_view() is not None and session.id not in session.round_view().alive):
                watch_step += 1 if event.button == 1 else -1    # out of the round: watch the next / previous player
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_SPACE:
                jump_pressed = True
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_TAB:
                mouse.set_captured(not mouse.captured)
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_r:
                reload_pressed = True
            elif event.type == pygame.KEYDOWN and pygame.K_1 <= event.key <= pygame.K_9:
                equips.append(event.key - pygame.K_1)          # 1-9 take out that gun (again: put it away)
            elif event.type == pygame.MOUSEWHEEL and mouse.captured:
                cycle -= event.y                               # the wheel steps through the guns
            else:
                mouse.handle_event(event)

        forward, strafe, key_turn, sprint = read_movement(pygame.key.get_pressed())
        mouse_turn, tilt = mouse.take(zoom)
        wish = Inputs(forward, strafe, mouse_turn, tilt, jump_pressed, sprint,
                      mouse.captured and pygame.mouse.get_pressed()[0], reload_pressed, tuple(equips), cycle,
                      tuple(buys), use=bool(pygame.key.get_pressed()[pygame.K_e]), drop=drop_pressed,
                      crouch=read_crouch(pygame.key.get_pressed()), ready=ready_pressed, throw=throw_pressed,
                      next_throwable=next_pressed)
        if menu.open or typing is not None:
            wish, held, key_turn = Inputs(), Inputs(), 0        # (the player stands still in the menu or typing)
        held = held.then(wish)                              # (kept for the next step: there may be none this frame)
        jump_pressed = reload_pressed = drop_pressed = ready_pressed = throw_pressed = next_pressed = False
        equips, cycle, buys = [], 0, []
        if watcher and watcher.changed():
            try:
                reload_game(session, graphics, map_path, lobby=lobby_for is not None)
                watcher = map_watcher(map_path)                 # (a sheet may have been added)
                message, message_left = "Map reloaded", 2.0
            except (OSError, ValueError, KeyError, TypeError, pygame.error) as e:   # keep playing the old map
                print(f"Reload failed: {e}")
                message, message_left = f"Reload failed: {e}"[:80], 4.0
        # Playing alone, the menu pauses the game; a host or joiner plays on (the others are still playing).
        times.mark("input")
        happened = Events()
        if menu.open and type(session) is LocalSession:
            steps.hold()
        else:
            owed = steps.advance(elapsed)
            for i in range(owed):                           # (the frame's presses and turning go to its first step)
                one = held if i == 0 else held.held()
                one = replace(one, turn=one.turn + key_turn * TURN_SPEED * STEP)
                session.remember()
                happened = happened.then(session.step(one, STEP, STEP))
            if owed:
                held = Inputs()
        times.mark("game")
        if lobby_for and session.lobby_over():              # everyone stayed ready: on to the real map
            try:
                reload_game(session, graphics, lobby_for)
            except (OSError, ValueError, KeyError, TypeError, pygame.error) as e:
                message, message_left = f"Could not start the game: {e}"[:80], 4.0
            else:
                map_path = menu.map_path = lobby_for
                watcher = map_watcher(map_path)
                message, message_left = "The game has started", 2.0
            lobby_for = None
        if getattr(session, "loads", 0) > loads:            # (a joiner) the host switched to a new map
            loads, message, message_left = session.loads, "The host loaded a new map", 2.0
        if session.ended:
            print(f"Game over: {session.ended}")
            running, why = False, f"Game over: {session.ended}"
            quit_all = quit_all or not from_home
        if happened.fired:
            kick = 1.0
        kick = max(0.0, kick - dt * KICK_DECAY)
        hurt = hurt_flash(hurt, happened.hurt, dt)
        if happened.picked:
            message, message_left = ", ".join(happened.picked), 1.5
            buy.bought(happened.picked)
        view = session.round_view()                         # bomb defusal's or KotH's round (None in other modes)
        if buy.open and (not session.level.settings.buy_menu or (view is not None and not view.can_buy)):
            buy.hide()                                      # the map has no buy menu now, or the buy time is over
            mouse.set_captured(True)
        message_left = max(0.0, message_left - dt)
        session.chat.update(elapsed)

        me = session.me
        camera, hidden, watching, shown = me.body, None, None, me
        if view is not None and session.id not in view.alive:   # out of the round: see through a teammate's eyes
            others = session.watchable()                    # (who the map's death camera allows, teammates first)
            watching_id = next_watch([o[0] for o in others], watching_id, watch_step)
            if watching_id is not None:
                hidden, camera, watching = next(o for o in others if o[0] == watching_id)
                shown = session.watched(watching_id)        # their health, guns and ammo (None until a host sends them)
            # else: nobody to watch, so the view stays where we were knocked out
        else:
            watching_id = None
        watch_step = 0
        session.watch(watching_id)
        aiming = (mouse.captured and not menu.open and not buy.open and hidden is None and pygame.mouse.get_pressed()[2]
                  and (view is None or session.id in view.alive))
        zoom = scope_zoom(me.inventory.current(), aiming)     # the right mouse button looks down a gun's scope
        graphics.renderer.set_zoom(zoom)
        # Drawn between the last two steps (as far on as the time since), turned and tilted by what the mouse and
        # the keys did since the last step, so the picture moves smoothly and looking round answers at once.
        with session.view(steps.blend, STEP, held.turn + key_turn * TURN_SPEED * steps.owed, held.tilt):
            sounds, files = session.take_sounds(), session.take_sound_files()
            if audio is not None:
                audio.add_files(files)                          # (a joiner: the map's own sounds, from the host)
                audio.play(sounds, camera, session.world)       # heard from where we look from (a teammate, when out)
            times.mark("sound")
            drawn = (session.sprites(hidden, particles=False, enemies=False), session.lighting(), session.lines(),
                     session.particle_sprites(), session.enemy_arrays())
            times.mark("gather")
            picture = graphics.renderer.draw(session.world, camera, *drawn)
            for part, seconds in graphics.renderer.timings.items():     # (the picture's parts, as it timed them)
                times.add(part, seconds)
            times.restart()
            draw_smoke(picture, veil(session.clouds(), eye(camera)))     # (inside smoke: nothing else to see)
            draw_names(picture, name_font, graphics.renderer, camera, session.labels(hidden, eye(camera)), me.team)
            if zoom != 1.0:
                draw_scope(picture)
            draw_hurt(picture, hurt)                            # (under the HUD, which stays easy to read)
            if hidden is None:
                draw_blind(picture, me.blind)                   # a flash whited out our screen
            rules = session.level.settings
            team = None
            if me.team != NO_TEAM and rules.has_teams():
                team = {"bomb": TEAM_TITLES, "koth": KOTH_NAMES}.get(rules.mode, {}).get(me.team, me.team)
            if hidden is not None and shown is not None:        # watching someone: their HUD and the gun in their hand
                draw_hud(picture, font, shown.stats, message if message_left > 0 else "", shown.inventory,
                         graphics.tiles, money=session.level.uses_money(), score=session.level.uses_score(),
                         level=session.level)
            else:
                draw_hud(picture, font, me.stats, message if message_left > 0 else "",
                         me.inventory if hidden is None and (view is None or session.id in view.alive) else None,
                         graphics.tiles, kick,
                         money=session.level.uses_money(), score=session.level.uses_score(), team=team,
                         buy_key=rules.buy_menu and not buy.open and (view is None or view.can_buy),
                         level=session.level, scoped=zoom != 1.0)
            draw_round(picture, font, big_font, view, session.id, me, session.level, watching, graphics.tiles)
            if hidden is None:
                draw_downed(picture, font, big_font, graphics.renderer, camera, view, session.id, me, session.level)
                draw_rebuild(picture, font, view, session.id, me, session.level)
                draw_doors(picture, font, view, session.id, me, session.level)
                draw_interact(picture, font, view, session.id, me, session.level)
                draw_offer(picture, font, session.items, view, session.id, me)
            if typing is not None and not (session.level.settings.has_teams() and me.team != NO_TEAM):
                typing.team_only = False                        # (no teams to keep it to: it goes to everyone)
            draw_chat(picture, session.chat.shown(everything=typing is not None), typing, session.level,
                      suggestions(typing.base, session.level, session.player_names()) if typing is not None else ())
            if times_font is not None:
                notes = [f"{'enemies':<9}{len(view.enemies):6d}"] if hasattr(view, "enemies") else []
                if session.particles is not None:
                    notes.append(f"{'particles':<9}{session.particles.count():6d}")
                times.draw(picture, times_font, pacer.fps, notes)
            overlay = None
            if menu.open or buy.open:
                overlay = pygame.Surface(screen.window.size, pygame.SRCALPHA)
                (menu if menu.open else buy).draw(overlay, pygame.mouse.get_pos())
            times.mark("hud")
            screen.show(picture, overlay)
        times.mark("present")
        screen.title = f"{GAME_NAME} {version_label()} - {pacer.fps:.0f} fps{session.status()}"
    loud_collector()
    mouse.set_captured(False)
    if graphics.renderer is not None:
        graphics.renderer.set_zoom(1.0)
    session.close()
    return quit_all, why


def main():
    pygame.mixer.pre_init(44100, -16, 2, 512)       # (a small buffer: a shot is heard as it is fired)
    pygame.init()
    # A normal resizable window: the picture is scaled onto it by Screen (on the graphics card), not by
    # pygame.display, so mouse movement arrives in plain screen pixels.
    screen = Screen(f"{GAME_NAME} {version_label()}", (WIDTH * 2, HEIGHT * 2))
    clock = pygame.time.Clock()
    graphics = Graphics()
    settings = GameSettings.load()
    graphics.players = settings.player_sprites
    audio = Audio()
    if os.path.exists(ATLAS_PATH):
        graphics.load(ATLAS_PATH)
    snapshot = "--snapshot" in sys.argv
    if not snapshot:
        maximize(screen.window)      # the game opens maximized; the picture scales to fit
        if settings.fullscreen:
            screen.toggle_fullscreen()
        if settings.vsync:
            screen.set_vsync(True)
        if not prepare(screen, clock):
            pygame.quit()
            return
    # Started with --map (the map editor's Play), --host, --join or --snapshot: straight into that game.
    # Otherwise the home screen, which comes back after each game.
    if not any(flag in sys.argv for flag in ("--map", "--host", "--join", "--steam-host", "--steam-join", "--snapshot")):
        why = ""
        while True:
            started = home_screen(screen, clock, graphics, settings, why)
            if started is None:
                break
            quit_all, why = play(screen, clock, graphics, settings, *started, from_home=True, audio=audio)
            if quit_all:
                break
        pygame.quit()
        return

    steam_join = arg_values("--steam-join", 2)
    joining = bool(arg_values("--join", 2) or steam_join)
    if graphics.renderer is None and not joining:           # a joiner is sent the host's textures
        sys.exit("textures.png not found - run `python make_atlas.py` first")
    port = int((arg_values("--port", 1) or [net.DEFAULT_PORT])[0])
    map_path = None
    if steam_join:
        session = join(steam_join[0], steam_join[1], None, graphics, settings.name, steam=True)
    elif joining:
        address, password = arg_values("--join", 2)
        session = join(address, password, port, graphics, settings.name)
    else:
        map_path = (arg_values("--map", 1) or [MAP_PATH])[0]
        if "--map" in sys.argv and not os.path.exists(map_path):
            sys.exit(f"map file not found: {map_path}")      # don't silently play another map
        if arg_values("--steam-host", 1):
            try:
                session = start_host(graphics, map_path, arg_values("--steam-host", 1)[0], name=settings.name, steam=True)
            except OSError as e:
                sys.exit(f"cannot host on Steam: {e}")
            print(f"Hosting on Steam; others join with --steam-join {session.host.steam_id} <password>")
        elif arg_values("--host", 1):
            bind = (arg_values("--bind", 1) or ["0.0.0.0"])[0]
            try:
                session = start_host(graphics, map_path, arg_values("--host", 1)[0], port, bind, name=settings.name)
            except OSError as e:
                sys.exit(f"cannot host on {bind}:{port}: {e}")
            print(f"Hosting on {bind}:{session.host.port}; others join with --join <your address> <password>")
        else:
            level = load_or_default(map_path)
            graphics.load_map(map_path)
            session = LocalSession(Game(level, graphics.make_world(level), character_tile=graphics.character_tile),
                                   settings.name)

    # `--snapshot out.png` renders one frame and exits (for checking).
    if snapshot:
        player, world = session.me.body, session.game.world
        at = arg_values("--at", 3)
        if at:
            player.x, player.y, player.angle = (float(v) for v in at)
            floor = int((arg_values("--span", 1) or ["0"])[0])      # index of the floor to stand on
            player.span = floor
            player.z = world.floor_of(floor, player.x, player.y)
        pitch = arg_values("--pitch", 1)
        if pitch:
            look(player, math.radians(float(pitch[0])))
        pygame.image.save(graphics.renderer.draw(world, player, session.game.items.sprites(), session.lighting()), arg_values("--snapshot", 1)[0])
        return

    play(screen, clock, graphics, settings, session, map_path, audio=audio)
    pygame.quit()


if __name__ == "__main__":
    main()
