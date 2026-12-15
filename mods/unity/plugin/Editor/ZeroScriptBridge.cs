// SPDX-License-Identifier: GPL-3.0-or-later
// ZeroScriptModify Live Bridge for Unity Editor (2021.3+ / 2022.3+ / Unity 6)
// Copy this file to: Assets/Editor/ZeroScriptBridge.cs
// Listens only on 127.0.0.1:17623 (JSON-line protocol, zero external packages).

using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace ZeroScriptModify
{
    [InitializeOnLoad]
    public static class ZeroScriptBridge
    {
        private const int DefaultPort = 17623;
        private const int MaxBufferedLogs = 300;

        private static readonly object ServerLock = new object();
        private static readonly object QueueLock = new object();
        private static readonly object LogLock = new object();

        private static TcpListener _listener;
        private static Thread _thread;
        private static volatile bool _running;
        private static int _port = DefaultPort;

        private sealed class PendingTask
        {
            public string Action;
            public Dictionary<string, object> Params;
            public ManualResetEventSlim Done = new ManualResetEventSlim(false);
            public bool Ok;
            public object Result;
            public string Error;
        }

        private sealed class LogItem
        {
            public string Time;
            public string Level;
            public string Message;
            public string StackTrace;
        }

        private static readonly Queue<PendingTask> TaskQueue = new Queue<PendingTask>();
        private static readonly List<LogItem> LogBuffer = new List<LogItem>();

        static ZeroScriptBridge()
        {
            EditorApplication.update -= ProcessQueue;
            EditorApplication.update += ProcessQueue;
            Application.logMessageReceivedThreaded -= OnLogReceived;
            Application.logMessageReceivedThreaded += OnLogReceived;
            AssemblyReloadEvents.beforeAssemblyReload -= StopServer;
            AssemblyReloadEvents.beforeAssemblyReload += StopServer;
            EditorApplication.quitting -= StopServer;
            EditorApplication.quitting += StopServer;

            if (EditorPrefs.GetBool("ZeroScriptBridge.AutoStart", true))
            {
                StartServer(DefaultPort);
            }
        }

        [MenuItem("Tools/ZeroScript Bridge/Start (127.0.0.1:17623)")]
        public static void MenuStart()
        {
            EditorPrefs.SetBool("ZeroScriptBridge.AutoStart", true);
            StartServer(DefaultPort);
            Debug.Log($"[ZeroScript] Unity bridge listening on 127.0.0.1:{_port}");
        }

        [MenuItem("Tools/ZeroScript Bridge/Stop")]
        public static void MenuStop()
        {
            EditorPrefs.SetBool("ZeroScriptBridge.AutoStart", false);
            StopServer();
            Debug.Log("[ZeroScript] Unity bridge stopped.");
        }

        [MenuItem("Tools/ZeroScript Bridge/Status")]
        public static void MenuStatus()
        {
            Debug.Log(_running
                ? $"[ZeroScript] Running on 127.0.0.1:{_port}"
                : "[ZeroScript] Stopped.");
        }

        public static void StartServer(int port)
        {
            lock (ServerLock)
            {
                if (_running) return;
                try
                {
                    _port = port;
                    _listener = new TcpListener(IPAddress.Loopback, _port);
                    _listener.Server.SetSocketOption(SocketOptionLevel.Socket, SocketOptionName.ReuseAddress, true);
                    _listener.Start();
                    _running = true;
                    _thread = new Thread(AcceptLoop) { IsBackground = true, Name = "ZeroScriptUnityBridge" };
                    _thread.Start();
                }
                catch (Exception ex)
                {
                    _running = false;
                    Debug.LogWarning($"[ZeroScript] Failed to bind 127.0.0.1:{port}: {ex.Message}");
                }
            }
        }

        public static void StopServer()
        {
            lock (ServerLock)
            {
                _running = false;
                if (_listener != null)
                {
                    try { _listener.Stop(); } catch { }
                    _listener = null;
                }
                _thread = null;
            }
        }

        private static void OnLogReceived(string condition, string stackTrace, LogType type)
        {
            string level = type == LogType.Error || type == LogType.Exception || type == LogType.Assert
                ? "error"
                : (type == LogType.Warning ? "warning" : "log");
            lock (LogLock)
            {
                LogBuffer.Add(new LogItem
                {
                    Time = DateTime.Now.ToString("HH:mm:ss"),
                    Level = level,
                    Message = condition ?? "",
                    StackTrace = stackTrace ?? ""
                });
                if (LogBuffer.Count > MaxBufferedLogs)
                {
                    LogBuffer.RemoveRange(0, LogBuffer.Count - MaxBufferedLogs);
                }
            }
        }

        private static void AcceptLoop()
        {
            while (_running)
            {
                try
                {
                    TcpListener listener = _listener;
                    if (listener == null) break;
                    if (!listener.Pending())
                    {
                        Thread.Sleep(25);
                        continue;
                    }
                    TcpClient client = listener.AcceptTcpClient();
                    ThreadPool.QueueUserWorkItem(_ => HandleClient(client));
                }
                catch (SocketException)
                {
                    if (!_running) break;
                    Thread.Sleep(50);
                }
                catch (ObjectDisposedException)
                {
                    break;
                }
                catch
                {
                    if (!_running) break;
                    Thread.Sleep(50);
                }
            }
        }

        private static void HandleClient(TcpClient client)
        {
            using (client)
            {
                try
                {
                    client.ReceiveTimeout = 30000;
                    client.SendTimeout = 30000;
                    NetworkStream stream = client.GetStream();
                    using (var reader = new StreamReader(stream, Encoding.UTF8, false, 4096, true))
                    using (var writer = new StreamWriter(stream, new UTF8Encoding(false), 4096, true))
                    {
                        string line = reader.ReadLine();
                        if (string.IsNullOrWhiteSpace(line)) return;

                        var parsed = MiniJson.Deserialize(line) as Dictionary<string, object>;
                        if (parsed == null)
                        {
                            WriteReply(writer, null, false, null, "Invalid JSON request");
                            return;
                        }

                        object reqId = parsed.ContainsKey("id") ? parsed["id"] : null;
                        string action = parsed.ContainsKey("action") ? Convert.ToString(parsed["action"]) : "";
                        var prms = parsed.ContainsKey("params") && parsed["params"] is Dictionary<string, object> d
                            ? d
                            : new Dictionary<string, object>();

                        var task = new PendingTask { Action = action, Params = prms };
                        lock (QueueLock) { TaskQueue.Enqueue(task); }

                        if (!task.Done.Wait(25000))
                        {
                            WriteReply(writer, reqId, false, null, "Unity main thread execution timed out");
                            return;
                        }
                        WriteReply(writer, reqId, task.Ok, task.Result, task.Error);
                    }
                }
                catch
                {
                    // Client disconnected or timed out.
                }
            }
        }

        private static void WriteReply(StreamWriter writer, object id, bool ok, object result, string error)
        {
            var reply = new Dictionary<string, object> { ["id"] = id, ["ok"] = ok };
            if (ok) reply["result"] = result;
            else reply["error"] = error ?? "Unknown error";
            writer.WriteLine(MiniJson.Serialize(reply));
            writer.Flush();
        }

        private static void ProcessQueue()
        {
            int processed = 0;
            while (processed < 16)
            {
                PendingTask task = null;
                lock (QueueLock)
                {
                    if (TaskQueue.Count > 0) task = TaskQueue.Dequeue();
                }
                if (task == null) break;
                processed++;
                try
                {
                    task.Result = Dispatch(task.Action, task.Params);
                    task.Ok = true;
                }
                catch (Exception ex)
                {
                    task.Ok = false;
                    task.Error = $"{ex.GetType().Name}: {ex.Message}";
                }
                finally
                {
                    task.Done.Set();
                }
            }
        }

        private static object Dispatch(string action, Dictionary<string, object> p)
        {
            switch (action)
            {
                case "ping": return ActPing();
                case "get_hierarchy": return ActGetHierarchy(p);
                case "create_gameobject": return ActCreateGameObject(p);
                case "modify_gameobject": return ActModifyGameObject(p);
                case "write_script": return ActWriteScript(p);
                case "play_mode": return ActPlayMode(p);
                case "get_console_logs": return ActGetConsoleLogs(p);
                case "save_scene": return ActSaveScene(p);
                case "execute_menu": return ActExecuteMenu(p);
                case "capture_scene": return ActCaptureScene(p);
                default: throw new InvalidOperationException($"Unknown action: {action}");
            }
        }

        private static Dictionary<string, object> ActPing()
        {
            Scene scene = SceneManager.GetActiveScene();
            return new Dictionary<string, object>
            {
                ["engine"] = "unity",
                ["version"] = Application.unityVersion,
                ["project_path"] = Path.GetFullPath(Path.Combine(Application.dataPath, "..")),
                ["scene_name"] = scene.name,
                ["scene_path"] = scene.path,
                ["is_playing"] = EditorApplication.isPlaying,
                ["is_compiling"] = EditorApplication.isCompiling,
                ["port"] = _port
            };
        }

        private static Dictionary<string, object> SerializeGO(GameObject go, string prefix, int depth, int maxDepth, bool incComp, bool incTrans)
        {
            string path = string.IsNullOrEmpty(prefix) ? go.name : prefix + "/" + go.name;
            var info = new Dictionary<string, object>
            {
                ["name"] = go.name,
                ["path"] = path,
                ["active"] = go.activeSelf
            };
            if (incComp)
            {
                var comps = new List<object>();
                foreach (Component c in go.GetComponents<Component>())
                {
                    comps.Add(c != null ? c.GetType().Name : "MissingScript");
                }
                info["components"] = comps;
            }
            if (incTrans)
            {
                Transform t = go.transform;
                info["position"] = Vec3List(t.localPosition);
                info["rotation"] = Vec3List(t.localEulerAngles);
                info["scale"] = Vec3List(t.localScale);
            }
            var children = new List<object>();
            if (depth < maxDepth)
            {
                for (int i = 0; i < go.transform.childCount; i++)
                {
                    children.Add(SerializeGO(go.transform.GetChild(i).gameObject, path, depth + 1, maxDepth, incComp, incTrans));
                }
            }
            info["children"] = children;
            return info;
        }

        private static Dictionary<string, object> ActGetHierarchy(Dictionary<string, object> p)
        {
            int maxDepth = GetInt(p, "max_depth", 10);
            bool incComp = GetBool(p, "include_components", true);
            bool incTrans = GetBool(p, "include_transforms", false);
            Scene scene = SceneManager.GetActiveScene();
            var roots = new List<object>();
            foreach (GameObject go in scene.GetRootGameObjects())
            {
                roots.Add(SerializeGO(go, "", 0, maxDepth, incComp, incTrans));
            }
            return new Dictionary<string, object>
            {
                ["scene_name"] = scene.name,
                ["scene_path"] = scene.path,
                ["root_count"] = roots.Count,
                ["objects"] = roots
            };
        }

        private static GameObject FindByHierarchyPath(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return null;
            string[] parts = path.Trim('/').Split('/');
            Scene scene = SceneManager.GetActiveScene();
            GameObject current = null;
            foreach (GameObject root in scene.GetRootGameObjects())
            {
                if (root.name == parts[0])
                {
                    current = root;
                    break;
                }
            }
            if (current == null) return GameObject.Find(path);
            for (int i = 1; i < parts.Length; i++)
            {
                Transform child = current.transform.Find(parts[i]);
                if (child == null) return null;
                current = child.gameObject;
            }
            return current;
        }

        private static Dictionary<string, object> ActCreateGameObject(Dictionary<string, object> p)
        {
            string name = GetString(p, "name", "GameObject");
            string prim = GetString(p, "primitive", "Empty");
            string parentPath = GetString(p, "parent_path", "");

            GameObject go;
            if (string.Equals(prim, "Empty", StringComparison.OrdinalIgnoreCase))
            {
                go = new GameObject(name);
            }
            else if (Enum.TryParse(prim, true, out PrimitiveType primType))
            {
                go = GameObject.CreatePrimitive(primType);
                go.name = name;
            }
            else
            {
                throw new ArgumentException($"Unsupported primitive: {prim}");
            }

            Undo.RegisterCreatedObjectUndo(go, "ZeroScript Create GameObject");
            if (!string.IsNullOrEmpty(parentPath))
            {
                GameObject parent = FindByHierarchyPath(parentPath);
                if (parent == null) throw new ArgumentException($"Parent not found: {parentPath}");
                go.transform.SetParent(parent.transform, false);
            }
            if (TryGetVec3(p, "position", out Vector3 pos)) go.transform.localPosition = pos;
            if (TryGetVec3(p, "rotation", out Vector3 rot)) go.transform.localEulerAngles = rot;
            if (TryGetVec3(p, "scale", out Vector3 scl)) go.transform.localScale = scl;

            EditorSceneManager.MarkSceneDirty(SceneManager.GetActiveScene());
            return new Dictionary<string, object>
            {
                ["name"] = go.name,
                ["position"] = Vec3List(go.transform.localPosition),
                ["rotation"] = Vec3List(go.transform.localEulerAngles),
                ["scale"] = Vec3List(go.transform.localScale)
            };
        }

        private static Type ResolveComponentType(string typeName)
        {
            if (string.IsNullOrWhiteSpace(typeName)) return null;
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type t = asm.GetType(typeName, false, true);
                if (t != null && typeof(Component).IsAssignableFrom(t)) return t;
                t = asm.GetType("UnityEngine." + typeName, false, true);
                if (t != null && typeof(Component).IsAssignableFrom(t)) return t;
            }
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type[] types;
                try { types = asm.GetTypes(); } catch { continue; }
                foreach (var t in types)
                {
                    if (string.Equals(t.Name, typeName, StringComparison.OrdinalIgnoreCase) && typeof(Component).IsAssignableFrom(t))
                        return t;
                }
            }
            return null;
        }

        private static Dictionary<string, object> ActModifyGameObject(Dictionary<string, object> p)
        {
            string path = GetString(p, "path", "");
            GameObject go = FindByHierarchyPath(path);
            if (go == null) throw new ArgumentException($"GameObject not found: {path}");

            if (GetBool(p, "delete", false))
            {
                Undo.DestroyObjectImmediate(go);
                EditorSceneManager.MarkSceneDirty(SceneManager.GetActiveScene());
                return new Dictionary<string, object> { ["deleted"] = path };
            }

            Undo.RecordObject(go.transform, "ZeroScript Modify GameObject");
            Undo.RecordObject(go, "ZeroScript Modify GameObject");
            if (TryGetVec3(p, "position", out Vector3 pos)) go.transform.localPosition = pos;
            if (TryGetVec3(p, "rotation", out Vector3 rot)) go.transform.localEulerAngles = rot;
            if (TryGetVec3(p, "scale", out Vector3 scl)) go.transform.localScale = scl;
            if (p.ContainsKey("active") && p["active"] != null) go.SetActive(GetBool(p, "active", true));
            string newName = GetString(p, "new_name", "");
            if (!string.IsNullOrEmpty(newName)) go.name = newName;

            string addComp = GetString(p, "add_component", "");
            string addedCompName = null;
            if (!string.IsNullOrEmpty(addComp))
            {
                Type compType = ResolveComponentType(addComp);
                if (compType == null) throw new ArgumentException($"Component type not found: {addComp}");
                Undo.AddComponent(go, compType);
                addedCompName = compType.FullName;
            }

            EditorSceneManager.MarkSceneDirty(SceneManager.GetActiveScene());
            return new Dictionary<string, object>
            {
                ["name"] = go.name,
                ["active"] = go.activeSelf,
                ["position"] = Vec3List(go.transform.localPosition),
                ["rotation"] = Vec3List(go.transform.localEulerAngles),
                ["scale"] = Vec3List(go.transform.localScale),
                ["added_component"] = addedCompName
            };
        }

        private static Dictionary<string, object> ActWriteScript(Dictionary<string, object> p)
        {
            string assetPath = GetString(p, "asset_path", "").Replace('\\', '/');
            string code = GetString(p, "code", "");
            bool refresh = GetBool(p, "refresh", true);
            if (!assetPath.StartsWith("Assets/", StringComparison.Ordinal))
            {
                throw new ArgumentException("asset_path must start with Assets/");
            }
            string projectRoot = Path.GetFullPath(Path.Combine(Application.dataPath, ".."));
            string fullPath = Path.GetFullPath(Path.Combine(projectRoot, assetPath));
            if (!fullPath.StartsWith(projectRoot, StringComparison.OrdinalIgnoreCase))
            {
                throw new ArgumentException("asset_path escapes the Unity project root");
            }
            string dir = Path.GetDirectoryName(fullPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllText(fullPath, code, new UTF8Encoding(false));
            if (refresh) AssetDatabase.Refresh();
            return new Dictionary<string, object>
            {
                ["asset_path"] = assetPath,
                ["bytes"] = Encoding.UTF8.GetByteCount(code),
                ["refreshed"] = refresh
            };
        }

        private static Dictionary<string, object> ActPlayMode(Dictionary<string, object> p)
        {
            string action = GetString(p, "action", "status").ToLowerInvariant();
            if (action == "play") EditorApplication.isPlaying = true;
            else if (action == "stop") EditorApplication.isPlaying = false;
            else if (action == "pause") EditorApplication.isPaused = true;
            else if (action == "unpause") EditorApplication.isPaused = false;
            return new Dictionary<string, object>
            {
                ["is_playing"] = EditorApplication.isPlaying,
                ["is_paused"] = EditorApplication.isPaused,
                ["is_compiling"] = EditorApplication.isCompiling
            };
        }

        private static Dictionary<string, object> ActGetConsoleLogs(Dictionary<string, object> p)
        {
            int limit = Math.Max(1, Math.Min(GetInt(p, "limit", 50), MaxBufferedLogs));
            string level = GetString(p, "level", "all").ToLowerInvariant();
            bool clear = GetBool(p, "clear", false);
            var items = new List<object>();
            lock (LogLock)
            {
                for (int i = LogBuffer.Count - 1; i >= 0 && items.Count < limit; i--)
                {
                    var entry = LogBuffer[i];
                    if (level != "all" && entry.Level != level) continue;
                    items.Add(new Dictionary<string, object>
                    {
                        ["time"] = entry.Time,
                        ["level"] = entry.Level,
                        ["message"] = entry.Message
                    });
                }
                if (clear) LogBuffer.Clear();
            }
            items.Reverse();
            return new Dictionary<string, object> { ["count"] = items.Count, ["logs"] = items };
        }

        private static Dictionary<string, object> ActSaveScene(Dictionary<string, object> p)
        {
            string path = GetString(p, "path", "");
            Scene scene = SceneManager.GetActiveScene();
            bool ok = string.IsNullOrEmpty(path)
                ? EditorSceneManager.SaveScene(scene)
                : EditorSceneManager.SaveScene(scene, path);
            if (!ok) throw new InvalidOperationException("EditorSceneManager.SaveScene returned false");
            return new Dictionary<string, object> { ["saved"] = string.IsNullOrEmpty(path) ? scene.path : path };
        }

        private static Dictionary<string, object> ActExecuteMenu(Dictionary<string, object> p)
        {
            string menuPath = GetString(p, "menu_path", "");
            bool ok = EditorApplication.ExecuteMenuItem(menuPath);
            return new Dictionary<string, object> { ["menu_path"] = menuPath, ["executed"] = ok };
        }

        private static Dictionary<string, object> ActCaptureScene(Dictionary<string, object> p)
        {
            string source = GetString(p, "source", "scene").ToLowerInvariant();
            int width = Math.Max(64, Math.Min(GetInt(p, "width", 800), 2048));
            int height = Math.Max(64, Math.Min(GetInt(p, "height", 600), 2048));

            Camera cam = null;
            if (source == "camera")
            {
                cam = Camera.main;
            }
            else if (SceneView.lastActiveSceneView != null)
            {
                cam = SceneView.lastActiveSceneView.camera;
            }
            if (cam == null) cam = Camera.main;
            if (cam == null) throw new InvalidOperationException("No active SceneView camera or Main Camera available");

            RenderTexture rt = new RenderTexture(width, height, 24);
            RenderTexture prevTarget = cam.targetTexture;
            RenderTexture prevActive = RenderTexture.active;
            Texture2D tex = new Texture2D(width, height, TextureFormat.RGB24, false);
            try
            {
                cam.targetTexture = rt;
                cam.Render();
                RenderTexture.active = rt;
                tex.ReadPixels(new Rect(0, 0, width, height), 0, 0);
                tex.Apply();
                byte[] png = tex.EncodeToPNG();
                return new Dictionary<string, object>
                {
                    ["caption"] = $"Unity {source} view ({width}x{height})",
                    ["mime_type"] = "image/png",
                    ["image_base64"] = Convert.ToBase64String(png),
                    ["width"] = width,
                    ["height"] = height,
                    ["source"] = source
                };
            }
            finally
            {
                cam.targetTexture = prevTarget;
                RenderTexture.active = prevActive;
                UnityEngine.Object.DestroyImmediate(rt);
                UnityEngine.Object.DestroyImmediate(tex);
            }
        }

        private static List<object> Vec3List(Vector3 v) => new List<object> { Math.Round(v.x, 4), Math.Round(v.y, 4), Math.Round(v.z, 4) };

        private static string GetString(Dictionary<string, object> p, string key, string fallback)
        {
            if (p != null && p.TryGetValue(key, out object val) && val != null) return Convert.ToString(val, CultureInfo.InvariantCulture);
            return fallback;
        }

        private static int GetInt(Dictionary<string, object> p, string key, int fallback)
        {
            if (p != null && p.TryGetValue(key, out object val) && val != null)
            {
                try { return Convert.ToInt32(val, CultureInfo.InvariantCulture); } catch { }
            }
            return fallback;
        }

        private static bool GetBool(Dictionary<string, object> p, string key, bool fallback)
        {
            if (p != null && p.TryGetValue(key, out object val) && val != null)
            {
                try { return Convert.ToBoolean(val, CultureInfo.InvariantCulture); } catch { }
            }
            return fallback;
        }

        private static bool TryGetVec3(Dictionary<string, object> p, string key, out Vector3 vec)
        {
            vec = Vector3.zero;
            if (p == null || !p.TryGetValue(key, out object val) || !(val is IList list) || list.Count < 3) return false;
            vec = new Vector3(
                Convert.ToSingle(list[0], CultureInfo.InvariantCulture),
                Convert.ToSingle(list[1], CultureInfo.InvariantCulture),
                Convert.ToSingle(list[2], CultureInfo.InvariantCulture));
            return true;
        }

        // Minimal self-contained JSON parser/serializer so this script needs no external packages.
        private static class MiniJson
        {
            public static object Deserialize(string json)
            {
                if (string.IsNullOrEmpty(json)) return null;
                int idx = 0;
                return ParseValue(json, ref idx);
            }

            private static void SkipWs(string s, ref int i)
            {
                while (i < s.Length && char.IsWhiteSpace(s[i])) i++;
            }

            private static object ParseValue(string s, ref int i)
            {
                SkipWs(s, ref i);
                if (i >= s.Length) return null;
                char c = s[i];
                if (c == '{') return ParseObject(s, ref i);
                if (c == '[') return ParseArray(s, ref i);
                if (c == '"') return ParseString(s, ref i);
                if (c == 't' && s.Length - i >= 4 && s.Substring(i, 4) == "true") { i += 4; return true; }
                if (c == 'f' && s.Length - i >= 5 && s.Substring(i, 5) == "false") { i += 5; return false; }
                if (c == 'n' && s.Length - i >= 4 && s.Substring(i, 4) == "null") { i += 4; return null; }
                return ParseNumber(s, ref i);
            }

            private static Dictionary<string, object> ParseObject(string s, ref int i)
            {
                var dict = new Dictionary<string, object>();
                i++; // '{'
                while (i < s.Length)
                {
                    SkipWs(s, ref i);
                    if (i < s.Length && s[i] == '}') { i++; return dict; }
                    string key = ParseString(s, ref i);
                    SkipWs(s, ref i);
                    if (i < s.Length && s[i] == ':') i++;
                    dict[key] = ParseValue(s, ref i);
                    SkipWs(s, ref i);
                    if (i < s.Length && s[i] == ',') { i++; continue; }
                    if (i < s.Length && s[i] == '}') { i++; return dict; }
                    break;
                }
                return dict;
            }

            private static List<object> ParseArray(string s, ref int i)
            {
                var list = new List<object>();
                i++; // '['
                while (i < s.Length)
                {
                    SkipWs(s, ref i);
                    if (i < s.Length && s[i] == ']') { i++; return list; }
                    list.Add(ParseValue(s, ref i));
                    SkipWs(s, ref i);
                    if (i < s.Length && s[i] == ',') { i++; continue; }
                    if (i < s.Length && s[i] == ']') { i++; return list; }
                    break;
                }
                return list;
            }

            private static string ParseString(string s, ref int i)
            {
                var sb = new StringBuilder();
                if (i < s.Length && s[i] == '"') i++;
                while (i < s.Length)
                {
                    char c = s[i++];
                    if (c == '"') break;
                    if (c == '\\' && i < s.Length)
                    {
                        char e = s[i++];
                        switch (e)
                        {
                            case '"': sb.Append('"'); break;
                            case '\\': sb.Append('\\'); break;
                            case '/': sb.Append('/'); break;
                            case 'b': sb.Append('\b'); break;
                            case 'f': sb.Append('\f'); break;
                            case 'n': sb.Append('\n'); break;
                            case 'r': sb.Append('\r'); break;
                            case 't': sb.Append('\t'); break;
                            case 'u':
                                if (i + 4 <= s.Length)
                                {
                                    int code = int.Parse(s.Substring(i, 4), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
                                    sb.Append((char)code);
                                    i += 4;
                                }
                                break;
                        }
                    }
                    else sb.Append(c);
                }
                return sb.ToString();
            }

            private static object ParseNumber(string s, ref int i)
            {
                int start = i;
                while (i < s.Length && "0123456789+-.eE".IndexOf(s[i]) >= 0) i++;
                string raw = s.Substring(start, i - start);
                if (raw.IndexOf('.') >= 0 || raw.IndexOf('e') >= 0 || raw.IndexOf('E') >= 0)
                {
                    if (double.TryParse(raw, NumberStyles.Float, CultureInfo.InvariantCulture, out double d)) return d;
                }
                else if (long.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out long l))
                {
                    return l;
                }
                return 0;
            }

            public static string Serialize(object obj)
            {
                var sb = new StringBuilder();
                WriteValue(sb, obj);
                return sb.ToString();
            }

            private static void WriteValue(StringBuilder sb, object val)
            {
                if (val == null) { sb.Append("null"); return; }
                if (val is string str) { WriteString(sb, str); return; }
                if (val is bool b) { sb.Append(b ? "true" : "false"); return; }
                if (val is IDictionary dict)
                {
                    sb.Append('{');
                    bool first = true;
                    foreach (DictionaryEntry kv in dict)
                    {
                        if (!first) sb.Append(',');
                        first = false;
                        WriteString(sb, Convert.ToString(kv.Key, CultureInfo.InvariantCulture));
                        sb.Append(':');
                        WriteValue(sb, kv.Value);
                    }
                    sb.Append('}');
                    return;
                }
                if (val is IEnumerable list)
                {
                    sb.Append('[');
                    bool first = true;
                    foreach (object item in list)
                    {
                        if (!first) sb.Append(',');
                        first = false;
                        WriteValue(sb, item);
                    }
                    sb.Append(']');
                    return;
                }
                if (val is IFormattable fmt)
                {
                    sb.Append(fmt.ToString(null, CultureInfo.InvariantCulture));
                    return;
                }
                WriteString(sb, val.ToString());
            }

            private static void WriteString(StringBuilder sb, string str)
            {
                sb.Append('"');
                foreach (char c in str)
                {
                    switch (c)
                    {
                        case '"': sb.Append("\\\""); break;
                        case '\\': sb.Append("\\\\"); break;
                        case '\b': sb.Append("\\b"); break;
                        case '\f': sb.Append("\\f"); break;
                        case '\n': sb.Append("\\n"); break;
                        case '\r': sb.Append("\\r"); break;
                        case '\t': sb.Append("\\t"); break;
                        default:
                            if (c < 0x20) sb.Append("\\u").Append(((int)c).ToString("x4"));
                            else sb.Append(c);
                            break;
                    }
                }
                sb.Append('"');
            }
        }
    }
}
