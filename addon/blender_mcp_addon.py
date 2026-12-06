"""Antigravity Blender MCP Add-on.

Runs a lightweight TCP JSON server inside Blender (on a background thread) and
dispatches all `bpy` operations onto Blender's main thread via `bpy.app.timers`.

Compatible with Blender 4.x and 5.x (tested for Blender 5.3.0).
"""

bl_info = {
    "name": "Antigravity Blender MCP",
    "author": "Antigravity MCP",
    "version": (0, 1, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar (N) > Antigravity MCP",
    "description": "Connects Blender to the Antigravity MCP Server over local TCP socket",
    "category": "Interface",
}

import base64
import contextlib
import io
import json
import math
import os
import queue
import socket
import struct
import tempfile
import threading
import time
import traceback
from typing import Any

import bmesh  # type: ignore[import-not-found]
import bpy  # type: ignore[import-not-found]
from mathutils import Euler, Vector  # type: ignore[import-not-found]

HEADER_FORMAT = "!I"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)
MAX_MESSAGE_SIZE = 64 * 1024 * 1024  # 64 MB


# ---------------------------------------------------------------------------
# Framing helpers (matches src/blender_mcp/protocol.py)
# ---------------------------------------------------------------------------

def _encode_message(payload: dict[str, Any]) -> bytes:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(body) > MAX_MESSAGE_SIZE:
        raise ValueError(f"Response exceeds max size ({len(body)} bytes)")
    return struct.pack(HEADER_FORMAT, len(body)) + body


def _recv_exact(sock: socket.socket, num_bytes: int) -> bytes:
    chunks: list[bytes] = []
    remaining = num_bytes
    while remaining > 0:
        chunk = sock.recv(min(remaining, 65536))
        if not chunk:
            raise ConnectionError("Client disconnected before full frame received")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _receive_message(sock: socket.socket) -> dict[str, Any]:
    header = _recv_exact(sock, HEADER_SIZE)
    (length,) = struct.unpack(HEADER_FORMAT, header)
    if length == 0 or length > MAX_MESSAGE_SIZE:
        raise ValueError(f"Invalid frame length: {length}")
    body = _recv_exact(sock, length)
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object")
    return data


def _send_message(sock: socket.socket, payload: dict[str, Any]) -> None:
    sock.sendall(_encode_message(payload))


# ---------------------------------------------------------------------------
# Blender helper utilities
# ---------------------------------------------------------------------------

def _vec_to_list(vec) -> list[float]:
    return [round(float(v), 6) for v in vec]


def _deg_to_rad_tuple(deg_list: list[float]) -> tuple[float, float, float]:
    return (
        math.radians(float(deg_list[0])),
        math.radians(float(deg_list[1])),
        math.radians(float(deg_list[2])),
    )


def _find_view3d_override() -> dict[str, Any] | None:
    wm = bpy.context.window_manager
    if not wm:
        return None
    for window in wm.windows:
        screen = window.screen
        for area in screen.areas:
            if area.type == "VIEW_3D":
                for region in area.regions:
                    if region.type == "WINDOW":
                        return {
                            "window": window,
                            "screen": screen,
                            "area": area,
                            "region": region,
                        }
    return None


def _safe_undo_push(message: str) -> None:
    try:
        bpy.ops.ed.undo_push(message=message)
    except Exception:
        pass


def _resolve_eevee_engine() -> str:
    """Return the valid EEVEE engine identifier for the current Blender version."""
    render_prop = bpy.types.RenderSettings.bl_rna.properties.get("engine")
    if render_prop:
        ids = [item.identifier for item in render_prop.enum_items]
        for candidate in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
            if candidate in ids:
                return candidate
    return "BLENDER_EEVEE"


def _get_principled_bsdf(mat: bpy.types.Material):
    if not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    if not nt:
        return None
    for node in nt.nodes:
        if node.type == "BSDF_PRINCIPLED":
            return node
    # Create one if missing
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    output = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if output is None:
        output = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])
    return bsdf


def _set_bsdf_input(bsdf, names: tuple[str, ...], value: Any) -> bool:
    for name in names:
        inp = bsdf.inputs.get(name)
        if inp is not None:
            inp.default_value = value
            return True
    return False


def _point_object_at(obj: bpy.types.Object, target: list[float]) -> None:
    direction = Vector(target) - obj.location
    if direction.length > 1e-6:
        rot_quat = direction.to_track_quat("-Z", "Y")
        obj.rotation_euler = rot_quat.to_euler()


def _count_orphans() -> dict[str, int]:
    collections = {
        "meshes": bpy.data.meshes,
        "materials": bpy.data.materials,
        "particles": bpy.data.particles,
        "curves": bpy.data.curves,
        "metaballs": bpy.data.metaballs,
        "images": bpy.data.images,
        "lights": bpy.data.lights,
        "cameras": bpy.data.cameras,
    }
    counts = {k: sum(1 for item in col if item.users == 0) for k, col in collections.items()}
    counts["total"] = sum(counts.values())
    return counts


def _remove_data_block_if_unused(data_block: Any) -> bool:
    """Safely remove a single object's own data-block ONLY if nothing else uses it."""
    if data_block is None or getattr(data_block, "users", 1) != 0:
        return False
    for attr in ("meshes", "curves", "lights", "cameras", "metaballs", "lattices", "armatures"):
        collection = getattr(bpy.data, attr, None)
        if collection is None:
            continue
        try:
            if data_block.name in collection and collection[data_block.name] == data_block:
                collection.remove(data_block)
                return True
        except Exception:
            continue
    return False


# ---------------------------------------------------------------------------
# Command Handlers (always executed on Blender's Main Thread)
# ---------------------------------------------------------------------------

def handle_ping(_params: dict[str, Any]) -> dict[str, Any]:
    return {
        "pong": True,
        "blender_version": ".".join(str(v) for v in bpy.app.version),
        "scene": bpy.context.scene.name if bpy.context.scene else None,
        "object_count": len(bpy.data.objects),
    }


def handle_get_scene_info(_params: dict[str, Any]) -> dict[str, Any]:
    scene = bpy.context.scene
    objects = []
    for obj in scene.objects:
        objects.append(
            {
                "name": obj.name,
                "type": obj.type,
                "location": _vec_to_list(obj.location),
                "rotation_deg": [round(math.degrees(a), 4) for a in obj.rotation_euler],
                "scale": _vec_to_list(obj.scale),
                "visible": not obj.hide_viewport,
                "parent": obj.parent.name if obj.parent else None,
            }
        )

    collections = [c.name for c in bpy.data.collections]
    materials = [m.name for m in bpy.data.materials]
    active_obj = bpy.context.view_layer.objects.active

    total_vertices = 0
    total_polygons = 0
    total_hair_strands = 0
    for obj in scene.objects:
        if obj.type == "MESH" and obj.data:
            total_vertices += len(obj.data.vertices)
            total_polygons += len(obj.data.polygons)
        for psys in getattr(obj, "particle_systems", ()):
            ps = psys.settings
            if getattr(ps, "type", None) == "HAIR":
                children = max(1, int(getattr(ps, "rendered_child_count", 0) or 0))
                total_hair_strands += int(ps.count) * children

    orphans = _count_orphans()

    return {
        "scene_name": scene.name,
        "filepath": bpy.data.filepath,
        "is_saved": bpy.data.is_saved,
        "blender_version": ".".join(str(v) for v in bpy.app.version),
        "render_engine": scene.render.engine,
        "resolution": [scene.render.resolution_x, scene.render.resolution_y],
        "frame_current": scene.frame_current,
        "frame_range": [scene.frame_start, scene.frame_end],
        "active_camera": scene.camera.name if scene.camera else None,
        "active_object": active_obj.name if active_obj else None,
        "collections": collections,
        "materials": materials,
        "object_count": len(objects),
        "stats": {
            "total_vertices": total_vertices,
            "total_polygons": total_polygons,
            "total_hair_strands": total_hair_strands,
            "orphan_data_blocks": orphans["total"],
        },
        "objects": objects,
    }


def handle_get_object_info(params: dict[str, Any]) -> dict[str, Any]:
    name = params["name"]
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise ValueError(f"Object '{name}' not found.")

    world_bbox = [
        _vec_to_list(obj.matrix_world @ Vector(corner)) for corner in obj.bound_box
    ]
    xs = [p[0] for p in world_bbox]
    ys = [p[1] for p in world_bbox]
    zs = [p[2] for p in world_bbox]

    info: dict[str, Any] = {
        "name": obj.name,
        "type": obj.type,
        "location": _vec_to_list(obj.location),
        "rotation_deg": [round(math.degrees(a), 4) for a in obj.rotation_euler],
        "scale": _vec_to_list(obj.scale),
        "dimensions": _vec_to_list(obj.dimensions),
        "hide_viewport": obj.hide_viewport,
        "hide_render": obj.hide_render,
        "parent": obj.parent.name if obj.parent else None,
        "children": [c.name for c in obj.children],
        "materials": [slot.material.name for slot in obj.material_slots if slot.material],
        "modifiers": [{"name": m.name, "type": m.type} for m in obj.modifiers],
        "world_bounds": {
            "min": [min(xs), min(ys), min(zs)],
            "max": [max(xs), max(ys), max(zs)],
        },
    }

    if obj.type == "MESH" and obj.data:
        mesh = obj.data
        info["mesh"] = {
            "vertices": len(mesh.vertices),
            "edges": len(mesh.edges),
            "polygons": len(mesh.polygons),
        }
    elif obj.type == "LIGHT" and obj.data:
        light = obj.data
        info["light"] = {
            "light_type": light.type,
            "energy": light.energy,
            "color": _vec_to_list(light.color),
        }
    elif obj.type == "CAMERA" and obj.data:
        cam = obj.data
        info["camera"] = {
            "lens": cam.lens,
            "clip_start": cam.clip_start,
            "clip_end": cam.clip_end,
            "is_active": bpy.context.scene.camera == obj,
        }

    return info


def handle_create_primitive(params: dict[str, Any]) -> dict[str, Any]:
    prim_type = str(params.get("primitive_type", "cube")).lower()
    name = params.get("name")
    location = tuple(float(v) for v in params.get("location", [0.0, 0.0, 0.0]))
    rotation_deg = params.get("rotation", [0.0, 0.0, 0.0])
    rotation_rad = _deg_to_rad_tuple(rotation_deg)
    scale = tuple(float(v) for v in params.get("scale", [1.0, 1.0, 1.0]))
    size = float(params.get("size", 2.0))

    override = _find_view3d_override()
    ctx = bpy.context.temp_override(**override) if override else contextlib.nullcontext()

    with ctx:
        if prim_type == "cube":
            bpy.ops.mesh.primitive_cube_add(size=size, location=location, rotation=rotation_rad)
        elif prim_type in ("sphere", "uv_sphere"):
            bpy.ops.mesh.primitive_uv_sphere_add(
                radius=size / 2.0, location=location, rotation=rotation_rad
            )
        elif prim_type == "ico_sphere":
            bpy.ops.mesh.primitive_ico_sphere_add(
                radius=size / 2.0, location=location, rotation=rotation_rad
            )
        elif prim_type == "cylinder":
            bpy.ops.mesh.primitive_cylinder_add(
                radius=size / 2.0, depth=size, location=location, rotation=rotation_rad
            )
        elif prim_type == "cone":
            bpy.ops.mesh.primitive_cone_add(
                radius1=size / 2.0, depth=size, location=location, rotation=rotation_rad
            )
        elif prim_type == "plane":
            bpy.ops.mesh.primitive_plane_add(size=size, location=location, rotation=rotation_rad)
        elif prim_type == "torus":
            bpy.ops.mesh.primitive_torus_add(
                major_radius=size / 2.0,
                minor_radius=size / 6.0,
                location=location,
                rotation=rotation_rad,
            )
        elif prim_type in ("monkey", "suzanne"):
            bpy.ops.mesh.primitive_monkey_add(size=size, location=location, rotation=rotation_rad)
        elif prim_type == "empty":
            bpy.ops.object.empty_add(type="PLAIN_AXES", location=location, rotation=rotation_rad)
        elif prim_type == "camera":
            bpy.ops.object.camera_add(location=location, rotation=rotation_rad)
        elif prim_type == "light":
            light_type = str(params.get("light_type", "POINT")).upper()
            bpy.ops.object.light_add(type=light_type, location=location, rotation=rotation_rad)
        else:
            raise ValueError(
                f"Unsupported primitive_type '{prim_type}'. Supported: cube, sphere, "
                "ico_sphere, cylinder, cone, plane, torus, monkey, empty, camera, light."
            )

        obj = bpy.context.active_object
        if obj is None:
            raise RuntimeError("Failed to create object.")
        obj.scale = scale
        if name:
            obj.name = name

    _safe_undo_push(f"MCP Create {prim_type}")
    return {
        "name": obj.name,
        "type": obj.type,
        "location": _vec_to_list(obj.location),
        "rotation_deg": [round(math.degrees(a), 4) for a in obj.rotation_euler],
        "scale": _vec_to_list(obj.scale),
    }


def handle_modify_object(params: dict[str, Any]) -> dict[str, Any]:
    name = params["name"]
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise ValueError(f"Object '{name}' not found.")

    if params.get("location") is not None:
        obj.location = tuple(float(v) for v in params["location"])
    if params.get("rotation") is not None:
        obj.rotation_euler = Euler(_deg_to_rad_tuple(params["rotation"]), "XYZ")
    if params.get("scale") is not None:
        obj.scale = tuple(float(v) for v in params["scale"])
    if params.get("hide_viewport") is not None:
        obj.hide_viewport = bool(params["hide_viewport"])
    if params.get("hide_render") is not None:
        obj.hide_render = bool(params["hide_render"])
    if params.get("new_name"):
        obj.name = str(params["new_name"])

    _safe_undo_push(f"MCP Modify {obj.name}")
    return {
        "name": obj.name,
        "location": _vec_to_list(obj.location),
        "rotation_deg": [round(math.degrees(a), 4) for a in obj.rotation_euler],
        "scale": _vec_to_list(obj.scale),
        "hide_viewport": obj.hide_viewport,
        "hide_render": obj.hide_render,
    }


def handle_delete_object(params: dict[str, Any]) -> dict[str, Any]:
    names = params.get("names")
    if names is None:
        names = [params["name"]]
    cleanup_data = bool(params.get("cleanup_data", True))

    deleted: list[str] = []
    missing: list[str] = []
    cleaned_data_blocks = 0
    for name in names:
        obj = bpy.data.objects.get(name)
        if obj is None:
            missing.append(name)
        else:
            obj_data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            deleted.append(name)
            if cleanup_data and _remove_data_block_if_unused(obj_data):
                cleaned_data_blocks += 1

    _safe_undo_push("MCP Delete Object")
    return {
        "deleted": deleted,
        "missing": missing,
        "cleaned_data_blocks": cleaned_data_blocks,
    }


def handle_purge_orphans(_params: dict[str, Any]) -> dict[str, Any]:
    before = _count_orphans()
    removed = 0
    if hasattr(bpy.data, "orphans_purge"):
        try:
            removed = int(
                bpy.data.orphans_purge(
                    do_local_ids=True, do_linked_ids=True, do_recursive=True
                )
            )
        except TypeError:
            removed = int(bpy.data.orphans_purge())
    after = _count_orphans()
    return {
        "purged_count": removed,
        "orphans_before": before,
        "orphans_after": after,
    }


def handle_duplicate_object(params: dict[str, Any]) -> dict[str, Any]:
    name = params["name"]
    src = bpy.data.objects.get(name)
    if src is None:
        raise ValueError(f"Object '{name}' not found.")

    linked = bool(params.get("linked", False))
    new_obj = src.copy()
    if not linked and src.data is not None:
        new_obj.data = src.data.copy()
    if params.get("new_name"):
        new_obj.name = str(params["new_name"])

    # Link to the same collections as source (or scene collection)
    if src.users_collection:
        for col in src.users_collection:
            col.objects.link(new_obj)
    else:
        bpy.context.scene.collection.objects.link(new_obj)

    if params.get("location") is not None:
        new_obj.location = tuple(float(v) for v in params["location"])

    _safe_undo_push(f"MCP Duplicate {name}")
    return {
        "source": name,
        "name": new_obj.name,
        "location": _vec_to_list(new_obj.location),
    }


def handle_set_parent(params: dict[str, Any]) -> dict[str, Any]:
    child_name = params["child_name"]
    parent_name = params.get("parent_name")
    keep_transform = bool(params.get("keep_transform", True))

    child = bpy.data.objects.get(child_name)
    if child is None:
        raise ValueError(f"Child object '{child_name}' not found.")

    world_matrix = child.matrix_world.copy()
    if parent_name is None:
        child.parent = None
    else:
        parent = bpy.data.objects.get(parent_name)
        if parent is None:
            raise ValueError(f"Parent object '{parent_name}' not found.")
        child.parent = parent

    if keep_transform:
        child.matrix_world = world_matrix

    _safe_undo_push(f"MCP Set Parent {child_name}")
    return {
        "child": child.name,
        "parent": child.parent.name if child.parent else None,
    }


def handle_list_materials(_params: dict[str, Any]) -> dict[str, Any]:
    items = []
    for mat in bpy.data.materials:
        entry: dict[str, Any] = {"name": mat.name, "use_nodes": mat.use_nodes}
        if mat.use_nodes and mat.node_tree:
            bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf:
                bc = bsdf.inputs.get("Base Color")
                met = bsdf.inputs.get("Metallic")
                rgh = bsdf.inputs.get("Roughness")
                entry["base_color"] = _vec_to_list(bc.default_value) if bc else None
                entry["metallic"] = round(float(met.default_value), 4) if met else None
                entry["roughness"] = round(float(rgh.default_value), 4) if rgh else None
        items.append(entry)
    return {"count": len(items), "materials": items}


def _apply_material_props(mat: bpy.types.Material, params: dict[str, Any]) -> None:
    bsdf = _get_principled_bsdf(mat)
    if bsdf is None:
        raise RuntimeError(f"Could not access Principled BSDF for material '{mat.name}'.")

    if params.get("base_color") is not None:
        col = [float(c) for c in params["base_color"]]
        if len(col) == 3:
            col.append(1.0)
        _set_bsdf_input(bsdf, ("Base Color",), tuple(col[:4]))

    if params.get("metallic") is not None:
        _set_bsdf_input(bsdf, ("Metallic",), float(params["metallic"]))

    if params.get("roughness") is not None:
        _set_bsdf_input(bsdf, ("Roughness",), float(params["roughness"]))

    if params.get("alpha") is not None:
        _set_bsdf_input(bsdf, ("Alpha",), float(params["alpha"]))

    if params.get("ior") is not None:
        _set_bsdf_input(bsdf, ("IOR",), float(params["ior"]))

    if params.get("emission_color") is not None:
        ec = [float(c) for c in params["emission_color"]]
        if len(ec) == 3:
            ec.append(1.0)
        _set_bsdf_input(bsdf, ("Emission Color", "Emission"), tuple(ec[:4]))

    if params.get("emission_strength") is not None:
        _set_bsdf_input(bsdf, ("Emission Strength",), float(params["emission_strength"]))


def handle_create_material(params: dict[str, Any]) -> dict[str, Any]:
    name = str(params["name"])
    mat = bpy.data.materials.get(name)
    created = False
    if mat is None:
        mat = bpy.data.materials.new(name=name)
        mat.use_nodes = True
        created = True

    _apply_material_props(mat, params)

    assigned_to = None
    object_name = params.get("object_name")
    if object_name:
        obj = bpy.data.objects.get(object_name)
        if obj is None:
            raise ValueError(f"Object '{object_name}' not found.")
        if obj.data is None or not hasattr(obj.data, "materials"):
            raise ValueError(f"Object '{object_name}' does not support materials.")
        if len(obj.data.materials) == 0:
            obj.data.materials.append(mat)
        else:
            obj.data.materials[0] = mat
        assigned_to = obj.name

    _safe_undo_push(f"MCP Material {mat.name}")
    return {"name": mat.name, "created": created, "assigned_to": assigned_to}


def handle_assign_material(params: dict[str, Any]) -> dict[str, Any]:
    object_name = params["object_name"]
    material_name = params["material_name"]
    slot_index = int(params.get("slot_index", 0))

    obj = bpy.data.objects.get(object_name)
    if obj is None:
        raise ValueError(f"Object '{object_name}' not found.")
    mat = bpy.data.materials.get(material_name)
    if mat is None:
        raise ValueError(f"Material '{material_name}' not found.")
    if obj.data is None or not hasattr(obj.data, "materials"):
        raise ValueError(f"Object '{object_name}' does not support materials.")

    if len(obj.data.materials) == 0 or slot_index >= len(obj.data.materials):
        obj.data.materials.append(mat)
    else:
        obj.data.materials[slot_index] = mat

    _safe_undo_push(f"MCP Assign Material {material_name}")
    return {"object": obj.name, "material": mat.name}


def handle_set_material_properties(params: dict[str, Any]) -> dict[str, Any]:
    name = params["name"]
    mat = bpy.data.materials.get(name)
    if mat is None:
        raise ValueError(f"Material '{name}' not found.")
    _apply_material_props(mat, params)
    _safe_undo_push(f"MCP Update Material {mat.name}")
    return {"name": mat.name, "updated": True}


def handle_setup_camera(params: dict[str, Any]) -> dict[str, Any]:
    name = str(params.get("name", "Camera"))
    obj = bpy.data.objects.get(name)
    if obj is None or obj.type != "CAMERA":
        cam_data = bpy.data.cameras.new(name=name)
        obj = bpy.data.objects.new(name=name, object_data=cam_data)
        bpy.context.scene.collection.objects.link(obj)

    if params.get("location") is not None:
        obj.location = tuple(float(v) for v in params["location"])
    if params.get("rotation") is not None:
        obj.rotation_euler = Euler(_deg_to_rad_tuple(params["rotation"]), "XYZ")
    if params.get("target") is not None:
        _point_object_at(obj, params["target"])
    if params.get("lens") is not None:
        obj.data.lens = float(params["lens"])
    if params.get("clip_start") is not None:
        obj.data.clip_start = float(params["clip_start"])
    if params.get("clip_end") is not None:
        obj.data.clip_end = float(params["clip_end"])
    if params.get("set_active", True):
        bpy.context.scene.camera = obj

    _safe_undo_push(f"MCP Setup Camera {obj.name}")
    return {
        "name": obj.name,
        "location": _vec_to_list(obj.location),
        "rotation_deg": [round(math.degrees(a), 4) for a in obj.rotation_euler],
        "lens": obj.data.lens,
        "is_active": bpy.context.scene.camera == obj,
    }


def handle_setup_light(params: dict[str, Any]) -> dict[str, Any]:
    name = str(params.get("name", "Light"))
    light_type = str(params.get("light_type", "AREA")).upper()
    if light_type not in ("POINT", "SUN", "SPOT", "AREA"):
        raise ValueError("light_type must be one of POINT, SUN, SPOT, AREA.")

    obj = bpy.data.objects.get(name)
    if obj is None or obj.type != "LIGHT":
        light_data = bpy.data.lights.new(name=name, type=light_type)
        obj = bpy.data.objects.new(name=name, object_data=light_data)
        bpy.context.scene.collection.objects.link(obj)
    else:
        obj.data.type = light_type

    if params.get("location") is not None:
        obj.location = tuple(float(v) for v in params["location"])
    if params.get("rotation") is not None:
        obj.rotation_euler = Euler(_deg_to_rad_tuple(params["rotation"]), "XYZ")
    if params.get("target") is not None:
        _point_object_at(obj, params["target"])
    if params.get("energy") is not None:
        obj.data.energy = float(params["energy"])
    if params.get("color") is not None:
        col = [float(c) for c in params["color"]]
        obj.data.color = tuple(col[:3])
    if params.get("size") is not None:
        if light_type == "AREA" and hasattr(obj.data, "size"):
            obj.data.size = float(params["size"])
        elif hasattr(obj.data, "shadow_soft_size"):
            obj.data.shadow_soft_size = float(params["size"])

    _safe_undo_push(f"MCP Setup Light {obj.name}")
    return {
        "name": obj.name,
        "light_type": obj.data.type,
        "location": _vec_to_list(obj.location),
        "energy": obj.data.energy,
        "color": _vec_to_list(obj.data.color),
    }


def handle_get_viewport_screenshot(params: dict[str, Any]) -> dict[str, Any]:
    max_size = int(params.get("max_size", 1024))
    override = _find_view3d_override()
    if override is None:
        raise RuntimeError("No 3D Viewport found in the current Blender workspace.")

    tmp_fd, tmp_path = tempfile.mkstemp(prefix="blender_mcp_vp_", suffix=".png")
    os.close(tmp_fd)

    scene = bpy.context.scene
    orig_filepath = scene.render.filepath
    orig_format = scene.render.image_settings.file_format
    orig_res_x = scene.render.resolution_x
    orig_res_y = scene.render.resolution_y
    orig_pct = scene.render.resolution_percentage

    try:
        area = override["area"]
        w = max(1, area.width)
        h = max(1, area.height)
        scale = min(1.0, max_size / max(w, h))
        out_w = max(64, int(w * scale))
        out_h = max(64, int(h * scale))

        scene.render.filepath = tmp_path
        scene.render.image_settings.file_format = "PNG"
        scene.render.resolution_x = out_w
        scene.render.resolution_y = out_h
        scene.render.resolution_percentage = 100

        with bpy.context.temp_override(**override):
            try:
                bpy.ops.render.opengl(write_still=True)
            except Exception:
                bpy.ops.screen.screenshot_area(filepath=tmp_path)

        with open(tmp_path, "rb") as f:
            img_bytes = f.read()

        if not img_bytes:
            raise RuntimeError("Viewport screenshot produced an empty file.")

        return {
            "image_base64": base64.b64encode(img_bytes).decode("ascii"),
            "mime_type": "image/png",
            "width": out_w,
            "height": out_h,
        }
    finally:
        scene.render.filepath = orig_filepath
        scene.render.image_settings.file_format = orig_format
        scene.render.resolution_x = orig_res_x
        scene.render.resolution_y = orig_res_y
        scene.render.resolution_percentage = orig_pct
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def handle_render_scene(params: dict[str, Any]) -> dict[str, Any]:
    scene = bpy.context.scene
    ephemeral = bool(params.get("ephemeral", False))
    image_format = str(params.get("image_format", "JPEG" if ephemeral else "PNG")).upper()
    if image_format not in ("PNG", "JPEG"):
        raise ValueError("image_format must be 'PNG' or 'JPEG'.")
    ext = ".jpg" if image_format == "JPEG" else ".png"
    mime_type = "image/jpeg" if image_format == "JPEG" else "image/png"

    user_output_path = params.get("output_path")
    created_temp_file = False
    if ephemeral and not user_output_path:
        tmp_fd, output_path = tempfile.mkstemp(prefix="blender_mcp_render_", suffix=ext)
        os.close(tmp_fd)
        created_temp_file = True
    elif user_output_path:
        output_path = os.path.abspath(str(user_output_path))
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
    else:
        output_path = os.path.abspath(
            os.path.join(tempfile.gettempdir(), f"blender_mcp_render{ext}")
        )
        os.makedirs(os.path.dirname(output_path), exist_ok=True)

    orig_filepath = scene.render.filepath
    orig_format = scene.render.image_settings.file_format
    orig_quality = getattr(scene.render.image_settings, "quality", 90)
    orig_res_x = scene.render.resolution_x
    orig_res_y = scene.render.resolution_y

    try:
        engine = params.get("engine")
        if engine:
            eng_upper = str(engine).upper()
            if eng_upper in ("EEVEE", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
                scene.render.engine = _resolve_eevee_engine()
            elif eng_upper == "CYCLES":
                scene.render.engine = "CYCLES"
            else:
                scene.render.engine = eng_upper

        if params.get("resolution_x"):
            scene.render.resolution_x = int(params["resolution_x"])
        if params.get("resolution_y"):
            scene.render.resolution_y = int(params["resolution_y"])
        if params.get("samples"):
            samples = int(params["samples"])
            if scene.render.engine == "CYCLES":
                scene.cycles.samples = samples
            elif hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
                scene.eevee.taa_render_samples = samples
        if params.get("camera_name"):
            cam = bpy.data.objects.get(params["camera_name"])
            if cam is None or cam.type != "CAMERA":
                raise ValueError(f"Camera '{params['camera_name']}' not found.")
            scene.camera = cam

        if scene.camera is None:
            raise RuntimeError("No active camera in scene. Create or set a camera first.")

        scene.render.filepath = output_path
        scene.render.image_settings.file_format = image_format
        if image_format == "JPEG" and hasattr(scene.render.image_settings, "quality"):
            scene.render.image_settings.quality = int(params.get("quality", 85))

        bpy.ops.render.render(write_still=True)

        result: dict[str, Any] = {
            "output_path": None if created_temp_file else output_path,
            "ephemeral": created_temp_file,
            "engine": scene.render.engine,
            "format": image_format,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y],
        }
        if (params.get("return_base64", False) or created_temp_file) and os.path.exists(output_path):
            with open(output_path, "rb") as f:
                result["image_base64"] = base64.b64encode(f.read()).decode("ascii")
                result["mime_type"] = mime_type
        return result
    finally:
        scene.render.filepath = orig_filepath
        scene.render.image_settings.file_format = orig_format
        if hasattr(scene.render.image_settings, "quality"):
            scene.render.image_settings.quality = orig_quality
        if created_temp_file:
            scene.render.resolution_x = orig_res_x
            scene.render.resolution_y = orig_res_y
            if os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except OSError:
                    pass


def handle_import_model(params: dict[str, Any]) -> dict[str, Any]:
    filepath = os.path.abspath(str(params["filepath"]))
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"File not found: {filepath}")

    ext = os.path.splitext(filepath)[1].lower()
    before = set(bpy.data.objects.keys())

    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=filepath)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=filepath)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=filepath)
    elif ext == ".stl":
        bpy.ops.wm.stl_import(filepath=filepath)
    else:
        raise ValueError(f"Unsupported import format '{ext}'. Use .glb, .gltf, .fbx, .obj, or .stl.")

    after = set(bpy.data.objects.keys())
    imported = sorted(after - before)
    _safe_undo_push(f"MCP Import {os.path.basename(filepath)}")
    return {"filepath": filepath, "imported_objects": imported}


def handle_export_model(params: dict[str, Any]) -> dict[str, Any]:
    filepath = os.path.abspath(str(params["filepath"]))
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    ext = os.path.splitext(filepath)[1].lower()
    selected_only = bool(params.get("selected_only", False))
    compress = bool(params.get("compress", True))

    object_names = params.get("object_names")
    if object_names:
        bpy.ops.object.select_all(action="DESELECT")
        for name in object_names:
            obj = bpy.data.objects.get(name)
            if obj is None:
                raise ValueError(f"Object '{name}' not found.")
            obj.select_set(True)
        selected_only = True

    draco_used = False
    if ext in (".glb", ".gltf"):
        export_format = "GLB" if ext == ".glb" else "GLTF_SEPARATE"
        export_kwargs: dict[str, Any] = {
            "filepath": filepath,
            "export_format": export_format,
            "use_selection": selected_only,
        }
        if compress:
            try:
                bpy.ops.export_scene.gltf(
                    **export_kwargs,
                    export_draco_mesh_compression_enable=True,
                )
                draco_used = True
            except TypeError:
                bpy.ops.export_scene.gltf(**export_kwargs)
        else:
            bpy.ops.export_scene.gltf(**export_kwargs)
    elif ext == ".fbx":
        bpy.ops.export_scene.fbx(filepath=filepath, use_selection=selected_only)
    elif ext == ".obj":
        bpy.ops.wm.obj_export(filepath=filepath, export_selected_objects=selected_only)
    elif ext == ".stl":
        bpy.ops.wm.stl_export(filepath=filepath, export_selected_objects=selected_only)
    else:
        raise ValueError(f"Unsupported export format '{ext}'. Use .glb, .gltf, .fbx, .obj, or .stl.")

    size_bytes = os.path.getsize(filepath) if os.path.exists(filepath) else 0
    return {
        "filepath": filepath,
        "selected_only": selected_only,
        "draco_compressed": draco_used,
        "size_bytes": size_bytes,
    }


def handle_save_blend(params: dict[str, Any]) -> dict[str, Any]:
    filepath = params.get("filepath") or bpy.data.filepath
    if not filepath:
        raise ValueError("No filepath provided and the current Blender file has never been saved.")
    filepath = os.path.abspath(str(filepath))
    if not filepath.lower().endswith(".blend"):
        filepath += ".blend"
    os.makedirs(os.path.dirname(filepath), exist_ok=True)

    compress = bool(params.get("compress", True))
    purge_before_save = bool(params.get("purge_before_save", False))
    purged = 0
    if purge_before_save:
        purged = handle_purge_orphans({})["purged_count"]

    bpy.ops.wm.save_as_mainfile(filepath=filepath, compress=compress)
    size_bytes = os.path.getsize(filepath) if os.path.exists(filepath) else 0
    return {
        "filepath": filepath,
        "compressed": compress,
        "purged_orphans": purged,
        "size_bytes": size_bytes,
    }


def handle_execute_blender_code(params: dict[str, Any]) -> dict[str, Any]:
    code = str(params["code"])
    push_undo = bool(params.get("push_undo", True))
    auto_purge = bool(params.get("auto_purge", False))

    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    namespace: dict[str, Any] = {
        "bpy": bpy,
        "bmesh": bmesh,
        "math": math,
        "Vector": Vector,
        "Euler": Euler,
        "result": None,
    }

    with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
        exec(compile(code, "<antigravity_mcp>", "exec"), namespace)

    purged = 0
    if auto_purge:
        purged = handle_purge_orphans({})["purged_count"]

    if push_undo:
        _safe_undo_push("MCP Execute Code")

    res_val = namespace.get("result")
    try:
        json.dumps(res_val)
    except TypeError:
        res_val = repr(res_val)

    return {
        "executed": True,
        "stdout": stdout_buf.getvalue(),
        "stderr": stderr_buf.getvalue(),
        "result": res_val,
        "purged_orphans": purged,
    }


COMMAND_HANDLERS = {
    "ping": handle_ping,
    "get_scene_info": handle_get_scene_info,
    "get_object_info": handle_get_object_info,
    "create_primitive": handle_create_primitive,
    "modify_object": handle_modify_object,
    "delete_object": handle_delete_object,
    "purge_orphans": handle_purge_orphans,
    "duplicate_object": handle_duplicate_object,
    "set_parent": handle_set_parent,
    "list_materials": handle_list_materials,
    "create_material": handle_create_material,
    "assign_material": handle_assign_material,
    "set_material_properties": handle_set_material_properties,
    "setup_camera": handle_setup_camera,
    "setup_light": handle_setup_light,
    "get_viewport_screenshot": handle_get_viewport_screenshot,
    "render_scene": handle_render_scene,
    "import_model": handle_import_model,
    "export_model": handle_export_model,
    "save_blend": handle_save_blend,
    "execute_blender_code": handle_execute_blender_code,
}


# ---------------------------------------------------------------------------
# Background TCP Server + Main-Thread Queue Dispatcher
# ---------------------------------------------------------------------------

class BlenderMCPServer:
    def __init__(self) -> None:
        self.host: str = "127.0.0.1"
        self.port: int = 9876
        self.running: bool = False
        self.server_socket: socket.socket | None = None
        self.thread: threading.Thread | None = None
        self.task_queue: queue.Queue = queue.Queue()
        self.last_command: str = "None"
        self.last_command_time: str = "-"
        self.request_count: int = 0

    def start(self, host: str = "127.0.0.1", port: int = 9876) -> None:
        if self.running:
            return
        self.host = host
        self.port = port

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(5)
        sock.settimeout(0.5)

        self.server_socket = sock
        self.running = True

        self.thread = threading.Thread(
            target=self._accept_loop, name="AntigravityMCPServer", daemon=True
        )
        self.thread.start()

        if not bpy.app.timers.is_registered(self._process_queue):
            bpy.app.timers.register(self._process_queue, first_interval=0.03, persistent=True)

        print(f"[Antigravity MCP] Server listening on {self.host}:{self.port}")

    def stop(self) -> None:
        self.running = False
        if self.server_socket is not None:
            try:
                self.server_socket.close()
            except OSError:
                pass
            self.server_socket = None
        if bpy.app.timers.is_registered(self._process_queue):
            bpy.app.timers.unregister(self._process_queue)
        print("[Antigravity MCP] Server stopped.")

    def _accept_loop(self) -> None:
        while self.running and self.server_socket is not None:
            try:
                client_sock, _addr = self.server_socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            client_thread = threading.Thread(
                target=self._handle_client, args=(client_sock,), daemon=True
            )
            client_thread.start()

    def _handle_client(self, client_sock: socket.socket) -> None:
        client_sock.settimeout(60.0)
        try:
            while self.running:
                try:
                    request = _receive_message(client_sock)
                except (ConnectionError, OSError):
                    break
                except Exception as exc:
                    _send_message(
                        client_sock, {"status": "error", "message": f"Invalid request: {exc}"}
                    )
                    break

                done_event = threading.Event()
                box: dict[str, Any] = {}
                self.task_queue.put((request, done_event, box))

                if not done_event.wait(timeout=120.0):
                    response = {
                        "status": "error",
                        "message": "Timed out waiting for Blender main thread.",
                    }
                else:
                    response = box.get(
                        "response",
                        {"status": "error", "message": "Empty response from main thread."},
                    )

                try:
                    _send_message(client_sock, response)
                except OSError:
                    break
        finally:
            try:
                client_sock.close()
            except OSError:
                pass

    def _process_queue(self) -> float | None:
        if not self.running:
            return None

        processed = 0
        while processed < 10:
            try:
                request, done_event, box = self.task_queue.get_nowait()
            except queue.Empty:
                break

            cmd_type = str(request.get("type", ""))
            params = request.get("params") or {}
            self.last_command = cmd_type or "unknown"
            self.last_command_time = time.strftime("%H:%M:%S")
            self.request_count += 1

            handler = COMMAND_HANDLERS.get(cmd_type)
            if handler is None:
                box["response"] = {
                    "status": "error",
                    "message": f"Unknown command: '{cmd_type}'",
                }
            else:
                try:
                    result = handler(params)
                    box["response"] = {"status": "success", "result": result}
                except Exception as exc:
                    box["response"] = {
                        "status": "error",
                        "message": str(exc),
                        "traceback": traceback.format_exc(),
                    }

            done_event.set()
            processed += 1

        if processed > 0:
            _redraw_view3d_panels()

        return 0.03


def _redraw_view3d_panels() -> None:
    wm = bpy.context.window_manager
    if not wm:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


_SERVER = BlenderMCPServer()


# ---------------------------------------------------------------------------
# Blender UI Operators & N-Panel
# ---------------------------------------------------------------------------

class ANTIGRAVITY_OT_start_mcp_server(bpy.types.Operator):
    bl_idname = "antigravity_mcp.start_server"
    bl_label = "Start MCP Server"
    bl_description = "Start the local TCP server for Antigravity MCP"

    def execute(self, context):
        port = context.scene.antigravity_mcp_port
        try:
            _SERVER.start(host="127.0.0.1", port=port)
            self.report({"INFO"}, f"Antigravity MCP listening on 127.0.0.1:{port}")
        except Exception as exc:
            self.report({"ERROR"}, f"Failed to start server: {exc}")
            return {"CANCELLED"}
        return {"FINISHED"}


class ANTIGRAVITY_OT_stop_mcp_server(bpy.types.Operator):
    bl_idname = "antigravity_mcp.stop_server"
    bl_label = "Stop MCP Server"
    bl_description = "Stop the local TCP server for Antigravity MCP"

    def execute(self, context):
        _SERVER.stop()
        self.report({"INFO"}, "Antigravity MCP server stopped")
        return {"FINISHED"}


class ANTIGRAVITY_PT_mcp_panel(bpy.types.Panel):
    bl_label = "Antigravity MCP"
    bl_idname = "ANTIGRAVITY_PT_mcp_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Antigravity MCP"

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        col = layout.column(align=True)
        col.prop(scene, "antigravity_mcp_port", text="Port")

        row = layout.row(align=True)
        if _SERVER.running:
            row.operator("antigravity_mcp.stop_server", text="Stop Server", icon="PAUSE")
        else:
            row.operator("antigravity_mcp.start_server", text="Start Server", icon="PLAY")

        box = layout.box()
        if _SERVER.running:
            box.label(text=f"Status: Running (:{_SERVER.port})", icon="CHECKMARK")
        else:
            box.label(text="Status: Stopped", icon="X")
        box.label(text=f"Requests: {_SERVER.request_count}")
        box.label(text=f"Last Cmd: {_SERVER.last_command}")
        box.label(text=f"Last Time: {_SERVER.last_command_time}")


CLASSES = (
    ANTIGRAVITY_OT_start_mcp_server,
    ANTIGRAVITY_OT_stop_mcp_server,
    ANTIGRAVITY_PT_mcp_panel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.antigravity_mcp_port = bpy.props.IntProperty(
        name="Port",
        description="TCP port for Antigravity MCP Server",
        default=9876,
        min=1024,
        max=65535,
    )


def unregister():
    _SERVER.stop()
    if hasattr(bpy.types.Scene, "antigravity_mcp_port"):
        del bpy.types.Scene.antigravity_mcp_port
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
