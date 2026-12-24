"""Menus drawn over the game window: the in-game menu (Esc) and, built the same way, the home screen (home.py).

Pages lays out a page's rows of buttons, text, text boxes and sliders in the middle of the window, draws them, and
turns clicks and keys into actions; a page's rows come from lines(). The in-game Menu has the main page (Resume,
Settings, Host settings for the host, Exit or Leave game), Settings (mouse sensitivity: a slider to drag and a box to
type the number in; the volume and the sound effects' volume, as sliders; fullscreen; vsync), Host settings (who is
playing, Change map) and the list of maps to change to.
Menu.handle() returns "resume", "exit", "settings" (a setting changed: apply and save them) or "map:<path>" (the
host wants everyone moved to that map), and main.py does it. The player's settings are kept between runs in a
small file (GameSettings).
"""
import json
import os
from dataclasses import asdict, dataclass, fields

import pygame

SETTINGS_PATH = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".config"),
                             "raycast-game", "game.json")
MIN_SENSITIVITY, MAX_SENSITIVITY = 0.1, 5.0     # times the standard mouse sensitivity
SLIDER_STEP = 0.05                              # the slider moves the sensitivity in steps of this
SLIDERS = {"sensitivity": (MIN_SENSITIVITY, MAX_SENSITIVITY, SLIDER_STEP),     # setting -> (least, most, step)
           "volume": (0.0, 1.0, 0.05), "effects_volume": (0.0, 1.0, 0.05)}
VOLUME_LABEL_W = 150                            # the name and percent beside a volume slider
MIN_PLAYERS, MAX_PLAYERS = 2, 16                # the most players a host may let in (themselves included)
BUTTON_W, BUTTON_H, GAP = 360, 46, 12
INPUT_W = 90                                    # the box the sensitivity can be typed into, beside its slider
LIST_ROWS = 8                                   # maps shown at once in a list of maps
SCROLLBAR_W = 6                                 # the bar beside a list that has more than it shows
SHADE = (0, 0, 0, 160)
PANEL, EDGE = (32, 34, 42, 235), (90, 94, 110)
BUTTON, BUTTON_HOT, BUTTON_OFF, BUTTON_ON = (62, 65, 76), (88, 92, 108), (46, 48, 56), (70, 110, 190)
TRACK, FIELD = (70, 74, 88), (22, 24, 30)
SCROLL_TRACK, SCROLL_THUMB = (52, 55, 66), (140, 143, 155)
TEXT, DIM, ACCENT, WARN = (230, 230, 235), (150, 152, 162), (255, 205, 60), (255, 120, 100)


@dataclass
class GameSettings:
    """The player's own settings, kept between runs, and what they last chose to host with (passwords are never
    kept)."""
    sensitivity: float = 1.0                    # times the standard mouse sensitivity
    fullscreen: bool = False
    vsync: bool = False                         # frames wait for the screen's refresh (no tearing, a little more lag)
    host_map: str = ""                          # the map file (name) last hosted
    max_players: int = 8                        # the most players last allowed in when hosting
    name: str = ""                              # what the player is called in the game
    network: str = "ip"                         # how to host and join: "ip" (address and port) or "steam"
    volume: float = 1.0                         # the master volume, 0 to 1
    effects_volume: float = 1.0                 # the sound effects' volume, 0 to 1 (times the master volume)
    player_sprites: str = "classic"             # how other players are drawn: "classic" or "3d" (character.PLAYER_SHEETS)

    @classmethod
    def load(cls, path=None):
        """The settings saved at `path` (SETTINGS_PATH if None), or the defaults for anything missing or
        unreadable."""
        try:
            with open(path or SETTINGS_PATH, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return cls()
        except (OSError, ValueError):
            return cls()
        settings = cls()
        for f in fields(cls):
            value = data.get(f.name, getattr(settings, f.name))
            try:
                setattr(settings, f.name, type(getattr(settings, f.name))(value))
            except (TypeError, ValueError):
                pass
        for name, (low, high, _step) in SLIDERS.items():
            setattr(settings, name, max(low, min(high, getattr(settings, name))))
        settings.max_players = max(MIN_PLAYERS, min(MAX_PLAYERS, settings.max_players))
        if settings.network not in ("ip", "steam"):
            settings.network = "ip"
        if settings.player_sprites not in ("classic", "3d"):
            settings.player_sprites = "classic"
        return settings

    def save(self, path=None):
        """Keep the settings at `path` (SETTINGS_PATH if None). Not being able to write them changes nothing
        else."""
        path = path or SETTINGS_PATH
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(asdict(self), f)
        except OSError:
            pass


@dataclass
class Item:
    """One cell of a page: a button (with an action), text (action None), a slider ("slider:<name>") or a text box
    ("input:<name>")."""
    rect: pygame.Rect
    label: str
    action: str = None
    enabled: bool = True
    color: tuple = TEXT
    selected: bool = False
    listed: bool = False                        # part of the page's scrolled list (Pages.scroll_rows)

    @property
    def kind(self):
        if not self.action:
            return "text"
        return self.action.split(":")[0] if self.action.startswith(("slider:", "input:")) else "button"


def cell(label, action=None, enabled=True, color=TEXT, width=None, selected=False, listed=False):
    """One cell of a row in Pages.lines(): `width` in pixels, or None to share what the row has left. `listed`
    marks it as part of the page's scrolled list (Pages.scroll_rows sets it)."""
    return (label, action, enabled, color, width, selected, listed)


def fit_text(font, text, width):
    """`text` cut short with "..." so it is at most `width` pixels wide in `font` (all of it if it fits)."""
    if font.size(text)[0] <= width:
        return text
    while text and font.size(text + "...")[0] > width:
        text = text[:-1]
    return text.rstrip() + "..."


def draw_tooltip(surface, font, text, mouse):
    """A box with `text` in it by the mouse, kept inside the window."""
    label = font.render(text, True, TEXT)
    box = label.get_rect(topleft=(mouse[0] + 14, mouse[1] + 18)).inflate(14, 8)
    box.clamp_ip(surface.get_rect())
    pygame.draw.rect(surface, (20, 21, 27), box, border_radius=4)
    pygame.draw.rect(surface, EDGE, box, 1, border_radius=4)
    surface.blit(label, label.get_rect(center=box.center))


def map_files(folder):

    """The map files in `folder`, by name."""
    try:
        return sorted((n for n in os.listdir(folder) if n.lower().endswith(".json")), key=str.lower)
    except OSError:
        return []


class Pages:
    """A set of pages of buttons over the game window. Subclasses give each page's rows (lines()), its title
    (TITLES), where Back goes (BACK) and what their own buttons do (press())."""
    TITLES = {}
    BACK = {}
    FIRST = "main"

    def __init__(self, settings):
        self.settings = settings
        self.open = False
        self.page = self.FIRST
        self.scroll = 0                         # first row shown of the page's scrolled list (maps, entries, ...)
        self.list_size = None                   # (rows in that list, rows shown at once), or None: no such list
        self.scroll_grab = None                 # while its bar is dragged: how far down the thumb it was grabbed
        self.message, self.message_color = "", DIM
        self.dragging = None                    # the setting whose slider is being dragged (None: none)
        self.typing = None                      # text being typed into a box (None: not typing)
        self.typing_field = None                # ... and which box
        self.font = pygame.font.Font(None, 30)
        self.title_font = pygame.font.Font(None, 46)

    def show(self):
        self.open, self.page, self.message = True, self.FIRST, ""
        self.dragging, self.typing = None, None

    def hide(self):
        self.open = False

    def say(self, text, warn=False):
        self.message, self.message_color = text, WARN if warn else DIM

    def go(self, page):
        self.page, self.message, self.scroll, self.typing = page, "", 0, None
        self.scroll_grab = None

    # ------------------------------------------------------------------ what the pages hold

    def lines(self):
        """The rows of the open page: each a list of cell()s."""
        return []

    def title(self):
        """The open page's title, drawn at the top of its box ("" for none)."""
        return self.TITLES.get(self.page, "")

    def settings_lines(self):
        """The Settings page's rows (both menus have it)."""
        shown = self.typing if self.typing_field == "sensitivity" and self.typing is not None \
            else f"{self.settings.sensitivity:g}"
        return [[cell("Mouse sensitivity")],
                [cell("", "slider:sensitivity", width=BUTTON_W - INPUT_W - GAP),
                 cell(shown, "input:sensitivity", width=INPUT_W)],
                [cell(f"Volume {round(self.settings.volume * 100)}%", width=VOLUME_LABEL_W),
                 cell("", "slider:volume")],
                [cell(f"Effects {round(self.settings.effects_volume * 100)}%", width=VOLUME_LABEL_W),
                 cell("", "slider:effects_volume")],
                [cell(f"Fullscreen: {'on' if self.settings.fullscreen else 'off'}", "fullscreen")],
                [cell(f"VSync: {'on' if self.settings.vsync else 'off'}", "vsync")],
                [cell(f"Player sprites: {'3D' if self.settings.player_sprites == '3d' else 'classic'} (next map)",
                      "player_sprites")],
                [cell("Back", "back")]]

    def scroll_rows(self, rows, shown):
        """The `shown` rows of `rows` (each a list of cell()s) from self.scroll on: the page's scrolled list. The
        wheel scrolls it, and when it has more than it shows, a bar beside it shows where they are and can be
        dragged."""
        self.scroll = max(0, min(self.scroll, len(rows) - shown))
        self.list_size = (len(rows), shown)
        return [[c[:6] + (True,) for c in row] for row in rows[self.scroll:self.scroll + shown]]

    def map_list_lines(self, names, current="", picked="", rows=LIST_ROWS, playing_note=""):
        """Rows listing maps (scrolled by the wheel): the one being played greyed out with `playing_note`, the one
        picked highlighted."""
        listed = []
        for name in names:
            playing = bool(playing_note) and name == current
            listed.append([cell(name[:-5] + (f"  ({playing_note})" if playing else ""), f"map:{name}", not playing,
                                selected=name == picked)])
        out = self.scroll_rows(listed, rows)
        if not names:
            out.append([cell("No maps found", color=DIM)])
        if len(names) > rows:
            out.append([cell(f"{self.scroll + 1}-{min(len(names), self.scroll + rows)} of {len(names)}"
                             "  (the wheel scrolls)", color=DIM)])
        return out

    def items(self, size):
        """The cells of the open page, laid out in the middle of a window of `size`."""
        self.list_size = None                   # (lines() sets it again if the page has a scrolled list)
        rows = self.lines()
        top = size[1] // 2 - (len(rows) * (BUTTON_H + GAP)) // 2 + 30
        x0 = size[0] // 2 - BUTTON_W // 2
        out = []
        for r, row in enumerate(rows):
            fixed = sum(c[4] for c in row if c[4] is not None)
            free = [c for c in row if c[4] is None]
            share = (BUTTON_W - fixed - GAP * (len(row) - 1)) // max(1, len(free))
            x, y = x0, top + r * (BUTTON_H + GAP)
            for label, action, enabled, color, width, selected, listed in row:
                w = width if width is not None else share
                out.append(Item(pygame.Rect(x, y, w, BUTTON_H), label, action, enabled, color, selected, listed))
                x += w + GAP
        return out

    def scrollbar(self, size):
        """(track, thumb) of the bar beside the page's scrolled list when it has more rows than it shows, else
        None."""
        listed = [item.rect for item in self.items(size) if item.listed]
        if not listed or self.list_size is None or self.list_size[0] <= self.list_size[1]:
            return None
        total, shown = self.list_size
        top, bottom = min(r.top for r in listed), max(r.bottom for r in listed)
        track = pygame.Rect(size[0] // 2 + BUTTON_W // 2 + 10, top, SCROLLBAR_W, bottom - top)
        height = max(24, track.h * shown // total)
        y = track.y + (track.h - height) * self.scroll // (total - shown)
        return track, pygame.Rect(track.x, y, track.w, height)

    def scroll_to(self, y, size):
        """Scroll so the point of the bar's thumb that was grabbed is at screen row `y`."""
        bar = self.scrollbar(size)
        if bar is None:
            return
        track, thumb = bar
        total, shown = self.list_size
        fraction = (y - self.scroll_grab - track.y) / max(1, track.h - thumb.h)
        self.scroll = max(0, min(total - shown, round(fraction * (total - shown))))

    def panel(self, size):
        """The box the page sits in."""
        items = self.items(size)
        top = min(i.rect.top for i in items) - 80
        bottom = max(i.rect.bottom for i in items) + (52 if self.message else 24)
        return pygame.Rect(size[0] // 2 - BUTTON_W // 2 - 30, top, BUTTON_W + 60, bottom - top)

    # ------------------------------------------------------------------ input

    def handle(self, event, size):
        """React to one event while the page is up. Returns what the caller should do, or None."""
        if self.typing is not None:                     # typing into a box takes the keys
            if event.type == pygame.KEYDOWN:
                return self.type_key(event)
            if event.type == pygame.MOUSEBUTTONDOWN:
                changed = self.finish_typing(True)       # clicking away keeps what was typed
                return self.handle(event, size) or changed
            return None
        if self.scroll_grab is not None:                # dragging the scrolled list's bar
            if event.type == pygame.MOUSEMOTION:
                self.scroll_to(event.pos[1], size)
            elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                self.scroll_grab = None
            return None
        if self.dragging:
            if event.type == pygame.MOUSEMOTION:
                self.slide_to(event.pos[0], size)
            elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                self.dragging = None
                return "settings"                       # (applied and saved once, when it is let go)
            return None
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            return self.escape()
        if event.type == pygame.MOUSEWHEEL:
            self.scroll = max(0, self.scroll - event.y)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            bar = self.scrollbar(size)
            if bar is not None and bar[0].inflate(12, 0).collidepoint(event.pos):
                _track, thumb = bar                     # on the thumb: drag it from there; else jump to the click
                self.scroll_grab = event.pos[1] - thumb.y if thumb.top <= event.pos[1] < thumb.bottom else thumb.h // 2
                self.scroll_to(event.pos[1], size)
                return None
            for item in self.items(size):
                if item.action and item.enabled and item.rect.collidepoint(event.pos):
                    if item.kind == "slider":
                        self.dragging = item.action[7:]
                        self.slide_to(event.pos[0], size)
                        return None
                    if item.kind == "input":
                        self.typing_field = item.action[6:]
                        self.typing = self.field_value(self.typing_field)
                        return None
                    return self.press(item.action)
        return None

    def escape(self):
        """Esc: back a page (the first page's own Esc is the subclass's to say)."""
        if self.page in self.BACK:
            self.go(self.BACK[self.page])
        return None

    def press(self, action):
        """Do what a button says on the pages themselves; return what the caller should do."""
        if action.startswith("page:"):
            self.go(action[5:])
            return None
        if action == "back":
            self.go(self.BACK[self.page])
            return None
        if action == "fullscreen":
            self.settings.fullscreen = not self.settings.fullscreen
            return "settings"
        if action == "vsync":
            self.settings.vsync = not self.settings.vsync
            return "settings"
        if action == "player_sprites":
            self.settings.player_sprites = "classic" if self.settings.player_sprites == "3d" else "3d"
            return "settings"
        return action

    # ------------------------------------------------------------------ text boxes

    def field_value(self, name):
        """What a text box holds when typing into it starts."""
        return f"{self.settings.sensitivity:g}" if name == "sensitivity" else ""

    def field_accepts(self, name, char):
        """True if `char` may be typed into box `name`."""
        return char in "0123456789." and (char != "." or "." not in self.typing)

    def field_max(self, name):
        return 6

    def set_field(self, name, text):
        """Use what was typed into box `name`; return what the caller should do."""
        try:
            value = float(text)
        except ValueError:
            self.say("Type a number, like 1.5", warn=True)
            return None
        self.settings.sensitivity = round(max(MIN_SENSITIVITY, min(MAX_SENSITIVITY, value)), 4)
        self.say("")
        return "settings"

    def type_key(self, event):
        """A key while typing: allowed characters add to the box, Enter uses it, Esc forgets it."""
        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            return self.finish_typing(True)
        if event.key == pygame.K_ESCAPE:
            return self.finish_typing(False)
        if event.key == pygame.K_BACKSPACE:
            self.typing = self.typing[:-1]
        elif (event.key == pygame.K_v and event.mod & pygame.KMOD_CTRL) or \
                (event.key == pygame.K_INSERT and event.mod & pygame.KMOD_SHIFT):
            self.paste()
        elif getattr(event, "unicode", "") and event.unicode.isprintable():
            self.type_char(event.unicode)
        return None

    def type_char(self, char):
        if len(self.typing) < self.field_max(self.typing_field) and self.field_accepts(self.typing_field, char):
            self.typing += char

    def paste(self):
        """Ctrl+V: type what is on the clipboard, leaving out what the box does not take (the digits of a pasted
        Steam profile link go into the SteamID box)."""
        try:
            text = pygame.scrap.get_text() or ""
        except pygame.error:
            return
        for char in text:
            if char.isprintable():
                self.type_char(char)

    def finish_typing(self, keep):
        """Stop typing; keeping it hands the text to set_field (returns what it says to do)."""
        text, name, self.typing = self.typing, self.typing_field, None
        return self.set_field(name, text) if keep else None

    # ------------------------------------------------------------------ the sliders

    def slider_rect(self, size, name):
        return next(item.rect for item in self.items(size) if item.action == f"slider:{name}")

    @staticmethod
    def track(rect):
        """The part of the slider's rect the handle runs along (x from, x to)."""
        return rect.x + 14, rect.right - 14

    def slide_to(self, x, size):
        """Set the setting whose slider is being dragged from where along it screen column `x` is, in its steps."""
        name = self.dragging
        low, high, step = SLIDERS[name]
        start, end = self.track(self.slider_rect(size, name))
        fraction = max(0.0, min(1.0, (x - start) / max(1, end - start)))
        value = round(round((low + fraction * (high - low)) / step) * step, 4)
        setattr(self.settings, name, max(low, min(high, value)))

    # ------------------------------------------------------------------ drawing

    def shown_text(self, item):
        """What a text box shows (subclasses hide passwords)."""
        if item.action == "input:sensitivity":
            return item.label + ("" if self.typing_field == "sensitivity" and self.typing is not None else "x")
        return item.label

    def draw(self, surface, mouse=(-1, -1), shade=True):
        """Draw the open page over everything on `surface` (the size of the window)."""
        size = surface.get_size()
        if shade:
            veil = pygame.Surface(size, pygame.SRCALPHA)
            veil.fill(SHADE)
            surface.blit(veil, (0, 0))
        box = self.panel(size)
        back = pygame.Surface(box.size, pygame.SRCALPHA)
        pygame.draw.rect(back, PANEL, back.get_rect(), border_radius=10)
        surface.blit(back, box)
        pygame.draw.rect(surface, EDGE, box, 1, border_radius=10)
        title = self.title_font.render(self.title(), True, ACCENT)
        surface.blit(title, title.get_rect(midtop=(box.centerx, box.y + 22)))
        tip = None                                      # the whole text of a cut-short label under the mouse
        for item in self.items(size):
            if item.kind == "slider":
                self.draw_slider(surface, item.rect, mouse, item.action[7:])
                continue
            if item.kind == "input":
                self.draw_input(surface, item)
                continue
            if item.action:
                hot = item.enabled and item.rect.collidepoint(mouse)
                color = BUTTON_ON if item.selected else (BUTTON_HOT if hot else (BUTTON if item.enabled else BUTTON_OFF))
                pygame.draw.rect(surface, color, item.rect, border_radius=6)
            text = self.font.render(item.label, True, item.color if item.enabled else DIM)
            if text.get_width() > item.rect.w - 12:     # too long for its cell: cut short, whole on hover
                text = self.font.render(fit_text(self.font, item.label, item.rect.w - 12), True,
                                        item.color if item.enabled else DIM)
                if item.rect.collidepoint(mouse):
                    tip = item.label
            surface.blit(text, text.get_rect(center=item.rect.center))
        if self.message:
            note = self.font.render(self.message, True, self.message_color)
            surface.blit(note, note.get_rect(midbottom=(box.centerx, box.bottom - 14)))
        self.draw_scrollbar(surface, mouse)
        if tip is not None:
            draw_tooltip(surface, self.font, tip, mouse)


    def draw_scrollbar(self, surface, mouse):
        """The thin bar beside the page's scrolled list, when it has more than it shows."""
        bar = self.scrollbar(surface.get_size())
        if bar is None:
            return
        track, thumb = bar
        pygame.draw.rect(surface, SCROLL_TRACK, track, border_radius=3)
        hot = self.scroll_grab is not None or track.inflate(12, 0).collidepoint(mouse)
        pygame.draw.rect(surface, TEXT if hot else SCROLL_THUMB, thumb, border_radius=3)

    def draw_slider(self, surface, rect, mouse, name):
        """A setting's slider: a track filled up to the handle, which sits at the current value."""
        start, end = self.track(rect)
        low, high, _step = SLIDERS[name]
        fraction = (getattr(self.settings, name) - low) / (high - low)
        handle = round(start + fraction * (end - start))
        middle = rect.centery
        pygame.draw.rect(surface, TRACK, (start, middle - 3, end - start, 6), border_radius=3)
        pygame.draw.rect(surface, ACCENT, (start, middle - 3, handle - start, 6), border_radius=3)
        hot = self.dragging == name or rect.collidepoint(mouse)
        pygame.draw.circle(surface, TEXT if hot else (200, 200, 208), (handle, middle), 11)
        pygame.draw.circle(surface, ACCENT, (handle, middle), 11, 2)

    def draw_input(self, surface, item):
        """A text box: what it holds, or what is being typed with a caret (an empty one says to click it)."""
        typing = self.typing is not None and item.action == f"input:{self.typing_field}"
        pygame.draw.rect(surface, FIELD, item.rect, border_radius=6)
        pygame.draw.rect(surface, ACCENT if typing else EDGE, item.rect, 2, border_radius=6)
        if item.label or typing:
            text = self.font.render(self.shown_text(item) + ("|" if typing else ""), True, TEXT)
        else:
            text = self.font.render("(click to type)", True, DIM)
        surface.blit(text, text.get_rect(center=item.rect.center))


class Menu(Pages):
    """The in-game menu."""
    TITLES = {"main": "Paused", "settings": "Settings", "host": "Host settings", "maps": "Change map"}
    BACK = {"settings": "main", "host": "main", "maps": "host"}

    def __init__(self, settings, is_host=False, map_path=None, players=lambda: 1, leave_label="Exit game"):
        """`map_path` is the map being played (its folder holds the maps the host can change to), `players` says
        how many are in the game (shown to the host), and `leave_label` names the button that ends the game."""
        super().__init__(settings)
        self.is_host = is_host
        self.map_path = map_path
        self.players = players
        self.leave_label = leave_label

    def maps(self):
        """The map files in the folder of the map being played, by name."""
        return map_files(os.path.dirname(os.path.abspath(self.map_path))) if self.map_path else []

    def lines(self):
        if self.page == "main":
            rows = [[cell("Resume", "resume")], [cell("Settings", "page:settings")]]
            if self.is_host:
                rows.append([cell("Host settings", "page:host")])
            return rows + [[cell(self.leave_label, "exit")]]
        if self.page == "settings":
            return self.settings_lines()
        if self.page == "host":
            count = self.players()
            return [[cell(f"{count} player{'s' if count != 1 else ''} in the game")],
                    [cell(f"Map: {os.path.basename(self.map_path) if self.map_path else '(none)'}")],
                    [cell("Change map", "page:maps")], [cell("Back", "back")]]
        if self.page == "maps":
            return ([[cell("Everyone moves to the map picked")]]
                    + self.map_list_lines(self.maps(), os.path.basename(self.map_path or ""), playing_note="playing")
                    + [[cell("Back", "back")]])
        return []

    def escape(self):
        if self.page == "main":
            return "resume"
        return super().escape()

    def press(self, action):
        if action.startswith("map:"):
            return "map:" + os.path.join(os.path.dirname(os.path.abspath(self.map_path)), action[4:])
        return super().press(action)                    # pages, settings, resume, exit
