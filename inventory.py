"""The player's inventory: things picked up and kept, and the guns they can equip and fire.

No pygame. main.py feeds it the trigger and reload buttons each frame and turns what it reports into
projectiles (projectiles.py) and HUD text (hud.py).
"""
from dataclasses import dataclass, field

from mapfile import Gun


@dataclass
class GunState:
    """One gun the player owns: its definition, its magazine and its timers. Spare rounds are not
    kept here: they are the inventory's pool for the gun's ammo type, shared by every gun that uses it."""
    gun: Gun
    mag: int = 0                 # rounds ready to fire
    cooldown: float = 0.0        # seconds until the next shot is allowed
    reload_left: float = 0.0     # seconds left of a reload in progress (0 when not reloading)
    trigger_was_down: bool = False
    powered: bool = False        # punched by the mo-powa-baby o punch (`gun` is then the map's gun's Gun.powered())
    powa_boosts: tuple = ()      # ... the boosts of the levels it was taken up beyond the first (Gun.powered)
    powa_tint: tuple = None      # ... the (r, g, b) its pictures turn toward at its level (None: the purple)
    powa_glow: str = ""          # ... the glow its level names (mapfile.PunchLevel.glow; "": the gun's mo-powa glow)
    glow: object = None          # ... and the mapfile.Glow it has then (None: none)
    inventory: object = field(default=None, repr=False)      # whose pool of spare rounds this draws on

    @property
    def reserve(self):
        """Spare rounds of this gun's ammo type (shared with other guns of the type)."""
        return 0 if self.inventory is None else self.inventory.ammo.get(self.gun.ammo, 0)

    @reserve.setter
    def reserve(self, rounds):
        if self.inventory is not None:
            self.inventory.ammo[self.gun.ammo] = max(0, int(rounds))

    @property
    def reloading(self):
        return self.reload_left > 0.0

    @property
    def powa_level(self):
        """How many times the mo-powa-baby o punch punched it (0: never)."""
        return len(self.powa_boosts) + 1 if self.powered else 0


@dataclass
class Inventory:
    items: dict = field(default_factory=dict)       # name -> how many
    guns: list = field(default_factory=list)         # GunState, in the order they were picked up
    equipped: int = None                             # index in `guns` of the gun in the player's hands
    ammo: dict = field(default_factory=dict)         # spare rounds per ammo type name (shared by guns)
    throwables: dict = field(default_factory=dict)   # throwable name -> how many carried (in the order picked up)
    throwable: str = ""                              # the one the throw key throws ("": the first carried)
    throw_wait: float = 0.0                          # seconds until another can be thrown

    # ------------------------------------------------------------------ what is carried

    def add_item(self, name, count=1):
        name = (name or "Item").strip() or "Item"
        self.items[name] = self.items.get(name, 0) + max(0, int(count))
        return self.items[name]

    def count(self, name):
        return self.items.get(name, 0)

    def find_gun(self, name):
        for state in self.guns:
            if state.gun.name == name:
                return state
        return None

    def refill(self):
        """Fresh ammo for the guns already carried (a new bomb defusal round): every magazine full, no reload
        under way, and each ammo type's spare rounds back to what a gun of that type comes with (the most of them
        when several guns share the type)."""
        spare = {}
        for state in self.guns:
            state.mag, state.reload_left, state.cooldown = state.gun.capacity, 0.0, 0.0
            if state.gun.melee:
                continue                             # (a melee weapon takes no ammunition)
            spare[state.gun.ammo] = max(spare.get(state.gun.ammo, 0), state.gun.start_ammo)
        self.ammo.update(spare)

    def top_up(self):
        """The max ammo power-up: each ammo type of the guns carried gets back to at least the spare rounds a gun of
        that type comes with (the most of them when several guns share the type). The magazines stay as they are."""
        for state in self.guns:
            if not state.gun.melee:
                self.ammo[state.gun.ammo] = max(self.ammo.get(state.gun.ammo, 0), state.gun.start_ammo)

    def give_gun(self, gun):
        """Pick up a gun. A new one comes loaded, with its starting spare rounds added to its ammo type's
        pool, and is equipped if nothing is; one already owned just adds the starting rounds again. A melee weapon
        brings no rounds."""
        rounds = 0 if gun.melee else gun.start_ammo
        state = self.find_gun(gun.name)
        if state is not None:
            self.add_ammo(gun.ammo, rounds)
            return state
        state = GunState(gun, mag=gun.capacity, inventory=self)
        self.add_ammo(gun.ammo, rounds)
        self.guns.append(state)
        if self.equipped is None:
            self.equipped = len(self.guns) - 1
        return state

    def punch(self, glow=None, base=None, step=None):
        """The mo-powa-baby o punch: the gun in the player's hands becomes its powered self, with a full magazine and
        at least its (boosted) spare rounds, glowing with `glow` (a mapfile.Glow: the map's Level.glow_for the gun;
        None for none). A gun already punched goes up to the next level, `step` (a mapfile.PunchLevel: its boost
        and look; `glow` is then its glow, or None to keep the one it has), and `base` is the map's gun it was
        (its stats before any punch). Returns its GunState, or None with no gun out, or one already punched and no
        step or base."""
        state = self.current()
        if state is None or (state.powered and (step is None or base is None)):
            return None
        if state.powered:
            state.powa_boosts += (step.boost,)
            state.gun = base.powered(state.powa_boosts)
            state.powa_tint, state.powa_glow = step.tint, step.glow or state.powa_glow
            state.glow = glow or state.glow
        else:
            state.gun, state.powered, state.glow = state.gun.powered(), True, glow
        state.mag, state.reload_left, state.cooldown = state.gun.capacity, 0.0, 0.0
        if not state.gun.melee:
            state.reserve = max(state.reserve, state.gun.start_ammo)
        return state

    def take_gun(self, name):
        """Take away the gun called `name` (out of the player's hands if it was there; its ammo type's spare rounds
        stay). Returns whether they had it."""
        state = self.find_gun(name)
        if state is None:
            return False
        index = self.guns.index(state)
        del self.guns[index]
        if self.equipped is not None and self.equipped >= index:
            self.equipped = None if self.equipped == index else self.equipped - 1
        return True

    def add_ammo(self, ammo_name, rounds):
        """Spare rounds of an ammo type, usable by every gun that fires it, whether the player has one yet or
        not. Returns whether they have a gun that uses it."""
        self.ammo[ammo_name] = self.ammo.get(ammo_name, 0) + max(0, int(rounds))
        return any(state.gun.ammo == ammo_name for state in self.guns)

    # ------------------------------------------------------------------ throwables

    def add_throwable(self, throwable, count=1):
        """Pick up `count` of a Throwable (a mapfile.Throwable), up to the most of it that can be carried. Returns how
        many were taken."""
        have = self.throwables.get(throwable.name, 0)
        take = max(0, min(int(count), throwable.max_carry - have))
        if take:
            self.throwables[throwable.name] = have + take
        return take

    def selected_throwable(self):
        """The name of the throwable the throw key throws: the one chosen, else the first carried ("" for none)."""
        if self.throwables.get(self.throwable, 0) > 0:
            return self.throwable
        return next((name for name, count in self.throwables.items() if count > 0), "")

    def next_throwable(self):
        """Choose the next throwable carried (round and round) for the throw key."""
        names = [name for name, count in self.throwables.items() if count > 0]
        if names:
            here = self.selected_throwable()
            self.throwable = names[(names.index(here) + 1) % len(names)]

    def take_throwable(self, delay):
        """Throw one of the chosen throwable, if there is one and the last throw was long enough ago: one fewer is
        carried and the next waits `delay` seconds. Returns its name, or "" when nothing is thrown."""
        name = self.selected_throwable()
        if not name or self.throw_wait > 0.0:
            return ""
        self.throwables[name] -= 1
        if self.throwables[name] <= 0:
            del self.throwables[name]
        self.throwable = name if name in self.throwables else self.selected_throwable()
        self.throw_wait = delay
        return name

    # ------------------------------------------------------------------ the gun in hand

    def current(self):
        if self.equipped is None or not 0 <= self.equipped < len(self.guns):
            return None
        return self.guns[self.equipped]

    def equip(self, index):
        """Take out the gun in slot `index` (0 based); asking for the one already out puts it away.
        Switching cancels a reload. Returns True if the slot exists."""
        if not 0 <= index < len(self.guns):
            return False
        current = self.current()
        if current is not None:
            current.reload_left = 0.0
            current.trigger_was_down = False
        self.equipped = None if self.equipped == index else index
        return True

    def cycle(self, step):
        """Wheel through the guns (and the empty hands) one slot at a time."""
        if not self.guns:
            return
        order = [None] + list(range(len(self.guns)))
        here = order.index(self.equipped) if self.equipped in order else 0
        nxt = order[(here + step) % len(order)]
        current = self.current()
        if current is not None:
            current.reload_left = 0.0
        self.equipped = nxt

    def start_reload(self):
        state = self.current()
        if state is None or state.reloading or state.gun.melee:
            return False
        if state.mag >= state.gun.capacity or state.reserve <= 0:
            return False
        state.reload_left = max(state.gun.reload_time, 1e-6)
        return True

    def update(self, dt, trigger, reload_pressed=False, rate=1.0, reload_rate=1.0):
        """Advance dt seconds. `trigger` is whether the fire button is held. Returns the list of Gun
        definitions fired this tick (one per round or swing; usually zero or one). A melee weapon swings at its
        fire rate and never runs out. `rate` multiplies every gun's fire rate (the double tap perk), `reload_rate`
        how fast it reloads (the fast hands perk)."""
        fired = []
        self.throw_wait = max(0.0, self.throw_wait - dt)
        for state in self.guns:                      # guns in the bag still count down their timers
            state.cooldown = max(0.0, state.cooldown - dt)
        state = self.current()
        if state is None:
            return fired
        gun = state.gun
        if state.reloading:
            state.reload_left -= dt * reload_rate
            if state.reload_left <= 0.0:
                state.reload_left = 0.0
                take = min(gun.capacity - state.mag, state.reserve)
                state.mag += take
                state.reserve -= take
            state.trigger_was_down = trigger
            return fired
        if reload_pressed:
            self.start_reload()
            state.trigger_was_down = trigger
            return fired
        wants = trigger and (gun.mode == "auto" or not state.trigger_was_down)
        state.trigger_was_down = trigger
        if wants and state.cooldown <= 0.0:
            if gun.melee:
                state.cooldown = 1.0 / (gun.fire_rate * rate)
                fired.append(gun)
            elif state.mag > 0:
                state.mag -= 1
                state.cooldown = 1.0 / (gun.fire_rate * rate)
                fired.append(gun)
                if state.mag == 0 or gun.mode == "single":
                    self.start_reload()              # a single shot gun reloads after every round
            else:
                self.start_reload()                  # pulling the trigger on an empty gun reloads it
        return fired
