"""Antigravity Blender MCP Server (MCPServer over Stdio)."""

from __future__ import annotations

import base64
import json
from typing import Any

from mcp.server.mcpserver import Image, MCPServer

from blender_mcp.client import BlenderSocketClient

mcp = MCPServer(
    "blender-mcp",
    instructions=(
        "Control a live Blender instance over local TCP socket. "
        "Use get_scene_info and get_viewport_screenshot (or render_preview) to inspect the scene "
        "without leaving temporary images on disk. For complex procedural geometry, modifiers, "
        "or animation, use execute_blender_code. "
        "Memory & disk hygiene: prefer linked=True on duplicate_object for repeated assets, "
        "keep viewport hair strand counts modest (e.g. <= 30,000 viewport strands), "
        "use purge_orphans after heavy rebuilds, and keep compress=True on save_blend/export_model."
    ),
)

_client = BlenderSocketClient()


def _format_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# MCP Resources
# ---------------------------------------------------------------------------

@mcp.resource("blender://scene/info")
def resource_scene_info() -> str:
    """Live JSON summary of the active Blender scene."""
    return _format_json(_client.send_command("get_scene_info"))


# ---------------------------------------------------------------------------
# Scene & Inspection Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def ping_blender() -> str:
    """Check connectivity to Blender and return Blender version and active scene info."""
    return _format_json(_client.send_command("ping"))


@mcp.tool()
def get_scene_info() -> str:
    """Get a summary of the current Blender scene, objects, collections, materials, and render settings."""
    return _format_json(_client.send_command("get_scene_info"))


@mcp.tool()
def get_object_info(name: str) -> str:
    """Get detailed information about a specific Blender object by name (transform, bounds, mesh, materials, modifiers)."""
    return _format_json(_client.send_command("get_object_info", {"name": name}))


@mcp.tool()
def get_viewport_screenshot(max_size: int = 1024) -> Image:
    """Capture a PNG screenshot of Blender's active 3D Viewport so you can visually inspect the scene."""
    res = _client.send_command("get_viewport_screenshot", {"max_size": max_size})
    img_bytes = base64.b64decode(res["image_base64"])
    return Image(data=img_bytes, format="png")


# ---------------------------------------------------------------------------
# Object & Transform Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def create_primitive(
    primitive_type: str = "cube",
    name: str | None = None,
    location: list[float] | None = None,
    rotation: list[float] | None = None,
    scale: list[float] | None = None,
    size: float = 2.0,
    light_type: str = "POINT",
) -> str:
    """Create a primitive object in Blender.

    Args:
        primitive_type: One of cube, sphere, ico_sphere, cylinder, cone, plane, torus, monkey, empty, camera, light.
        name: Optional custom name for the new object.
        location: [x, y, z] world coordinates. Defaults to [0, 0, 0].
        rotation: [rx, ry, rz] rotation in degrees. Defaults to [0, 0, 0].
        scale: [sx, sy, sz] scale factors. Defaults to [1, 1, 1].
        size: Base size/diameter in Blender units (meters).
        light_type: Used when primitive_type='light' (POINT, SUN, SPOT, AREA).
    """
    params: dict[str, Any] = {
        "primitive_type": primitive_type,
        "size": size,
        "light_type": light_type,
    }
    if name is not None:
        params["name"] = name
    if location is not None:
        params["location"] = location
    if rotation is not None:
        params["rotation"] = rotation
    if scale is not None:
        params["scale"] = scale
    return _format_json(_client.send_command("create_primitive", params))


@mcp.tool()
def modify_object(
    name: str,
    location: list[float] | None = None,
    rotation: list[float] | None = None,
    scale: list[float] | None = None,
    new_name: str | None = None,
    hide_viewport: bool | None = None,
    hide_render: bool | None = None,
) -> str:
    """Modify transform, name, or visibility of an existing Blender object.

    Args:
        name: Current name of the object.
        location: Optional new [x, y, z] location.
        rotation: Optional new [rx, ry, rz] rotation in degrees.
        scale: Optional new [sx, sy, sz] scale.
        new_name: Optional new name to rename the object.
        hide_viewport: Optional visibility flag for the 3D Viewport.
        hide_render: Optional visibility flag for rendering.
    """
    params: dict[str, Any] = {"name": name}
    if location is not None:
        params["location"] = location
    if rotation is not None:
        params["rotation"] = rotation
    if scale is not None:
        params["scale"] = scale
    if new_name is not None:
        params["new_name"] = new_name
    if hide_viewport is not None:
        params["hide_viewport"] = hide_viewport
    if hide_render is not None:
        params["hide_render"] = hide_render
    return _format_json(_client.send_command("modify_object", params))


@mcp.tool()
def delete_object(
    name: str | None = None,
    names: list[str] | None = None,
    cleanup_data: bool = True,
) -> str:
    """Delete one object (`name`) or multiple objects (`names`) from the Blender scene.

    Args:
        name: Single object name to delete.
        names: List of object names to delete.
        cleanup_data: When True (default), also removes the deleted object's own data-block
            (mesh/curve/light/camera) if no other object uses it, preventing memory leaks.
    """
    if names is not None:
        params: dict[str, Any] = {"names": names, "cleanup_data": cleanup_data}
    elif name is not None:
        params = {"name": name, "cleanup_data": cleanup_data}
    else:
        raise ValueError("Provide either 'name' or 'names'.")
    return _format_json(_client.send_command("delete_object", params))


@mcp.tool()
def purge_orphans() -> str:
    """Purge unused orphan data-blocks (meshes, materials, particles, curves) from Blender's memory.

    Does NOT delete any files on disk and does NOT remove data-blocks still used by objects
    or marked with Fake User.
    """
    return _format_json(_client.send_command("purge_orphans"))


@mcp.tool()
def duplicate_object(
    name: str,
    new_name: str | None = None,
    location: list[float] | None = None,
    linked: bool = False,
) -> str:
    """Duplicate an existing Blender object, optionally placing the copy at a new location."""
    params: dict[str, Any] = {"name": name, "linked": linked}
    if new_name is not None:
        params["new_name"] = new_name
    if location is not None:
        params["location"] = location
    return _format_json(_client.send_command("duplicate_object", params))


@mcp.tool()
def set_parent(
    child_name: str,
    parent_name: str | None = None,
    keep_transform: bool = True,
) -> str:
    """Parent `child_name` to `parent_name`, or unparent if `parent_name` is None."""
    return _format_json(
        _client.send_command(
            "set_parent",
            {
                "child_name": child_name,
                "parent_name": parent_name,
                "keep_transform": keep_transform,
            },
        )
    )


# ---------------------------------------------------------------------------
# Material & Shading Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def list_materials() -> str:
    """List all materials in the Blender file with their basic Principled BSDF values."""
    return _format_json(_client.send_command("list_materials"))


@mcp.tool()
def create_material(
    name: str,
    base_color: list[float] | None = None,
    metallic: float | None = None,
    roughness: float | None = None,
    alpha: float | None = None,
    ior: float | None = None,
    emission_color: list[float] | None = None,
    emission_strength: float | None = None,
    object_name: str | None = None,
) -> str:
    """Create (or update) a Principled BSDF material and optionally assign it to an object.

    Args:
        name: Material name.
        base_color: RGB or RGBA list with values in [0.0, 1.0].
        metallic: Metallic factor [0.0, 1.0].
        roughness: Roughness factor [0.0, 1.0].
        alpha: Opacity [0.0, 1.0].
        ior: Index of refraction (e.g. 1.45 for glass/plastic).
        emission_color: RGB or RGBA emission color [0.0, 1.0].
        emission_strength: Emission intensity (>= 0.0).
        object_name: Optional object name to assign this material to immediately.
    """
    params: dict[str, Any] = {"name": name}
    for key, val in (
        ("base_color", base_color),
        ("metallic", metallic),
        ("roughness", roughness),
        ("alpha", alpha),
        ("ior", ior),
        ("emission_color", emission_color),
        ("emission_strength", emission_strength),
        ("object_name", object_name),
    ):
        if val is not None:
            params[key] = val
    return _format_json(_client.send_command("create_material", params))


@mcp.tool()
def assign_material(object_name: str, material_name: str, slot_index: int = 0) -> str:
    """Assign an existing material to an object at the specified material slot index."""
    return _format_json(
        _client.send_command(
            "assign_material",
            {
                "object_name": object_name,
                "material_name": material_name,
                "slot_index": slot_index,
            },
        )
    )


@mcp.tool()
def set_material_properties(
    name: str,
    base_color: list[float] | None = None,
    metallic: float | None = None,
    roughness: float | None = None,
    alpha: float | None = None,
    ior: float | None = None,
    emission_color: list[float] | None = None,
    emission_strength: float | None = None,
) -> str:
    """Update Principled BSDF properties on an existing material."""
    params: dict[str, Any] = {"name": name}
    for key, val in (
        ("base_color", base_color),
        ("metallic", metallic),
        ("roughness", roughness),
        ("alpha", alpha),
        ("ior", ior),
        ("emission_color", emission_color),
        ("emission_strength", emission_strength),
    ):
        if val is not None:
            params[key] = val
    return _format_json(_client.send_command("set_material_properties", params))


# ---------------------------------------------------------------------------
# Camera, Lighting & Render Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def setup_camera(
    name: str = "Camera",
    location: list[float] | None = None,
    rotation: list[float] | None = None,
    target: list[float] | None = None,
    lens: float | None = None,
    clip_start: float | None = None,
    clip_end: float | None = None,
    set_active: bool = True,
) -> str:
    """Create or update a camera, optionally aiming it at a 3D `target` point."""
    params: dict[str, Any] = {"name": name, "set_active": set_active}
    for key, val in (
        ("location", location),
        ("rotation", rotation),
        ("target", target),
        ("lens", lens),
        ("clip_start", clip_start),
        ("clip_end", clip_end),
    ):
        if val is not None:
            params[key] = val
    return _format_json(_client.send_command("setup_camera", params))


@mcp.tool()
def setup_light(
    name: str = "Light",
    light_type: str = "AREA",
    location: list[float] | None = None,
    rotation: list[float] | None = None,
    target: list[float] | None = None,
    energy: float | None = None,
    color: list[float] | None = None,
    size: float | None = None,
) -> str:
    """Create or update a light (POINT, SUN, SPOT, AREA) and optionally aim it at `target`."""
    params: dict[str, Any] = {"name": name, "light_type": light_type}
    for key, val in (
        ("location", location),
        ("rotation", rotation),
        ("target", target),
        ("energy", energy),
        ("color", color),
        ("size", size),
    ):
        if val is not None:
            params[key] = val
    return _format_json(_client.send_command("setup_light", params))


@mcp.tool()
def render_preview(
    engine: str = "EEVEE",
    resolution_x: int = 800,
    resolution_y: int = 600,
    samples: int = 16,
    camera_name: str | None = None,
    image_format: str = "JPEG",
) -> Image:
    """Render an ephemeral preview of the active Blender scene and return it directly as an Image.

    The temporary render file is deleted immediately after reading, leaving zero files on disk.
    Prefer this over render_scene when visually inspecting work in progress.
    """
    params: dict[str, Any] = {
        "ephemeral": True,
        "return_base64": True,
        "engine": engine,
        "resolution_x": resolution_x,
        "resolution_y": resolution_y,
        "samples": samples,
        "image_format": image_format,
    }
    if camera_name is not None:
        params["camera_name"] = camera_name
    res = _client.send_command("render_scene", params)
    img_bytes = base64.b64decode(res["image_base64"])
    fmt = "jpeg" if str(res.get("format", image_format)).upper() == "JPEG" else "png"
    return Image(data=img_bytes, format=fmt)


@mcp.tool()
def render_scene(
    output_path: str | None = None,
    engine: str | None = None,
    resolution_x: int | None = None,
    resolution_y: int | None = None,
    samples: int | None = None,
    camera_name: str | None = None,
    image_format: str = "PNG",
) -> str:
    """Render the active Blender scene to an image file on disk.

    Args:
        output_path: Destination image file path. Defaults to system temp folder.
        engine: 'EEVEE' or 'CYCLES'.
        resolution_x: Image width in pixels.
        resolution_y: Image height in pixels.
        samples: Render sample count.
        camera_name: Optional camera name to render from.
        image_format: 'PNG' (default) or 'JPEG'.
    """
    params: dict[str, Any] = {"image_format": image_format}
    for key, val in (
        ("output_path", output_path),
        ("engine", engine),
        ("resolution_x", resolution_x),
        ("resolution_y", resolution_y),
        ("samples", samples),
        ("camera_name", camera_name),
    ):
        if val is not None:
            params[key] = val
    return _format_json(_client.send_command("render_scene", params))


# ---------------------------------------------------------------------------
# Import / Export & Save Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def import_model(filepath: str) -> str:
    """Import a 3D model (.glb, .gltf, .fbx, .obj, .stl) into the current Blender scene."""
    return _format_json(_client.send_command("import_model", {"filepath": filepath}))


@mcp.tool()
def export_model(
    filepath: str,
    selected_only: bool = False,
    object_names: list[str] | None = None,
    compress: bool = True,
) -> str:
    """Export the scene or specified `object_names` to .glb, .gltf, .fbx, .obj, or .stl.

    Args:
        filepath: Destination model path.
        selected_only: Export only currently selected objects.
        object_names: Optional list of object names to select and export.
        compress: When True (default), enables Draco mesh compression for .glb/.gltf exports.
    """
    params: dict[str, Any] = {
        "filepath": filepath,
        "selected_only": selected_only,
        "compress": compress,
    }
    if object_names is not None:
        params["object_names"] = object_names
    return _format_json(_client.send_command("export_model", params))


@mcp.tool()
def save_blend(
    filepath: str | None = None,
    compress: bool = True,
    purge_before_save: bool = False,
) -> str:
    """Save the current Blender project as a .blend file (compressed by default).

    Args:
        filepath: Destination .blend path. If omitted, saves to the current file's path.
        compress: Enable Zstandard compression (default True, reduces .blend size by 60-80%).
        purge_before_save: Optionally purge unused orphan data-blocks before saving (default False).
    """
    params: dict[str, Any] = {
        "compress": compress,
        "purge_before_save": purge_before_save,
    }
    if filepath is not None:
        params["filepath"] = filepath
    return _format_json(_client.send_command("save_blend", params))


# ---------------------------------------------------------------------------
# Power Tool: Arbitrary Blender Python Execution
# ---------------------------------------------------------------------------

@mcp.tool()
def execute_blender_code(
    code: str,
    push_undo: bool = True,
    auto_purge: bool = False,
) -> str:
    """Execute arbitrary Python code inside Blender's main thread.

    Pre-imported globals: `bpy`, `bmesh`, `math`, `Vector`, `Euler`.
    Assign to a variable named `result` to return structured data, and use
    `print(...)` to capture stdout output.

    Args:
        code: Python source code to execute inside Blender.
        push_undo: Record an Undo step after execution (default True; set False for
            intermediate/exploratory scripts to reduce RAM usage).
        auto_purge: Purge orphan data-blocks after execution (default False).
    """
    return _format_json(
        _client.send_command(
            "execute_blender_code",
            {"code": code, "push_undo": push_undo, "auto_purge": auto_purge},
        )
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
