"""The map editor's Rail tool: thin walls (railings, fences, glass screens: mapfile.RailKind and Rail, rails.py) drawn
along the lines between cells. RailEditor is mixed into map_editor.Editor and works through the editor's own pieces
(the Details pane's Fields, begin_edit for undo, say, the map's drawing helpers).

Dragging from one point where cell corners meet to another lays a straight line of pieces between them (along x or
along y, whichever the drag is longer along) of the railing type picked in the Details pane, on the floor being
edited; right-dragging takes the pieces there off. A click on a piece picks its type. The Details pane lists the types
(and adds one) above the picked type's settings: its pictures (left end, right end, middle ones), height and whether
bullets pass it."""
import math

import pygame

from details import Field
from mapfile import MAX_NAME, MAX_RAIL_KINDS, MAX_RAIL_MIDDLES, MAX_RAILS, RAIL_HEIGHT, Rail, RailKind, rail_fits, \
    unique_thing_name

RAIL_COLOR, RAIL_PICKED, RAIL_REMOVE = (230, 150, 60), (255, 205, 60), (230, 60, 60)
CLICK_REACH = 0.3                               # how near (in cells) a click must be to a piece's line to pick it


def rail_line(a, b):
    """The edges (x, y, side) of the straight line of pieces from map point a to map point b: along x when the drag
    went further that way, else along y (from a's row or column)."""
    (ax, ay), (bx, by) = a, b
    if abs(bx - ax) >= abs(by - ay):
        return [(x, ay, "h") for x in range(min(ax, bx), max(ax, bx))]
    return [(ax, y, "v") for y in range(min(ay, by), max(ay, by))]


class RailEditor:
    """The Rail tool (see the module's description)."""

    def init_rail_editor(self):
        self.rail_kind_pick = ""                # the railing type placed, and edited in the Details pane
        self.rail_drag = None                   # (start point, current point, taking off) while dragging

    def rail_pane_active(self):
        return self.tool == "rail" and not self.section_open()

    def picked_rail_kind(self):
        found = self.level.rail_kind_named(self.rail_kind_pick)
        if found is None and self.level.rail_kinds:
            found = self.level.rail_kinds[0]
            self.rail_kind_pick = found.name
        return found

    # ---------------------------------------------------------------- on the map

    def grid_point(self, pos):
        """The point where cell corners meet nearest the screen position `pos`."""
        x, y = self.map_point(pos)
        return (max(0, min(self.level.width, round(x))), max(0, min(self.level.height, round(y))))

    def rail_press(self, pos, button):
        point = self.grid_point(pos)
        self.rail_drag = (point, point, button == 3)
        self.field_edit = self.menu_open = None

    def rail_move(self, pos):
        if self.rail_drag is not None:
            self.rail_drag = (self.rail_drag[0], self.grid_point(pos), self.rail_drag[2])

    def finish_rail_drag(self, pos):
        """The Rail tool's drag let go: lay the line of pieces (or take it off); a click picks the type of the piece
        it is on."""
        a, b, taking = self.rail_drag
        self.rail_drag = None
        level = self.level
        if a == b:
            found = self.rail_near(self.map_point(pos))
            if found is not None:
                if taking:
                    self.begin_edit()
                    del level.rails[found]
                else:
                    self.rail_kind_pick = level.rails[found].kind
                    self.field_edit = self.menu_open = None
            return
        edges = [e for e in rail_line(a, b) if rail_fits(level, Rail(*e))]
        if taking:
            gone = [i for i, r in enumerate(level.rails) if r.floor == self.floor and (r.x, r.y, r.side) in edges]
            if gone:
                self.begin_edit()
                level.rails = [r for i, r in enumerate(level.rails) if i not in set(gone)]
                self.say(f"Took off {len(gone)} piece{'s' if len(gone) != 1 else ''}")
            return
        kind = self.picked_rail_kind()
        self.begin_edit()
        if kind is None:                                # (the first railing: a type to start with)
            kind = RailKind()
            level.rail_kinds.append(kind)
            self.rail_kind_pick = kind.name
        placed = 0
        for x, y, side in edges:
            found = level.rail_at(x, y, side, self.floor)
            if found is not None:
                level.rails[found].kind = kind.name
            elif len(level.rails) < MAX_RAILS:
                level.rails.append(Rail(x, y, side, self.floor, kind.name))
                placed += 1
        if len(level.rails) >= MAX_RAILS:
            self.say(f"A map has at most {MAX_RAILS} railing pieces")
        else:
            self.say(f"{kind.name}: {len(edges)} piece{'s' if len(edges) != 1 else ''}; set it up in the Details pane")

    def rail_near(self, point):
        """The index of the piece on the floor being edited whose line passes nearest the map point (within
        CLICK_REACH), or None."""
        px, py = point
        best = None
        for i, rail in enumerate(self.level.rails):
            if rail.floor != self.floor:
                continue
            (ax, ay), (bx, by) = rail.ends()
            gap = math.hypot(px - min(max(px, ax), bx), py - min(max(py, ay), by))
            if gap <= CLICK_REACH and (best is None or gap < best[0]):
                best = (gap, i)
        return None if best is None else best[1]

    def draw_rails(self, screen):
        """The pieces on the floor being edited, as thick lines along their edges (the picked type's brighter), and
        the line being dragged."""
        origin = self.cell_rect(0, 0)
        z = self.zoom

        def point(p):
            return origin.x + p[0] * z, origin.y + p[1] * z
        thick = max(3, int(z * 0.12))
        for rail in self.level.rails:
            if rail.floor != self.floor:
                continue
            a, b = rail.ends()
            color = RAIL_PICKED if rail.kind == self.rail_kind_pick and self.tool == "rail" else RAIL_COLOR
            pygame.draw.line(screen, color, point(a), point(b), thick)
        if self.rail_drag is not None:
            a, b, taking = self.rail_drag
            for x, y, side in rail_line(a, b):
                ends = Rail(x, y, side).ends()
                pygame.draw.line(screen, RAIL_REMOVE if taking else (255, 255, 255), point(ends[0]), point(ends[1]),
                                 max(2, thick - 1))
        if self.tool == "rail" and self.map_area().collidepoint(self.mouse):
            pygame.draw.circle(screen, RAIL_PICKED, point(self.grid_point(self.mouse)), max(3, thick))

    # ---------------------------------------------------------------- the Details pane

    def rail_fields(self):
        """The Rail tool's pane: the types to place, then the picked one's settings."""
        level = self.level
        kind = self.picked_rail_kind()

        def pick(name):
            return lambda: setattr(self, "rail_kind_pick", name)
        fields = [Field("rail_palette", "Railing types", "header", None, None)]
        for i, k in enumerate(level.rail_kinds):
            fields.append(Field(f"rail_pick_{i}", k.name, "button", (lambda n=k.name: self.rail_kind_pick == n), None,
                                action=pick(k.name), icon=k.left))
        if len(level.rail_kinds) < MAX_RAIL_KINDS:
            fields.append(Field("rail_add", "Add type", "button", None, None, action=self.add_rail_kind,
                                text_override="+ New railing type"))
        if kind is None:
            fields.append(Field("rail_none", "Types", "info", (lambda: "none yet: drag on the map to start one"), None))
            return fields

        def field(name, label, kind_, **options):
            return Field(name, label, kind_, (lambda n=name: getattr(kind, n)),
                         (lambda v, n=name: self.set_rail_kind(n, v)), **options)
        pieces = sum(1 for r in level.rails if r.kind == kind.name)
        fields += [Field("rail_settings", f"{kind.name} ({pieces} piece{'s' if pieces != 1 else ''})", "header",
                         None, None),
                   field("name", "Name", "text"),
                   field("height", "Height", "num", step=0.1, low=RAIL_HEIGHT[0], high=RAIL_HEIGHT[1]),
                   field("shoot_through", "Bullets", "enum", choices=(False, True),
                         labels={False: "Stopped by it", True: "Pass through it"}),
                   Field("rail_left", "Left end", "tile", (lambda: kind.left), (lambda v: self.set_rail_kind("left", v)),
                         low=0, high=len(self.tiles) - 1),
                   Field("rail_right", "Right end", "tile", (lambda: kind.right),
                         (lambda v: self.set_rail_kind("right", v)), low=0, high=len(self.tiles) - 1)]
        for i in range(len(kind.middle)):
            fields.append(Field(f"rail_mid{i}", f"Middle {i + 1}", "tile", (lambda i=i: kind.middle[i]),
                                (lambda v, i=i: self.set_rail_middle(i, v)), low=0, high=len(self.tiles) - 1))
        if len(kind.middle) < MAX_RAIL_MIDDLES:
            fields.append(Field("rail_mid_add", "Add middle", "button", None, None, action=self.add_rail_middle,
                                text_override="+ Another middle picture"))
        if len(kind.middle) > 1:
            fields.append(Field("rail_mid_remove", "Remove middle", "button", None, None,
                                action=self.remove_rail_middle, text_override="- The last middle picture"))
        return fields

    def rail_text(self):
        return "Railings", ("Drag between the points where cells", "meet to lay a railing of the picked",
                            "type; right-drag (or right-click a", "piece) takes it off; click one to pick",
                            "its type. Click a picture row, then", "an atlas tile. Pieces that touch end",
                            "to end (round corners too) are one", "railing: its ends show the end",
                            "pictures, the rest the middle ones.")

    def add_rail_kind(self):
        if len(self.level.rail_kinds) >= MAX_RAIL_KINDS:
            return
        self.begin_edit()
        taken = {k.name for k in self.level.rail_kinds}
        base = self.picked_rail_kind()
        kind = base.clone() if base is not None else RailKind()
        kind.name = "Railing" if "Railing" not in taken else unique_thing_name("Railing", taken)
        self.level.rail_kinds.append(kind)
        self.rail_kind_pick = kind.name
        self.say(f"{kind.name}: picked to place; drag on the map to lay it")

    def set_rail_kind(self, name, value):
        kind = self.picked_rail_kind()
        if kind is None:
            return
        if name == "name":
            taken = {k.name for k in self.level.rail_kinds if k is not kind}
            value = str(value).strip()[:MAX_NAME] or "Railing"
            value = value if value not in taken else unique_thing_name(value, taken)
        elif name in ("left", "right"):
            value = max(0, min(len(self.tiles) - 1, int(value)))
        elif name == "height":
            value = max(RAIL_HEIGHT[0], min(RAIL_HEIGHT[1], float(value)))
        if getattr(kind, name) == value:
            return
        self.begin_edit()
        kind = self.picked_rail_kind()
        if name == "name":
            for rail in self.level.rails:
                if rail.kind == kind.name:
                    rail.kind = value
            self.rail_kind_pick = value
        setattr(kind, name, value)

    def set_rail_middle(self, index, value):
        kind = self.picked_rail_kind()
        if kind is None or not 0 <= index < len(kind.middle):
            return
        value = max(0, min(len(self.tiles) - 1, int(value)))
        if kind.middle[index] != value:
            self.set_rail_kind("middle", kind.middle[:index] + (value,) + kind.middle[index + 1:])

    def add_rail_middle(self):
        kind = self.picked_rail_kind()
        if kind is not None and len(kind.middle) < MAX_RAIL_MIDDLES:
            self.set_rail_kind("middle", kind.middle + (kind.middle[-1],))
            self.tile_target = f"rail_mid{len(kind.middle) - 1}"
            self.say(f"Middle picture {len(kind.middle)}: click an atlas tile for it")

    def remove_rail_middle(self):
        kind = self.picked_rail_kind()
        if kind is not None and len(kind.middle) > 1:
            self.set_rail_kind("middle", kind.middle[:-1])

    def rail_atlas_pick(self, tile):
        """An atlas tile was clicked with the Rail tool's pane open: it becomes the picture of the row last clicked
        (left end unless another was)."""
        kind = self.picked_rail_kind()
        if kind is None:
            self.say("Lay a railing first (drag on the map), then pick its pictures")
            return
        target = self.tile_target
        if target.startswith("rail_mid") and target[8:].isdigit():
            self.set_rail_middle(int(target[8:]), tile)
            self.say(f"{kind.name} middle {int(target[8:]) + 1}: tile {tile + 1}")
        elif target == "rail_right":
            self.set_rail_kind("right", tile)
            self.say(f"{kind.name} right end: tile {tile + 1}")
        else:
            self.set_rail_kind("left", tile)
            self.say(f"{kind.name} left end: tile {tile + 1}")

    def delete_rail_kind(self):
        """Delete the picked railing type and every piece of it."""
        kind = self.picked_rail_kind()
        if kind is None:
            return
        self.begin_edit()
        self.level.rails = [r for r in self.level.rails if r.kind != kind.name]
        self.level.rail_kinds = [k for k in self.level.rail_kinds if k.name != kind.name]
        self.rail_kind_pick = ""
        self.say(f"Deleted the railing type {kind.name} and its pieces")
