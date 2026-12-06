"""Headless integration test executed inside Blender 5.3.0.

Run with:
    D:\\Blender\\blender.exe --background --python tests\\test_blender_addon_headless.py
"""

from __future__ import annotations

import os
import sys
import tempfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON_DIR = os.path.join(PROJECT_ROOT, "addon")
if ADDON_DIR not in sys.path:
    sys.path.insert(0, ADDON_DIR)

import blender_mcp_addon as addon  # noqa: E402  # type: ignore[import-not-found]


def main() -> None:
    # 1. Register / Unregister lifecycle
    addon.register()

    # 2. Ping & Scene info
    ping = addon.handle_ping({})
    assert ping["pong"] is True
    print("[PASS] ping:", ping["blender_version"])

    scene = addon.handle_get_scene_info({})
    assert "objects" in scene
    print("[PASS] get_scene_info: objects =", scene["object_count"])

    # 3. Create, inspect, modify, duplicate, parent
    cube = addon.handle_create_primitive(
        {
            "primitive_type": "cube",
            "name": "TestBox",
            "location": [1.0, 2.0, 3.0],
            "rotation": [0.0, 0.0, 45.0],
            "scale": [1.0, 1.0, 2.0],
        }
    )
    assert cube["name"] == "TestBox"

    info = addon.handle_get_object_info({"name": "TestBox"})
    assert info["mesh"]["vertices"] == 8
    print("[PASS] create_primitive + get_object_info")

    mod = addon.handle_modify_object({"name": "TestBox", "location": [0.0, 0.0, 1.0]})
    assert mod["location"] == [0.0, 0.0, 1.0]

    dup = addon.handle_duplicate_object(
        {"name": "TestBox", "new_name": "TestBoxCopy", "location": [3.0, 0.0, 1.0]}
    )
    assert dup["name"] == "TestBoxCopy"

    par = addon.handle_set_parent({"child_name": "TestBoxCopy", "parent_name": "TestBox"})
    assert par["parent"] == "TestBox"
    print("[PASS] modify_object + duplicate_object + set_parent")

    # 4. Materials (Principled BSDF on Blender 5.3)
    mat = addon.handle_create_material(
        {
            "name": "TestGold",
            "base_color": [1.0, 0.76, 0.33, 1.0],
            "metallic": 1.0,
            "roughness": 0.2,
            "object_name": "TestBox",
        }
    )
    assert mat["assigned_to"] == "TestBox"
    addon.handle_set_material_properties(
        {"name": "TestGold", "emission_color": [1.0, 0.5, 0.0], "emission_strength": 0.5}
    )
    mats = addon.handle_list_materials({})
    assert any(m["name"] == "TestGold" for m in mats["materials"])
    print("[PASS] create_material + set_material_properties + list_materials")

    # 5. Camera & Light
    cam = addon.handle_setup_camera(
        {"name": "TestCam", "location": [6.0, -6.0, 4.0], "target": [0.0, 0.0, 1.0], "lens": 35.0}
    )
    assert cam["is_active"] is True

    light = addon.handle_setup_light(
        {
            "name": "TestKeyLight",
            "light_type": "AREA",
            "location": [4.0, -4.0, 6.0],
            "target": [0.0, 0.0, 1.0],
            "energy": 250.0,
            "color": [1.0, 0.95, 0.9],
            "size": 2.0,
        }
    )
    assert light["light_type"] == "AREA"
    print("[PASS] setup_camera + setup_light")

    # 6. Execute arbitrary Blender code
    code_res = addon.handle_execute_blender_code(
        {"code": "print('hello from blender'); result = {'count': len(bpy.data.objects)}"}
    )
    assert "hello from blender" in code_res["stdout"]
    assert code_res["result"]["count"] >= 2
    print("[PASS] execute_blender_code")

    # 7. Export & Import GLB
    with tempfile.TemporaryDirectory() as tmpdir:
        glb_path = os.path.join(tmpdir, "test_box.glb")
        addon.handle_export_model({"filepath": glb_path, "object_names": ["TestBox"]})
        assert os.path.exists(glb_path) and os.path.getsize(glb_path) > 0

        imp = addon.handle_import_model({"filepath": glb_path})
        assert len(imp["imported_objects"]) >= 1
    print("[PASS] export_model + import_model (.glb)")

    # 8. Delete object
    deleted = addon.handle_delete_object({"names": ["TestBox", "TestBoxCopy"]})
    assert "TestBox" in deleted["deleted"] and "TestBoxCopy" in deleted["deleted"]
    print("[PASS] delete_object")

    addon.unregister()
    print("ALL BLENDER 5.3 HEADLESS TESTS PASSED!")


if __name__ == "__main__":
    main()
