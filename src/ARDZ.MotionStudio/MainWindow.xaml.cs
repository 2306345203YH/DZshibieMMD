using System.Diagnostics;
using System.Globalization;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Windows;
#if ARXJ
using ARCameraConverter;
#endif
using Microsoft.Web.WebView2.Core;
using Microsoft.Win32;

namespace ARDZ.MotionStudio;

public partial class MainWindow : Window
{
    private const string Home = "https://viewer.ardz.local/index.html";
    private readonly string root;
    private CoreWebView2 web = null!;
    private string? model, input, capture, output, motion, package, pose;
    private bool mirrored, busy, recording, cancelled, closed;
    private int serial;
    private Process? worker;
    private readonly Dictionary<string, (int Id, string Path)> files = new();
    private static readonly string[] Images = [".png", ".jpg", ".jpeg", ".bmp", ".webp"];
    private static readonly string[] Models = [".pmx", ".pmd", ".glb", ".vrm"];
    private const string MediaFilter = "图片或视频|*.png;*.jpg;*.jpeg;*.bmp;*.webp;*.mp4;*.mov;*.avi;*.mkv;*.webm;*.wmv";
    private string Python => Path.Combine(root, ".venv311", "Scripts", "python.exe");
    private string Outputs => Path.Combine(root, "data", "outputs");
    private readonly Dictionary<string, string> examples = new();

    public MainWindow()
    {
        InitializeComponent();
        Width = Math.Min(Width, SystemParameters.WorkArea.Width);
        Height = Math.Min(Height, SystemParameters.WorkArea.Height);
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir != null && !File.Exists(Path.Combine(dir.FullName, "src", "PoseBackend", "capture_video.py")))
            dir = dir.Parent;
        root = dir?.FullName ?? AppContext.BaseDirectory;
        var samples = Path.Combine(Outputs, "samples");
        if (Directory.Exists(samples))
            foreach (var folder in Directory.EnumerateDirectories(samples).Order())
                if (File.Exists(Path.Combine(folder, "studio.json")))
                    examples.Add(Path.GetFileName(folder), Path.Combine(folder, "studio.json"));
        var white = Path.Combine(Outputs, "white-model-studio", "studio.json");
        if (examples.Count == 0 && File.Exists(white)) examples.Add("白模舞蹈", white);
        Closed += (_, _) =>
        {
            closed = true;
            if (worker is { HasExited: false }) worker.Kill(true);
            Browser.Dispose();
        };
    }

    private async void Window_Loaded(object sender, RoutedEventArgs e)
    {
        try
        {
            if (!File.Exists(Python))
                throw new FileNotFoundException(@"请在 ARDZ 项目的 dist 目录打开软件，缺少 " + Python);
            var assembly = Assembly.GetExecutingAssembly();
            var cache = Path.Combine(root, "cache", "studio");
            var assets = Directory.CreateDirectory(Path.Combine(cache, assembly.ManifestModule.ModuleVersionId.ToString("N"))).FullName;
            foreach (var item in assembly.GetManifestResourceNames().Where(name => name.StartsWith("viewer/")))
            {
                var path = Path.Combine(assets, item["viewer/".Length..]);
                using var stream = assembly.GetManifestResourceStream(item)!;
                if (File.Exists(path) && (new FileInfo(path).Length == stream.Length ||
                    (item == "viewer/index.html" && File.ReadAllText(path).Contains("studio.js")))) continue;
                using var file = File.Create(path);
                stream.CopyTo(file);
            }
            var page = Path.Combine(assets, "index.html");
            var html = File.ReadAllText(page);
            if (!html.Contains("studio.js"))
                File.WriteAllText(page, html.Replace("</head>", "<link rel='stylesheet' href='studio.css'></head>")
                    .Replace("</body>", File.ReadAllText(Path.Combine(assets, "shell.html")) +
                        "<script src='studio.js'></script></body>"));
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(cache, "profile"));
            await Browser.EnsureCoreWebView2Async(env);
            web = Browser.CoreWebView2;
            web.Settings.AreDefaultContextMenusEnabled = false;
            web.Settings.IsStatusBarEnabled = false;
            web.Settings.IsZoomControlEnabled = false;
            web.Settings.IsBuiltInErrorPageEnabled = false;
            web.AddWebResourceRequestedFilter("https://viewer.ardz.local/*", CoreWebView2WebResourceContext.All);
            web.WebResourceRequested += (_, args) => ServeFile(args, assets);
            web.NavigationStarting += (_, args) => args.Cancel = args.Uri != Home;
            web.NewWindowRequested += (_, args) => args.Handled = true;
            web.PermissionRequested += (_, args) => args.State = CoreWebView2PermissionState.Deny;
            web.WebMessageReceived += OnMessage;
            web.Navigate(Home);
        }
        catch (Exception ex)
        {
            MessageBox.Show(this, ex.Message, "ARDZ 启动失败", MessageBoxButton.OK, MessageBoxImage.Error);
            Close();
        }
    }

    private void Post(object data)
    {
        if (!closed) web.PostWebMessageAsJson(JsonSerializer.Serialize(data));
    }

    private string Map(string kind, string path)
    {
        if (!File.Exists(path)) throw new FileNotFoundException("找不到文件 " + path);
        files[kind] = (++serial, path);
        return $"https://viewer.ardz.local/files/{kind}/{serial}/{Uri.EscapeDataString(Path.GetFileName(path))}";
    }

    private void ServeFile(CoreWebView2WebResourceRequestedEventArgs e, string assets)
    {
        var env = web.Environment;
        var parts = new Uri(e.Request.Uri).AbsolutePath.Split('/', 5);
        e.Response = env.CreateWebResourceResponse(null, 404, "Not Found", "");
        if (parts.Length == 2)
        {
            var mime = parts[1] switch
            {
                "index.html" => "text/html", "studio.js" or "viewer.js" => "text/javascript",
                "studio.css" => "text/css", "icons.svg" => "image/svg+xml", _ => null
            };
            if (mime != null) e.Response = env.CreateWebResourceResponse(File.OpenRead(Path.Combine(assets, parts[1])), 200, "OK",
                $"Content-Type: {mime}; charset=utf-8\r\nCache-Control: no-store");
            return;
        }
        if (parts.Length != 5 || parts[1] != "files" || !files.TryGetValue(parts[2], out var file) || parts[3] != file.Id.ToString()) return;
        try
        {
            var folder = Path.GetDirectoryName(file.Path)! + Path.DirectorySeparatorChar;
            var path = Path.GetFullPath(Uri.UnescapeDataString(parts[4]), folder);
            var type = Path.GetExtension(path).ToLowerInvariant() switch
            {
                ".png" => "image/png", ".jpg" or ".jpeg" => "image/jpeg", ".bmp" => "image/bmp",
                ".webp" => "image/webp", ".tga" or ".sph" or ".spa" => "image/x-tga",
                ".mp4" or ".mov" => "video/mp4", ".webm" => "video/webm",
                _ => "application/octet-stream"
            };
            if (path != file.Path && (parts[2] != "model" || !type.StartsWith("image/") ||
                !path.StartsWith(folder, StringComparison.OrdinalIgnoreCase))) return;
            if (!File.Exists(path)) return;
            var size = new FileInfo(path).Length;
            var headers = $"Content-Type: {type}\r\nCache-Control: no-store\r\nAccept-Ranges: bytes\r\n";
            if (e.Request.Headers.Contains("Range"))
            {
                var range = Regex.Match(e.Request.Headers.GetHeader("Range"), @"^bytes=(\d+)-(\d*)$");
                if (!long.TryParse(range.Groups[1].Value, out var start) || start >= size) return;
                var end = long.TryParse(range.Groups[2].Value, out var last) ? Math.Min(last, size - 1) : size - 1;
                if (end < start) return;
                var bytes = new byte[Math.Min(end - start + 1, 4 * 1024 * 1024)];
                using var stream = File.OpenRead(path);
                stream.Position = start;
                stream.ReadExactly(bytes);
                headers += $"Content-Range: bytes {start}-{start + bytes.Length - 1}/{size}\r\nContent-Length: {bytes.Length}";
                e.Response = env.CreateWebResourceResponse(new MemoryStream(bytes), 206, "Partial Content", headers);
            }
            else
            {
                e.Response = env.CreateWebResourceResponse(File.OpenRead(path), 200, "OK", headers + $"Content-Length: {size}");
            }
        }
        catch (ArgumentException) { e.Response = env.CreateWebResourceResponse(null, 400, "Bad Request", ""); }
        catch (IOException) { e.Response = env.CreateWebResourceResponse(null, 500, "Read Failed", ""); }
        catch (UnauthorizedAccessException) { e.Response = env.CreateWebResourceResponse(null, 403, "Access Denied", ""); }
    }

    private static string StringField(JsonElement data, string key) =>
        data.GetProperty(key).GetString() ?? throw new InvalidDataException("缺少参数 " + key);

    private async void OnMessage(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (e.Source != Home || closed) return;
        using var document = JsonDocument.Parse(e.WebMessageAsJson);
        var data = document.RootElement;
        var cmd = StringField(data, "cmd");
        int id = data.GetProperty("id").GetInt32();
        bool ownsJob = false;
        try
        {
            object? value = null;
            if (cmd == "stop")
            {
                if (worker is { HasExited: false })
                {
                    if (recording) await worker.StandardInput.WriteLineAsync("stop");
                    else { cancelled = true; worker.Kill(true); }
                }
            }
            else
            {
                if (busy) throw new InvalidOperationException("请等待当前任务结束。");
                ownsJob = busy = true;
                switch (cmd)
                {
                    case "examples": value = examples.Keys; break;
                    case "ready":
                        var args = Environment.GetCommandLineArgs();
                        if (args.Length == 3 && Models.Contains(Path.GetExtension(args[1]).ToLowerInvariant()))
                        {
                            model = Require(Path.GetFullPath(args[1]));
                            input = Require(Path.GetFullPath(args[2]));
                            value = new { model = ModelInfo(model), source = SourceInfo(input), mirrored = false };
                            break;
                        }
                        var file = args.Length == 2 ? Path.GetFullPath(args[1]) : examples.Values.FirstOrDefault();
                        if (file != null && Path.GetExtension(file) == ".json") value = OpenJob(file);
                        break;
                    case "example": value = OpenJob(examples[StringField(data, "name")]); break;
                    case "open":
                        if (Pick("打开已有任务", "识别记录|studio.json;motion.json", Outputs) is string job)
                            value = OpenJob(job);
                        break;
                    case "model":
                        var library = Path.GetFullPath(Path.Combine(root, "..", "ARXJ"));
                        if (Pick("选择模型", "MMD 与人形模型|*.pmx;*.pmd;*.vrm;*.glb", Directory.Exists(library) ? library : root) is string path)
                        {
                            model = path;
                            ResetOutput();
                            value = ModelInfo(path);
                        }
                        break;
                    case "source":
                        if (Pick("选择图片或视频", MediaFilter, root) is string source)
                        {
                            input = source;
                            capture = null;
                            ResetOutput();
                            value = SourceInfo(source);
                        }
                        break;
                    case "run":
                    case "camera": value = await ProcessAsync(data, cmd == "camera"); break;
                    case "export": value = Export(StringField(data, "format")); break;
                    case "folder":
                        if (output != null) Process.Start(new ProcessStartInfo(output) { UseShellExecute = true });
                        break;
                    default: throw new InvalidDataException("未知操作 " + cmd);
                }
            }
            Post(new { id, value });
        }
        catch (Exception ex)
        {
            Post(new { id, error = ex.Message });
        }
        finally
        {
            if (ownsJob) busy = false;
        }
    }

    private string? Pick(string title, string filter, string folder)
    {
        var dialog = new OpenFileDialog { Title = title, Filter = filter, CheckFileExists = true, InitialDirectory = folder };
        return dialog.ShowDialog(this) == true ? dialog.FileName : null;
    }

    private object ModelInfo(string path) => new { name = Path.GetFileName(path), path, url = Map("model", path) };
    private static bool IsImage(string path) => Images.Contains(Path.GetExtension(path).ToLowerInvariant());
    private object SourceInfo(string path) => new { name = Path.GetFileName(path), path, url = Map("source", path), image = IsImage(path) };

    private void ResetOutput() => output = motion = package = pose = null;
    private static JsonElement Load(string path) => JsonSerializer.Deserialize<JsonElement>(File.ReadAllText(path));
    private static string Require(string path) => File.Exists(path) ? path : throw new FileNotFoundException("找不到文件 " + path);
    private static string NewName() => DateTime.Now.ToString("yyyyMMdd-HHmmss-fff", CultureInfo.InvariantCulture);

    private object OpenJob(string path)
    {
        var file = Load(Require(path));
        var format = StringField(file, "format");
        if (format != "ARDZStudio" && format != "ARDZMotion") throw new InvalidDataException("请选择 studio.json 或 motion.json。");
        var isJob = format == "ARDZStudio";
        var folder = Path.GetDirectoryName(path)!;
        var captureDir = isJob ? Path.GetFullPath(StringField(file, "capture"), folder) : folder;
        var report = Load(Path.Combine(captureDir, "report.json"));
        var original = StringField(report, "input");
        var isImage = IsImage(original);
        var normalized = Path.Combine(captureDir, isImage ? "source.png" : "source.mp4");
        var src = File.Exists(normalized) ? normalized : Require(original);
        var target = isJob ? Require(StringField(file, "model")) : model;
        if (target != null && !Models.Contains(Path.GetExtension(target).ToLowerInvariant()))
            throw new InvalidDataException("模型格式不受支持。");
        var settings = isJob ? file.GetProperty("settings") : default;
        mirrored = isJob ? settings.GetProperty("mirror").GetBoolean() : file.GetProperty("poseBackend").GetProperty("mirrored").GetBoolean();
        capture = captureDir;
        input = original;
        model = target;
        ResetOutput();
        return new
        {
            source = isJob ? null : SourceInfo(src), model = target == null ? null : ModelInfo(target),
            settings = isJob ? (JsonElement?)settings : null, mirrored, captured = true,
            result = isJob ? Result(folder, captureDir, original) : null
        };
    }

    private string SourceName(string folder, string original) =>
        examples.ContainsValue(Path.Combine(folder, "studio.json"))
            ? Path.GetFileName(folder) + Path.GetExtension(original) : Path.GetFileName(original);

    private object Result(string folder, string captureDir, string original)
    {
        var vmd = Require(Path.Combine(folder, "motion.vmd"));
        var zip = Require(Path.Combine(folder, "motion.arcaction.zip"));
        var vpd = IsImage(original) ? Require(Path.Combine(folder, "motion.vpd")) : null;
        var report = Load(Path.Combine(folder, "retarget-report.json"));
        var tracks = report.GetProperty("vmd");
#if ARXJ
        var info = VmdValidator.Read(vmd);
        if (info.BoneFrames <= 0 || info.BoneFrames != tracks.GetProperty("boneFrames").GetInt32() ||
            info.MaxFrame != tracks.GetProperty("maxFrame").GetInt32())
            throw new InvalidDataException("VMD 骨骼帧与动作报告不一致。");
#else
        // MotionCore emits dense 111-byte bone records followed by five empty sections.
        using (var reader = new BinaryReader(File.OpenRead(vmd)))
        {
            if (!reader.ReadBytes(30).AsSpan().StartsWith("Vocaloid Motion Data 0002"u8))
                throw new InvalidDataException("VMD 文件头不正确。");
            reader.BaseStream.Position = 50;
            var count = reader.ReadInt32();
            if (count <= 0 || count != tracks.GetProperty("boneFrames").GetInt32() ||
                reader.BaseStream.Length != 54L + 111L * count + 20)
                throw new InvalidDataException("VMD 骨骼帧数或文件长度不正确。");
            reader.BaseStream.Position = 54L + 111L * (count - 1) + 15;
            if (reader.ReadInt32() != tracks.GetProperty("maxFrame").GetInt32())
                throw new InvalidDataException("VMD 末帧与报告不一致。");
        }
#endif
        using var archive = ZipFile.OpenRead(zip);
        if (archive.GetEntry("motion.vmd")?.Length != new FileInfo(vmd).Length || archive.GetEntry("manifest.json") == null)
            throw new InvalidDataException("ARXJ 动作包不完整。");
        var source = Path.Combine(captureDir, IsImage(original) ? "source.png" : "source.mp4");
        var overlay = Path.Combine(captureDir, IsImage(original) ? "overlay.png" : "overlay.mp4");
        var result = new
        {
            motion = Map("motion", vmd), overlay = Map("overlay", overlay),
            source = SourceInfo(File.Exists(source) ? source : original),
            name = SourceName(folder, original), summary = Load(Path.Combine(captureDir, "report.json")).GetProperty("summary"),
            report, hasPose = vpd != null, folder
        };
        (output, motion, package, pose) = (folder, vmd, zip, vpd);
        return result;
    }

    private async Task<object> ProcessAsync(JsonElement data, bool camera)
    {
        if (model == null) throw new InvalidOperationException("请先导入模型。");
        if (!camera && input == null) throw new InvalidOperationException("请选择图片或视频。");
        var settings = data.GetProperty("settings");
        bool mirror = settings.GetProperty("mirror").GetBoolean();
        var scale = (17 * settings.GetProperty("scale").GetDouble()).ToString("G6", CultureInfo.InvariantCulture);
        string yaw = settings.GetProperty("yaw").GetRawText();
        List<string> mapping = ["--model", model, "--root-scale", scale];
        if (!settings.GetProperty("lock").GetBoolean()) mapping.Add("--no-foot-lock");
        var folder = Directory.CreateDirectory(Path.Combine(Outputs, "ui-" + NewName())).FullName;
        ResetOutput();
        cancelled = false;
        if (camera || capture == null || mirrored != mirror)
        {
            string kind = camera ? "camera" : IsImage(input!) ? "image" : "video";
            List<string> args = [Path.Combine(root, "src", "PoseBackend", $"capture_{kind}.py"), "--output-dir", folder];
            if (mirror) args.Add("--mirror");
            if (camera)
            {
                args.AddRange(mapping);
                args.AddRange(["--yaw", yaw]);
                if (settings.GetProperty("unity").GetBoolean())
                    args.AddRange(["--live-file", Path.Combine(root, "data", "cache", "live-pose.json")]);
            }
            else args.AddRange(["--input", input!]);
            await RunAsync(args, camera);
            if (camera) input = Require(Path.Combine(folder, "source.mp4"));
            capture = folder;
            mirrored = mirror;
        }
        Post(new { type = "progress", value = 91, text = "正在匹配骨骼与生成动作" });
        var source = input!;
        List<string> options = [
            Path.Combine(root, "src", "MotionCore", "retarget_vmd.py"),
            "--motion", Path.Combine(capture, "motion.json"), "--output-dir", folder, "--output-name", "motion",
            "--display-name", Path.GetFileNameWithoutExtension(source) + " · " + Path.GetFileName(folder)[3..],
            "--smooth", settings.GetProperty("smooth").GetRawText(), "--yaw-degrees", yaw
        ];
        options.AddRange(mapping);
        await RunAsync(options, false);
        var result = Result(folder, capture, source);
        File.WriteAllText(Path.Combine(folder, "studio.json"), JsonSerializer.Serialize(new
        {
            format = "ARDZStudio", version = 2, model, capture = Path.GetRelativePath(folder, capture), settings
        }));
        return result;
    }

    private async Task RunAsync(List<string> args, bool camera)
    {
        var start = new ProcessStartInfo(Python)
        {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = camera, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        start.Environment["PYTHONUTF8"] = "1";
        start.ArgumentList.Add("-u");
        foreach (var arg in args) start.ArgumentList.Add(arg);
        using var process = Process.Start(start) ?? throw new InvalidOperationException("动作处理程序启动失败。");
        worker = process;
        recording = camera;
        try
        {
            var errors = process.StandardError.ReadToEndAsync();
            while (await process.StandardOutput.ReadLineAsync() is string line)
            {
                if (line.StartsWith("LIVE "))
                {
                    if (!closed) web.PostWebMessageAsJson("{\"type\":\"live\",\"data\":" + line[5..] + "}");
                    continue;
                }
                var match = Regex.Match(line, @"processed (\d+)/(\d+)");
                if (match.Success && int.TryParse(match.Groups[2].Value, out int total) && total > 0)
                {
                    int count = int.Parse(match.Groups[1].Value);
                    Post(new { type = "progress", value = Math.Min(90, count * 90 / total), text = $"识别中  {count} / {total} 帧" });
                }
            }
            await process.WaitForExitAsync();
            var stderr = (await errors).Trim();
            if (cancelled) throw new OperationCanceledException("本次处理已取消。");
            if (process.ExitCode != 0)
            {
                var error = stderr.Split('\n').Last();
                throw new InvalidOperationException(error.Length > 0 ? error.Replace("ERROR ", "") : $"动作处理失败，退出码 {process.ExitCode}");
            }
        }
        finally
        {
            worker = null;
            recording = false;
        }
    }

    private string? Export(string format)
    {
        var (path, extension) = format switch
        {
            "vmd" => (motion, ".vmd"), "vpd" => (pose, ".vpd"), "package" => (package, ".arcaction.zip"),
            _ => throw new InvalidDataException("未知格式")
        };
        if (path == null) throw new InvalidOperationException("请先完成识别。");
        var name = Path.GetFileNameWithoutExtension(SourceName(output!, input!));
        var dialog = new SaveFileDialog
        {
            Title = "导出动作", FileName = name + extension, OverwritePrompt = true, AddExtension = true,
            DefaultExt = extension, Filter = $"动作文件|*{extension}"
        };
        if (dialog.ShowDialog(this) != true) return null;
        if (!string.Equals(dialog.FileName, path, StringComparison.OrdinalIgnoreCase))
            File.Copy(Require(path), dialog.FileName, true);
        return dialog.FileName;
    }
}
