# SPDX-License-Identifier: GPL-3.0-or-later
"""One Module Script Live Bridge Addon for Blender 3.6+ / 4.x.

Install in Blender:
  Edit > Preferences > Add-ons > Install... > select this file > Enable.
Then open the 3D Viewport N-panel -> ZeroScript tab -> Start Bridge.
Listens only on 127.0.0.1:17621 (JSON-line protocol).
"""

bl_info = {
    "name": "One Module Script Live Bridge",
    "author": "One Module Script",
    "version": (0, 1, 0),
    "blender": (3, 6, 0),
    "location": "View3D > Sidebar > ZeroScript",
    "description": "Local TCP bridge (127.0.0.1:17621) for One Module Script Blender MCP",
    "category": "System",
}

import base64
import contextlib
import io
import json
import os
import queue
import socket
import tempfile
import threading
import traceback

import bpy

_SERVER_LOCK = threading.Lock()
_SERVER_SOCKET = None
_SERVER_THREAD = None
_SERVER_RUNNING = False
_SERVER_PORT = 17621
_TASK_QUEUE = queue.Queue()


def _vec(val):
    return [round(float(x), 5) for x in val]


def _handle_ping(_params):
    scene = bpy.context.scene
    return {
        "engine": "blender",
        "version": bpy.app.version_string,
        "filepath": bpy.data.filepath or "",
        "scene": scene.name if scene else "",
        "objects_count": len(bpy.data.objects),
        "port": _SERVER_PORT,
    }


def _handle_get_scene(params):
    scene = bpy.context.scene
    include_meshes = bool(params.get("include_meshes", False))
    limit = max(1, min(int(params.get("limit", 200)), 1000))
    objs = []
    for obj in list(scene.objects)[:limit]:
        item = {
            "name": obj.name,
            "type": obj.type,
            "location": _vec(obj.location),
            "rotation": _vec(obj.rotation_euler),
            "scale": _vec(obj.scale),
            "visible": not obj.hide_viewport,
        }
        if include_meshes and obj.type == "MESH" and obj.data:
            item["vertices"] = len(obj.data.vertices)
            item["polygons"] = len(obj.data.polygons)
        objs.append(item)
    return {
        "scene": scene.name,
        "render_engine": scene.render.engine,
        "frame_current": scene.frame_current,
        "frame_start": scene.frame_start,
        "frame_end": scene.frame_end,
        "active_camera": scene.camera.name if scene.camera else None,
        "total_objects": len(scene.objects),
        "objects": objs,
        "collections": [c.name for c in bpy.data.collections],
    }


def _handle_get_object(params):
    name = str(params.get("name") or "")
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise ValueError(f"Object not found: {name}")
    info = {
        "name": obj.name,
        "type": obj.type,
        "location": _vec(obj.location),
        "rotation": _vec(obj.rotation_euler),
        "scale": _vec(obj.scale),
        "dimensions": _vec(obj.dimensions),
        "visible": not obj.hide_viewport,
        "parent": obj.parent.name if obj.parent else None,
        "children": [c.name for c in obj.children],
        "modifiers": [{"name": m.name, "type": m.type} for m in obj.modifiers],
        "materials": [m.name for m in obj.data.materials if m] if hasattr(obj.data, "materials") else [],
    }
    if obj.type == "MESH" and obj.data:
        info["vertices"] = len(obj.data.vertices)
        info["edges"] = len(obj.data.edges)
        info["polygons"] = len(obj.data.polygons)
    return info


def _handle_create_primitive(params):
    prim = str(params.get("primitive") or "cube").lower()
    loc = tuple(float(x) for x in (params.get("location") or [0.0, 0.0, 0.0])[:3])
    rot = tuple(float(x) for x in (params.get("rotation") or [0.0, 0.0, 0.0])[:3])
    scale = tuple(float(x) for x in (params.get("scale") or [1.0, 1.0, 1.0])[:3])
    size = float(params.get("size", 2.0))

    if prim == "cube":
        bpy.ops.mesh.primitive_cube_add(size=size, location=loc, rotation=rot)
    elif prim == "uv_sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(radius=size * 0.5, location=loc, rotation=rot)
    elif prim == "ico_sphere":
        bpy.ops.mesh.primitive_ico_sphere_add(radius=size * 0.5, location=loc, rotation=rot)
    elif prim == "cylinder":
        bpy.ops.mesh.primitive_cylinder_add(radius=size * 0.5, depth=size, location=loc, rotation=rot)
    elif prim == "cone":
        bpy.ops.mesh.primitive_cone_add(radius1=size * 0.5, depth=size, location=loc, rotation=rot)
    elif prim == "plane":
        bpy.ops.mesh.primitive_plane_add(size=size, location=loc, rotation=rot)
    elif prim == "torus":
        bpy.ops.mesh.primitive_torus_add(major_radius=size * 0.5, minor_radius=size * 0.15, location=loc, rotation=rot)
    elif prim == "monkey":
        bpy.ops.mesh.primitive_monkey_add(size=size, location=loc, rotation=rot)
    elif prim == "empty":
        bpy.ops.object.empty_add(location=loc, rotation=rot)
    elif prim == "light":
        bpy.ops.object.light_add(type="POINT", location=loc, rotation=rot)
    elif prim == "camera":
        bpy.ops.object.camera_add(location=loc, rotation=rot)
    else:
        raise ValueError(f"Unsupported primitive: {prim}")

    obj = bpy.context.active_object
    if obj is None:
        raise RuntimeError("Primitive creation did not yield an active object")
    obj.scale = scale
    if params.get("name"):
        obj.name = str(params["name"])
    return {
        "name": obj.name,
        "type": obj.type,
        "location": _vec(obj.location),
        "rotation": _vec(obj.rotation_euler),
        "scale": _vec(obj.scale),
    }


def _handle_transform_object(params):
    name = str(params.get("name") or "")
    obj = bpy.data.objects.get(name)
    if obj is None:
        raise ValueError(f"Object not found: {name}")
    if params.get("delete"):
        bpy.data.objects.remove(obj, do_unlink=True)
        return {"deleted": name}
    if "location" in params and params["location"] is not None:
        obj.location = tuple(float(x) for x in params["location"][:3])
    if "rotation" in params and params["rotation"] is not None:
        obj.rotation_euler = tuple(float(x) for x in params["rotation"][:3])
    if "scale" in params and params["scale"] is not None:
        obj.scale = tuple(float(x) for x in params["scale"][:3])
    if "visible" in params and params["visible"] is not None:
        hide = not bool(params["visible"])
        obj.hide_viewport = hide
        obj.hide_render = hide
    if params.get("new_name"):
        obj.name = str(params["new_name"])
    return {
        "name": obj.name,
        "location": _vec(obj.location),
        "rotation": _vec(obj.rotation_euler),
        "scale": _vec(obj.scale),
        "visible": not obj.hide_viewport,
    }


def _rgba(val):
    arr = [float(x) for x in val]
    if len(arr) == 3:
        arr.append(1.0)
    return tuple(arr[:4])


def _handle_set_material(params):
    obj_name = str(params.get("object_name") or "")
    obj = bpy.data.objects.get(obj_name)
    if obj is None:
        raise ValueError(f"Object not found: {obj_name}")
    if not hasattr(obj.data, "materials"):
        raise ValueError(f"Object '{obj_name}' cannot hold materials")

    mat_name = str(params.get("material_name") or f"{obj.name}_Material")
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        mat = bpy.data.materials.new(name=mat_name)
    mat.use_nodes = True
    bsdf = None
    for node in mat.node_tree.nodes:
        if node.type == "BSDF_PRINCIPLED":
            bsdf = node
            break
    if bsdf is None:
        bsdf = mat.node_tree.nodes.new(type="ShaderNodeBsdfPrincipled")

    if params.get("base_color") is not None:
        bsdf.inputs["Base Color"].default_value = _rgba(params["base_color"])
    if params.get("metallic") is not None and "Metallic" in bsdf.inputs:
        bsdf.inputs["Metallic"].default_value = float(params["metallic"])
    if params.get("roughness") is not None and "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = float(params["roughness"])
    if params.get("emission_color") is not None:
        em_key = "Emission Color" if "Emission Color" in bsdf.inputs else "Emission"
        if em_key in bsdf.inputs:
            bsdf.inputs[em_key].default_value = _rgba(params["emission_color"])
    if params.get("emission_strength") is not None and "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Strength"].default_value = float(params["emission_strength"])

    if len(obj.data.materials) == 0:
        obj.data.materials.append(mat)
    else:
        obj.data.materials[0] = mat
    return {"object": obj.name, "material": mat.name}


def _handle_execute_python(params):
    code = str(params.get("code") or "")
    buf = io.StringIO()
    ns = {"bpy": bpy, "result": None}
    with contextlib.redirect_stdout(buf):
        exec(code, ns, ns)
    out = {
        "stdout": buf.getvalue(),
        "result": ns.get("result"),
    }
    return out


def _handle_render_viewport(params):
    scene = bpy.context.scene
    width = max(64, min(int(params.get("width", 800)), 2048))
    height = max(64, min(int(params.get("height", 600)), 2048))
    mode = str(params.get("mode", "viewport")).lower()
    samples = max(1, min(int(params.get("samples", 16)), 256))

    fd, tmp_path = tempfile.mkstemp(prefix="zs_blender_render_", suffix=".png")
    os.close(fd)

    orig_filepath = scene.render.filepath
    orig_res_x = scene.render.resolution_x
    orig_res_y = scene.render.resolution_y
    orig_pct = scene.render.resolution_percentage
    orig_fmt = scene.render.image_settings.file_format
    orig_cycles_samples = getattr(scene.cycles, "samples", None) if hasattr(scene, "cycles") else None

    try:
        scene.render.filepath = tmp_path
        scene.render.resolution_x = width
        scene.render.resolution_y = height
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
        if orig_cycles_samples is not None:
            scene.cycles.samples = samples

        if mode == "camera":
            if scene.camera is None:
                raise RuntimeError("No active camera in scene for camera render")
            bpy.ops.render.render(write_still=True)
        else:
            rendered = False
            for window in bpy.context.window_manager.windows:
                screen = window.screen
                for area in screen.areas:
                    if area.type == "VIEW_3D":
                        with bpy.context.temp_override(window=window, screen=screen, area=area):
                            bpy.ops.render.opengl(write_still=True)
                        rendered = True
                        break
                if rendered:
                    break
            if not rendered:
                bpy.ops.render.render(write_still=True)

        with open(tmp_path, "rb") as fh:
            png_bytes = fh.read()
        return {
            "caption": f"Blender {mode} render ({width}x{height})",
            "mime_type": "image/png",
            "image_base64": base64.b64encode(png_bytes).decode("ascii"),
            "width": width,
            "height": height,
            "mode": mode,
        }
    finally:
        scene.render.filepath = orig_filepath
        scene.render.resolution_x = orig_res_x
        scene.render.resolution_y = orig_res_y
        scene.render.resolution_percentage = orig_pct
        scene.render.image_settings.file_format = orig_fmt
        if orig_cycles_samples is not None:
            scene.cycles.samples = orig_cycles_samples
        try:
            os.remove(tmp_path)
        except OSError:
            pass


_ACTIONS = {
    "ping": _handle_ping,
    "get_scene": _handle_get_scene,
    "get_object": _handle_get_object,
    "create_primitive": _handle_create_primitive,
    "transform_object": _handle_transform_object,
    "set_material": _handle_set_material,
    "execute_python": _handle_execute_python,
    "render_viewport": _handle_render_viewport,
}


def _process_queue():
    while True:
        try:
            action, params, event, box = _TASK_QUEUE.get_nowait()
        except queue.Empty:
            break
        try:
            handler = _ACTIONS.get(action)
            if handler is None:
                box["ok"] = False
                box["error"] = f"Unknown action: {action}"
            else:
                box["result"] = handler(params or {})
                box["ok"] = True
        except Exception as exc:
            box["ok"] = False
            box["error"] = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}"
        finally:
            event.set()
    return 0.05 if _SERVER_RUNNING else None


def _handle_client(conn):
    try:
        conn.settimeout(60.0)
        buf = bytearray()
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf.extend(chunk)
            if b"\n" in chunk:
                break
        raw = buf.split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
        if not raw:
            return
        req = json.loads(raw)
        req_id = req.get("id")
        action = str(req.get("action") or "")
        params = req.get("params") if isinstance(req.get("params"), dict) else {}

        event = threading.Event()
        box = {}
        _TASK_QUEUE.put((action, params, event, box))
        if not event.wait(timeout=55.0):
            reply = {"id": req_id, "ok": False, "error": "Main thread execution timed out"}
        elif box.get("ok"):
            reply = {"id": req_id, "ok": True, "result": box.get("result")}
        else:
            reply = {"id": req_id, "ok": False, "error": box.get("error", "unknown error")}
        conn.sendall((json.dumps(reply, ensure_ascii=False, default=str) + "\n").encode("utf-8"))
    except Exception as exc:
        try:
            err = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            conn.sendall((json.dumps(err) + "\n").encode("utf-8"))
        except Exception:
            pass
    finally:
        try:
            conn.close()
        except OSError:
            pass


def _server_loop(sock):
    while _SERVER_RUNNING:
        try:
            conn, _addr = sock.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        threading.Thread(target=_handle_client, args=(conn,), daemon=True).start()


def start_bridge(port=17621):
    global _SERVER_SOCKET, _SERVER_THREAD, _SERVER_RUNNING, _SERVER_PORT
    with _SERVER_LOCK:
        if _SERVER_RUNNING:
            return True
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", int(port)))
        sock.listen(8)
        sock.settimeout(0.5)
        _SERVER_SOCKET = sock
        _SERVER_PORT = int(port)
        _SERVER_RUNNING = True
        _SERVER_THREAD = threading.Thread(target=_server_loop, args=(sock,), daemon=True)
        _SERVER_THREAD.start()
        if not bpy.app.timers.is_registered(_process_queue):
            bpy.app.timers.register(_process_queue, persistent=True)
        return True


def stop_bridge():
    global _SERVER_SOCKET, _SERVER_THREAD, _SERVER_RUNNING
    with _SERVER_LOCK:
        _SERVER_RUNNING = False
        if _SERVER_SOCKET is not None:
            try:
                _SERVER_SOCKET.close()
            except OSError:
                pass
            _SERVER_SOCKET = None
        _SERVER_THREAD = None
        try:
            if bpy.app.timers.is_registered(_process_queue):
                bpy.app.timers.unregister(_process_queue)
        except Exception:
            pass


class ZEROSCRIPT_OT_StartBridge(bpy.types.Operator):
    bl_idname = "zeroscript.start_bridge"
    bl_label = "Start ZeroScript Bridge"

    def execute(self, context):
        port = context.scene.zeroscript_bridge_port
        try:
            start_bridge(port)
            self.report({"INFO"}, f"ZeroScript Bridge listening on 127.0.0.1:{port}")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"Failed to start bridge: {exc}")
            return {"CANCELLED"}


class ZEROSCRIPT_OT_StopBridge(bpy.types.Operator):
    bl_idname = "zeroscript.stop_bridge"
    bl_label = "Stop ZeroScript Bridge"

    def execute(self, context):
        stop_bridge()
        self.report({"INFO"}, "ZeroScript Bridge stopped")
        return {"FINISHED"}


class ZEROSCRIPT_PT_Panel(bpy.types.Panel):
    bl_label = "ZeroScript Bridge"
    bl_idname = "ZEROSCRIPT_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "ZeroScript"

    def draw(self, context):
        layout = self.layout
        layout.prop(context.scene, "zeroscript_bridge_port")
        if _SERVER_RUNNING:
            layout.label(text=f"Status: Listening on 127.0.0.1:{_SERVER_PORT}", icon="CHECKMARK")
            layout.operator("zeroscript.stop_bridge", icon="CANCEL")
        else:
            layout.label(text="Status: Stopped", icon="PAUSE")
            layout.operator("zeroscript.start_bridge", icon="PLAY")


_CLASSES = (
    ZEROSCRIPT_OT_StartBridge,
    ZEROSCRIPT_OT_StopBridge,
    ZEROSCRIPT_PT_Panel,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.zeroscript_bridge_port = bpy.props.IntProperty(
        name="Port",
        default=17621,
        min=1024,
        max=65535,
    )
    try:
        start_bridge(17621)
    except Exception:
        pass


def unregister():
    stop_bridge()
    if hasattr(bpy.types.Scene, "zeroscript_bridge_port"):
        del bpy.types.Scene.zeroscript_bridge_port
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
