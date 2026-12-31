"""A map's triggers, in every mode: what the map makes happen when something happens. No pygame.

Things that happen are events, plain names: "game_start", "round_start", "used:<interact>" (a player used an interact
point), "picked:<item>" (picked up, or bought, an item: mapfile.pickup_name), "door:<door>" (a door opened),
"counter:<counter>" (a counter changed), "shot:<target>" (a bullet or a swing struck a target, mapfile.Target),
"destroyed:<target>" (a target's health ran out), and any name an "event" action fires. Each of the map's triggers
(mapfile.Trigger) waiting for an event runs its actions, in order, when every one of its conditions holds. Counters
(mapfile.Counter) are numbers kept through a game that actions change and conditions test.

Logic belongs to a game.Game, whatever its mode, and keeps what the triggers work with: the counters, the interact
points used up, which doors are open, which spawn points are on, the targets' and shootable items' health. What only a mode's rounds have (the
zombies' enemies and rounds, a round's message) it asks of the game's round, when it has one. Events set off by
actions are handled at once (an action can open a door whose opening sets off another trigger), but no deeper than
MAX_DEPTH and no more than MAX_PER_STEP in one step of the game, so triggers that set each other off cannot hang it.

LogicView is what players are shown of it (the host sends it to joiners in every mode): the doors open, the counters,
the interact points used up, the targets removed and the ones (and the shootable items) struck.
"""
from dataclasses import dataclass, field

from mapfile import MAX_MONEY, SHOT_ITEM, SHOT_SPOT, pickup_name, shot_name
from zombies import (ZombieRound, apply_doors, apply_removed, door_price, interact_needs, interact_sprites,
                     nearest_door, nearest_interact)

MAX_DEPTH = 16                  # events set off by events set off by ... at most this deep
MAX_PER_STEP = 256              # triggers run in one step of the game at most


@dataclass
class LogicView:
    """What players are shown of a game's Logic (see the module's description). Made by the host (Logic.view) and
    sent to joiners."""
    doors: list = field(default_factory=list)       # whether each of the level's doors is open
    counters: dict = field(default_factory=dict)    # counter name -> its value
    used: list = field(default_factory=list)        # whether each of the level's interact points is used up
    removed: list = field(default_factory=list)     # whether each of the level's targets is taken out of the map
    damaged: dict = field(default_factory=dict)     # name of a target struck and not yet destroyed -> its strikes
    damaged_items: dict = field(default_factory=dict)   # ... and the index of such a shootable item -> its strikes
    cells_removed: list = field(default_factory=list)   # (name, x, y) of each cell of a target taken out of the map

    def removed_names(self, level):
        return {t.name for t, gone in zip(level.targets, self.removed) if gone}

    def removed_cells(self):
        return {tuple(c) for c in self.cells_removed}

    def to_dict(self):
        return {"doors": "".join("1" if opened else "0" for opened in self.doors),
                "counters": {name: round(value, 3) for name, value in self.counters.items()},
                "used": "".join("1" if gone else "0" for gone in self.used),
                "removed": "".join("1" if gone else "0" for gone in self.removed),
                "damaged": [[name, hits] for name, hits in sorted(self.damaged.items())],
                "damaged_items": [[index, hits] for index, hits in sorted(self.damaged_items.items())],
                "cells_removed": [list(c) for c in sorted(self.cells_removed)]}

    @classmethod
    def from_dict(cls, data):
        """The view in a snapshot (an empty one if it is not one: it came off the network)."""
        try:
            return cls([c == "1" for c in str(data.get("doors", ""))],
                       {str(name)[:40]: float(value) for name, value in data.get("counters", {}).items()},
                       [c == "1" for c in str(data.get("used", ""))],
                       [c == "1" for c in str(data.get("removed", ""))],
                       {str(name)[:40]: int(hits) for name, hits in data.get("damaged", [])[:256]},
                       {int(index): int(hits) for index, hits in data.get("damaged_items", [])[:4096]},
                       [(str(name)[:40], int(x), int(y)) for name, x, y in data.get("cells_removed", [])[:4096]])
        except (AttributeError, TypeError, ValueError):
            return cls()


class Logic:
    def __init__(self, game):
        self.game = game
        self.reset()

    @property
    def round(self):
        return self.game.round

    @property
    def level(self):
        return self.game.level

    def reset(self):
        """A new game: the counters at their start, every trigger and interact point ready again, the doors as the
        map starts them, every target whole (its walls back) and every shootable item back. "game_start" fires again
        (see started)."""
        self.started = False                    # "game_start" has been fired (Game.advance_world fires it)
        self.doors = [d.open_at_start for d in self.level.doors]       # whether each of the level's doors is open
        self.counters = {c.name: c.start for c in self.level.counters}
        self.spawners_on = [s.enabled for s in self.level.spawners]    # whether each of the level's spawn points is on
        self.spawners_of = self.level           # (the map those are of: a new map's start before its Logic is made)
        self.done = set()                       # indices of the once-only triggers that have run
        self.used = set()                       # indices of the once-only interact points that have been used
        self.health = {t.name: t.health for t in self.level.targets}   # each target's health left
        self.destroyed = set()                  # names of the targets destroyed
        self.removed = set()                    # names of the targets whose walls a trigger took out of the map
        self.cells_removed = set()              # (name, x, y) of each cell of a target a trigger took out of the map
        self.damaged = {}                       # name of a target struck and not yet destroyed -> strikes that counted
        for index in getattr(self, "items_removed", ()):        # (the items triggers removed are back)
            if index < len(self.game.items.items):
                self.game.items.items[index].present = True
        self.item_health = {}                   # index of a shootable item (Entities.items) -> its health left
        self.items_destroyed = set()            # indices of the shootable items destroyed
        self.items_removed = set()              # ... and of those a trigger took out of the map
        self.items_damaged = {}                 # ... and of one struck and not yet destroyed -> strikes that counted
        self.shot_item = None                   # the item whose strike set off the triggers running, or None
        self.shot_spot = None                   # (x, y, z) the strike that set off the triggers running struck, or None
        self.shot_cell = None                   # (name, x, y) of the target's cell it struck, or None
        self.depth = 0
        self.ran = 0                            # triggers run this step
        apply_doors(self.game.world, self.level, self.doors)
        self.show_removed()

    def spawner_on(self, index):
        """Whether the level's spawn point `index` is in use: on at the start, or turned on by a trigger since."""
        spawners = self.level.spawners
        if not 0 <= index < len(spawners):
            return True
        return self.spawners_on[index] if self.spawners_of is self.level else spawners[index].enabled

    def view(self):
        level = self.level
        return LogicView(list(self.doors), dict(self.counters), [k in self.used for k in range(len(level.interacts))],
                         [t.name in self.removed for t in level.targets], dict(self.damaged), dict(self.items_damaged),
                         sorted(self.cells_removed))

    def sprites(self):
        """The renderer's sprites of the interact points (that have a picture and are not used up)."""
        return interact_sprites(self.level, self.game.world, self.view().used)

    def show_removed(self):
        """Make the world show the targets (and the cells of targets) the triggers removed gone, and the rest there."""
        apply_removed(self.game.world, self.level, self.removed, self.cells_removed)

    def say(self, text):
        """Tell everyone `text`: as the round's news where the round has some (zombies), else as a note to each."""
        say = getattr(self.round, "say", None)
        if say is not None:
            say(text)
            return
        for pid in self.game.players:
            self.game.notes.setdefault(pid, []).append(text)

    def step(self):
        self.ran = 0

    # ------------------------------------------------------------------ events

    def fire(self, event, pid=None):
        """`event` happened (set off by player `pid`, if anyone): run every trigger waiting for it whose conditions
        all hold."""
        if not event or self.depth >= MAX_DEPTH:
            return
        self.depth += 1
        try:
            for i, trigger in enumerate(self.level.triggers):
                if trigger.on != event or (trigger.once and i in self.done) or self.ran >= MAX_PER_STEP:
                    continue
                if all(self.holds(c, pid) for c in trigger.conditions):
                    self.ran += 1
                    if trigger.once:
                        self.done.add(i)
                    for action in trigger.actions:
                        self.run(action, pid)
        finally:
            self.depth -= 1

    def holds(self, condition, pid):
        kind, name, amount = condition.kind, condition.name, condition.amount
        if kind == "counter_at_least":
            return self.counters.get(name, 0.0) >= amount
        if kind == "counter_below":
            return self.counters.get(name, 0.0) < amount
        if kind == "round_at_least":
            return getattr(self.round, "number", 0) >= amount
        if kind == "player_has":
            state = self.game.players.get(pid)
            return state is not None and state.inventory.count(name) >= amount
        if kind == "player_has_gun":
            state = self.game.players.get(pid)
            return state is not None and state.inventory.find_gun(name) is not None
        if kind == "team_has":
            return sum(s.inventory.count(name) for s in self.game.players.values() if s.alive) >= amount
        if kind in ("target_destroyed", "target_intact"):
            return self.level.target_named(name) is not None and (name in self.destroyed) == (kind == "target_destroyed")
        if kind == "target_health_below":
            return self.level.target_named(name) is not None and self.health.get(name, 0.0) < amount
        if kind in ("door_open", "door_closed"):
            index = next((i for i, d in enumerate(self.level.doors) if d.name == name), None)
            return index is not None and self.doors[index] == (kind == "door_open")
        return False

    # ------------------------------------------------------------------ actions

    def who(self, action, pid):
        """The players an action gives to (or takes from): the one who set it off, or everyone."""
        players = self.game.players
        if action.who == "everyone":
            return list(players.values())
        return [players[pid]] if pid in players else []

    def run(self, action, pid):
        kind, name, amount = action.kind, action.name, action.amount
        if kind in ("open_door", "close_door"):
            index = next((i for i, d in enumerate(self.level.doors) if d.name == name), None)
            if index is not None:
                self.open_door(index, kind == "open_door", pid)
        elif kind in ("enable_spawner", "disable_spawner"):
            for i, spawner in enumerate(self.level.spawners):
                if name and spawner.name == name and self.spawners_of is self.level:
                    self.spawners_on[i] = kind == "enable_spawner"
        elif kind in ("add_counter", "set_counter"):
            self.set_counter(name, (self.counters.get(name, 0.0) if kind == "add_counter" else 0.0) + amount, pid)
        elif kind == "give_money":
            for state in self.who(action, pid):
                state.stats.money = max(0.0, min(MAX_MONEY, state.stats.money + amount))
        elif kind == "give_score":
            for state in self.who(action, pid):
                state.stats.score += amount
        elif kind in ("give_item", "take_item"):
            count = int(amount) if kind == "give_item" else -int(amount)
            for state in self.who(action, pid):
                give_item(state.inventory, name, count)
        elif kind in ("give_gun", "take_gun"):
            gun = next((g for g in self.level.guns if g.name == name), None)
            for state in self.who(action, pid) if gun is not None else ():
                if kind == "give_gun":
                    state.inventory.give_gun(gun)
                else:
                    state.inventory.take_gun(name)
        elif kind in ("give_throwable", "take_throwable"):
            thrown = self.level.throwable(name)
            for state in self.who(action, pid) if thrown is not None else ():
                give_throwable(state.inventory, thrown, int(amount), take=kind == "take_throwable")
        elif kind == "give_ammo":
            for state in self.who(action, pid):
                give_ammo(state.inventory, name, int(amount))
        elif kind == "give_health":
            downed = [self.game.players[p] for p in getattr(self.round, "downed", ()) if p in self.game.players]
            for state in self.who(action, pid):
                if state.alive and not any(state is d for d in downed):
                    stats = state.stats             # (never taken below 1: that would knock them out unseen)
                    stats.health = max(min(1.0, stats.health), min(stats.max_health, stats.health + amount))
        elif kind == "remove_item":
            if self.shot_item is not None:
                self.items_removed.add(self.shot_item)
                self.items_damaged.pop(self.shot_item, None)
                self.game.items.items[self.shot_item].present = False
        elif kind == "remove_target_cell":
            if self.shot_cell is not None and self.shot_cell not in self.cells_removed:
                self.cells_removed.add(self.shot_cell)
                self.show_removed()
        elif kind == "explode":
            spot = self.spot(action, pid)
            if spot is not None:
                self.game.explode_at(action.blast(), *spot, hurts=action.hurts)
        elif kind == "message":
            if action.who == "everyone" or pid is None:
                self.say(action.text)
            else:
                self.game.notes.setdefault(pid, []).append(action.text)
        elif kind in ("effect", "light"):
            spot = self.spot(action, pid)
            if spot is not None and name:
                if kind == "effect":
                    self.game.fx.append((name, *spot, 0.0, 0.0, 1.0))
                else:
                    self.game.flashes.append((name, *spot))
        elif kind == "spawn_enemies":                     # (the zombies' rounds only)
            if isinstance(self.round, ZombieRound):
                self.round.send_enemies(max(0, int(amount)), name)
        elif kind == "next_round":
            if isinstance(self.round, ZombieRound):
                self.round.skip_round()
        elif kind == "event":
            self.fire(name, pid)
        elif kind == "win":                               # (zombies: the game is won; elsewhere just the news)
            if isinstance(self.round, ZombieRound):
                self.round.win(action.text or "You made it!")
            else:
                self.say(action.text or "You made it!")
        elif kind == "damage_target":
            self.damage(name, amount, pid)
        elif kind == "repair_target":
            self.repair(name, amount)
        elif kind == "remove_target":
            self.remove(name)

    def set_counter(self, name, value, pid=None):
        if self.counters.get(name) != value:
            self.counters[name] = value
            self.fire(f"counter:{name}", pid)

    # ------------------------------------------------------------------ targets

    def strike(self, name, damage, pid=None, gun="", spot=None, cell=None):
        """A bullet or a swing of player `pid` struck target `name`, for `damage`, at `spot` ((x, y, z), or None) in
        its cell `cell` ((x, y), or None): fires "shot:<name>" after taking the damage off its health (so the
        triggers it sets off see what is left), and "destroyed:<name>" once the health runs out, with the triggers
        knowing where it struck (shot_spot, shot_cell). A destroyed target is struck no more (until repaired), nor
        a cell of it a trigger removed."""
        target = self.level.target_named(name)
        if target is None or name in self.destroyed or name in self.removed or not target.hurt_by(gun):
            return
        shot_cell = None if cell is None else (name, *cell)
        if shot_cell in self.cells_removed:
            return
        if target.health > 0:
            self.health[name] = max(0.0, self.health.get(name, target.health) - max(0.0, damage))
        self.damaged[name] = self.damaged.get(name, 0) + 1
        before = self.shot_spot, self.shot_cell
        self.shot_spot, self.shot_cell = spot, shot_cell
        try:
            self.fire(f"shot:{name}", pid)
            if target.health > 0 and self.health[name] <= 0 and name not in self.destroyed:
                self.destroyed.add(name)
                self.damaged.pop(name, None)
                self.fire(f"destroyed:{name}", pid)
        finally:
            self.shot_spot, self.shot_cell = before

    def strike_item(self, index, damage, pid=None, gun="", spot=None):
        """A bullet or a swing of player `pid` struck shootable item `index` (of Entities.items), for `damage`, at
        `spot`: as strike does for a target, that copy alone loses the health and is destroyed, firing
        "shot:<name>" and "destroyed:<name>" (mapfile.shot_name), with the triggers knowing which copy it was
        (shot_item) and where it struck (shot_spot)."""
        item = self.game.items.items[index]
        entity = item.entity
        if (index in self.items_destroyed or not item.present
                or (entity.target_weapons and gun not in entity.target_weapons)):
            return
        if entity.target_health > 0:
            health = self.item_health.get(index, entity.target_health) - max(0.0, damage)
            self.item_health[index] = max(0.0, health)
        before, self.shot_item = self.shot_item, index
        before_spot = self.shot_spot, self.shot_cell
        self.shot_spot, self.shot_cell = spot, None
        self.items_damaged[index] = self.items_damaged.get(index, 0) + 1
        try:
            name = shot_name(entity)
            self.fire(f"shot:{name}", pid)
            if entity.target_health > 0 and self.item_health[index] <= 0 and index not in self.items_destroyed:
                self.items_destroyed.add(index)
                self.items_damaged.pop(index, None)
                self.fire(f"destroyed:{name}", pid)
        finally:
            self.shot_item = before
            self.shot_spot, self.shot_cell = before_spot

    def damage(self, name, amount, pid=None):
        """A trigger takes `amount` off target `name`'s health (destroying it if that runs it out), without it
        counting as shot."""
        target = self.level.target_named(name)
        if target is None or name in self.destroyed or target.health <= 0:
            return
        self.health[name] = max(0.0, self.health.get(name, target.health) - max(0.0, amount))
        self.damaged[name] = self.damaged.get(name, 0) + 1
        if self.health[name] <= 0:
            self.destroyed.add(name)
            self.damaged.pop(name, None)
            self.fire(f"destroyed:{name}", pid)

    def remove(self, name):
        """A trigger takes target `name` out of the map: the walls in its cells are gone for everyone (enemies find
        their way through) until a new game, and it is struck no more."""
        if self.level.target_named(name) is not None and name not in self.removed:
            self.removed.add(name)
            self.damaged.pop(name, None)
            self.show_removed()

    def repair(self, name, amount=0.0):
        """A trigger gives target `name` back `amount` of health (0 or less: all of it), up to what it starts with; a
        destroyed one can be shot (and destroyed) again."""
        target = self.level.target_named(name)
        if target is None:
            return
        health = target.health if amount <= 0 else min(target.health, self.health.get(name, 0.0) + amount)
        self.health[name] = health
        if health >= target.health:
            self.damaged.pop(name, None)                # (whole again)
        if health > 0 or target.health <= 0:
            self.destroyed.discard(name)

    # ------------------------------------------------------------------ the use key: interact points and doors

    def use(self, pid):
        """Player `pid` pressed the use key: use the interact point beside them, else open the door beside them."""
        if not self.try_interact(pid):
            self.try_door(pid)

    def try_interact(self, pid):
        """Use the interact point beside player `pid` if they have what it asks for (paying it, and handing over the
        items it needs if it takes them), else say what they are short of. True if there was one beside them."""
        state = self.game.players[pid]
        level = self.level
        index = nearest_interact(level, self.view().used, state.body)
        if index is None:
            return False
        interact = level.interacts[index]
        missing = interact_needs(interact, state.stats, state.inventory)
        if missing:
            self.game.notes.setdefault(pid, []).append(f"To {interact.label()} you need {missing}")
            return True
        if interact.cost_kind == "money":
            state.stats.money -= interact.cost
        elif interact.cost_kind == "score":
            state.stats.score -= interact.cost
        if interact.needs and interact.consume:
            give_item(state.inventory, interact.needs, -int(interact.needs_amount))
        if interact.once:
            self.used.add(index)
        self.fire(f"used:{interact.name}", pid)
        return True

    def try_door(self, pid):
        """Open the door beside player `pid` (and those it touches) if they can pay its group's cost, else say what
        it needs."""
        state = self.game.players[pid]
        level = self.level
        index = nearest_door(level, self.doors, state.body.x, state.body.y, state.body.span)
        if index is None:
            return
        door = level.doors[level.door_leader(index)]       # (the group's settings)
        have = state.stats.money if door.cost_kind == "money" else state.stats.score
        if door.cost_kind != "free" and have < door.cost:
            self.game.notes.setdefault(pid, []).append(f"Opening {door.label()} needs {door_price(door)}")
            return
        if door.cost_kind == "money":
            state.stats.money -= door.cost
        elif door.cost_kind == "score":
            state.stats.score -= door.cost
        self.game.notes.setdefault(pid, []).append(f"Opened {door.label()}")
        self.open_door(index, True, pid)

    def open_door(self, index, is_open=True, pid=None):
        """Open (or close) a door and every door it touches, for everyone; enemies' ways change with it. Each door
        opened sets off its "door:<name>" event."""
        if not 0 <= index < len(self.doors):
            return
        group = next(g for g in self.level.door_groups() if index in g)
        changed = [i for i in group if self.doors[i] != is_open]
        if changed:
            for i in group:
                self.doors[i] = is_open
            apply_doors(self.game.world, self.level, self.doors)
            if is_open:
                for i in changed:
                    self.fire(f"door:{self.level.doors[i].name}", pid)

    def picked(self, pid, entity):
        """A player picked up (or bought) an item: its pickup event, and for an "Add to a counter" item its amount
        added to its counter (if the map has that counter)."""
        name = pickup_name(entity)
        if name:
            self.fire(f"picked:{name}", pid)
        if entity.effect == "counter" and self.level.counter_named(entity.counter) is not None:
            self.set_counter(entity.counter, self.counters.get(entity.counter, 0.0) + entity.amount, pid)

    def spot(self, action, pid):
        """Where an effect, light or explosion action plays: at its interact point, or the middle of its target's
        cells (half way up its floor's room there), or where the strike that set it off struck, else at the player
        who set it off."""
        world = self.game.world
        if action.at == SHOT_SPOT:
            return self.shot_spot
        if action.at == SHOT_ITEM:
            if self.shot_item is None:
                return None
            item = self.game.items.items[self.shot_item]
            return item.entity.x, item.entity.y, item.z + item.entity.size / 2
        interact = self.level.interact_named(action.at) if action.at else None
        if interact is not None:
            return interact.x, interact.y, world.floor_of(interact.span, interact.x, interact.y) + interact.size / 2
        target = self.level.target_named(action.at) if action.at else None
        if target is not None and target.cells:
            x = sum(c[0] for c in target.cells) / len(target.cells) + 0.5
            y = sum(c[1] for c in target.cells) / len(target.cells) + 0.5
            floor = min(target.floor, world.floors - 1)
            low, high = world.floor_of(floor, x, y), world.ceil_of(floor, x, y)
            return x, y, low + max(0.0, high - low) / 2
        state = self.game.players.get(pid)
        return None if state is None else (state.body.x, state.body.y, state.body.z + state.body.height / 2)


def give_throwable(inventory, thrown, amount, take=False):
    """Give `amount` of a Throwable (up to the most that can be carried; 0: as many as can be), or with `take` take
    that many away (never below none; 0: every one)."""
    if not take:
        inventory.add_throwable(thrown, amount if amount > 0 else thrown.max_carry)
        return
    left = inventory.throwables.get(thrown.name, 0) - amount if amount > 0 else 0
    if left > 0:
        inventory.throwables[thrown.name] = left
    else:
        inventory.throwables.pop(thrown.name, None)


def give_ammo(inventory, name, rounds):
    """Ammo for the guns carried that fire ammo type `name` ("": every gun carried): `rounds` more spare rounds of
    it, or with 0 every one of those guns full, its magazine and its spare rounds (as Inventory.refill does)."""
    guns = [s for s in inventory.guns if not s.gun.melee and (not name or s.gun.ammo == name)]
    if rounds > 0:
        for ammo in {name} if name else {s.gun.ammo for s in guns}:
            inventory.add_ammo(ammo, rounds)
        return
    for state in guns:
        state.mag = state.gun.capacity
        inventory.ammo[state.gun.ammo] = max(inventory.ammo.get(state.gun.ammo, 0), state.gun.start_ammo)


def give_item(inventory, name, count):
    """Add `count` of an item to an inventory, or take -count away (never below none)."""
    if count > 0:
        inventory.add_item(name, count)
    elif count < 0 and name in inventory.items:
        left = inventory.items[name] + count
        if left > 0:
            inventory.items[name] = left
        else:
            del inventory.items[name]
