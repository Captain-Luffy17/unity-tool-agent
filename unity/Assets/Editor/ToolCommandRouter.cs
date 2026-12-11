#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using UnityEditor;
using UnityEngine;

/// <summary>
/// 命令路由：把 op 名字映射到具体的编辑器操作，返回手写 JSON（避免依赖第三方序列化库）。
/// 这里就定义了 agent 能使用的全部"工具"，工具粒度直接决定 agent 任务完成率。
/// </summary>
public static class ToolCommandRouter
{
    public static string Execute(string op, string argsJson)
    {
        switch (op)
        {
            case "ping": return Ping();
            case "scene.hierarchy": return SceneHierarchy(argsJson);
            case "object.find": return ObjectFind(argsJson);
            case "object.info": return ObjectInfo(argsJson);
            case "object.setTransform": return SetTransform(argsJson);
            case "component.set": return SetComponentProperty(argsJson);
            case "component.get": return GetComponentProperty(argsJson);
            case "compile.errors": return CompileErrors();
            case "camera.capture": return CameraCapture(argsJson);
            case "image.diff": return ImageDiff(argsJson);
            default: throw new ArgumentException("unknown op: " + op);
        }
    }

    #region 参数类型

    [Serializable] private class HierarchyArgs { public string path; public int depth = 2; }
    [Serializable] private class FindArgs { public string nameContains; public int limit = 20; }
    [Serializable] private class InfoArgs { public string path; }
    [Serializable] private class TransformArgs { public string path; public string position; public string rotation; public string scale; }
    [Serializable] private class ComponentArgs { public string path; public string type; public string property; public string value; }
    [Serializable] private class CaptureArgs { public string camera; public int width = 960; public int height = 540; public string savePath; }
    [Serializable] private class DiffArgs { public string pathA; public string pathB; public float threshold = 0.02f; }

    #endregion

    private static string Ping()
    {
        return "{\"pong\":true,\"protocol\":\"" + UnityToolBridge.ProtocolVersion + "\"," +
               "\"unity\":\"" + Escape(Application.unityVersion) + "\"," +
               "\"playing\":" + Bool(EditorApplication.isPlaying) + "," +
               "\"scene\":\"" + Escape(UnityEngine.SceneManagement.SceneManager.GetActiveScene().name) + "\"}";
    }

    private static string SceneHierarchy(string json)
    {
        var args = Parse<HierarchyArgs>(json);
        var depth = Mathf.Clamp(args.depth <= 0 ? 2 : args.depth, 1, 10);
        var sb = new StringBuilder();
        sb.Append("{\"roots\":[");

        Transform[] roots;
        if (!string.IsNullOrEmpty(args.path))
        {
            var go = GameObject.Find(args.path);
            if (go == null) throw new ArgumentException("object not found: " + args.path);
            roots = new[] { go.transform };
        }
        else
        {
            roots = UnityEngine.Object.FindObjectsOfType<Transform>().Where(t => t.parent == null).ToArray();
        }

        for (var i = 0; i < roots.Length; i++)
        {
            if (i > 0) sb.Append(',');
            AppendTransform(sb, roots[i], depth);
        }

        sb.Append("]}");
        return sb.ToString();
    }

    private static void AppendTransform(StringBuilder sb, Transform t, int depth)
    {
        sb.Append('{');
        sb.Append("\"name\":").Append(Quote(t.name));
        sb.Append(",\"path\":").Append(Quote(PathOf(t)));
        sb.Append(",\"active\":").Append(Bool(t.gameObject.activeInHierarchy));
        sb.Append(",\"components\":").Append(ComponentList(t.gameObject));
        sb.Append(",\"position\":").Append(Quote(FormatVector(t.position)));

        if (depth > 1 && t.childCount > 0)
        {
            sb.Append(",\"children\":[");
            for (var i = 0; i < t.childCount; i++)
            {
                if (i > 0) sb.Append(',');
                AppendTransform(sb, t.GetChild(i), depth - 1);
            }
            sb.Append(']');
        }
        else if (t.childCount > 0)
        {
            sb.Append(",\"childCount\":").Append(t.childCount);
        }

        sb.Append('}');
    }

    private static string ObjectFind(string json)
    {
        var args = Parse<FindArgs>(json);
        if (string.IsNullOrEmpty(args.nameContains)) throw new ArgumentException("nameContains required");

        var limit = Mathf.Clamp(args.limit <= 0 ? 20 : args.limit, 1, 200);
        var matches = UnityEngine.Object.FindObjectsOfType<Transform>()
            .Where(t => t.name.IndexOf(args.nameContains, StringComparison.OrdinalIgnoreCase) >= 0)
            .Take(limit)
            .ToArray();

        var sb = new StringBuilder("{\"query\":").Append(Quote(args.nameContains));
        sb.Append(",\"count\":").Append(matches.Length).Append(",\"matches\":[");
        for (var i = 0; i < matches.Length; i++)
        {
            if (i > 0) sb.Append(',');
            sb.Append('{')
              .Append("\"name\":").Append(Quote(matches[i].name))
              .Append(",\"path\":").Append(Quote(PathOf(matches[i])))
              .Append(",\"position\":").Append(Quote(FormatVector(matches[i].position)))
              .Append(",\"components\":").Append(ComponentList(matches[i].gameObject))
              .Append('}');
        }
        sb.Append("]}");
        return sb.ToString();
    }

    private static string ObjectInfo(string json)
    {
        var args = Parse<InfoArgs>(json);
        var go = RequireObject(args.path);
        var t = go.transform;

        return "{\"name\":" + Quote(go.name) +
               ",\"path\":" + Quote(PathOf(t)) +
               ",\"active\":" + Bool(go.activeSelf) +
               ",\"tag\":" + Quote(go.tag) +
               ",\"layer\":" + go.layer +
               ",\"position\":" + Quote(FormatVector(t.position)) +
               ",\"rotation\":" + Quote(FormatVector(t.eulerAngles)) +
               ",\"localScale\":" + Quote(FormatVector(t.localScale)) +
               ",\"components\":" + ComponentList(go) + "}";
    }

    private static string SetTransform(string json)
    {
        var args = Parse<TransformArgs>(json);
        var go = RequireObject(args.path);
        var t = go.transform;

        var before = FormatVector(t.position);
        Undo.RecordObject(t, "agent:set-transform");
        if (!string.IsNullOrEmpty(args.position)) t.position = ParseVector(args.position, t.position);
        if (!string.IsNullOrEmpty(args.rotation)) t.eulerAngles = ParseVector(args.rotation, t.eulerAngles);
        if (!string.IsNullOrEmpty(args.scale)) t.localScale = ParseVector(args.scale, t.localScale);

        return "{\"path\":" + Quote(PathOf(t)) +
               ",\"position\":" + Quote(FormatVector(t.position)) +
               ",\"rotation\":" + Quote(FormatVector(t.eulerAngles)) +
               ",\"scale\":" + Quote(FormatVector(t.localScale)) +
               ",\"before\":" + Quote(before) + "}";
    }

    private static string SetComponentProperty(string json)
    {
        var args = Parse<ComponentArgs>(json);
        var go = RequireObject(args.path);
        var type = FindType(args.type);
        if (type == null) throw new ArgumentException("component type not found: " + args.type);

        var component = go.GetComponent(type);
        if (component == null) throw new ArgumentException("object has no component: " + args.type);
        if (string.IsNullOrEmpty(args.property)) throw new ArgumentException("property required");

        var serialized = new SerializedObject(component);
        var prop = serialized.FindProperty(args.property);
        if (prop == null) throw new ArgumentException("property not found: " + args.property);

        var before = Describe(prop);
        ApplyValue(prop, args.value);
        serialized.ApplyModifiedPropertiesWithoutUndo();
        EditorUtility.SetDirty(component);

        return "{\"path\":" + Quote(PathOf(go.transform)) +
               ",\"component\":" + Quote(type.Name) +
               ",\"property\":" + Quote(args.property) +
               ",\"before\":" + Quote(before) +
               ",\"after\":" + Quote(Describe(prop)) + "}";
    }

    private static string GetComponentProperty(string json)
    {
        var args = Parse<ComponentArgs>(json);
        var go = RequireObject(args.path);
        var type = FindType(args.type);
        if (type == null) throw new ArgumentException("component type not found: " + args.type);

        var component = go.GetComponent(type);
        if (component == null) throw new ArgumentException("object has no component: " + args.type);
        if (string.IsNullOrEmpty(args.property)) throw new ArgumentException("property required");

        var serialized = new SerializedObject(component);
        var prop = serialized.FindProperty(args.property);
        if (prop == null) throw new ArgumentException("property not found: " + args.property);

        return "{\"path\":" + Quote(PathOf(go.transform)) +
               ",\"component\":" + Quote(type.Name) +
               ",\"property\":" + Quote(args.property) +
               ",\"value\":" + Quote(Describe(prop)) +
               ",\"type\":" + Quote(prop.propertyType.ToString()) + "}";
    }

    private static string CompileErrors()
    {
        var failed = EditorUtility.scriptCompilationFailed;
        var entries = new List<string>();

        try
        {
            // 反射读取编辑器日志（内部 API），失败则只返回布尔结果
            var logEntries = Type.GetType("UnityEditor.LogEntries, UnityEditor");
            var logEntryType = Type.GetType("UnityEditor.LogEntry, UnityEditor");
            if (logEntries != null && logEntryType != null)
            {
                var getCount = logEntries.GetMethod("GetCount", BindingFlags.Public | BindingFlags.Static);
                var getEntry = logEntries.GetMethod("GetEntryInternal", BindingFlags.Public | BindingFlags.Static);
                var start = logEntries.GetMethod("StartGettingEntries", BindingFlags.Public | BindingFlags.Static);
                var end = logEntries.GetMethod("EndGettingEntries", BindingFlags.Public | BindingFlags.Static);

                var total = (int)getCount.Invoke(null, null);
                var entry = Activator.CreateInstance(logEntryType);
                var messageField = logEntryType.GetField("message");
                var modeField = logEntryType.GetField("mode");

                start.Invoke(null, null);
                for (var i = 0; i < total; i++)
                {
                    getEntry.Invoke(null, new[] { (object)i, entry });
                    var mode = (int)modeField.GetValue(entry);
                    // LogEntry.Mode 的 Error/Assert/Exception 位
                    if ((mode & 0x1) == 0 && (mode & 0x2) == 0 && (mode & 0x10) == 0) continue;

                    var message = (string)messageField.GetValue(entry);
                    if (string.IsNullOrEmpty(message)) continue;
                    if (message.StartsWith("Assets/") || message.Contains("error CS"))
                    {
                        entries.Add(message.Replace("\r", " ").Replace("\n", " "));
                    }
                }
                end.Invoke(null, null);
            }
        }
        catch (Exception e)
        {
            Debug.LogWarning("[AgentBridge] 读取日志失败：" + e.Message);
        }

        var sb = new StringBuilder();
        sb.Append("{\"failed\":").Append(Bool(failed)).Append(",\"count\":").Append(entries.Count).Append(",\"entries\":[");
        for (var i = 0; i < entries.Count && i < 20; i++)
        {
            if (i > 0) sb.Append(',');
            sb.Append(Quote(entries[i]));
        }
        sb.Append("]}");
        return sb.ToString();
    }

    private static string CameraCapture(string json)
    {
        var args = Parse<CaptureArgs>(json);
        var camera = ResolveCamera(args.camera);
        var width = Mathf.Clamp(args.width <= 0 ? 960 : args.width, 64, 4096);
        var height = Mathf.Clamp(args.height <= 0 ? 540 : args.height, 64, 4096);

        var rt = RenderTexture.GetTemporary(width, height, 24, RenderTextureFormat.ARGB32);
        var previous = UnityEngine.RenderTexture.active;
        var previousTarget = camera.targetTexture;

        try
        {
            camera.targetTexture = rt;
            camera.Render();
            UnityEngine.RenderTexture.active = rt;

            var tex = new Texture2D(width, height, TextureFormat.RGB24, false);
            tex.ReadPixels(new Rect(0, 0, width, height), 0, 0);
            tex.Apply();

            var png = tex.EncodeToPNG();
            UnityEngine.Object.DestroyImmediate(tex);

            var savePath = string.IsNullOrEmpty(args.savePath)
                ? Path.Combine("Temp", "agent-capture", "capture-" + DateTime.Now.ToString("HHmmssfff") + ".png")
                : args.savePath;

            var dir = Path.GetDirectoryName(Path.GetFullPath(savePath));
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllBytes(savePath, png);

            return "{\"path\":" + Quote(Path.GetFullPath(savePath)) +
                   ",\"width\":" + width + ",\"height\":" + height +
                   ",\"bytes\":" + png.Length +
                   ",\"camera\":" + Quote(PathOf(camera.transform)) + "}";
        }
        finally
        {
            camera.targetTexture = previousTarget;
            UnityEngine.RenderTexture.active = previous;
            RenderTexture.ReleaseTemporary(rt);
        }
    }

    private static string ImageDiff(string json)
    {
        var args = Parse<DiffArgs>(json);
        if (!File.Exists(args.pathA)) throw new ArgumentException("file not found: " + args.pathA);
        if (!File.Exists(args.pathB)) throw new ArgumentException("file not found: " + args.pathB);

        var a = new Texture2D(2, 2, TextureFormat.RGB24, false);
        var b = new Texture2D(2, 2, TextureFormat.RGB24, false);
        try
        {
            a.LoadImage(File.ReadAllBytes(args.pathA));
            b.LoadImage(File.ReadAllBytes(args.pathB));

            if (a.width != b.width || a.height != b.height)
            {
                return "{\"sameSize\":false,\"sizeA\":\"" + a.width + "x" + a.height +
                       "\",\"sizeB\":\"" + b.width + "x" + b.height + "\",\"diffRatio\":1.0}";
            }

            var pa = a.GetPixels32();
            var pb = b.GetPixels32();
            var threshold = Mathf.Clamp(args.threshold <= 0f ? 0.02f : args.threshold, 0.001f, 1f) * 255f;

            var diff = 0;
            for (var i = 0; i < pa.Length; i++)
            {
                var d = Mathf.Abs(pa[i].r - pb[i].r) + Mathf.Abs(pa[i].g - pb[i].g) + Mathf.Abs(pa[i].b - pb[i].b);
                if (d / 3f > threshold) diff++;
            }

            var ratio = (float)diff / pa.Length;
            return "{\"sameSize\":true,\"width\":" + a.width + ",\"height\":" + a.height +
                   ",\"diffPixels\":" + diff + ",\"totalPixels\":" + pa.Length +
                   ",\"diffRatio\":" + ratio.ToString("0.00000") + "}";
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(a);
            UnityEngine.Object.DestroyImmediate(b);
        }
    }

    #region 辅助

    private static T Parse<T>(string json) where T : new()
    {
        if (string.IsNullOrEmpty(json) || json.Trim() == "null") return new T();
        var value = JsonUtility.FromJson<T>(json);
        return value ?? new T();
    }

    private static GameObject RequireObject(string path)
    {
        if (string.IsNullOrEmpty(path)) throw new ArgumentException("path required");
        var go = GameObject.Find(path);
        if (go == null) throw new ArgumentException("object not found: " + path);
        return go;
    }

    private static Camera ResolveCamera(string name)
    {
        if (!string.IsNullOrEmpty(name))
        {
            var go = GameObject.Find(name);
            var cam = go != null ? go.GetComponent<Camera>() : null;
            if (cam != null) return cam;
        }

        var tagged = Camera.main;
        if (tagged != null) return tagged;

        var any = UnityEngine.Object.FindObjectsOfType<Camera>().FirstOrDefault();
        if (any == null) throw new ArgumentException("no camera in scene");
        return any;
    }

    private static readonly Dictionary<string, Type> typeCache = new Dictionary<string, Type>();

    private static Type FindType(string name)
    {
        if (string.IsNullOrEmpty(name)) throw new ArgumentException("component type required");

        Type cached;
        if (typeCache.TryGetValue(name, out cached)) return cached;

        var result = Type.GetType(name);
        if (result == null) result = Type.GetType("UnityEngine." + name + ", UnityEngine");
        if (result == null) result = Type.GetType("UnityEngine.UI." + name + ", UnityEngine.UI");

        if (result == null)
        {
            foreach (var assembly in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type[] types;
                try { types = assembly.GetTypes(); }
                catch { continue; }

                foreach (var t in types)
                {
                    if (t.FullName == name) { result = t; break; }
                    if (result == null && t.Name == name && typeof(Component).IsAssignableFrom(t)) result = t;
                }

                if (result != null && result.FullName == name) break;
            }
        }

        if (result != null) typeCache[name] = result;
        return result;
    }

    private static void ApplyValue(SerializedProperty prop, string value)
    {
        switch (prop.propertyType)
        {
            case SerializedPropertyType.Integer:
            case SerializedPropertyType.Enum:
                prop.intValue = int.Parse(value);
                break;
            case SerializedPropertyType.Float:
                prop.floatValue = float.Parse(value, System.Globalization.CultureInfo.InvariantCulture);
                break;
            case SerializedPropertyType.Boolean:
                prop.boolValue = value == "1" || value.Equals("true", StringComparison.OrdinalIgnoreCase);
                break;
            case SerializedPropertyType.String:
                prop.stringValue = value;
                break;
            case SerializedPropertyType.Vector3:
                prop.vector3Value = ParseVector(value, prop.vector3Value);
                break;
            case SerializedPropertyType.Vector2:
                {
                    var p = ParseVector(value, Vector3.zero);
                    prop.vector2Value = new Vector2(p.x, p.y);
                    break;
                }
            case SerializedPropertyType.Color:
                {
                    var p = ParseVector(value, Vector3.one);
                    var alpha = 1f;
                    var parts = value.Split(',');
                    if (parts.Length > 3) float.TryParse(parts[3], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out alpha);
                    prop.colorValue = new Color(p.x, p.y, p.z, alpha);
                    break;
                }
            default:
                throw new ArgumentException("unsupported property type: " + prop.propertyType);
        }
    }

    private static string Describe(SerializedProperty prop)
    {
        switch (prop.propertyType)
        {
            case SerializedPropertyType.Integer:
            case SerializedPropertyType.Enum: return prop.intValue.ToString();
            case SerializedPropertyType.Float: return prop.floatValue.ToString(System.Globalization.CultureInfo.InvariantCulture);
            case SerializedPropertyType.Boolean: return prop.boolValue ? "true" : "false";
            case SerializedPropertyType.String: return prop.stringValue;
            case SerializedPropertyType.Vector3: return FormatVector(prop.vector3Value);
            case SerializedPropertyType.Vector2: return prop.vector2Value.x + "," + prop.vector2Value.y;
            case SerializedPropertyType.Color: return prop.colorValue.ToString();
            default: return prop.propertyType.ToString();
        }
    }

    private static Vector3 ParseVector(string value, Vector3 fallback)
    {
        if (string.IsNullOrEmpty(value)) return fallback;
        var parts = value.Split(new[] { ',', ' ' }, StringSplitOptions.RemoveEmptyEntries);
        if (parts.Length < 2) return fallback;

        var x = float.Parse(parts[0], System.Globalization.CultureInfo.InvariantCulture);
        var y = float.Parse(parts[1], System.Globalization.CultureInfo.InvariantCulture);
        var z = parts.Length > 2 ? float.Parse(parts[2], System.Globalization.CultureInfo.InvariantCulture) : fallback.z;
        return new Vector3(x, y, z);
    }

    private static string FormatVector(Vector3 v)
    {
        return v.x.ToString("0.###", System.Globalization.CultureInfo.InvariantCulture) + "," +
               v.y.ToString("0.###", System.Globalization.CultureInfo.InvariantCulture) + "," +
               v.z.ToString("0.###", System.Globalization.CultureInfo.InvariantCulture);
    }

    private static string PathOf(Transform t)
    {
        var stack = new Stack<string>();
        var current = t;
        while (current != null)
        {
            stack.Push(current.name);
            current = current.parent;
        }
        return string.Join("/", stack.ToArray());
    }

    private static string ComponentList(GameObject go)
    {
        var names = go.GetComponents<Component>()
            .Where(c => c != null)
            .Select(c => c.GetType().Name)
            .ToArray();

        var sb = new StringBuilder("[");
        for (var i = 0; i < names.Length; i++)
        {
            if (i > 0) sb.Append(',');
            sb.Append(Quote(names[i]));
        }
        return sb.Append(']').ToString();
    }

    private static string Bool(bool value) { return value ? "true" : "false"; }

    private static string Quote(string value) { return ToolCommandRouter.JsonString(value); }

    private static string Escape(string value)
    {
        var quoted = ToolCommandRouter.JsonString(value ?? "");
        return quoted.Substring(1, quoted.Length - 2);
    }

    #endregion
}
#endif
