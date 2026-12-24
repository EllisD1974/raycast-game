"""Builds one of the baked sprites' 3D models (bake_sprites.MODELS) in Blender, posed and animated, to look at.

Run:  blender --python blender_model.py                             (opens Blender with the zombie in a new scene)
      blender --python blender_model.py -- --model character3d     (... the player instead)
      blender --python blender_model.py -- --save out.blend         (... and saves it there)

Blender 4.4 or later. Nothing here is read back: the sheet is still made by bake_sprites.py, from the same bones,
boxes and actions, so a change to the model is made there and seen here by running this again.

The model stands on the ground facing -Y (Blender's front view, numpad 1), a box for each of bake_sprites.BONES' boxes
under an empty for each bone. The timeline plays each of its actions in turn, marked with its name: standing,
crouching, walking (a few times through), the zombie's winding up and striking, and the player looking from down to
up. The player's shirt is the magenta
the game recolors for each player. The camera (numpad 0) is the bake's: orthographic, square on,
one sheet tile across. The bake also draws what the model leaves out: the outline, the steps of shading and the
mottled skin.
"""
import math
import os
import sys

import bpy
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
sys.path.insert(0, HERE)
import bake_sprites as model                                # noqa: E402  (its rig needs only numpy)

SCALE = 0.06                                                # meters a sheet pixel is: the figure about 1.8 m tall
FPS = 24
FRAMES = {"standing": 12, "crouching": 12, "walking": 72, "windup": 12, "strike": 8, "looking": 36}   # on the timeline
CYCLES = {"walking": 3}                                     # times through an action in its frames
GAP = 6                                                     # frames between two actions
TO_BLENDER = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))   # the bake's y up, z ahead


def blender(m):
    """A bake_sprites matrix (numpy, y up, facing +z) in Blender's axes (z up, facing -y)."""
    return TO_BLENDER @ Matrix(m.tolist()) @ TO_BLENDER.transposed()


def to_linear(c):
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def palette(source):
    """bake_sprites.Palette, read from assets/`source` through Blender's image loading."""
    image = bpy.data.images.load(os.path.join(model.ASSETS, source), check_existing=True)
    width, height = image.size
    pixels = image.pixels[:]

    def at(view, x, y):
        i = ((height - 1 - y) * width + view * model.TILE + x) * 4
        return tuple(round(v * 255) for v in pixels[i:i + 3])
    colors = model.Palette(None, at=at)
    bpy.data.images.remove(image)
    return colors


def material(name, rgb):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    color = tuple(to_linear(float(c)) for c in rgb) + (1.0,)
    mat.diffuse_color = color                               # (what the viewport's solid shading shows)
    if mat.node_tree is None:                               # (before Blender 5, a material's nodes are asked for)
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = color
        bsdf.inputs["Roughness"].default_value = 1.0
    return mat


def box(name, middle, half, materials, faces=None, parent=None, collection=None):
    """A box mesh object, `half` its half sizes and `middle` its middle (Blender's axes) in `parent`'s space.
    `faces` gives a material index for each side (-x, +x, -y, +y, -z, +z), 0 for all when not given."""
    hx, hy, hz = half
    verts = [((hx if i & 1 else -hx) + middle[0], (hy if i & 2 else -hy) + middle[1],
              (hz if i & 4 else -hz) + middle[2]) for i in range(8)]
    sides = [(0, 4, 6, 2), (1, 3, 7, 5), (0, 1, 5, 4), (2, 6, 7, 3), (0, 2, 3, 1), (4, 5, 7, 6)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], sides)
    for mat in materials:
        mesh.materials.append(mat)
    for polygon, index in zip(mesh.polygons, faces or [0] * 6):
        polygon.material_index = index
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.parent = parent
    collection.objects.link(obj)
    return obj


def empty(name, parent, collection, size=2.0):
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = "PLAIN_AXES"
    obj.empty_display_size = size
    obj.parent = parent
    collection.objects.link(obj)
    return obj


def build(name="zombie3d"):
    scene = bpy.context.scene
    for obj in list(scene.collection.all_objects):           # (a fresh scene: the default cube and the rest go)
        bpy.data.objects.remove(obj, do_unlink=True)
    source, actions, looks = model.MODELS[name]
    collection = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if collection.name not in scene.collection.children:
        scene.collection.children.link(collection)

    colors = palette(source)
    mats = {"shirt": material("shirt", colors.shirt), "trousers": material("trousers", colors.trousers),
            "skin": material("skin", colors.skin[len(colors.skin) // 2]), "hair": material("hair", colors.hair),
            "eyes": material("eyes", colors.eyes)}

    root = empty(name, None, collection, size=1.0)
    root.scale = (SCALE,) * 3
    ground = empty("ground", root, collection)              # carries how far each pose is lifted onto the ground
    bones = {}
    for name, (parent, _pivot, boxes) in model.BONES.items():
        bone = bones[name] = empty(name, bones[parent] if parent else ground, collection)
        bone.rotation_mode = "QUATERNION"
        for i, (middle, half, kind, _part) in enumerate(boxes):
            x, y, z = middle
            where, size = (x, -z, y), (half[0], half[2], half[1])
            label = f"{name}_box" if len(boxes) == 1 else f"{name}_box{i}"
            if kind == "head":                              # hair at the back and on top, the face in front
                box(label, where, size, [mats["skin"], mats["hair"]], faces=[0, 0, 0, 1, 0, 1], parent=bone,
                    collection=collection)
                front = where[1] - size[1]
                for side in (-2.0, 2.0):                    # the eyes (bake_sprites.surface_color's)
                    box(f"{name}_eye{'_l' if side < 0 else '_r'}", (x + side, front - 0.05, y + 1.5),
                        (1.0, 0.05, 1.0), [mats["eyes"]], parent=bone, collection=collection)
            else:
                box(label, where, size, [mats[kind]], parent=bone, collection=collection)

    frame = 1
    scene.timeline_markers.clear()
    sections = [(action, posed) for action, (posed, _pictures) in actions.items()]
    if len(looks) > 1:                                      # standing, looking from all the way down to all the way up
        standing_pose = actions["standing"][0]
        sections.append(("looking", lambda t: model.looking(standing_pose(0.0), min(looks) + t * (max(looks) -
                                                                                                  min(looks)))))
    for action, posed in sections:
        frames = FRAMES[action]
        scene.timeline_markers.new(action, frame=frame)
        cycles = CYCLES.get(action, 1)
        for f in range(frames + 1):
            t = (f / frames * cycles) % 1.0 if cycles > 1 else min(f / frames, 0.999)
            pose = posed(t)
            for name, (_parent, pivot, _boxes) in model.BONES.items():
                bone = bones[name]
                bone.matrix_basis = blender(model.move(*pivot) @ pose.get(name, model.move(0, 0, 0)))
                bone.keyframe_insert("location", frame=frame + f)
                bone.keyframe_insert("rotation_quaternion", frame=frame + f)
            ground.location = (0.0, 0.0, model.ground_lift(pose))
            ground.keyframe_insert("location", frame=frame + f)
        frame += frames + 1 + GAP
    scene.frame_start, scene.frame_end, scene.render.fps = 1, frame - GAP - 1, FPS
    walking = next(m.frame for m in scene.timeline_markers if m.name == "walking")
    scene.frame_set(walking)

    camera_data = bpy.data.cameras.new("bake camera")
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = model.TILE * SCALE
    camera = bpy.data.objects.new("bake camera", camera_data)
    camera.location = (0.0, -10.0, model.TILE / 2 * SCALE)
    camera.rotation_euler = (math.pi / 2, 0.0, 0.0)
    collection.objects.link(camera)
    scene.camera = camera
    scene.render.resolution_x = scene.render.resolution_y = 512

    sun_data = bpy.data.lights.new("sun", "SUN")
    sun = bpy.data.objects.new("sun", sun_data)
    lx, ly, lz = model.LIGHT                                # (toward the light, in the bake's axes)
    sun.rotation_euler = (-(TO_BLENDER.to_3x3() @ Vector((lx, ly, lz)))).to_track_quat("-Z", "Y").to_euler()
    collection.objects.link(sun)

    for window in getattr(bpy.context.window_manager, "windows", []):   # (with Blender's window open)
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                space.shading.type = "SOLID"
                space.shading.color_type = "MATERIAL"
                space.region_3d.view_perspective = "PERSP"
                space.region_3d.view_location = (0.0, 0.0, 0.9)
                space.region_3d.view_distance = 5.0


def main():
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    build(args[args.index("--model") + 1] if "--model" in args else "zombie3d")
    if "--save" in args:
        path = os.path.abspath(args[args.index("--save") + 1])
        bpy.ops.wm.save_as_mainfile(filepath=path)
        print("saved", path)


main()
