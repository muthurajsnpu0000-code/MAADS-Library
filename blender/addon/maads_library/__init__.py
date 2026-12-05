"""MAADS Library for Blender: browse the MAADS cloud library and add buildings to your scene.
Files come from github.com/muthurajsnpu0000-code/MAADS-Library (blender/ folder) and are cached on this computer."""
bl_info = {
    "name": "MAADS Library",
    "author": "MAADS STUDIO",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "3D View > Sidebar (N) > MAADS",
    "description": "Download Bengaluru buildings from the MAADS cloud library",
    "category": "Import-Export",
}

import bpy, json, os, threading, urllib.request
import bpy.utils.previews

RAW = "https://raw.githubusercontent.com/muthurajsnpu0000-code/MAADS-Library/main/"
STATE = {"cat": None, "err": "", "busy": ""}
PREV = None


def cache_dir(*p):
    d = os.path.join(bpy.utils.user_resource("DATAFILES", path="maads_library", create=True), *p)
    os.makedirs(os.path.dirname(d) if p and "." in p[-1] else d, exist_ok=True)
    return d


def fetch(rel, force=False):
    """Download a repo file into the cache (once) and return its local path."""
    dst = cache_dir(*rel.split("/"))
    if force or not os.path.isfile(dst) or os.path.getsize(dst) == 0:
        req = urllib.request.Request(RAW + rel, headers={"User-Agent": "MAADS-Library-Blender"})
        with urllib.request.urlopen(req, timeout=60) as r, open(dst + ".part", "wb") as f:
            f.write(r.read())
        os.replace(dst + ".part", dst)
    return dst


def catalog():
    return STATE["cat"] or {"packs": []}


_KEEP = {}


def pack_items(self, ctx):
    _KEEP["p"] = [(p["id"], p["name"], p.get("licence", "")) for p in catalog()["packs"]] or [("NONE", "Press Refresh", "")]
    return _KEEP["p"]


def building_items(self, ctx):
    p = next((p for p in catalog()["packs"] if p["id"] == ctx.scene.maads_pack), None)
    if not p or PREV is None:
        return [("NONE", "-", "")]
    out = []
    for i, b in enumerate(p["buildings"]):
        key = p["id"] + "/" + b["id"]
        icon = PREV[key].icon_id if key in PREV else 0
        out.append((b["id"], b["id"], b["title"], icon, i))
    _KEEP["b"] = out
    return out


def load_thumbs(p):
    """Download the pack's thumbnails in the background, then show them."""
    def run():
        STATE["busy"] = "Loading thumbnails..."
        for b in p["buildings"]:
            key = p["id"] + "/" + b["id"]
            try:
                f = fetch(b["thumb"])
                if key not in PREV:
                    PREV.load(key, f, "IMAGE")
            except Exception as e:
                STATE["err"] = f"Thumbnail {b['id']}: {e}"
        STATE["busy"] = ""
    threading.Thread(target=run, daemon=True).start()


def on_pack(self, ctx):
    p = next((p for p in catalog()["packs"] if p["id"] == self.maads_pack), None)
    if p:
        load_thumbs(p)


class MAADS_OT_refresh(bpy.types.Operator):
    bl_idname = "maads.refresh"
    bl_label = "Refresh Library"
    bl_description = "Download the latest building list from the MAADS cloud library"

    def execute(self, ctx):
        try:
            with open(fetch("blender/catalog.json", force=True), encoding="utf-8") as f:
                STATE["cat"] = json.load(f)
            STATE["err"] = ""
        except Exception as e:
            STATE["err"] = f"Could not reach the library: {e}"
            self.report({"ERROR"}, STATE["err"])
            return {"CANCELLED"}
        ps = catalog()["packs"]
        if ps:
            if ctx.scene.maads_pack not in [p["id"] for p in ps]:
                ctx.scene.maads_pack = ps[0]["id"]
            on_pack(ctx.scene, ctx)
        self.report({"INFO"}, f"{sum(len(p['buildings']) for p in ps)} buildings in {len(ps)} packs")
        return {"FINISHED"}


def add_building(ctx, p, b, loc):
    blend = fetch(b["file"])
    with bpy.data.libraries.load(blend, link=False) as (src, dst):
        dst.collections = [c for c in src.collections if c.startswith("MAADS_")]
    tex = catalog().get("textures", [])
    for col in dst.collections:
        if col is None:
            continue
        for im in {n.image for o in col.all_objects for s in o.material_slots if s.material and s.material.use_nodes
                   for n in s.material.node_tree.nodes if n.type == "TEX_IMAGE" and n.image}:
            name = os.path.basename(im.filepath.replace("\\", "/"))
            if name in tex and not im.packed_file:
                im.filepath = fetch("blender/textures/" + name)
                im.reload()
        root = ctx.scene.collection
        root.children.link(col)
        for o in col.objects:
            if o.parent is None:
                o.location = o.location + loc
        col["maads_id"] = b["id"]
        col["maads_licence"] = p.get("licence", "")
    return dst.collections


class MAADS_OT_add(bpy.types.Operator):
    bl_idname = "maads.add"
    bl_label = "Add to Scene"
    bl_description = "Download the selected building (first time only) and add it at the 3D cursor"

    def execute(self, ctx):
        p = next((p for p in catalog()["packs"] if p["id"] == ctx.scene.maads_pack), None)
        b = p and next((b for b in p["buildings"] if b["id"] == ctx.scene.maads_building), None)
        if not b:
            self.report({"ERROR"}, "Press Refresh and pick a building first")
            return {"CANCELLED"}
        try:
            add_building(ctx, p, b, ctx.scene.cursor.location.copy())
        except Exception as e:
            self.report({"ERROR"}, f"Download failed: {e}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Added {b['title']}")
        return {"FINISHED"}


class MAADS_OT_add_row(bpy.types.Operator):
    bl_idname = "maads.add_row"
    bl_label = "Add Whole Pack as a Row"
    bl_description = "Download every building in this pack and line them up along X from the 3D cursor"

    def execute(self, ctx):
        p = next((p for p in catalog()["packs"] if p["id"] == ctx.scene.maads_pack), None)
        if not p:
            return {"CANCELLED"}
        x = 0.0
        wm = ctx.window_manager
        wm.progress_begin(0, len(p["buildings"]))
        for i, b in enumerate(p["buildings"]):
            w = b.get("size_m", [10, 10, 10])[0]
            loc = ctx.scene.cursor.location.copy()
            loc.x += x + w / 2
            try:
                add_building(ctx, p, b, loc)
            except Exception as e:
                self.report({"WARNING"}, f"{b['id']}: {e}")
            x += w + 0.5
            wm.progress_update(i)
        wm.progress_end()
        return {"FINISHED"}


class MAADS_PT_panel(bpy.types.Panel):
    bl_label = "MAADS Library"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MAADS"

    def draw(self, ctx):
        l = self.layout
        l.operator("maads.refresh", icon="FILE_REFRESH")
        if STATE["err"]:
            l.label(text=STATE["err"], icon="ERROR")
        if not STATE["cat"]:
            l.label(text="Press Refresh to load the library")
            return
        l.prop(ctx.scene, "maads_pack", text="")
        p = next((p for p in catalog()["packs"] if p["id"] == ctx.scene.maads_pack), None)
        if not p:
            return
        l.template_icon_view(ctx.scene, "maads_building", show_labels=True, scale=8, scale_popup=6)
        b = next((b for b in p["buildings"] if b["id"] == ctx.scene.maads_building), None)
        if b:
            l.label(text=b["title"])
            s = b.get("size_m")
            if s:
                l.label(text=f"{s[0]:.1f} x {s[1]:.1f} m, {s[2]:.1f} m tall")
        if STATE["busy"]:
            l.label(text=STATE["busy"], icon="TIME")
        l.operator("maads.add", icon="ADD")
        l.operator("maads.add_row", icon="MOD_ARRAY")
        l.label(text="Licence: " + p.get("licence", ""), icon="INFO")


CLASSES = (MAADS_OT_refresh, MAADS_OT_add, MAADS_OT_add_row, MAADS_PT_panel)


def _redraw():
    for w in bpy.context.window_manager.windows:
        for a in w.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    return 1.0 if STATE["busy"] else 2.0


def register():
    global PREV
    PREV = bpy.utils.previews.new()
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.maads_pack = bpy.props.EnumProperty(name="Pack", items=pack_items, update=on_pack)
    bpy.types.Scene.maads_building = bpy.props.EnumProperty(name="Building", items=building_items)
    bpy.app.timers.register(_redraw, persistent=True)


def unregister():
    global PREV
    if bpy.app.timers.is_registered(_redraw):
        bpy.app.timers.unregister(_redraw)
    del bpy.types.Scene.maads_building
    del bpy.types.Scene.maads_pack
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
    bpy.utils.previews.remove(PREV)
    PREV = None
