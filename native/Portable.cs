// First launch only. No service, installer, elevation or per-machine changes.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal sealed class Portable : Form {
    internal Exception Failure;
    readonly ProgressBar bar = new ProgressBar();
    readonly Label status = new Label();

    internal Portable(string root) {
        Text = "欧卡助手";
        Font = new Font("Microsoft YaHei UI", 10);
        Icon = Icon.ExtractAssociatedIcon(EuroGo.Self);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        ControlBox = false;
        BackColor = Color.FromArgb(20, 31, 45);
        ForeColor = Color.White;
        ClientSize = new Size(414, 134);
        var title = new Label { Text = "欧卡助手   ·   " + BuildInfo.Version,
            Font = new Font(Font.FontFamily, 15, FontStyle.Bold) };
        title.SetBounds(22, 18, 366, 36);
        status.Text = "首次打开，正在准备本地运行环境…";
        status.SetBounds(23, 61, 370, 28);
        status.ForeColor = Color.FromArgb(186, 208, 226);
        bar.SetBounds(26, 99, 361, 6);
        bar.Maximum = 1 + BuildInfo.Wheels.Length;
        Controls.AddRange(new Control[] { title, status, bar });
        Shown += async delegate {
            var progress = new Progress<int>(i => {
                if (IsDisposed) return;
                bar.Value = i;
                status.Text = i == bar.Maximum ? "即将打开助手…" : "首次打开，正在准备运行组件  " + i + " / " + bar.Maximum;
            });
            try { await Task.Run(() => Expand(root, progress)); }
            catch (Exception exc) { Failure = exc; }
            Close();
        };
    }

    static string Digest(string file) {
        using (var data = File.OpenRead(Integration.Local(file))) return EuroGo.Hash(data);
    }

    static void Extract(string name, string expected, string root, string prefix) {
        using (var data = Assembly.GetExecutingAssembly().GetManifestResourceStream(name)) {
            if (data == null || EuroGo.Hash(data) != expected)
                throw new InvalidDataException("程序不完整，请重新下载 EuroGo.exe。");
            data.Position = 0;
            using (var zip = new ZipArchive(data, ZipArchiveMode.Read, false, Encoding.UTF8)) {
                foreach (var entry in zip.Entries) {
                    string key = entry.FullName;
                    if (!key.StartsWith(prefix, StringComparison.Ordinal) || key.Contains(":") ||
                        key.Contains("\\") || key.Contains("..")) throw new InvalidDataException("程序包路径异常。");
                    if (key.EndsWith("/", StringComparison.Ordinal)) continue;
                    string file = Path.GetFullPath(Path.Combine(root, key.Substring(prefix.Length)));
                    if (!file.StartsWith(root + "\\", StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException("程序包路径越界。");
                    Directory.CreateDirectory(Path.GetDirectoryName(file));
                    using (var input = entry.Open())
                    using (var output = new FileStream(file, FileMode.CreateNew, FileAccess.Write))
                        input.CopyTo(output);
                }
            }
        }
    }

    internal static void Expand(string root, IProgress<int> progress) {
        root = Integration.Local(root);
        if (Directory.Exists(root) && Directory.GetFileSystemEntries(root).Length != 0)
            throw new IOException("运行目录已被占用，未覆盖任何文件。请检查 " + root);
        // Publish the whole cache at once. An interrupted extraction cannot become a runnable copy.
        string stage = root + "-" + Guid.NewGuid().ToString("N").Substring(0, 10);
        if (Directory.Exists(stage)) throw new IOException("暂存路径已被占用。");
        Directory.CreateDirectory(stage);
        try {
            Extract("EuroGo.zip", BuildInfo.Bundle, stage, "EUCarAssister/");
            int done = 1;
            progress.Report(done);
            string runtime = Path.Combine(stage, ".runtime");
            string site = Path.Combine(runtime, "site");
            foreach (var wheel in BuildInfo.Wheels) {
                Extract(wheel[0], wheel[1], site, "");
                progress.Report(++done);
            }
            File.WriteAllText(Path.Combine(site, "ready"), Digest(Path.Combine(stage, "wheels.lock.json")));
            File.WriteAllText(Path.Combine(runtime, "install.json"),
                "{\"format\":\"EUCarAssister-win64-v1\",\"portable\":true,\"plugins\":{},\"files\":{}}");
            File.WriteAllText(Path.Combine(stage, Integration.Marker), Integration.Identity);
            if (Directory.Exists(root)) Directory.Delete(root, false);
            Directory.Move(stage, root);
        } finally {
            if (Directory.Exists(stage) && (File.GetAttributes(stage) & FileAttributes.ReparsePoint) == 0)
                Directory.Delete(stage, true);
        }
    }

    // Only known 1.0.1 builds with the same runtime can be refreshed in place.
    // Never use a cache-provided manifest alone to authorize a repair.
    static void RefreshProgram(string root, string index, byte[] previous) {
        string hash;
        using (var stream = new MemoryStream(previous)) hash = EuroGo.Hash(stream);
        if (BuildInfo.Version != "1.0.1" ||
            (hash != "16665ee4efc772d1b3d8ca265f4965e5a1d50cfcf6477facb7c70c98b0457d50" &&
             hash != "9d01e25b0bb9462b03787b9563b318c0aa2c4d24c00b7c5bb14c39bf1a08a95a" &&
             hash != "aee3dd586ea6d1b45d44be043163e685a14afa7b7e03355453727ba1f7ed5325" &&
             hash != "beefd04ac290cebe54e2b51bb6dd83e72c429839bf7b424cfdd781e1e1a4f145" &&
             hash != "282a0c0fcf5d1291e67b2afce67bf79be204850f314462fdabe2a174c32bcdce"))
            throw new InvalidDataException("运行缓存与此版本不匹配，未覆盖本地文件。");
        var dashboard = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                     @"EUCarAssister\dashboard.lock");
        if (File.Exists(dashboard)) throw new IOException("请先关闭正在运行的欧卡助手，再打开新版。");

        var json = new JavaScriptSerializer();
        var old = json.Deserialize<Dictionary<string, string>>(Encoding.UTF8.GetString(previous));
        var allowed = new HashSet<string>(StringComparer.Ordinal) {
            "README.md", "euca/desktop.qss", "euca/gui.py", "euca/markings.py",
            "euca/settings.py", "euca/update_ui.py", "native/Portable.cs",
            "euca/navmap.py", "euca/navindex.py", "euca/nav.js",
            "SR中控屏.md", "euca/cabview.py", "euca/drawing.py", "euca/sr.py",
            "euca/surround.py", "euca/vehicles.py", "euca/vision.py",
            "euca/cab.py", "euca/instruments.py", "euca/nav.py", "euca/road.py",
            "euca/runtime.py", "euca/distribution.py", "euca/installer.py", "euca/update_apply.py"
        };
        var additions = new HashSet<string>(StringComparer.Ordinal) {
            "euca/calibration.py", "euca/laneindex.py", "euca/lanemap.py"
        };
        string stage = root + "-refresh-" + Guid.NewGuid().ToString("N");
        if (Directory.Exists(stage)) throw new IOException("暂存路径已被占用。");
        Directory.CreateDirectory(stage);
        try {
            Extract("EuroGo.zip", BuildInfo.Bundle, stage, "EUCarAssister/");
            string manifest = Path.Combine(stage, @"payload\checksums.json");
            if (Digest(manifest) != BuildInfo.Index) throw new InvalidDataException("内置清单校验失败。");
            var next = json.Deserialize<Dictionary<string, string>>(File.ReadAllText(manifest));
            if (next.Count != old.Count + additions.Count)
                throw new InvalidDataException("此版本需要完整更新。");
            var changes = new List<string>();
            foreach (string name in additions) {
                string expected;
                string relative = name.Replace('/', '\\');
                string target = Integration.Local(Path.Combine(root, relative));
                if (old.ContainsKey(name) || !next.TryGetValue(name, out expected) ||
                    Digest(Path.Combine(stage, relative)) != expected)
                    throw new InvalidDataException("新增组件未通过校验。");
                if (File.Exists(target) && Digest(target) == expected) continue;
                if (File.Exists(target) || Directory.Exists(target))
                    throw new InvalidDataException("新增组件与本地文件同名，已保留本地文件。");
                changes.Add(name);
            }
            foreach (var item in old) {
                string expected;
                if (!next.TryGetValue(item.Key, out expected) ||
                    (expected != item.Value && !allowed.Contains(item.Key)))
                    throw new InvalidDataException("此版本需要完整更新。");
                string relative = item.Key.Replace('/', '\\');
                string current = Digest(Path.Combine(root, relative));
                if (current == expected) continue; // Also handles an interrupted refresh.
                if (current != item.Value || Digest(Path.Combine(stage, relative)) != expected)
                    throw new InvalidDataException("运行文件已改变，已保留本地文件。");
                changes.Add(item.Key);
            }
            // Publish the index last. Until then either verified revision of each
            // changed file is safe to resume from. No caches or user data are moved.
            foreach (string name in changes) {
                string target = Integration.Local(Path.Combine(root, name.Replace('/', '\\')));
                if (additions.Contains(name)) {
                    // Move never overwrites an existing file. A partial update
                    // is accepted only if the installed digest matches exactly.
                    File.Move(Path.Combine(stage, name), target);
                    continue;
                }
                if (Digest(target) != old[name]) throw new IOException("程序文件已改变，请重新打开助手。");
                File.Replace(Path.Combine(stage, name), target, null);
            }
            File.Replace(manifest, index, null);
        } finally {
            if (Directory.Exists(stage) && (File.GetAttributes(stage) & FileAttributes.ReparsePoint) == 0)
                Directory.Delete(stage, true);
        }
    }

    internal static void Verify(string root, bool runtime = true) {
        // A signed in-app update replaces the inner files, never the file in Downloads.
        root = Integration.Local(root);
        string engine = Integration.Local(Path.Combine(root, "EuroGo.exe"));
        var cached = new Version(FileVersionInfo.GetVersionInfo(engine).ProductVersion);
        var bundled = new Version(BuildInfo.Version);
        string index = Integration.Local(Path.Combine(root, @"payload\checksums.json"));
        if (cached < bundled)
            throw new IOException("请先从原版助手的设置更新软件，或在原版中卸载后再打开新版。");
        if (new FileInfo(index).Length > 1024 * 1024)
            throw new InvalidDataException("运行缓存与此版本不匹配，未覆盖本地文件。");
        if (cached == bundled && Digest(index) != BuildInfo.Index) {
            RefreshProgram(root, index, File.ReadAllBytes(index));
            if (Digest(index) != BuildInfo.Index) throw new InvalidDataException("更新后的清单校验失败。");
        }
        var files = new JavaScriptSerializer().Deserialize<Dictionary<string, string>>(File.ReadAllText(index));
        if (!files.ContainsKey("EuroGo.exe") || !files.ContainsKey("payload/python/pythonw.exe") ||
            !files.ContainsKey("euca/__main__.py") || !files.ContainsKey("wheels.lock.json"))
            throw new InvalidDataException("运行清单不完整。");
        foreach (var item in files) {
            if (item.Key.Contains("..") || item.Key.Contains(":") || item.Key.Contains("\\") ||
                item.Key.StartsWith("/", StringComparison.Ordinal) || Digest(Path.Combine(root, item.Key.Replace('/', '\\'))) != item.Value)
                throw new InvalidDataException("运行文件已改变，请保留个人文件并重新准备助手缓存。");
        }
        var ready = Integration.Local(Path.Combine(root, @".runtime\site\ready"));
        if (runtime && (!File.Exists(ready) || File.ReadAllText(ready) != files["wheels.lock.json"]))
            throw new InvalidDataException("运行库不完整，请使用 EuroGo.exe --repair 重新配置。");
    }
}
