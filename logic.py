"""Zombies' triggers: what the map makes happen when something happens. No pygame.

Things that happen are events, plain names: "game_start", "round_start", "used:<interact>" (a player used an interact
point), "picked:<item>" (picked up, or bought, an item: mapfile.pickup_name), "door:<door>" (a door opened),
"counter:<counter>" (a counter changed), "shot:<target>" (a bullet or a swing struck a target, mapfile.Target),
"destroyed:<target>" (a target's health ran out), and any name an "event" action fires. Each of the map's triggers
(mapfile.Trigger) waiting for an event runs its actions, in order, when every one of its conditions holds. Counters
(mapfile.Counter) are numbers kept through a game that actions change and conditions test.

Logic belongs to a zombies.ZombieRound, and works through it: its doors, its enemies, its messages. Events set off by
actions are handled at once (an action can open a door whose opening sets off another trigger), but no deeper than
MAX_DEPTH and no more than MAX_PER_STEP in one step of the game, so triggers that set each other off cannot hang it.
"""
from mapfile import MAX_MONEY, SHOT_ITEM, shot_name

MAX_DEPTH = 16                  # events set off by events set off by ... at most this deep
MAX_PER_STEP = 256              # triggers run in one step of the game at most


class Logic:
    def __init__(self, round_):
        self.round = round_
        self.reset()

    @property
    def game(self):
        return self.round.game

    @property
    def level(self):
        return self.round.game.level

    def reset(self):
        """A new game: the counters at their start, every trigger and interact point ready again."""
        self.counters = {c.name: c.start for c in self.level.counters}
        self.done = set()                       # indices of the once-only triggers that have run
        self.used = set()                       # indices of the once-only interact points that have been used
        self.health = {t.name: t.health for t in self.level.targets}   # each target's health left
        self.destroyed = set()                  # names of the targets destroyed
        self.removed = set()                    # names of the targets whose walls a trigger took out of the map
        for index in getattr(self, "items_removed", ()):        # (the items triggers removed are back)
            if index < len(self.game.items.items):
                self.game.items.items[index].present = True
        self.item_health = {}                   # index of a shootable item (Entities.items) -> its health left
        self.items_destroyed = set()            # indices of the shootable items destroyed
        self.items_removed = set()              # ... and of those a trigger took out of the map
        self.shot_item = None                   # the item whose strike set off the triggers running, or None
        self.depth = 0
        self.ran = 0                            # triggers run this step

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
            return self.round.number >= amount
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
            return index is not None and self.round.doors[index] == (kind == "door_open")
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
                self.round.open_door(index, kind == "open_door", pid)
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
            downed = [self.game.players[p] for p in self.round.downed if p in self.game.players]
            for state in self.who(action, pid):
                if state.alive and not any(state is d for d in downed):
                    stats = state.stats             # (never taken below 1: that would knock them out unseen)
                    stats.health = max(min(1.0, stats.health), min(stats.max_health, stats.health + amount))
        elif kind == "remove_item":
            if self.shot_item is not None:
                self.items_removed.add(self.shot_item)
                self.game.items.items[self.shot_item].present = False
        elif kind == "explode":
            spot = self.spot(action, pid)
            if spot is not None:
                self.game.explode_at(action.blast(), *spot, hurts=action.hurts)
        elif kind == "message":
            if action.who == "everyone" or pid is None:
                self.round.say(action.text)
            else:
                self.game.notes.setdefault(pid, []).append(action.text)
        elif kind in ("effect", "light"):
            spot = self.spot(action, pid)
            if spot is not None and name:
                if kind == "effect":
                    self.game.fx.append((name, *spot, 0.0, 0.0, 1.0))
                else:
                    self.game.flashes.append((name, *spot))
        elif kind == "spawn_enemies":
            self.round.send_enemies(max(0, int(amount)), name)
        elif kind == "next_round":
            self.round.skip_round()
        elif kind == "event":
            self.fire(name, pid)
        elif kind == "win":
            self.round.win(action.text or "You made it!")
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

    def strike(self, name, damage, pid=None, gun=""):
        """A bullet or a swing of player `pid` struck target `name`, for `damage`: fires "shot:<name>" after taking
        the damage off its health (so the triggers it sets off see what is left), and "destroyed:<name>" once the
        health runs out. A destroyed target is struck no more (until repaired)."""
        target = self.level.target_named(name)
        if target is None or name in self.destroyed or name in self.removed or not target.hurt_by(gun):
            return
        if target.health > 0:
            self.health[name] = max(0.0, self.health.get(name, target.health) - max(0.0, damage))
        self.fire(f"shot:{name}", pid)
        if target.health > 0 and self.health[name] <= 0 and name not in self.destroyed:
            self.destroyed.add(name)
            self.fire(f"destroyed:{name}", pid)

    def strike_item(self, index, damage, pid=None, gun=""):
        """A bullet or a swing of player `pid` struck shootable item `index` (of Entities.items), for `damage`: as
        strike does for a target, that copy alone loses the health and is destroyed, firing "shot:<name>" and
        "destroyed:<name>" (mapfile.shot_name), with the triggers knowing which copy it was (shot_item)."""
        item = self.game.items.items[index]
        entity = item.entity
        if (index in self.items_destroyed or not item.present
                or (entity.target_weapons and gun not in entity.target_weapons)):
            return
        if entity.target_health > 0:
            health = self.item_health.get(index, entity.target_health) - max(0.0, damage)
            self.item_health[index] = max(0.0, health)
        before, self.shot_item = self.shot_item, index
        try:
            name = shot_name(entity)
            self.fire(f"shot:{name}", pid)
            if entity.target_health > 0 and self.item_health[index] <= 0 and index not in self.items_destroyed:
                self.items_destroyed.add(index)
                self.fire(f"destroyed:{name}", pid)
        finally:
            self.shot_item = before

    def damage(self, name, amount, pid=None):
        """A trigger takes `amount` off target `name`'s health (destroying it if that runs it out), without it
        counting as shot."""
        target = self.level.target_named(name)
        if target is None or name in self.destroyed or target.health <= 0:
            return
        self.health[name] = max(0.0, self.health.get(name, target.health) - max(0.0, amount))
        if self.health[name] <= 0:
            self.destroyed.add(name)
            self.fire(f"destroyed:{name}", pid)

    def remove(self, name):
        """A trigger takes target `name` out of the map: the walls in its cells are gone for everyone (enemies find
        their way through) until a new game, and it is struck no more."""
        if self.level.target_named(name) is not None and name not in self.removed:
            self.removed.add(name)
            self.round.show_removed()

    def repair(self, name, amount=0.0):
        """A trigger gives target `name` back `amount` of health (0 or less: all of it), up to what it starts with; a
        destroyed one can be shot (and destroyed) again."""
        target = self.level.target_named(name)
        if target is None:
            return
        health = target.health if amount <= 0 else min(target.health, self.health.get(name, 0.0) + amount)
        self.health[name] = health
        if health > 0 or target.health <= 0:
            self.destroyed.discard(name)

    def spot(self, action, pid):
        """Where an effect, light or explosion action plays: at its interact point, or the middle of its target's
        cells (half way up its floor's room there), else at the player who set it off."""
        world = self.game.world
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
