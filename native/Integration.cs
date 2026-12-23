using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

internal static class Integration
{
    const string Exe = "EuroGo.exe";
    static readonly StringComparer Same = StringComparer.OrdinalIgnoreCase;

    // Accept only canonical, local drive paths. Check ancestors before traversing them.
    internal static string Local(string path)
    {
        if (String.IsNullOrEmpty(path) || !Regex.IsMatch(path, @"\A[A-Za-z]:\\"))
            throw new IOException("请选择本机磁盘上的安装目录。");
        path = path.TrimEnd('\\');
        if (path.Length <= 3 || path.IndexOf(':', 2) >= 0 || !Same.Equals(path, Path.GetFullPath(path)))
            throw new IOException("安装路径无效。");
        foreach (string part in path.Substring(3).Split('\\'))
            if (part.Length == 0 || part != part.TrimEnd(' ', '.'))
                throw new IOException("路径包含无效文件名。");
        DriveType drive = new DriveInfo(path.Substring(0, 3)).DriveType;
        if (drive != DriveType.Fixed && drive != DriveType.Removable)
            throw new IOException("请选择本机磁盘上的安装目录。");
        Exists(path);
        return path;
    }

    static bool Exists(string path)
    {
        string current = Path.GetPathRoot(path);
        foreach (string part in path.Substring(current.Length).Split('\\'))
        {
            current = Path.Combine(current, part);
            FileAttributes attributes;
            try { attributes = File.GetAttributes(current); }
            catch (FileNotFoundException) { return false; }
            catch (DirectoryNotFoundException) { return false; }
            if ((attributes & FileAttributes.ReparsePoint) != 0)
                throw new IOException("为保护原文件，不能通过链接访问安装目录或程序文件。");
        }
        return true;
    }

    internal static string Cache {
        get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "EuroGoPortable"); }
    }

    internal const string Marker = ".eurogo-portable";
    internal const string Identity = "EuroGo single file v1";

    internal static bool IsPortable(string root) {
        if (!Same.Equals(Local(root), Cache)) return false;
        string marker = Path.Combine(root, Marker);
        return Exists(marker) && new FileInfo(marker).Length < 100 && File.ReadAllText(marker) == Identity;
    }

    // Only remove unmodified distribution files in the designated cache.
    static readonly HashSet<string> Files = new HashSet<string>(StringComparer.Ordinal) {
        Exe, "README.md", "LICENSE", "SR中控屏.md", "requirements.txt", "wheels.lock.json", "更新方案.md",
        "build/euca_ets2.dll", "build/euca_capture.dll", "build/euca_nav.dll", "build/euca_screen.dll",
        "payload/cityhash.node", "payload/gdeflate.node", "payload/maps.zip", "payload/node.zip",
        "payload/gdeflate.zip", "payload/libdeflate-COPYING.txt", "payload/maps-LICENSE.txt",
        "payload/node-addon-api-LICENSE.md", "payload/python/LICENSE.txt", "payload/python/python.cat",
        "payload/python/python.exe", "payload/python/pythonw.exe", "payload/python/python312._pth",
        "payload/python/python312.zip", "native/MINHOOK_LICENSE.txt", "native/SCS_LICENSE.txt",
        "euca/eurogo.ico"
    };

    static bool Allowed(string name)
    {
        if (Files.Contains(name)) return true;
        if (!Regex.IsMatch(name, @"\A(?:euca/[a-zA-Z0-9_-]+\.(?:py|qss|svg|html|js|css)"
            + @"|native/[a-zA-Z0-9_-]+\.(?:cpp|def|h|cs|manifest)"
            + @"|payload/python/[a-zA-Z0-9_-]+\.(?:dll|pyd))\z"))
            return false;
        return !Regex.IsMatch(name, @"/(?:con|prn|aux|nul|com[0-9]|lpt[0-9])\.", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    }

    static string Digest(string path)
    {
        using (var input = File.OpenRead(path))
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(input)).Replace("-", "");
    }

    static void RemovePackage(string root)
    {
        string manifest = Path.Combine(root, @"payload\checksums.json");
        if (!Exists(manifest) || new FileInfo(manifest).Length > 1024 * 1024)
            throw new InvalidDataException("无法核对安装清单，已保留程序文件。");
        var json = new JavaScriptSerializer { RecursionLimit = 4 };
        var index = json.Deserialize<Dictionary<string, string>>(File.ReadAllText(manifest));
        if (index == null || !index.ContainsKey(Exe) || !index.ContainsKey("euca/installer.py")
            || !index.ContainsKey("payload/python/python.exe"))
            throw new InvalidDataException("安装清单不完整，已保留程序文件。");
        var files = new Dictionary<string, string>(Same);
        foreach (var item in index)
        {
            if (!Allowed(item.Key) || !Regex.IsMatch(item.Value ?? "", @"\A[0-9a-fA-F]{64}\z"))
                throw new InvalidDataException("安装清单异常，已保留程序文件。");
            string path = Path.Combine(root, item.Key.Replace('/', '\\'));
            if (Exists(path)) files.Add(path, item.Value);
        }
        foreach (var file in files)
            if (Exists(file.Key) && Same.Equals(Digest(file.Key), file.Value)) File.Delete(file.Key);
        File.Delete(manifest);
        foreach (string folder in new[] { @"payload\python", "payload", "build", "native", "euca",
                                           ".cache", "models", ".runtime" })
        {
            string path = Path.Combine(root, folder);
            if (!Exists(path)) continue;
            try { Directory.Delete(path, false); }
            catch (IOException) { /* Nonempty or in use. */ }
        }
    }

    internal static void Remove(string root)
    {
        root = Local(root);
        if (!IsPortable(root)) return;
        RemovePackage(root);
        File.Delete(Path.Combine(root, Marker));
        try { Directory.Delete(root, false); }
        catch (IOException) { /* Keep personal files and any modified content. */ }
    }
}
