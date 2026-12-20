@tool
extends EditorPlugin

# SPDX-License-Identifier: GPL-3.0-or-later
# One Module Script Live Bridge for Godot 4 (TCP JSON-line on 127.0.0.1:17622)

const HOST := "127.0.0.1"
const PORT := 17622

var _server: TCPServer = null
var _clients: Array = []


func _enter_tree() -> void:
	_server = TCPServer.new()
	var err := _server.listen(PORT, HOST)
	if err == OK:
		print("[ZeroScript] Godot bridge listening on %s:%d" % [HOST, PORT])
	else:
		push_error("[ZeroScript] Failed to bind %s:%d (err=%d)" % [HOST, PORT, err])


func _exit_tree() -> void:
	for entry in _clients:
		var peer: StreamPeerTCP = entry["peer"]
		peer.disconnect_from_host()
	_clients.clear()
	if _server != null:
		_server.stop()
		_server = null
	print("[ZeroScript] Godot bridge stopped")


func _process(_delta: float) -> void:
	if _server == null or not _server.is_listening():
		return

	while _server.is_connection_available():
		var peer := _server.take_connection()
		if peer != null:
			peer.set_no_delay(true)
			_clients.append({"peer": peer, "buf": PackedByteArray()})

	var i := _clients.size() - 1
	while i >= 0:
		var entry: Dictionary = _clients[i]
		var peer: StreamPeerTCP = entry["peer"]
		peer.poll()
		var status := peer.get_status()
		if status == StreamPeerTCP.STATUS_NONE or status == StreamPeerTCP.STATUS_ERROR:
			_clients.remove_at(i)
			i -= 1
			continue
		if status == StreamPeerTCP.STATUS_CONNECTED:
			var avail := peer.get_available_bytes()
			if avail > 0:
				var res := peer.get_data(avail)
				if res[0] == OK:
					var chunk: PackedByteArray = res[1]
					var buf: PackedByteArray = entry["buf"]
					buf.append_array(chunk)
					entry["buf"] = buf
					var text := buf.get_string_from_utf8()
					var nl := text.find("\n")
					if nl != -1:
						var line := text.substr(0, nl).strip_edges()
						var reply := _handle_line(line)
						var out_bytes := (JSON.stringify(reply) + "\n").to_utf8_buffer()
						peer.put_data(out_bytes)
						peer.disconnect_from_host()
						_clients.remove_at(i)
		i -= 1


func _handle_line(line: String) -> Dictionary:
	if line.is_empty():
		return {"ok": false, "error": "Empty request"}
	var parsed = JSON.parse_string(line)
	if typeof(parsed) != TYPE_DICTIONARY:
		return {"ok": false, "error": "Invalid JSON object"}
	var req: Dictionary = parsed
	var req_id = req.get("id", "")
	var action := str(req.get("action", ""))
	var params = req.get("params", {})
	if typeof(params) != TYPE_DICTIONARY:
		params = {}

	var outcome: Dictionary = _dispatch(action, params)
	if outcome.get("ok", false):
		return {"id": req_id, "ok": true, "result": outcome.get("result", {})}
	return {"id": req_id, "ok": false, "error": str(outcome.get("error", "Unknown error"))}


func _dispatch(action: String, params: Dictionary) -> Dictionary:
	match action:
		"ping":
			return _act_ping()
		"get_scene_tree":
			return _act_get_scene_tree(params)
		"add_node":
			return _act_add_node(params)
		"set_node_property":
			return _act_set_node_property(params)
		"attach_script":
			return _act_attach_script(params)
		"save_scene":
			return _act_save_scene(params)
		"run_gdscript":
			return _act_run_gdscript(params)
		"capture_viewport":
			return _act_capture_viewport(params)
		_:
			return {"ok": false, "error": "Unknown action: %s" % action}


func _act_ping() -> Dictionary:
	var ei := get_editor_interface()
	var root := ei.get_edited_scene_root()
	var ver := Engine.get_version_info()
	return {
		"ok": true,
		"result": {
			"engine": "godot",
			"version": ver.get("string", ""),
			"project_path": ProjectSettings.globalize_path("res://"),
			"edited_scene": root.scene_file_path if root != null else "",
			"root_name": root.name if root != null else "",
			"port": PORT,
		},
	}


func _serialize_node(node: Node, root: Node, depth: int, max_depth: int, include_props: bool) -> Dictionary:
	var rel := "." if node == root else str(root.get_path_to(node))
	var info: Dictionary = {
		"name": str(node.name),
		"type": node.get_class(),
		"path": rel,
	}
	var scr = node.get_script()
	if scr != null and scr is Resource:
		info["script"] = scr.resource_path
	if include_props:
		if node is Node3D:
			var n3 := node as Node3D
			info["position"] = [n3.position.x, n3.position.y, n3.position.z]
			info["rotation_degrees"] = [n3.rotation_degrees.x, n3.rotation_degrees.y, n3.rotation_degrees.z]
			info["scale"] = [n3.scale.x, n3.scale.y, n3.scale.z]
			info["visible"] = n3.visible
		elif node is Node2D:
			var n2 := node as Node2D
			info["position"] = [n2.position.x, n2.position.y]
			info["rotation_degrees"] = n2.rotation_degrees
			info["scale"] = [n2.scale.x, n2.scale.y]
			info["visible"] = n2.visible
	var children_arr: Array = []
	if depth < max_depth:
		for child in node.get_children():
			children_arr.append(_serialize_node(child, root, depth + 1, max_depth, include_props))
	info["children"] = children_arr
	return info


func _act_get_scene_tree(params: Dictionary) -> Dictionary:
	var ei := get_editor_interface()
	var root := ei.get_edited_scene_root()
	if root == null:
		return {"ok": false, "error": "No edited scene open in Godot Editor"}
	var max_depth := int(params.get("max_depth", 12))
	var include_props := bool(params.get("include_properties", false))
	return {
		"ok": true,
		"result": {
			"scene_path": root.scene_file_path,
			"tree": _serialize_node(root, root, 0, max_depth, include_props),
		},
	}


func _coerce_value(existing, val):
	if typeof(val) == TYPE_ARRAY:
		var arr: Array = val
		match typeof(existing):
			TYPE_VECTOR2:
				if arr.size() >= 2:
					return Vector2(float(arr[0]), float(arr[1]))
			TYPE_VECTOR2I:
				if arr.size() >= 2:
					return Vector2i(int(arr[0]), int(arr[1]))
			TYPE_VECTOR3:
				if arr.size() >= 3:
					return Vector3(float(arr[0]), float(arr[1]), float(arr[2]))
			TYPE_VECTOR3I:
				if arr.size() >= 3:
					return Vector3i(int(arr[0]), int(arr[1]), int(arr[2]))
			TYPE_COLOR:
				if arr.size() >= 4:
					return Color(float(arr[0]), float(arr[1]), float(arr[2]), float(arr[3]))
				elif arr.size() >= 3:
					return Color(float(arr[0]), float(arr[1]), float(arr[2]), 1.0)
	return val


func _apply_properties(node: Node, props: Dictionary) -> Array:
	var applied: Array = []
	for k in props.keys():
		var key := str(k)
		var cur = node.get(key)
		var coerced = _coerce_value(cur, props[k])
		node.set(key, coerced)
		applied.append(key)
	return applied


func _resolve_node(root: Node, node_path: String) -> Node:
	if node_path == "." or node_path == "" or node_path == str(root.name):
		return root
	return root.get_node_or_null(NodePath(node_path))


func _act_add_node(params: Dictionary) -> Dictionary:
	var ei := get_editor_interface()
	var root := ei.get_edited_scene_root()
	if root == null:
		return {"ok": false, "error": "No edited scene open in Godot Editor"}
	var type_name := str(params.get("type", "")).strip_edges()
	if type_name.is_empty() or not ClassDB.class_exists(type_name):
		return {"ok": false, "error": "Unknown Godot class: %s" % type_name}
	if not ClassDB.can_instantiate(type_name):
		return {"ok": false, "error": "Class cannot be instantiated: %s" % type_name}
	var parent_path := str(params.get("parent_path", "."))
	var parent := _resolve_node(root, parent_path)
	if parent == null:
		return {"ok": false, "error": "Parent node not found: %s" % parent_path}
	var obj = ClassDB.instantiate(type_name)
	if not (obj is Node):
		return {"ok": false, "error": "Class is not a Node: %s" % type_name}
	var node: Node = obj
	var desired_name = params.get("name")
	if desired_name != null and str(desired_name).strip_edges() != "":
		node.name = str(desired_name).strip_edges()
	parent.add_child(node, true)
	node.owner = root
	var props = params.get("properties", {})
	if typeof(props) == TYPE_DICTIONARY and not props.is_empty():
		_apply_properties(node, props)
	return {
		"ok": true,
		"result": {
			"name": str(node.name),
			"type": node.get_class(),
			"path": str(root.get_path_to(node)),
		},
	}


func _act_set_node_property(params: Dictionary) -> Dictionary:
	var ei := get_editor_interface()
	var root := ei.get_edited_scene_root()
	if root == null:
		return {"ok": false, "error": "No edited scene open in Godot Editor"}
	var node_path := str(params.get("node_path", ""))
	var node := _resolve_node(root, node_path)
	if node == null:
		return {"ok": false, "error": "Node not found: %s" % node_path}
	if bool(params.get("delete", false)):
		if node == root:
			return {"ok": false, "error": "Cannot delete the scene root node"}
		node.queue_free()
		return {"ok": true, "result": {"deleted": node_path}}
	var applied: Array = []
	var props = params.get("properties", {})
	if typeof(props) == TYPE_DICTIONARY and not props.is_empty():
		applied = _apply_properties(node, props)
	var new_name = params.get("new_name")
	if new_name != null and str(new_name).strip_edges() != "":
		node.name = str(new_name).strip_edges()
	return {
		"ok": true,
		"result": {
			"name": str(node.name),
			"path": "." if node == root else str(root.get_path_to(node)),
			"applied": applied,
		},
	}


func _act_attach_script(params: Dictionary) -> Dictionary:
	var ei := get_editor_interface()
	var root := ei.get_edited_scene_root()
	if root == null:
		return {"ok": false, "error": "No edited scene open in Godot Editor"}
	var node_path := str(params.get("node_path", ""))
	var node := _resolve_node(root, node_path)
	if node == null:
		return {"ok": false, "error": "Node not found: %s" % node_path}
	var script_path := str(params.get("script_path", "")).strip_edges()
	if not script_path.begins_with("res://"):
		return {"ok": false, "error": "script_path must start with res://"}
	var code = params.get("code")
	if code != null:
		var dir_abs := ProjectSettings.globalize_path(script_path.get_base_dir())
		DirAccess.make_dir_recursive_absolute(dir_abs)
		var f := FileAccess.open(script_path, FileAccess.WRITE)
		if f == null:
			return {"ok": false, "error": "Could not open %s for writing" % script_path}
		f.store_string(str(code))
		f.close()
		ei.get_resource_filesystem().scan()
	var script := ResourceLoader.load(script_path, "", ResourceLoader.CACHE_MODE_REPLACE)
	if script == null:
		return {"ok": false, "error": "Failed to load script: %s" % script_path}
	node.set_script(script)
	return {
		"ok": true,
		"result": {
			"node": str(node.name),
			"script_path": script_path,
		},
	}


func _act_save_scene(params: Dictionary) -> Dictionary:
	var ei := get_editor_interface()
	var target = params.get("path")
	if target != null and str(target).strip_edges() != "":
		var save_path := str(target).strip_edges()
		ei.save_scene_as(save_path)
		return {"ok": true, "result": {"saved_as": save_path}}
	var err := ei.save_scene()
	if err != OK:
		return {"ok": false, "error": "save_scene failed with code %d" % err}
	var root := ei.get_edited_scene_root()
	return {"ok": true, "result": {"saved": root.scene_file_path if root != null else ""}}


func _act_run_gdscript(params: Dictionary) -> Dictionary:
	var code := str(params.get("code", ""))
	if code.strip_edges().is_empty():
		return {"ok": false, "error": "code is empty"}
	var script := GDScript.new()
	if not code.begins_with("extends ") and not code.begins_with("@tool"):
		script.source_code = "@tool\nextends RefCounted\n" + code
	else:
		script.source_code = code
	var err := script.reload()
	if err != OK:
		return {"ok": false, "error": "GDScript compile error (code %d)" % err}
	var instance = script.new()
	if instance == null:
		return {"ok": false, "error": "Failed to instantiate GDScript"}
	if not instance.has_method("run"):
		return {"ok": false, "error": "GDScript must define func run(editor_interface, scene_root)"}
	var ei := get_editor_interface()
	var root := ei.get_edited_scene_root()
	var ret = instance.run(ei, root)
	return {"ok": true, "result": {"return_value": str(ret)}}


func _act_capture_viewport(params: Dictionary) -> Dictionary:
	var ei := get_editor_interface()
	var which := str(params.get("viewport", "3d")).to_lower()
	var vp: SubViewport = null
	if which == "2d":
		vp = ei.get_editor_viewport_2d()
	else:
		vp = ei.get_editor_viewport_3d(0)
	if vp == null:
		return {"ok": false, "error": "Editor viewport (%s) is unavailable" % which}
	var tex := vp.get_texture()
	if tex == null:
		return {"ok": false, "error": "Viewport texture is unavailable"}
	var img := tex.get_image()
	if img == null:
		return {"ok": false, "error": "Could not read image from viewport"}
	var png := img.save_png_to_buffer()
	return {
		"ok": true,
		"result": {
			"caption": "Godot %s editor viewport (%dx%d)" % [which, img.get_width(), img.get_height()],
			"mime_type": "image/png",
			"image_base64": Marshalls.raw_to_base64(png),
			"width": img.get_width(),
			"height": img.get_height(),
			"viewport": which,
		},
	}
