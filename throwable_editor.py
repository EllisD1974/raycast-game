"""The map editor's throwables: the map's grenades, smokes, flashes, molotovs, snowballs and whatever else players throw
(mapfile.Throwable), listed in the Guns section under the guns and ammo types, with a side view of how the selected
one flies, and edited in the Details pane.
ThrowablesEditor is mixed into map_editor.Editor and works through the editor's own pieces (the Details pane's Fields,
begin_edit for undo, the Guns section's layout and drawing helpers)."""
import math

import pygame

from details import Field
from mapfile import (
    CLOUD_KINDS,
    CLOUD_LABELS,
    MAX_CARRY,
    MAX_HIT_NAMES,
    MAX_NAME,
    THROWABLE_HIT_LABELS,
    THROWABLE_HITS,
    THROWABLE_NUMBERS,
    Throwable,
)
from throwables import throw_arc

THROW_CARD_H = 230                              # how tall the side view of the selected one's throw is
GROUND, PATH, MARK = (90, 84, 74), (255, 220, 120), (255, 120, 80)
TILE_TARGETS = ("tile", "icon_tile", "cloud_tile")     # the pictures of a throwable an atlas click can set


def go_off_text(t):
    """What a throwable does going off, in a few words: "explodes, smoke, flash"..."""
    parts = (["explodes"] if t.explodes else []) + ([t.cloud] if t.cloud != "none" else []) \
        + (["flash"] if t.blind_time > 0 else [])
    return ", ".join(parts) or "nothing but its effects"


def throwable_summary(t):
    """One line about a throwable for its row: how heavy, when it goes off and what it does then."""
    when = f"after {t.fuse:g} s" if t.fuse > 0 else "when it lies still"
    if t.on_player == "explode" and t.on_world == "explode":
        when = "on hitting anything"
    elif t.on_player == "explode":
        when = f"on hitting a player, or {when}"
    elif t.on_world == "explode":
        when = f"on hitting a wall or floor, or {when}"
    return f"weight {t.weight:g}   goes off {when}: {go_off_text(t)}"


class ThrowablesEditor:
    """The throwables in the Guns section (see the module's docstring). The Editor sets throwable_selected."""

    def selected_throwable(self):
        """The throwable being edited in the Guns section, or None."""
        if (self.guns_mode and self.throwable_selected is not None
                and 0 <= self.throwable_selected < len(self.level.throwables)):
            return self.level.throwables[self.throwable_selected]
        return None

    # ---------------------------------------------------------------- changing them

    def new_throwable_name(self, base="Grenade", skip=None):
        taken = {t.name for i, t in enumerate(self.level.throwables) if i != skip}
        if base not in taken:
            return base
        n = 2
        while f"{base} {n}"[:MAX_NAME] in taken:
            n += 1
        return f"{base} {n}"[:MAX_NAME]

    def add_throwable(self):
        """Add a throwable (a plain frag grenade) and select it."""
        self.begin_edit()
        self.level.throwables.append(Throwable(name=self.new_throwable_name()))
        self.throwable_selected = len(self.level.throwables) - 1
        self.gun_selected = self.ammo_selected = None
        self.tile_target = "tile"
        self.field_edit = self.menu_open = None
        self.say("Added a throwable: shape it in the Details pane, then hand it out with a Give throwables item, the "
                 "starting loadout or the buy menu")

    def set_throwable(self, name, value):
        """Change one setting of the selected throwable (one undo step). Renaming keeps the items, the starting
        loadout and the buy menu that hand it out pointing at it."""
        t = self.selected_throwable()
        if t is None or getattr(t, name) == value:
            return
        if name == "name":
            value = self.new_throwable_name(str(value).strip()[:MAX_NAME], skip=self.throwable_selected) \
                if str(value).strip() else t.name
            if value == t.name:
                return
        self.begin_edit()
        if name == "name":
            settings = self.level.settings
            for e in self.level.entities + self.level.prefabs:
                if e.effect == "throwable" and e.item == t.name:
                    e.item = value
            for entry in settings.buy_items:
                if entry.kind == "throwable" and entry.item == t.name:
                    entry.item = value
            for entry in settings.start_items:
                if entry.kind == "throwable" and entry.name == t.name:
                    entry.name = value
            self.level.rename_reference("throwable", t.name, value)
        setattr(t, name, value)

    def set_throwable_name(self, key, index, value):
        """Set entry `index` of one of the selected throwable's name lists (explosion effects or lights): one past the
        end adds one, "" takes it out."""
        t = self.selected_throwable()
        if t is None:
            return
        names = list(getattr(t, key))
        if not value:
            if index < len(names):
                del names[index]
        elif index < len(names):
            names[index] = value
        elif len(names) < MAX_HIT_NAMES:
            names.append(value)
        self.set_throwable(key, tuple(names))

    def delete_throwable(self):
        """Delete the selected throwable: it is no longer handed out at the start or sold, and items that gave it give
        nothing."""
        t = self.selected_throwable()
        if t is None:
            return
        self.begin_edit()
        settings = self.level.settings
        settings.start_items = [i for i in settings.start_items if not (i.kind == "throwable" and i.name == t.name)]
        settings.buy_items = [b for b in settings.buy_items if not (b.kind == "throwable" and b.item == t.name)]
        for e in self.level.entities + self.level.prefabs:
            if e.effect == "throwable" and e.item == t.name:
                e.item = ""
        self.level.throwables.remove(t)
        self.throwable_selected = None

    def pick_throwable_tile(self, tile):
        """An atlas tile was clicked with a throwable selected: it becomes the picture last clicked in the Details
        pane (flying, icon or cloud puffs; flying when none was)."""
        if self.selected_throwable() is None:
            self.say("Select a throwable first (or add one), then click a tile")
            return
        target = self.tile_target if self.tile_target in TILE_TARGETS else "tile"
        self.set_throwable(target, tile)
        self.say({"tile": "Picture flying", "icon_tile": "Icon", "cloud_tile": "Cloud puffs"}[target]
                 + f": tile {tile + 1}")

    def throwable_users(self, t):
        """Short names of what hands a throwable out: items, the starting loadout and the buy menu."""
        users = []
        giving = sum(1 for e in self.level.entities if e.effect == "throwable" and e.item == t.name)
        if giving:
            users.append(f"{giving} item{'s' if giving != 1 else ''}")
        users += [f"{p.name} prefab" for p in self.level.prefabs if p.effect == "throwable" and p.item == t.name]
        if any(i.kind == "throwable" and i.name == t.name for i in self.level.settings.start_items):
            users.append("starting loadout")
        if any(b.kind == "throwable" and b.item == t.name for b in self.level.settings.buy_items):
            users.append("buy menu")
        return users

    # ---------------------------------------------------------------- the Details pane

    def throwable_fields(self, t):
        """The settings of one throwable, for the Details pane, in groups: what it is, how it is thrown, what it does
        hitting things, what it does going off, and how it looks and sounds."""
        def field(name, label, kind, cast=None, **options):
            if kind == "num" and name in THROWABLE_NUMBERS:
                options.setdefault("low", THROWABLE_NUMBERS[name][0])
                options.setdefault("high", THROWABLE_NUMBERS[name][1])
            return Field(name, label, kind, (lambda n=name: getattr(t, n)),
                         (lambda v, n=name, c=cast: self.set_throwable(n, c(v) if c else v)), **options)

        def info(key, label, text):
            return Field(key, label, "info", (lambda: text), None)

        def header(key, label):
            return Field(key, label, "header", None, None)

        last = len(self.tiles) - 1
        fields = [field("name", "Name", "text"),
                  field("tile", "Sprite (flying)", "tile", int, low=0, high=last),
                  field("icon_tile", "Icon (HUD, menus)", "tile", int, low=-1, high=last,
                        labels={-1: "same as flying"}),
                  field("size", "Size", "num", step=0.05, unit=" cells"),
                  field("max_carry", "Most carried", "num", int, step=1.0, low=1, high=MAX_CARRY),
                  header("throwing", "Throwing"),
                  field("throw_strength", "Throw strength", "num", step=0.5, unit="/s"),
                  field("throw_lift", "Throw angle", "num", step=5.0, unit=" deg up"),
                  field("weight", "Weight", "num", step=0.1),
                  info("speed", "Leaves the hand at", f"{t.speed:.3g} cells/s"),
                  info("gravity", "Falls at", f"{t.gravity:.3g} cells/s2"),
                  field("throw_delay", "Next throw after", "num", step=0.1, unit="s"),
                  header("hitting", "Hitting things"),
                  field("on_player", "Hits a player", "enum", choices=THROWABLE_HITS, labels=THROWABLE_HIT_LABELS),
                  field("on_world", "Hits a wall / floor", "enum", choices=THROWABLE_HITS,
                        labels=THROWABLE_HIT_LABELS)]
        if "bounce" in (t.on_player, t.on_world):
            fields.append(field("bounce", "Bounciness", "num", step=0.05))
        fields += [field("damage", "Hit damage", "num", step=1.0),
                   header("going_off", "Going off"),
                   field("fuse", "Goes off after", "num", step=0.25, unit="s",
                         labels={0.0: "No timer"}),
                   field("explodes", "Explosion", "enum", choices=(False, True),
                         labels={False: "None", True: "Explodes"})]
        if t.explodes:
            fields += [field("blast_radius", "Blast radius", "num", step=0.25, unit=" cells"),
                       field("blast_damage", "Blast damage", "num", step=5.0),
                       field("knockback", "Knockback", "num", step=0.5, unit="/s"),
                       field("air_knockback_mult", "Air knockback x", "num", step=0.1),
                       field("self_damage_mult", "Self damage x", "num", step=0.05),
                       field("self_knockback_mult", "Self knockback x", "num", step=0.1)]
        fields.append(field("cloud", "Cloud", "enum", choices=CLOUD_KINDS, labels=CLOUD_LABELS))
        if t.cloud != "none":
            fields += [field("cloud_radius", "Cloud radius", "num", step=0.25, unit=" cells"),
                       field("cloud_time", "Cloud lasts", "num", step=1.0, unit="s")]
            if t.cloud == "fire":
                fields.append(field("cloud_damage", "Fire damage", "num", step=1.0, unit="/s"))
            fields += [field("cloud_tile", "Cloud puffs", "tile", int, low=-1, high=last, labels={-1: "none"}),
                       field("cloud_r", "Cloud red", "num", int, step=15.0, low=0, high=255),
                       field("cloud_g", "Cloud green", "num", int, step=15.0, low=0, high=255),
                       field("cloud_b", "Cloud blue", "num", int, step=15.0, low=0, high=255),
                       field("cloud_effect", "Cloud effect", "enum", choices=self.effect_choices(),
                             labels=self.effect_labels())]
        fields.append(field("blind_time", "Flash (blinds)", "num", step=0.5, unit="s", labels={0.0: "None"}))
        if t.blind_time > 0:
            fields.append(field("blind_radius", "Flash reach", "num", step=1.0, unit=" cells"))
        fields += [header("looks", "Looks and sounds"),
                   field("trail", "Trail effect", "enum", choices=self.effect_choices(), labels=self.effect_labels()),
                   field("light", "Light it carries", "enum", choices=self.light_choices(), labels=self.light_labels()),
                   *self.throwable_name_fields(t, "explosion_effects", "Going off effect", self.effect_choices(),
                                               self.effect_labels()),
                   *self.throwable_name_fields(t, "explosion_lights", "Going off light", self.light_choices(),
                                               self.light_labels()),
                   self.sound_field(field, t.throw_sound, "throw_sound", "Throw sound", "swing"),
                   self.sound_field(field, t.bounce_sound, "bounce_sound", "Bounce sound", "impact"),
                   self.sound_field(field, t.hit_sound, "hit_sound", "Player hit sound", "hit"),
                   self.sound_field(field, t.explosion_sound, "explosion_sound", "Going off sound",
                                    "explosion" if t.explodes else "impact")]
        return fields

    def throwable_name_fields(self, t, key, label, choices, labels):
        """One dropdown for each name in the throwable's list `key`, then one more, empty, to add another; choosing
        (none) takes that name out."""
        names = getattr(t, key)
        return [Field(f"{key}.{i}", f"{label} {i + 1}", "enum", (lambda i=i: names[i] if i < len(names) else ""),
                      (lambda v, i=i: self.set_throwable_name(key, i, v)), choices=choices, labels=labels)
                for i in range(min(len(names) + 1, MAX_HIT_NAMES))]

    def throwable_notes(self, t):
        """The notes under a throwable's rows in the Details pane."""
        users = self.throwable_users(t)
        return ("Players carry a number of it, no gun or", "ammo: Q throws one, T picks which.",
                "No timer: it goes off once it lies still", "(or when hitting something sets it off).",
                "Heavier: thrown slower, falls faster.", "Click a picture row, then an atlas tile.",
                "Handed out by: " + (", ".join(users) if users else "nothing yet"),
                "(a Give throwables item, the starting", "loadout or the buy menu: Map settings)")

    # ---------------------------------------------------------------- the list, under the guns and ammo types

    def throwable_rows(self):
        """([(rect, throwable index)], Add button rect) for the list of throwables, below the ammo types."""
        area = self.map_area()
        _rows, add_ammo = self.ammo_rows()
        start = add_ammo.bottom + self.SECTION_GAP + 30
        rows = [(pygame.Rect(area.x + 20, start + i * self.GUN_ROW_H, self._list_width(), self.GUN_ROW_H - 4), i)
                for i in range(len(self.level.throwables))]
        return rows, pygame.Rect(area.x + 20, start + len(rows) * self.GUN_ROW_H, 190, 34)

    def throwables_click(self, pos):
        """A click in the Guns section that is not on a gun or an ammo type: on a throwable, or its Add button."""
        rows, add = self.throwable_rows()
        if add.collidepoint(pos):
            self.add_throwable()
            return
        for rect, i in rows:
            if rect.collidepoint(pos):
                self.throwable_selected, self.gun_selected, self.ammo_selected = i, None, None
                self.tile_target = "tile"
                self.field_edit = self.menu_open = None
                return

    def arc_of(self, t):
        """throwables.throw_arc of `t`, worked out again only when one of its settings changes."""
        key = repr(t)
        cached = getattr(self, "_arc", None)
        if cached is None or cached[0] != key:
            self._arc = cached = (key, throw_arc(t))
        return cached[1]

    def throw_lines(self, t):
        """The lines under the selected throwable's side view: how far it goes, what it does, what hands it out."""
        _path, off = self.arc_of(t)
        where = (f"goes off {off[0]:.3g} cells away after {off[2]:.2g} s" if off is not None
                 else "has not gone off after 12 s")
        users = self.throwable_users(t)
        return (f"Thrown level over flat ground, it {where}.", f"Going off: {go_off_text(t)}.",
                "handed out by: " + (", ".join(users) if users else "nothing yet"))

    def draw_throw_preview(self, screen, card, t):
        """The selected throwable thrown by a player looking level over flat ground, seen from the side: its path, the
        bounces, where it goes off and how far its blast or cloud reaches. One grid square is one cell."""
        pygame.draw.rect(screen, (22, 24, 30), card)
        outside = screen.get_clip()
        screen.set_clip(card.clip(outside))             # (a wide blast circle stays inside the card)
        path, off = self.arc_of(t)
        far = max(4.0, max(x for x, _ in path), off[0] + max(t.blast_radius if t.explodes else 0.0,
                                                            t.cloud_radius if t.cloud != "none" else 0.0)
                  if off is not None else 0.0)
        high = max(1.5, max(z for _, z in path))
        scale = min((card.w - 40) / far, (card.h - 50) / high)
        ground_y = card.bottom - 28

        def spot(x, z):
            return round(card.x + 20 + x * scale), round(ground_y - z * scale)
        step = max(1, math.ceil(16 / scale))                # (grid lines at least 16 pixels apart)
        for gx in range(0, math.ceil(far) + 1, step):
            pygame.draw.line(screen, (36, 38, 46), spot(gx, 0), (spot(gx, 0)[0], card.y))
        pygame.draw.line(screen, GROUND, (card.x, ground_y), (card.right, ground_y), 2)
        pygame.draw.line(screen, (120, 160, 230), spot(0, 0), spot(0, 0.8), 3)          # the thrower
        if len(path) > 1:
            pygame.draw.lines(screen, PATH, False, [spot(x, z) for x, z in path], 2)
        if off is not None:
            reach = t.blast_radius if t.explodes else t.cloud_radius if t.cloud != "none" else 0.0
            if reach > 0:
                pygame.draw.circle(screen, MARK, spot(off[0], off[1]), max(2, round(reach * scale)), 1)
            pygame.draw.circle(screen, MARK, spot(off[0], off[1]), 4)
        screen.set_clip(outside)
        pygame.draw.rect(screen, (90, 96, 110), card.inflate(2, 2), 1)
        self.blit_fitted(screen, self.small, "from the side, thrown level; grid = 1 cell, circle = blast / cloud reach",
                         (170, 170, 180), (card.x + 8, card.bottom - 20), card.right - 8)

    def draw_throwable_rows(self, screen, area, colors):
        """The list of throwables in the Guns section and its Add button. `colors` is the editor's (TEXT, DIM, BUTTON,
        BUTTON_HOT, BUTTON_ON)."""
        text, dim, button, hot, on_color = colors
        rows, add = self.throwable_rows()
        for rect, i in rows:
            t = self.level.throwables[i]
            on = i == self.throwable_selected
            pygame.draw.rect(screen, on_color if on else (hot if rect.collidepoint(self.mouse) else button), rect,
                             border_radius=4)
            screen.set_clip(rect.clip(area))
            tile = self.tiles[max(0, min(t.icon, len(self.tiles) - 1))]
            screen.blit(tile, (rect.x + 6, rect.y + (rect.h - tile.get_height()) // 2))
            self.blit_fitted(screen, self.font, f"{t.name}   (up to {t.max_carry})", text, (rect.x + 48, rect.y + 5),
                             rect.right - 8)
            self.blit_fitted(screen, self.small, throwable_summary(t), text if on else dim, (rect.x + 48, rect.y + 24),
                             rect.right - 8)
            screen.set_clip(area)
        self._draw_add_button(screen, add, "+ Add throwable")
