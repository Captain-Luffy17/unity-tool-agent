#if UNITY_EDITOR
using System;
using System.Collections.Concurrent;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using UnityEditor;
using UnityEngine;

/// <summary>
/// Unity 侧的本地命令桥接：只监听 127.0.0.1，用最小 HTTP/1.1 实现接收 JSON 命令，
/// 所有 Unity API 调用都通过队列回到主线程执行（编辑器 API 非线程安全）。
///
/// 设计：不依赖第三方插件；每个请求带 id，便于上层 agent 记录轨迹与重试；
/// 端口默认 7877，可用环境变量 UNITY_TOOL_BRIDGE_PORT 覆盖。
/// </summary>
[InitializeOnLoad]
public static class UnityToolBridge
{
    public const int DefaultPort = 7877;
    public const string ProtocolVersion = "1.0";

    private static TcpListener listener;
    private static Thread acceptThread;
    private static volatile bool running;
    private static int port;

    private sealed class WorkItem
    {
        public string Op;
        public string ArgsJson;
        public string ResultJson;
        public Exception Error;
        public readonly ManualResetEventSlim Done = new ManualResetEventSlim(false);
    }

    private static readonly ConcurrentQueue<WorkItem> pending = new ConcurrentQueue<WorkItem>();

    static UnityToolBridge()
    {
        Log("ctor");
        EditorApplication.update += Watchdog;
        Start();
        AssemblyReloadEvents.beforeAssemblyReload += Stop;
        EditorApplication.quitting += Stop;
    }

    private static float lastStartAttempt = -999f;

    /// <summary>看门狗：编辑器重载/插件异常后自动把桥接拉起来（5 秒退避）。</summary>
    private static void Watchdog()
    {
        if (running) return;
        if (Time.realtimeSinceStartup - lastStartAttempt < 5f) return;
        lastStartAttempt = Time.realtimeSinceStartup;
        Start();
    }

    private static void Log(string message)
    {
        try
        {
            var dir = Path.Combine(Directory.GetCurrentDirectory(), "Temp", "agent-bridge");
            Directory.CreateDirectory(dir);
            File.AppendAllText(Path.Combine(dir, "bridge.log"),
                DateTime.Now.ToString("HH:mm:ss.fff") + "  " + message + Environment.NewLine);
        }
        catch
        {
            // 日志失败不影响主流程
        }
    }

    [MenuItem("Tools/FPS/Agent Bridge/Restart", priority = 900)]
    public static void RestartFromMenu()
    {
        Stop();
        Start();
    }

    public static void Start()
    {
        if (running) return;

        port = ReadPort();
        try
        {
            listener = new TcpListener(IPAddress.Loopback, port);
            listener.Server.SetSocketOption(SocketOptionLevel.Socket, SocketOptionName.ReuseAddress, true);
            listener.Start();
        }
        catch (Exception e)
        {
            Log("bind failed on port " + port + ": " + e.GetType().Name + " " + e.Message);
            Debug.LogWarning("[AgentBridge] 端口 " + port + " 不可用：" + e.Message);
            listener = null;
            return;
        }

        running = true;
        if (!watchdogRegistered)
        {
            EditorApplication.update += DrainQueue;
            watchdogRegistered = true;
        }

        acceptThread = new Thread(AcceptLoop) { IsBackground = true, Name = "UnityToolBridge" };
        acceptThread.Start();

        Log("started on " + port);
        Debug.Log("[AgentBridge] 已启动 http://127.0.0.1:" + port + "/command (protocol v" + ProtocolVersion + ")");
    }

    private static bool watchdogRegistered;

    public static void Stop()
    {
        running = false;
        if (watchdogRegistered)
        {
            EditorApplication.update -= DrainQueue;
            watchdogRegistered = false;
        }

        try { listener?.Stop(); } catch { }
        listener = null;

        WorkItem item;
        while (pending.TryDequeue(out item))
        {
            item.Error = new InvalidOperationException("bridge stopped");
            item.Done.Set();
        }

        Log("stopped");
    }

    private static int ReadPort()
    {
        var env = Environment.GetEnvironmentVariable("UNITY_TOOL_BRIDGE_PORT");
        int value;
        return int.TryParse(env, out value) && value > 0 ? value : DefaultPort;
    }

    private static void DrainQueue()
    {
        var budget = 8;
        WorkItem item;
        while (budget-- > 0 && pending.TryDequeue(out item))
        {
            try
            {
                item.ResultJson = ToolCommandRouter.Execute(item.Op, item.ArgsJson);
            }
            catch (Exception e)
            {
                item.Error = e;
            }
            finally
            {
                item.Done.Set();
            }
        }
    }

    private static void AcceptLoop()
    {
        while (running)
        {
            TcpClient client = null;
            try
            {
                client = listener.AcceptTcpClient();
            }
            catch
            {
                if (!running) return;
                continue;
            }

            var captured = client;
            ThreadPool.QueueUserWorkItem(delegate { HandleClient(captured); });
        }
    }

    private static void HandleClient(TcpClient client)
    {
        using (client)
        {
            try
            {
                client.ReceiveTimeout = 15000;
                var stream = client.GetStream();
                using (var reader = new StreamReader(stream, Encoding.UTF8, false, 8192, true))
                {
                    var requestLine = reader.ReadLine();
                    if (string.IsNullOrEmpty(requestLine)) return;

                    var parts = requestLine.Split(' ');
                    var method = parts.Length > 0 ? parts[0] : "";
                    var path = parts.Length > 1 ? parts[1] : "/";

                    var contentLength = 0;
                    string header;
                    while (!string.IsNullOrEmpty(header = reader.ReadLine()))
                    {
                        var idx = header.IndexOf(':');
                        if (idx <= 0) continue;
                        if (header.Substring(0, idx).Trim().Equals("Content-Length", StringComparison.OrdinalIgnoreCase))
                        {
                            int.TryParse(header.Substring(idx + 1).Trim(), out contentLength);
                        }
                    }

                    var body = contentLength > 0 ? new string(ReadChars(reader, contentLength)) : "";

                    if (method != "POST" || !path.StartsWith("/command"))
                    {
                        WriteResponse(stream, 404, "{\"ok\":false,\"error\":\"use POST /command\"}");
                        return;
                    }

                    WriteResponse(stream, 200, Dispatch(body));
                }
            }
            catch (Exception e)
            {
                try { WriteResponse(client.GetStream(), 500, "{\"ok\":false,\"error\":" + JsonString(e.Message) + "}"); }
                catch { }
            }
        }
    }

    private static char[] ReadChars(StreamReader reader, int count)
    {
        var buffer = new char[count];
        var read = 0;
        while (read < count)
        {
            var n = reader.Read(buffer, read, count - read);
            if (n <= 0) break;
            read += n;
        }
        return buffer;
    }

    private static void WriteResponse(NetworkStream stream, int status, string json)
    {
        var payload = Encoding.UTF8.GetBytes(json ?? "{}");
        var head = Encoding.ASCII.GetBytes(
            "HTTP/1.1 " + status + " " + (status == 200 ? "OK" : "Error") + "\r\n" +
            "Content-Type: application/json; charset=utf-8\r\n" +
            "Content-Length: " + payload.Length + "\r\n" +
            "Connection: close\r\n\r\n");

        stream.Write(head, 0, head.Length);
        stream.Write(payload, 0, payload.Length);
        stream.Flush();
    }

    private static string Dispatch(string body)
    {
        string id = null;
        string op;
        string args;

        try
        {
            var request = JsonUtility.FromJson<BridgeRequest>(body);
            if (request == null || string.IsNullOrEmpty(request.op))
            {
                return "{\"ok\":false,\"error\":\"missing op\"}";
            }
            id = request.id;
            op = request.op;
            args = request.args;
        }
        catch (Exception e)
        {
            return "{\"ok\":false,\"error\":" + JsonString("bad request: " + e.Message) + "}";
        }

        var item = new WorkItem { Op = op, ArgsJson = args };
        pending.Enqueue(item);

        if (!item.Done.Wait(TimeSpan.FromSeconds(20)))
        {
            return "{\"ok\":false,\"error\":\"unity main thread timeout\",\"id\":" + JsonString(id) + "}";
        }

        if (item.Error != null)
        {
            return "{\"ok\":false,\"error\":" + JsonString(item.Error.Message) + ",\"id\":" + JsonString(id) + "}";
        }

        return "{\"ok\":true,\"id\":" + JsonString(id) + ",\"data\":" + (item.ResultJson ?? "null") + "}";
    }

    [Serializable]
    private class BridgeRequest
    {
        public string id;
        public string op;
        public string args;
    }

    internal static string JsonString(string value)
    {
        if (value == null) return "null";
        var sb = new StringBuilder(value.Length + 8);
        sb.Append('"');
        foreach (var c in value)
        {
            switch (c)
            {
                case '"': sb.Append("\\\""); break;
                case '\\': sb.Append("\\\\"); break;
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
        return sb.ToString();
    }
}
#endif
