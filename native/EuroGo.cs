// Shared by the standalone player and its small in-cache maintenance launcher.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class EuroGo {
    internal const string Title = "欧卡助手";
    internal static readonly string Self = Application.ExecutablePath;
    internal static readonly string Home = Path.GetDirectoryName(Self);

    internal static string Hash(Stream data) {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(data)).Replace("-", "").ToLowerInvariant();
    }

    internal static void Local(string path) {
        Integration.Local(path);
    }

    internal static ProcessStartInfo Python(string root, bool gui, string arguments) {
        string path = Path.Combine(root, @"payload\python", gui ? "pythonw.exe" : "python.exe");
        if (!File.Exists(path) && !Directory.Exists(Path.Combine(root, "payload")))
            path = Path.Combine(root, @".venv\Scripts", gui ? "pythonw.exe" : "python.exe");
        if (!File.Exists(path)) throw new IOException("缺少运行环境，请重新下载完整的 EuroGo.exe。");
        return new ProcessStartInfo(path, "-B -E -s -u -m euca" + arguments) {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true
        };
    }

    internal static void Launch(string root, bool cab) {
        using (var app = Process.Start(Python(root, true, cab ? " --cab" : ""))) {
            if (app.WaitForExit(1300) && app.ExitCode != 0)
                throw new IOException("助手启动失败，请关闭其他实例后重试，或使用配置游戏功能。");
        }
    }

    // The installed launcher must be unlocked before the program files can be removed.
    static void StartUninstaller(int wait) {
        string worker = Path.Combine(Path.GetTempPath(), "EuroGo-" + Guid.NewGuid().ToString("N") + ".exe");
        File.Copy(Self, worker, false);
        try {
            Process.Start(new ProcessStartInfo(worker, "--remove-cache --wait " + wait) {
                WorkingDirectory = Path.GetDirectoryName(worker), UseShellExecute = false
            }).Dispose();
        } catch {
            File.Delete(worker);
            throw;
        }
    }

    static void CleanupWorker() {
        // No user paths in the command. Only the unique, independently verified temp copy.
        string shell = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
        var info = new ProcessStartInfo(shell,
            "-NoProfile -NonInteractive -Command \"Wait-Process -Id $env:EG_WAIT -ErrorAction SilentlyContinue; " +
            "if ($env:EG_TEMP -match '^EuroGo-[a-f0-9]{32}\\.exe$') { Remove-Item -LiteralPath " +
            "(Join-Path ([IO.Path]::GetTempPath()) $env:EG_TEMP) -Force -ErrorAction SilentlyContinue }\"") {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Environment.SystemDirectory
        };
        info.EnvironmentVariables["EG_WAIT"] = Process.GetCurrentProcess().Id.ToString();
        info.EnvironmentVariables["EG_TEMP"] = Path.GetFileName(Self);
        try { Process.Start(info).Dispose(); } catch { /* OS temp cleanup can reclaim this copy. */ }
    }

    [STAThread]
    public static int Main(string[] args) {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        bool temporary = false;
        try {
            string root = Home;
            string mode = args.Length == 0 ? "" : args[0];
            int wait = 0;
            if (args.Length > 1 && (args.Length != 3 || args[1] != "--wait" ||
                !Int32.TryParse(args[2], out wait) || wait < 0)) throw new ArgumentException("启动参数错误。");
#if SINGLE
            root = Integration.Cache;
            if (mode != "" && mode != "--cab" && mode != "--repair" && mode != "--map" && mode != "--uninstall")
                throw new ArgumentException("不支持此启动参数。");
#else
            if (mode == "--remove-cache") {
                root = Integration.Cache;
                if (!Integration.IsPortable(root) ||
                    !String.Equals(Path.GetDirectoryName(Self), Path.GetTempPath().TrimEnd('\\'), StringComparison.OrdinalIgnoreCase) ||
                    !System.Text.RegularExpressions.Regex.IsMatch(Path.GetFileName(Self), @"^EuroGo-[a-f0-9]{32}\.exe$"))
                    throw new IOException("无法确认助手缓存位置。");
                using (var installed = File.OpenRead(Path.Combine(root, "EuroGo.exe")))
                using (var current = File.OpenRead(Self))
                    if (Hash(current) != Hash(installed)) throw new IOException("缓存版本已改变，请重试。");
                mode = "--uninstall";
                temporary = true;
            } else if (mode == "--uninstall" && Integration.IsPortable(root)) {
                StartUninstaller(wait);
                return 0;
            }
            if (mode != "" && mode != "--cab" && mode != "--repair" && mode != "--map" && mode != "--uninstall")
                throw new ArgumentException("不支持此启动参数。");
#endif
            using (var gate = new Mutex(false, @"Local\EuroGo.Maintenance")) {
                bool acquired;
                try { acquired = gate.WaitOne(0); } catch (AbandonedMutexException) { acquired = true; }
                if (!acquired) throw new IOException("正在启动、维护或更新欧卡助手，请稍后再试。");
                try {
#if SINGLE
                    if (!Integration.IsPortable(root)) {
                        if (mode == "--uninstall") throw new IOException("当前用户没有欧卡助手缓存。");
                        using (var splash = new Portable(root)) {
                            Application.Run(splash);
                            if (splash.Failure != null) throw splash.Failure;
                        }
                    }
                    Portable.Verify(root, mode != "--repair" && mode != "--uninstall");
#endif
                    if (mode == "" || mode == "--cab") {
                        if (Integration.IsPortable(root) || File.Exists(Path.Combine(root, @".runtime\complete")) ||
                            (!Directory.Exists(Path.Combine(root, "payload")) && File.Exists(Path.Combine(root, @".venv\Scripts\pythonw.exe")))) {
                            Launch(root, mode == "--cab");
                            return 0;
                        }
                        mode = "--repair";
                    }
                    Application.Run(new Maintenance(root, mode, wait));
                }
                finally { gate.ReleaseMutex(); }
            }
            return 0;
        } catch (Exception ex) {
            MessageBox.Show(ex.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 1;
        } finally {
            if (temporary) CleanupWorker();
        }
    }
}

// The installer works before PySide6 or any model is available.
internal sealed class Maintenance : Form {
    readonly string mode;
    readonly int parent;
    readonly TextBox folder = new TextBox();
    readonly ComboBox game = new ComboBox();
    readonly Button action = new Button(), cancel = new Button();
    readonly ProgressBar progress = new ProgressBar();
    readonly Label status = new Label(), heading = new Label();
    readonly Panel fields = new Panel();
    readonly TextBox events = new TextBox();
    readonly Color ink = Color.FromArgb(23, 43, 69), blue = Color.FromArgb(15, 103, 222);
    bool busy, complete;
    bool Removing { get { return mode == "--uninstall"; } }
    bool Mapping { get { return mode == "--map"; } }
    string Verb { get { return Removing ? "卸载" : Mapping ? "重建地图" : "配置游戏"; } }

    static T At<T>(Control parent, T c, int x, int y, int width, int height) where T : Control {
        c.SetBounds(x, y, width, height);
        parent.Controls.Add(c);
        return c;
    }

    void Browse(Control field, string title) {
        using (var dialog = new FolderBrowserDialog()) {
            dialog.Description = title;
            dialog.ShowNewFolderButton = false;
            dialog.SelectedPath = Directory.Exists(field.Text) ? field.Text : "";
            if (dialog.ShowDialog(this) == DialogResult.OK) field.Text = dialog.SelectedPath;
        }
    }

    void Style(Button control, string label, bool primary) {
        control.Text = label;
        control.FlatStyle = FlatStyle.Flat;
        control.FlatAppearance.BorderSize = 0;
        control.ForeColor = primary ? Color.White : ink;
        control.BackColor = primary ? blue : Color.FromArgb(233, 240, 249);
        control.Cursor = Cursors.Hand;
    }

    internal Maintenance(string root, string operation, int wait) {
        mode = operation;
        parent = wait;
        AutoScaleDimensions = new SizeF(96, 96);
        AutoScaleMode = AutoScaleMode.Dpi;
        Font = new Font("Microsoft YaHei UI", 9.5f);
        ForeColor = ink;
        BackColor = Color.White;
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        Text = "EuroGo  ·  " + Verb;
        Icon = Icon.ExtractAssociatedIcon(EuroGo.Self);
        ClientSize = new Size(570, 462);
        var header = At(this, new Panel(), 0, 0, 570, 94);
        header.BackColor = Color.FromArgb(22, 42, 67);
        var mark = At(header, new PictureBox(), 26, 20, 54, 54);
        mark.Image = new Icon(Icon, 64, 64).ToBitmap();
        mark.SizeMode = PictureBoxSizeMode.Zoom;
        At(header, heading, 96, 15, 440, 36);
        heading.Text = "欧卡助手    " + Verb;
        heading.Font = new Font(Font.FontFamily, 16, FontStyle.Bold);
        heading.ForeColor = Color.White;
        var desc = At(header, new Label(), 98, 54, 430, 24);
        desc.Text = "EuroGo   /   " + BuildInfo.Version + "     ·     欧洲卡车模拟 2     ·     Windows x64";
        desc.ForeColor = Color.FromArgb(176, 203, 231);
        At(this, fields, 24, 108, 522, 144);
        At(fields, new Label(), 0, 0, 500, 23).Text = "程序目录";
        At(fields, folder, 1, 26, 519, 29);
        folder.Text = root;
        folder.ReadOnly = true;
        if (!Removing) {
            At(fields, new Label(), 0, 68, 512, 24).Text = "欧卡 2 游戏目录     留空时自动查找 Steam 游戏库";
            At(fields, game, 1, 95, 425, 28);
            var choose = At(fields, new Button(), 436, 92, 85, 32);
            Style(choose, "选择", false);
            choose.Click += delegate { Browse(game, "选择含 base.scs 和 bin 的欧卡 2 游戏目录"); };
        } else {
            var notice = At(fields, new Label(), 0, 67, 520, 70);
            notice.Text = Integration.IsPortable(root)
                ? "将移除助手管理的插件、依赖、地图、模型和程序缓存。保留个人设置、录制和下载的 EuroGo.exe。再次打开会重新准备。"
                : "仅清理本次安装管理的插件、依赖、地图和模型。保留便携程序或源码、个人设置和录制。";
        }
        At(this, status, 24, 250, 522, 29);
        status.Font = new Font(Font, FontStyle.Bold);
        status.Text = "请先关闭游戏、欧卡助手和独立导航。";
        At(this, progress, 25, 283, 520, 6);
        At(this, events, 25, 306, 521, 79);
        events.Multiline = true;
        events.ReadOnly = true;
        events.BorderStyle = BorderStyle.None;
        events.BackColor = Color.White;
        events.ForeColor = Color.FromArgb(74, 94, 119);
        events.ScrollBars = ScrollBars.Vertical;
        events.Text = Removing ? "请确认卸载范围，完成后将无法自动撤销。"
            : Mapping ? "读取本机游戏和 DLC，更新中文地点与路网。重建失败时保留原地图。"
            : "自动准备运行环境、模型、手机地图和游戏插件。\r\n首次配置需要联网，请预留 5 GB 空间。配置期间请勿启动游戏。";
        At(this, cancel, 296, 400, 101, 40);
        At(this, action, 407, 400, 138, 40);
        Style(cancel, "取消", false);
        Style(action, Removing ? "确认卸载" : Verb, true);
        if (Removing) action.BackColor = Color.FromArgb(181, 55, 55);
        cancel.Click += delegate { Close(); };
        action.Click += Run;
        CancelButton = cancel;
        ActiveControl = Removing ? cancel : action;
        FormClosing += delegate(object sender, FormClosingEventArgs e) {
            if (busy && e.CloseReason == CloseReason.UserClosing) e.Cancel = true;
        };
    }

    void Report(string line) {
        if (String.IsNullOrWhiteSpace(line) || line.Contains("://")) return;
        if (line.StartsWith("[") || line.StartsWith("正在")) status.Text = line;
        if (line.Length > 320) line = line.Substring(0, 320);
        if (events.TextLength > 3600) events.Clear();
        events.AppendText(line + Environment.NewLine);
    }

    static string Execute(string root, string operation, string path, IProgress<string> log) {
        string command = ".installer " + operation;
        if (!String.IsNullOrWhiteSpace(path)) {
            EuroGo.Local(path);
            command += " \"" + path.TrimEnd('\\') + "\"";
        }
        ProcessStartInfo info = EuroGo.Python(root, false, command);
        info.RedirectStandardInput = info.RedirectStandardOutput = info.RedirectStandardError = true;
        info.StandardOutputEncoding = info.StandardErrorEncoding = Encoding.UTF8;
        var output = new StringBuilder();
        using (var process = new Process { StartInfo = info }) {
            process.OutputDataReceived += delegate(object s, DataReceivedEventArgs e) {
                if (e.Data == null) return;
                if (operation == "detect") output.AppendLine(e.Data);
                else if (log != null) log.Report(e.Data);
            };
            process.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) {
                if (e.Data != null && log != null && e.Data.StartsWith("npm error")) log.Report(e.Data);
            };
            process.Start();
            process.StandardInput.Close();
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            process.WaitForExit();
            if (process.ExitCode != 0) throw new IOException("操作未完成，请检查游戏位置、网络与目录权限后重试。");
        }
        return output.ToString();
    }

    static void Wait(int id) {
        if (id == 0) return;
        try {
            using (var process = Process.GetProcessById(id))
                if (!process.WaitForExit(60000)) throw new IOException("等待助手退出超时。");
        } catch (ArgumentException) { /* already exited */ }
    }

    async void Run(object sender, EventArgs e) {
        if (busy) return;
        busy = true;
        fields.Enabled = action.Enabled = cancel.Enabled = false;
        try {
            string root = folder.Text.Trim().Trim('"').TrimEnd('\\');
            EuroGo.Local(root);
            if (complete) {
                if (!Removing) await Task.Run(() => EuroGo.Launch(root, false));
                busy = false;
                Close();
                return;
            }
            progress.Style = ProgressBarStyle.Marquee;
            events.Clear();
            status.Text = "正在检查运行环境…";
            await Task.Run(() => Wait(parent));
            string path = game.Text.Trim().Trim('"').TrimEnd('\\');
            if (!Removing && path.Length == 0) {
                var json = await Task.Run(() => Execute(root, "detect", null, null));
                var games = new JavaScriptSerializer().Deserialize<string[]>(json);
                game.Items.Clear();
                game.Items.AddRange(games);
                if (games.Length != 1)
                    throw new IOException(games.Length == 0 ? "请手动选择欧卡 2 的安装目录。" : "找到多个游戏目录，请从下拉列表选择一个。");
                game.Text = path = games[0];
            }
            var log = new Progress<string>(Report);
            string op = Removing ? "uninstall" : Mapping ? "map" : "install";
            status.Text = "正在" + Verb + "…";
            await Task.Run(() => Execute(root, op, path, log));
            if (Removing) Integration.Remove(root);
            progress.Style = ProgressBarStyle.Continuous;
            progress.Value = 100;
            status.Text = Verb + "完成";
            complete = true;
            action.Text = Removing ? "完成" : "启动助手";
            cancel.Text = "关闭";
            cancel.Visible = !Removing;
            if (Removing) events.Text = "已保留个人设置、录制与非本次安装管理的文件。";
        } catch (Exception ex) {
            progress.Style = ProgressBarStyle.Continuous;
            status.Text = complete ? "启动未完成" : Verb + "未完成";
            Report(ex.Message);
            action.Text = "重试";
        } finally {
            busy = false;
            if (!IsDisposed) {
                action.Enabled = cancel.Enabled = true;
                fields.Enabled = !complete;
            }
        }
    }
}
