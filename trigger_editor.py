"""The map editor's part for interact points, targets, counters and triggers, in any mode (see logic.py): the Interact
tool, which places interact points on the map, the Target tool, which groups cells into targets that can be shot, and
the Triggers section, which lists the map's triggers and counters to edit in the Details pane. LogicEditor is mixed into map_editor.Editor and works through the editor's own pieces (the Details
pane's Fields, begin_edit for undo, the section scrolling and drawing helpers)."""
import math

import pygame

from details import Field
from mapfile import (ACTION_KINDS, ACTION_LABELS, ACTION_WHO, ACTION_WHO_LABELS, BUY_COST_LABELS, BUY_COSTS,
                     EXPLODE_HURTS, EXPLODE_HURTS_LABELS, EXPLODE_NUMBERS, MAX_HIT_NAMES,
                     CONDITION_KINDS, CONDITION_LABELS, MAX_ACTIONS, MAX_CONDITIONS, MAX_COUNTERS, MAX_INTERACTS,
                     MAX_DAMAGE_STACK, MAX_DAMAGED_EFFECTS, MAX_NAME, MAX_TARGET_CELLS, MAX_TARGET_HEALTH,
                     MAX_TARGET_WEAPONS, MAX_TARGETS, MAX_TEXT, MAX_TRIGGERS, Action,
                     Condition, Counter, Interact, SHOT_ITEM, SHOT_SPOT, Target, Trigger, area_rect, shot_name,
                     unique_thing_name)

INTERACT_FILL, INTERACT_EDGE = (170, 90, 220), (240, 210, 255)     # an interact point on the map
TARGET_FILL, TARGET_EDGE = (255, 120, 60), (255, 190, 150)          # a target's cells on the map
TARGET_REMOVE = (230, 60, 60)                                       # ... and the rectangle taking cells off one
FIXED_EVENTS = (("game_start", "the game starts"), ("round_start", "a round starts"))
ZOMBIE_ACTIONS = ("spawn_enemies", "next_round", "win")            # actions only the zombies' rounds act on
ROUND_MODES = ("zombies", "bomb", "koth")                           # modes that count rounds (round_at_least)
# What each kind of condition or action names, for its row in the Details pane.
CONDITION_NAMES = {"counter_at_least": "counter", "counter_below": "counter", "player_has": "item",
                   "team_has": "item", "door_open": "door", "door_closed": "door", "round_at_least": None,
                   "target_destroyed": "target", "target_intact": "target", "target_health_below": "target",
                   "player_has_gun": "gun"}
ACTION_NAMES = {"open_door": "door", "close_door": "door", "add_counter": "counter", "set_counter": "counter",
                "give_item": "item", "take_item": "item", "effect": "effect", "light": "light",
                "spawn_enemies": "enemy", "event": "event", "give_money": None, "give_score": None,
                "message": None, "win": None, "next_round": None, "damage_target": "target",
                "repair_target": "target", "remove_target": "target", "give_gun": "gun", "take_gun": "gun",
                "give_throwable": "throwable", "take_throwable": "throwable", "give_ammo": "ammo",
                "give_health": None, "explode": None, "remove_item": None, "remove_target_cell": None,
                "enable_spawner": "spawner",
                "disable_spawner": "spawner"}
AMOUNT_ACTIONS = ("add_counter", "set_counter", "give_money", "give_score", "give_item", "take_item",
                  "spawn_enemies", "damage_target", "repair_target", "give_throwable", "take_throwable", "give_ammo",
                  "give_health", "explode")
WHO_ACTIONS = ("give_money", "give_score", "give_item", "take_item", "message", "give_gun", "take_gun",
               "give_throwable", "take_throwable", "give_ammo", "give_health")
AMOUNT_LABELS = {"give_money": "Money", "damage_target": "Damage", "repair_target": "Health back (0: all)",
                 "give_throwable": "How many (0: all that fit)", "take_throwable": "How many (0: all)",
                 "give_ammo": "Spare rounds (0: fill up)", "give_health": "Health", "explode": "Damage at the center"}
STEPS = {"give_money": 50.0, "damage_target": 10.0, "repair_target": 10.0, "give_ammo": 10.0, "give_health": 10.0,
         "explode": 10.0}
NEVER_NEGATIVE = ("damage_target", "repair_target", "give_throwable", "take_throwable", "give_ammo", "explode")
PLACED_ACTIONS = ("effect", "light", "explode")                    # actions that play somewhere (their At row)
ANY_NAME = {"enemy": "(any)", "ammo": "(every gun carried)"}       # what a blank name means, where it means one
TEXT_ACTIONS = ("message", "win")


def event_label(event):
    """An event in words: "the game starts", "Generator is used", "Fuse is picked up"..."""
    fixed = dict(FIXED_EVENTS)
    if event in fixed:
        return fixed[event]
    kind, _, name = event.partition(":")
    if name and kind == "used":
        return f"{name} is used"
    if name and kind == "picked":
        return f"{name} is picked up"
    if name and kind == "door":
        return f"{name} opens"
    if name and kind == "counter":
        return f"{name} changes"
    if name and kind == "shot":
        return f"{name} is shot"
    if name and kind == "destroyed":
        return f"{name} is destroyed"
    return f'"{event}" is fired'


def at_text(at):
    if at == SHOT_SPOT:
        return " where it was shot"
    return "" if not at else " at the item shot" if at == SHOT_ITEM else f" at {at}"


def condition_text(c):
    if c.kind == "round_at_least":
        return f"round {c.amount:g} or later"
    if c.kind in ("counter_at_least", "counter_below"):
        return f"{c.name or '?'} {'>=' if c.kind == 'counter_at_least' else '<'} {c.amount:g}"
    if c.kind == "target_health_below":
        return f"{c.name or '?'}'s health < {c.amount:g}"
    if c.kind in ("target_destroyed", "target_intact"):
        return f"{c.name or '?'} is {'destroyed' if c.kind == 'target_destroyed' else 'not destroyed'}"
    if c.kind == "player_has_gun":
        return f"the player carries the {c.name or '?'}"
    if c.kind in ("player_has", "team_has"):
        return f"{'the player' if c.kind == 'player_has' else 'the team'} carries {c.amount:g} {c.name or '?'}"
    return f"{c.name or '?'} is {'open' if c.kind == 'door_open' else 'closed'}"


def action_text(a):
    if a.kind in ("open_door", "close_door"):
        return f"{'open' if a.kind == 'open_door' else 'close'} {a.name or '?'}"
    if a.kind == "add_counter":
        return f"{a.name or '?'} {'+' if a.amount >= 0 else '-'}{abs(a.amount):g}"
    if a.kind == "set_counter":
        return f"{a.name or '?'} = {a.amount:g}"
    if a.kind in ("give_money", "give_score"):
        what = f"${a.amount:g}" if a.kind == "give_money" else f"{a.amount:g} score"
        return f"give {what}" + (" to everyone" if a.who == "everyone" else "")
    if a.kind in ("give_item", "take_item"):
        return f"{'give' if a.kind == 'give_item' else 'take'} {a.amount:g} {a.name or '?'}"
    if a.kind == "message":
        return f'say "{a.text}"'
    if a.kind in ("effect", "light"):
        return f"{a.kind} {a.name or '?'}" + at_text(a.at)
    if a.kind == "spawn_enemies":
        return f"send {a.amount:g} {a.name or 'enemies'}"
    if a.kind == "event":
        return f'fire "{a.name}"'
    if a.kind == "next_round":
        return "skip to the next round"
    if a.kind == "damage_target":
        return f"damage {a.name or '?'} by {a.amount:g}"
    everyone = " to everyone" if a.who == "everyone" else ""
    if a.kind in ("give_gun", "take_gun"):
        return f"{'give' if a.kind == 'give_gun' else 'take'} the {a.name or '?'}" + (
            everyone if a.kind == "give_gun" else " from everyone" if everyone else "")
    if a.kind in ("give_throwable", "take_throwable"):
        many = f"{a.amount:g}" if a.amount > 0 else "all"
        return f"{'give' if a.kind == 'give_throwable' else 'take'} {many} {a.name or '?'}" + (
            everyone if a.kind == "give_throwable" else " from everyone" if everyone else "")
    if a.kind == "give_ammo":
        what = f"{a.amount:g} rounds of {a.name}" if a.amount > 0 and a.name else (
            f"{a.amount:g} rounds" if a.amount > 0 else f"full {a.name}" if a.name else "full ammo")
        return f"give {what}{everyone}"
    if a.kind == "give_health":
        return f"give {a.amount:g} health{everyone}"
    if a.kind == "remove_target":
        return f"remove {a.name or '?'}"
    if a.kind == "remove_item":
        return "remove the item shot"
    if a.kind == "remove_target_cell":
        return "remove the target cell shot"
    if a.kind in ("enable_spawner", "disable_spawner"):
        return f"turn spawn points {a.name or '?'} {'on' if a.kind == 'enable_spawner' else 'off'}"
    if a.kind == "explode":
        hurts = {"everyone": "", "enemies": ", enemies only", "players": ", players only", "nobody": ", harmless"}
        return f"explode ({a.amount:g} damage, {a.radius:g} cells{hurts[a.hurts]})" + at_text(a.at)
    if a.kind == "repair_target":
        return f"repair {a.name or '?'}" + (f" by {a.amount:g}" if a.amount > 0 else "")
    return f'win ("{a.text}")' if a.text else "win"


class LogicEditor:
    """The Interact and Target tools and the Triggers section (see the module's description)."""

    def init_logic_editor(self):
        self.target_selected = None             # index in level.targets of the one being edited (Target tool)
        self.target_drag = None                 # (start cell, current cell, taking off) while cells are dragged over
        self.triggers_mode = False              # the Triggers section is showing instead of the map
        self.triggers_scroll = 0
        self.triggers_selected = None           # ("trigger", index) or ("counter", index) being edited
        self.interact_selected = None           # index in level.interacts of the one being edited (Interact tool)

    # ---------------------------------------------------------------- what is selected

    def selected_trigger(self):
        chosen = self.triggers_selected
        if self.triggers_mode and chosen and chosen[0] == "trigger" and chosen[1] < len(self.level.triggers):
            return self.level.triggers[chosen[1]]
        return None

    def selected_counter(self):
        chosen = self.triggers_selected
        if self.triggers_mode and chosen and chosen[0] == "counter" and chosen[1] < len(self.level.counters):
            return self.level.counters[chosen[1]]
        return None

    def selected_interact(self):
        i = self.interact_selected
        if self.tool == "interact" and not self.section_open() and i is not None and i < len(self.level.interacts):
            return self.level.interacts[i]
        return None

    def selected_target(self):
        i = self.target_selected
        if (self.tool == "target" and not self.section_open() and i is not None and 0 <= i < len(self.level.targets)
                and self.level.targets[i].on_floor(self.floor)):
            return self.level.targets[i]
        return None

    def logic_chosen(self):
        """What of the Interact or Target tool or the Triggers section the Details pane edits, or None."""
        return self.selected_trigger() or self.selected_counter() or self.selected_interact() or self.selected_target()

    def logic_fields(self):
        target = self.selected_target()
        if target is not None:
            return self.target_fields(target)
        trigger, counter, interact = self.selected_trigger(), self.selected_counter(), self.selected_interact()
        if trigger is not None:
            return self.trigger_fields(trigger)
        if counter is not None:
            return self.counter_fields(counter)
        if interact is not None:
            return self.interact_fields(interact)
        return None

    def logic_text(self):
        """(title, notes) of the Details pane for a trigger, counter or interact point, or None."""
        if self.selected_trigger() is not None:
            return "Trigger", ("When its event happens and every", "condition holds, its actions run in",
                               "order. Once: only the first time in", "a game. Events of things are picked",
                               "from the list; type your own name to", "wait for an \"Fire an event\" action.")
        if self.selected_counter() is not None:
            return "Counter", ("A number kept through a game, that", "triggers add to, set and test. The",
                               "HUD shows it (with its goal) when", "Show is on.")
        if self.selected_target() is not None:
            return "Target", ("A bullet or a swing striking", "anything solid in its cells (a wall,",
                              "a closed door, the floor) takes its", "damage off the target's health and",
                              "fires \"<name> is shot\"; when the health", "runs out, \"<name> is destroyed\".",
                              "Drag over cells to add them, right-", "drag to take them off; Esc lets go.")
        if self.selected_interact() is not None:
            return "Interact point", ("Pressing E beside it, a", "player who has what it asks for uses",
                                      "it, which fires \"<name> is used\" for", "the triggers. Once: it can be used",
                                      "once a game, then is gone. Click an", "atlas tile for its picture.")
        return None

    def delete_logic(self):
        """Delete the selected trigger, counter, interact point or target (True), or nothing is selected (False)."""
        level = self.level
        if self.selected_target() is not None:
            self.delete_target(self.target_selected)
            return True
        if self.selected_trigger() is not None:
            self.begin_edit()
            del level.triggers[self.triggers_selected[1]]
        elif self.selected_counter() is not None:
            self.begin_edit()
            del level.counters[self.triggers_selected[1]]
        elif self.selected_interact() is not None:
            self.begin_edit()
            del level.interacts[self.interact_selected]
            self.interact_selected = None
            return True
        else:
            return False
        self.triggers_selected = None
        return True

    def logic_delete_label(self):
        if self.selected_trigger() is not None:
            return "Delete trigger"
        if self.selected_counter() is not None:
            return "Delete counter"
        if self.selected_interact() is not None:
            return "Delete interact point"
        if self.selected_target() is not None:
            return "Delete target"
        return None

    # ---------------------------------------------------------------- the Interact tool

    def interact_at(self, cell):
        return next((k for k, i in enumerate(self.level.interacts)
                     if (math.floor(i.x), math.floor(i.y)) == tuple(cell) and i.span == self.floor), None)

    def place_interact(self, cell):
        """Interact tool: an interact point in the middle of an open cell of this floor (selected), or select the one
        there."""
        level = self.level
        if not level.in_bounds(*cell):
            return
        found = self.interact_at(cell)
        if found is not None:
            self.interact_selected = found
            self.field_edit = self.menu_open = None
            return
        if not level.span_present(self.floor, *cell) or level.is_solid(*cell, self.floor):
            self.say("An interact point goes in an open cell")
            return
        if len(level.interacts) >= MAX_INTERACTS:
            self.say(f"A map has at most {MAX_INTERACTS} interact points")
            return
        self.begin_edit()
        name = self.new_logic_name("Button", [i.name for i in level.interacts])
        level.interacts.append(Interact(name, cell[0] + 0.5, cell[1] + 0.5, self.floor))
        self.interact_selected = len(level.interacts) - 1
        self.field_edit = self.menu_open = None
        self.tile_target = "tile"
        self.say(f"{name}: what it costs and needs in the Details pane; triggers say what using it does")

    def remove_interact(self, cell):
        found = self.interact_at(cell)
        if found is not None:
            self.begin_edit()
            del self.level.interacts[found]
            self.interact_selected = None

    def new_logic_name(self, base, taken, skip=None):
        taken = {n for n in taken if n != skip}
        return base if base not in taken else unique_thing_name(base, taken)

    def interact_fields(self, interact):
        def field(name, label, kind, **options):
            return Field(name, label, kind, (lambda n=name: getattr(interact, n)),
                         (lambda v, n=name: self.set_interact(n, v)), **options)

        fields = [field("name", "Name", "text"), field("prompt", "Press E to", "text"),
                  field("cost_kind", "Costs", "enum", choices=BUY_COSTS, labels=BUY_COST_LABELS)]
        if interact.cost_kind != "free":
            fields.append(field("cost", "Price", "num", step=50.0, low=0.0, high=1000000.0))
        fields.append(field("needs", "Needs item (blank: none)", "text"))
        if interact.needs:
            fields += [field("needs_amount", "... how many", "num", step=1.0, low=1.0, high=1000.0),
                       field("consume", "... taken", "enum", choices=(True, False),
                             labels={True: "Yes (handed over)", False: "No (just carried)"})]
        fields += [field("once", "Used", "enum", choices=(False, True),
                         labels={False: "Any number of times", True: "Once a game (then gone)"}),
                   field("tile", "Picture (-1: none)", "tile", low=-1, high=len(self.tiles) - 1),
                   field("size", "Picture size", "num", step=0.05, low=0.1, high=3.0)]
        used = sum(1 for t in self.level.triggers if t.on == f"used:{interact.name}")
        fields.append(Field("interact_triggers", "Triggers on it", "info",
                            (lambda: f"{used} (Triggers section, Y)"), None))
        return fields

    def set_interact(self, name, value):
        interact = self.selected_interact()
        if interact is None:
            return
        if name == "name":
            value = self.new_logic_name(str(value).strip()[:MAX_NAME] or "Button",
                                        [i.name for i in self.level.interacts], skip=interact.name)
        elif name in ("prompt", "needs"):
            value = str(value).strip()[:MAX_TEXT if name == "prompt" else MAX_NAME]
        elif name == "tile":
            value = int(value)
        if getattr(interact, name) == value:
            return
        self.begin_edit()
        if name == "name":
            self.level.rename_reference("interact", interact.name, value)
        setattr(interact, name, value)

    def draw_interacts(self, screen):
        """Interact points on this floor: a purple diamond with the name."""
        z = self.zoom
        origin = self.cell_rect(0, 0)
        radius = max(4, z * 0.32)
        for k, i in enumerate(self.level.interacts):
            if i.span != self.floor:
                continue
            cx, cy = origin.x + i.x * z, origin.y + i.y * z
            points = [(cx, cy - radius), (cx + radius, cy), (cx, cy + radius), (cx - radius, cy)]
            pygame.draw.polygon(screen, INTERACT_FILL, points)
            edge = (255, 205, 60) if k == self.interact_selected and self.tool == "interact" else INTERACT_EDGE
            pygame.draw.polygon(screen, edge, points, 2)
            if z >= 16:
                label = self.small.render(i.name, True, (255, 255, 255))
                screen.blit(label, label.get_rect(midtop=(cx, cy + radius + 1)))

    # ---------------------------------------------------------------- the Target tool

    def target_press(self, cell, button):
        """Target tool: a press on the map starts dragging over cells, adding them (left) or taking them off (right)."""
        if self.level.in_bounds(*cell):
            self.target_drag = (cell, cell, button == 3)
            self.field_edit = self.menu_open = None

    def finish_target_drag(self):
        """The Target tool's drag let go. Left: a click on another target's cell selects it; otherwise the cells
        dragged over join the selected target, or make a new one on this floor when none is selected (cells of
        another target on the same floor are left to it). Right: the cells come off the selected target (none
        selected: off every target on this floor); a target left with no cells is gone."""
        a, b, taking = self.target_drag
        self.target_drag = None
        level = self.level
        x0, y0, x1, y1 = area_rect(level, a, b)
        cells = [[x, y] for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
        chosen = self.selected_target()
        if taking:
            touched = [chosen] if chosen is not None else [t for t in level.targets if t.on_floor(self.floor)]
            touched = [level.targets.index(t) for t in touched if any(c in t.cells for c in cells)]
            if not touched:
                return
            self.begin_edit()
            gone = []
            for i in touched:
                target = level.targets[i]
                target.cells = [c for c in target.cells if c not in cells]
                if not target.cells:
                    gone.append(target.name)
            level.targets = [t for t in level.targets if t.cells]
            if chosen is not None and chosen.name in gone:
                self.target_selected = None
            self.say(f"Removed {', '.join(gone)}: no cells left" if gone else "Took the cells off")
            return
        if a == b:
            found = level.target_at(*a, self.floor)
            if found is not None and level.targets[found] is not chosen:
                self.target_selected = found
                return
        if chosen is not None:
            taken = [c for c in cells if any(t is not chosen and t.shares_floor(chosen) and c in t.cells
                                             for t in level.targets)]
            new = [c for c in cells if c not in chosen.cells and c not in taken]
            if not new:
                if taken:
                    self.say("Those cells belong to another target")
                return
            if len(chosen.cells) + len(new) > MAX_TARGET_CELLS:
                self.say(f"A target has at most {MAX_TARGET_CELLS} cells")
                return
            self.begin_edit()
            target = self.selected_target()
            target.cells += new
            self.say(f"{target.name}: {len(target.cells)} cells" + (" (cells of another target left out)" if taken
                                                                     else ""))
            return
        new = [c for c in cells if level.target_at(*c, self.floor) is None][:MAX_TARGET_CELLS]
        if not new:
            self.say("Those cells belong to another target")
            return
        if len(level.targets) >= MAX_TARGETS:
            self.say(f"A map has at most {MAX_TARGETS} targets")
            return
        self.begin_edit()
        name = self.new_logic_name("Target", [t.name for t in level.targets])
        level.targets.append(Target(name, new, self.floor))
        self.target_selected = len(level.targets) - 1
        self.say(f"{name}: drag to add cells, right-drag to take them off; its health and triggers in the Details "
                 "pane")

    def delete_target(self, index):
        target = self.level.targets[index]
        self.begin_edit()
        del self.level.targets[index]
        self.target_selected = None
        self.say(f"Removed {target.name} (its triggers stay, waiting for a target of that name)")

    def target_fields(self, target):
        def field(name, label, kind, **options):
            return Field(name, label, kind, (lambda n=name: getattr(target, n)),
                         (lambda v, n=name: self.set_target(n, v)), **options)

        shot = sum(1 for t in self.level.triggers if t.on == f"shot:{target.name}")
        destroyed = sum(1 for t in self.level.triggers if t.on == f"destroyed:{target.name}")
        floor_name = self.level.names[min(target.floor, len(self.level.names) - 1)]
        fields = [field("name", "Name", "text"),
                  Field("target_cells", "Cells", "info", (lambda: f"{len(target.cells)}"), None),
                  field("all_floors", "Floors", "enum", choices=(False, True),
                        labels={False: f"Its floor ({floor_name})", True: "Every floor"}),
                  field("health", "Health (0: never destroyed)", "num", step=10.0, low=0.0, high=MAX_TARGET_HEALTH),
                  *self.weapon_fields("weapons", target.weapons, lambda v: self.set_target("weapons", v)),
                  *self.damaged_fields("", target, field, lambda v: self.set_target("damaged_effects", v)),
                  Field("target_triggers", "Triggers", "header", None, None),
                  Field("target_shot", "When shot", "info", (lambda: f"{shot} trigger{'s' if shot != 1 else ''}"),
                        None),
                  Field("add_shot", "Add shot trigger", "button", None, None,
                        action=lambda: self.add_target_trigger(target, "shot"),
                        text_override="+ Trigger when it is shot")]
        if target.health > 0:
            fields += [Field("target_destroyed", "When destroyed", "info",
                             (lambda: f"{destroyed} trigger{'s' if destroyed != 1 else ''}"), None),
                       Field("add_destroyed", "Add destroyed trigger", "button", None, None,
                             action=lambda: self.add_target_trigger(target, "destroyed"),
                             text_override="+ Trigger when it is destroyed")]
        return fields

    def weapon_fields(self, key, weapons, store):
        """Rows for the weapons a target (or shootable item) is struck by: one per gun listed, then one more to add
        another; (none) on a row takes that gun off. With none listed, any weapon strikes it. `store(names)` keeps
        the new list."""
        return self.name_list_rows(key, weapons, tuple(g.name for g in self.level.guns), store, MAX_TARGET_WEAPONS,
                                   "Only hurt by", "... or", "(any weapon)", "(add a weapon)")

    def damaged_fields(self, prefix, thing, field, store):
        """A target's (or shootable item's) While damaged rows: one per effect it plays, one more to add another, and
        whether they stack (once more with every strike)."""
        rows = self.name_list_rows("damaged_effects", thing.damaged_effects, tuple(f.name for f in self.level.effects),
                                   store, MAX_DAMAGED_EFFECTS, "While damaged", "... and", "(none)", "(add an effect)")
        if thing.damaged_effects:
            rows.append(field("damaged_stack", "Each hit", "enum", choices=(False, True),
                              labels={False: "Plays them once", True: f"Adds more (up to {MAX_DAMAGE_STACK})"}))
        return rows

    def name_list_rows(self, key, listed_names, names, store, most, first_label, more_label, empty_label, add_label):
        """Rows picking a list of names (of `names`): one per name listed, then one more to add another (up to
        `most`); (none) on a row takes that name off. `store(names)` keeps the new list."""
        weapons = listed_names
        choices = ("",) + names + tuple(n for n in weapons if n not in names)

        def put(i):
            def set_(value):
                listed = list(weapons)
                if not value:
                    if i < len(listed):
                        del listed[i]
                elif i < len(listed):
                    listed[i] = value
                elif len(listed) < most:
                    listed.append(value)
                store(tuple(dict.fromkeys(listed)))
            return set_
        rows = len(weapons) + (1 if len(weapons) < most else 0)
        return [Field(f"{key}.{i}", first_label if i == 0 else more_label, "enum",
                      (lambda i=i: weapons[i] if i < len(weapons) else ""), put(i), choices=choices,
                      labels={"": "(none)" if i < len(weapons) else (empty_label if not weapons else add_label),
                              **{n: n for n in choices if n}})
                for i in range(rows)]

    def set_target(self, name, value):
        target = self.selected_target()
        if target is None:
            return
        if name == "name":
            value = self.new_logic_name(str(value).strip()[:MAX_NAME] or "Target",
                                        [t.name for t in self.level.targets], skip=target.name)
        elif name == "health":
            value = max(0.0, min(MAX_TARGET_HEALTH, float(value)))
        if getattr(target, name) == value:
            return
        if name == "all_floors" and value and any(t is not target and c in t.cells for t in self.level.targets
                                                  for c in target.cells):
            self.say("Another target has some of its cells on another floor")
            return
        self.begin_edit()
        if name == "name":
            self.level.rename_reference("target", target.name, value)
        setattr(self.selected_target(), name, value)

    def add_target_trigger(self, target, event):
        """A new trigger waiting for `target` to be shot or destroyed, shown in the Triggers section to set up."""
        self.add_shot_trigger(target.name, event)

    def add_shot_trigger(self, name, event):
        """A new trigger waiting for the target or shootable items called `name` to be shot or destroyed, shown in the
        Triggers section to set up."""
        if len(self.level.triggers) >= MAX_TRIGGERS:
            self.say(f"A map has at most {MAX_TRIGGERS} triggers")
            return
        self.begin_edit()
        self.triggers_mode = False
        self.toggle_triggers()
        trigger = Trigger(self.new_logic_name(f"{name} {event}", [t.name for t in self.level.triggers]),
                          f"{event}:{name}", actions=[Action("message", text=f"{name} is {event}!")])
        self.level.triggers.append(trigger)
        self.triggers_selected = ("trigger", len(self.level.triggers) - 1)
        self.say(f"{trigger.name}: runs when {name} is {event}; add its conditions and actions in the Details pane")

    # ---------------------------------------------------------------- shootable items

    def shootable_items(self):
        """{name: health} of the shootable items' events (mapfile.shot_name): the shootable prefabs, and "Item" for
        shootable items of no prefab."""
        names = {}
        for e in self.level.prefabs + [e for e in self.level.entities if not e.prefab]:
            if e.shootable:
                names[shot_name(e)] = max(names.get(shot_name(e), 0.0), e.target_health)
        return names

    def shootable_fields(self, e, field):
        """An item's (or prefab's) rows for being shot: whether it can be, its health, and buttons adding triggers
        for it (one set of triggers covers every copy of a prefab)."""
        fields = [Field("shootable_header", "Target", "header", None, None),
                  field("shootable", "Can be shot", "enum", choices=(False, True),
                        labels={False: "No", True: "Yes (each copy)"})]
        if not e.shootable:
            return fields
        name = shot_name(e)
        fields += [field("target_health", "Health (0: never destroyed)", "num", step=10.0, low=0.0,
                         high=MAX_TARGET_HEALTH),
                   *self.weapon_fields("target_weapons", e.target_weapons,
                                       lambda v: self.set_entity("target_weapons", v)),
                   *self.damaged_fields("", e, field, lambda v: self.set_entity("damaged_effects", v)),
                   Field("shot_events", "Its events", "info", (lambda: f"{name} is shot / destroyed"), None),
                   Field("add_item_shot", "Add shot trigger", "button", None, None,
                         action=lambda: self.add_shot_trigger(name, "shot"), text_override="+ Trigger when one is shot")]
        if e.target_health > 0:
            fields.append(Field("add_item_destroyed", "Add destroyed trigger", "button", None, None,
                                action=lambda: self.add_shot_trigger(name, "destroyed"),
                                text_override="+ Trigger when one is destroyed"))
        return fields

    def draw_targets(self, screen):
        """Targets on the floor being edited: their cells tinted orange, the selected one's outline, each one's name
        and health; and the rectangle being dragged."""
        z = self.zoom
        chosen = self.selected_target()
        for target in sorted(self.level.targets, key=lambda t: t is chosen):      # (the selected one on top)
            if not target.on_floor(self.floor) or not target.cells:
                continue
            selected = target is chosen
            cells = {tuple(c) for c in target.cells}
            edge = (255, 205, 60) if selected else TARGET_EDGE
            for x, y in cells:
                box = self.cell_rect(x, y)
                shade = pygame.Surface(box.size, pygame.SRCALPHA)
                shade.fill((*TARGET_FILL, 150 if selected else 90))
                screen.blit(shade, box)
                for (dx, dy), (a, b) in (((0, -1), (box.topleft, box.topright)),
                                         ((1, 0), (box.topright, box.bottomright)),
                                         ((0, 1), (box.bottomleft, box.bottomright)),
                                         ((-1, 0), (box.topleft, box.bottomleft))):
                    if (x + dx, y + dy) not in cells:
                        pygame.draw.line(screen, edge, a, b, 2)
            if z >= 14:
                x, y = min(cells, key=lambda c: (c[1], c[0]))
                box = self.cell_rect(x, y)
                text = target.name + (f" {target.health:g}" if target.health > 0 else "")
                label = self.small.render(text, True, (255, 255, 255))
                pygame.draw.rect(screen, (20, 20, 26), label.get_rect(topleft=(box.x + 3, box.y + 2)).inflate(4, 2))
                screen.blit(label, (box.x + 3, box.y + 2))
        if self.target_drag:
            a, b, taking = self.target_drag
            pygame.draw.rect(screen, TARGET_REMOVE if taking else (255, 205, 60),
                             self.area_screen_rect(*area_rect(self.level, a, b)), 2)

    # ---------------------------------------------------------------- the Triggers section

    def toggle_triggers(self):
        self.triggers_mode = not self.triggers_mode
        self.guns_mode = self.prefabs_mode = self.effects_mode = self.lights_mode = self.settings_mode = False
        self.deselect()
        self.triggers_scroll = 0
        self.say("Triggers: what happens when things happen; counters keep numbers through a game"
                 if self.triggers_mode else "Back to the map")

    def known_events(self):
        """Every event the map's things can set off, for picking a trigger's event from."""
        level = self.level
        items = {e.item for e in level.entities + level.prefabs if e.effect == "item" and e.item}
        items |= {i.needs for i in level.interacts if i.needs}
        fired = {a.name for t in level.triggers for a in t.actions if a.kind == "event" and a.name}
        return ([e for e, _label in FIXED_EVENTS] + [f"used:{i.name}" for i in level.interacts]
                + [f"picked:{n}" for n in sorted(items)] + [f"door:{d.name}" for d in level.doors]
                + [f"counter:{c.name}" for c in level.counters]
                + [f"{event}:{t.name}" for t in level.targets for event in ("shot", "destroyed")
                   if event == "shot" or t.health > 0]
                + [f"{event}:{name}" for name, health in self.shootable_items().items()
                   for event in ("shot", "destroyed") if event == "shot" or health > 0]
                + sorted(fired))

    def trigger_summary(self, trigger):
        text = f"When {event_label(trigger.on)}"
        if trigger.conditions:
            text += "   if " + " and ".join(condition_text(c) for c in trigger.conditions)
        text += "   then " + (", ".join(action_text(a) for a in trigger.actions) or "nothing yet")
        return text + ("   (once)" if trigger.once else "")

    def counter_summary(self, counter):
        text = f"starts at {counter.start:g}" + (f", goal {counter.goal:g}" if counter.goal else "")
        return text + ("   on the HUD" + (f' as "{counter.label}"' if counter.label else "") if counter.show
                       else "   not shown")

    def triggers_rows(self):
        """([(rect, index)] of the triggers, Add trigger rect, [(rect, index)] of the counters, Add counter rect)."""
        area = self.map_area()
        width = self.settings_list_width()
        x, y = area.x + 20, area.y + 74 - self.triggers_scroll + 30
        triggers = []
        for i, trigger in enumerate(self.level.triggers):
            triggers.append((pygame.Rect(x, y, width, self.settings_row_height(self.trigger_summary(trigger), width)), i))
            y = triggers[-1][0].bottom + 4
        add_trigger = pygame.Rect(x, y, 220, 34)
        y = add_trigger.bottom + 16 + 30
        counters = []
        for i, counter in enumerate(self.level.counters):
            counters.append((pygame.Rect(x, y, width, self.settings_row_height(self.counter_summary(counter), width)), i))
            y = counters[-1][0].bottom + 4
        return triggers, add_trigger, counters, pygame.Rect(x, y, 220, 34)

    def triggers_content_bottom(self):
        return self.triggers_rows()[3].bottom + self.triggers_scroll + 20

    def triggers_click(self, pos):
        triggers, add_trigger, counters, add_counter = self.triggers_rows()
        if add_trigger.collidepoint(pos):
            self.add_trigger()
            return
        if add_counter.collidepoint(pos):
            self.add_counter()
            return
        for rect, choice in [(r, ("trigger", i)) for r, i in triggers] + [(r, ("counter", i)) for r, i in counters]:
            if rect.collidepoint(pos):
                self.triggers_selected = choice
                self.field_edit = self.menu_open = None
                return

    def draw_triggers(self, screen):
        area = self.map_area()
        screen.set_clip(area)
        pygame.draw.rect(screen, (30, 31, 36), area)
        self.set_scroll("triggers", self.triggers_scroll)
        top = area.y - self.triggers_scroll
        accent, dim = (255, 205, 60), (140, 142, 152)
        screen.blit(self.font.render("Triggers and counters", True, accent), (area.x + 20, top + 14))
        self.blit_fitted(screen, self.small, "When something happens (a point used, an item picked up, a door "
                         "opened, a round", dim, (area.x + 20, top + 36), area.right - 14)
        self.blit_fitted(screen, self.small, "starting...) and its conditions hold, a trigger's actions run. "
                         "Counters keep numbers.", dim, (area.x + 20, top + 52), area.right - 14)
        triggers, add_trigger, counters, add_counter = self.triggers_rows()
        screen.blit(self.font.render("Triggers", True, accent), (area.x + 20, top + 80))
        for rect, i in triggers:
            trigger = self.level.triggers[i]
            self.draw_settings_row(screen, rect, trigger.name, self.trigger_summary(trigger),
                                   self.triggers_selected == ("trigger", i))
        self._draw_add_button(screen, add_trigger, "+ Add trigger")
        screen.blit(self.font.render("Counters", True, accent), (add_trigger.x, add_trigger.bottom + 24))
        for rect, i in counters:
            counter = self.level.counters[i]
            self.draw_settings_row(screen, rect, counter.name, self.counter_summary(counter),
                                   self.triggers_selected == ("counter", i))
        self._draw_add_button(screen, add_counter, "+ Add counter")
        self.draw_scrollbar(screen, "triggers")
        screen.set_clip(None)

    def add_trigger(self):
        if len(self.level.triggers) >= MAX_TRIGGERS:
            self.say(f"A map has at most {MAX_TRIGGERS} triggers")
            return
        self.begin_edit()
        name = self.new_logic_name("Trigger", [t.name for t in self.level.triggers])
        self.level.triggers.append(Trigger(name, actions=[Action("message", text="Something happened")]))
        self.triggers_selected = ("trigger", len(self.level.triggers) - 1)
        self.field_edit = self.menu_open = None
        self.say(f"{name}: pick its event, then add conditions and actions in the Details pane")

    def add_counter(self):
        if len(self.level.counters) >= MAX_COUNTERS:
            self.say(f"A map has at most {MAX_COUNTERS} counters")
            return
        self.begin_edit()
        name = self.new_logic_name("Counter", [c.name for c in self.level.counters])
        self.level.counters.append(Counter(name))
        self.triggers_selected = ("counter", len(self.level.counters) - 1)
        self.field_edit = self.menu_open = None

    # ---------------------------------------------------------------- a trigger in the Details pane

    def name_choices(self, what):
        """The names a condition's or action's name can be picked from, for what it is about (None: typed)."""
        level = self.level
        return {"door": [d.name for d in level.doors], "counter": [c.name for c in level.counters],
                "target": [t.name for t in level.targets],
                "effect": [e.name for e in level.effects], "light": [light.name for light in level.lights],
                "enemy": [""] + [e.name for e in level.enemies], "gun": [g.name for g in level.guns],
                "throwable": [t.name for t in level.throwables],
                "spawner": sorted({s.name for s in level.spawners if s.name}),
                "ammo": [""] + [a.name for a in level.ammo_types if a.name]}.get(what)

    def name_field(self, key, label, what, get, set_):
        """A row for the name a condition or action is about: picked from the map's things of that kind, or typed."""
        choices = self.name_choices(what)
        if choices is None:
            return Field(key, label, "text", get, set_)
        current = get()
        choices = tuple(choices) + ((current,) if current not in choices else ())
        labels = {n: n or ANY_NAME.get(what, "(none)") for n in choices}
        if what not in ANY_NAME and "" in labels and "" not in self.name_choices(what):
            labels[""] = "(pick one)"
        return Field(key, label, "enum", get, set_, choices=choices, labels=labels)

    def trigger_fields(self, trigger):
        def field(name, label, kind, **options):
            return Field(name, label, kind, (lambda n=name: getattr(trigger, n)),
                         (lambda v, n=name: self.set_trigger(n, v)), **options)

        events = tuple(self.known_events())
        fields = [field("name", "Name", "text"),
                  Field("on_info", "When", "info", (lambda: event_label(trigger.on)), None),
                  Field("pick_event", "Pick the event", "menu", None, lambda v: self.set_trigger("on", v),
                        choices=events, labels={e: event_label(e) for e in events},
                        text_override="Pick what it waits for"),
                  field("on", "... or type an event", "text"),
                  field("once", "Runs", "enum", choices=(False, True),
                        labels={False: "Every time", True: "Once a game"}),
                  Field("if_header", "If (all of these)", "header", None, None)]
        for j, condition in enumerate(trigger.conditions):
            fields += self.condition_fields(j, condition)
        if len(trigger.conditions) < MAX_CONDITIONS:
            fields.append(Field("add_condition", "Add condition", "button", None, None, action=self.add_condition,
                                text_override="+ Add a condition"))
        fields.append(Field("then_header", "Then", "header", None, None))
        for j, action in enumerate(trigger.actions):
            fields += self.action_fields(j, action)
        if len(trigger.actions) < MAX_ACTIONS:
            fields.append(Field("add_action", "Add action", "button", None, None, action=self.add_action,
                                text_override="+ Add an action"))
        return fields

    def condition_fields(self, j, condition):
        def get(name):
            return lambda: getattr(condition, name)

        def put(name):
            return lambda v: self.set_part("conditions", j, name, v)

        fields = [Field(f"c{j}", f"Condition {j + 1}", "header", None, None,
                        action=lambda: self.remove_part("conditions", j)),
                  Field(f"c{j}_kind", "Is", "enum", get("kind"), put("kind"), choices=self.kinds_here(
                      CONDITION_KINDS, ("round_at_least",), ROUND_MODES, condition.kind),
                        labels=CONDITION_LABELS)]
        what = CONDITION_NAMES[condition.kind]
        if what is not None:
            fields.append(self.name_field(f"c{j}_name", what.capitalize(), what, get("name"), put("name")))
        label = {"round_at_least": "Round", "player_has": "How many", "team_has": "How many",
                 "target_health_below": "Health"}.get(condition.kind, "Number")
        if condition.kind not in ("door_open", "door_closed", "target_destroyed", "target_intact", "player_has_gun"):
            fields.append(Field(f"c{j}_amount", label, "num", get("amount"), put("amount"), step=1.0, low=-1e6,
                                high=1e6))
        return fields

    def action_fields(self, j, action):
        def get(name):
            return lambda: getattr(action, name)

        def put(name):
            return lambda v: self.set_part("actions", j, name, v)

        fields = [Field(f"a{j}", f"Action {j + 1}", "header", None, None, action=lambda: self.remove_part("actions", j)),
                  Field(f"a{j}_kind", "Do", "enum", get("kind"), put("kind"), choices=self.kinds_here(
                      ACTION_KINDS, ZOMBIE_ACTIONS, ("zombies",), action.kind),
                        labels=ACTION_LABELS)]
        what = ACTION_NAMES[action.kind]
        if what is not None:
            label = {"enemy": "Kind of enemy", "event": "Event name", "ammo": "Ammo type",
                     "spawner": "Spawn points named"}.get(what, what.capitalize())
            fields.append(self.name_field(f"a{j}_name", label, what, get("name"), put("name")))
        if action.kind in AMOUNT_ACTIONS:
            fields.append(Field(f"a{j}_amount", AMOUNT_LABELS.get(action.kind, "How many"), "num", get("amount"),
                                put("amount"), step=STEPS.get(action.kind, 1.0),
                                low=0.0 if action.kind in NEVER_NEGATIVE else -1e6, high=1e6))
        if action.kind in TEXT_ACTIONS:
            fields.append(Field(f"a{j}_text", "Text", "text", get("text"), put("text")))
        if action.kind in WHO_ACTIONS:
            fields.append(Field(f"a{j}_who", "For", "enum", get("who"), put("who"), choices=ACTION_WHO,
                                labels=ACTION_WHO_LABELS))
        if action.kind == "explode":
            fields += self.blast_action_fields(j, action, get, put)
        if action.kind in PLACED_ACTIONS:
            places = ("", SHOT_ITEM, SHOT_SPOT) + tuple(i.name for i in self.level.interacts) + tuple(
                t.name for t in self.level.targets)
            if action.at not in places:
                places += (action.at,)
            targets = {t.name for t in self.level.targets}
            labels = {p: f"{p} (target)" if p in targets else p or "the player who set it off" for p in places}
            labels[SHOT_ITEM] = "the item shot (shootable items)"
            labels[SHOT_SPOT] = "where it was shot (targets, shootable items)"
            fields.append(Field(f"a{j}_at", "At", "enum", get("at"), put("at"), choices=places, labels=labels))
        return fields

    def blast_action_fields(self, j, action, get, put):
        """An explosion action's own rows: how far it reaches and throws, who it hurts, and what it looks and sounds
        like (one row per effect and light, and one more to add another)."""
        fields = [Field(f"a{j}_radius", "Radius (cells)", "num", get("radius"), put("radius"), step=0.25,
                        low=EXPLODE_NUMBERS["radius"][0], high=EXPLODE_NUMBERS["radius"][1]),
                  Field(f"a{j}_knockback", "Knockback", "num", get("knockback"), put("knockback"), step=1.0,
                        low=EXPLODE_NUMBERS["knockback"][0], high=EXPLODE_NUMBERS["knockback"][1]),
                  Field(f"a{j}_hurts", "Hurts", "enum", get("hurts"), put("hurts"), choices=EXPLODE_HURTS,
                        labels=EXPLODE_HURTS_LABELS)]
        for key, label, choices, labels in (("effects", "Effect", self.effect_choices(), self.effect_labels()),
                                            ("lights", "Light", self.light_choices(), self.light_labels())):
            names = getattr(action, key)
            for i in range(len(names) + (len(names) < MAX_HIT_NAMES)):
                fields.append(Field(f"a{j}_{key}.{i}", f"{label} {i + 1}", "enum",
                                    (lambda key=key, i=i: getattr(action, key)[i] if i < len(getattr(action, key))
                                     else ""),
                                    (lambda v, key=key, i=i: self.set_action_name(j, key, i, v)),
                                    choices=choices, labels=labels))
        fields.append(self.sound_field(lambda key, label, kind, **options: Field(
            f"a{j}_{key}", label, kind, get(key), put(key), **options), action.sound, "sound", "Sound", "explosion"))
        return fields

    def set_action_name(self, j, key, index, value):
        """Set entry `index` of action j's list `key` (an explosion's effects or lights): one past the end adds one,
        "" takes it out."""
        trigger = self.selected_trigger()
        if trigger is None or not 0 <= j < len(trigger.actions):
            return
        names = list(getattr(trigger.actions[j], key))
        if not value:
            if index < len(names):
                del names[index]
        elif index < len(names):
            names[index] = value
        elif len(names) < MAX_HIT_NAMES:
            names.append(value)
        self.set_part("actions", j, key, tuple(names))

    def kinds_here(self, kinds, limited, modes, current):
        """The condition or action kinds to offer on this map: all of `kinds` but those in `limited` (only of use in
        `modes`) on a map of another mode, unless it is the one already picked (`current`)."""
        if self.level.settings.mode in modes:
            return kinds
        return tuple(k for k in kinds if k not in limited or k == current)

    def set_trigger(self, name, value):
        trigger = self.selected_trigger()
        if trigger is None:
            return
        if name == "name":
            value = self.new_logic_name(str(value).strip()[:MAX_NAME] or "Trigger",
                                        [t.name for t in self.level.triggers], skip=trigger.name)
        elif name == "on":
            value = str(value).strip()[:MAX_TEXT] or "game_start"
        if getattr(trigger, name) == value:
            return
        self.begin_edit()
        setattr(trigger, name, value)

    def set_part(self, which, j, name, value):
        """Change one setting of the selected trigger's condition or action j (one undo step)."""
        trigger = self.selected_trigger()
        parts = getattr(trigger, which) if trigger is not None else []
        if not 0 <= j < len(parts):
            return
        if name in ("name", "text", "at"):
            value = str(value).strip()[:MAX_TEXT if name == "text" else MAX_NAME]
        if getattr(parts[j], name) == value:
            return
        self.begin_edit()
        part = getattr(self.selected_trigger(), which)[j]
        setattr(part, name, value)
        if name == "kind":                              # (what it names belongs to the old kind)
            part.name = ""
            if value == "explode":
                part.amount = 50.0                      # (a blast that hurts, to start from)

    def add_condition(self):
        trigger = self.selected_trigger()
        if trigger is not None and len(trigger.conditions) < MAX_CONDITIONS:
            self.begin_edit()
            name = self.level.counters[0].name if self.level.counters else ""
            self.selected_trigger().conditions.append(Condition("counter_at_least", name, 1.0))

    def add_action(self):
        trigger = self.selected_trigger()
        if trigger is not None and len(trigger.actions) < MAX_ACTIONS:
            self.begin_edit()
            self.selected_trigger().actions.append(Action("message", text="Something happened"))

    def remove_part(self, which, j):
        trigger = self.selected_trigger()
        if trigger is not None and 0 <= j < len(getattr(trigger, which)):
            self.begin_edit()
            del getattr(self.selected_trigger(), which)[j]

    # ---------------------------------------------------------------- a counter in the Details pane

    def counter_fields(self, counter):
        def field(name, label, kind, **options):
            return Field(name, label, kind, (lambda n=name: getattr(counter, n)),
                         (lambda v, n=name: self.set_counter(n, v)), **options)

        return [field("name", "Name", "text"), field("label", "HUD calls it (blank: name)", "text"),
                field("start", "Starts at", "num", step=1.0, low=-1e6, high=1e6),
                field("goal", "Goal (0: none)", "num", step=1.0, low=0.0, high=1e6),
                field("show", "On the HUD", "enum", choices=(True, False), labels={True: "Shown", False: "Hidden"})]

    def set_counter(self, name, value):
        counter = self.selected_counter()
        if counter is None:
            return
        if name == "name":
            value = self.new_logic_name(str(value).strip()[:MAX_NAME] or "Counter",
                                        [c.name for c in self.level.counters], skip=counter.name)
        elif name == "label":
            value = str(value).strip()[:MAX_TEXT]
        if getattr(counter, name) == value:
            return
        self.begin_edit()
        if name == "name":
            self.level.rename_reference("counter", counter.name, value)
        setattr(counter, name, value)
