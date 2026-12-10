// build.py supplies the frozen release tag, archive digest, and embedded ZIP.
using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

internal static partial class LiteSetup {
    const string Release = "AJAZZ 工作台 " + ReleaseTag;
    const string Exe = "AJAZZWorkbench.exe";

    static string Hash(Stream input) {
        using (var hash = SHA256.Create()) return BitConverter.ToString(hash.ComputeHash(input)).Replace("-", "").ToLowerInvariant();
    }

    static void Install(string destination) {
        using (var payload = Assembly.GetExecutingAssembly().GetManifestResourceStream("release.zip")) {
            if (payload == null || Hash(payload) != ArchiveHash) throw new InvalidDataException("安装包校验失败，请重新下载完整 ZIP。");
            payload.Position = 0;
            using (var archive = new ZipArchive(payload, ZipArchiveMode.Read)) {
                // Only publish a complete install. A second run checks the existing files without replacing user data.
                bool verify = Directory.Exists(destination);
                string staging = destination + "." + Guid.NewGuid().ToString("N").Substring(0, 8);
                string root = verify ? destination : staging;
                if (!verify) Directory.CreateDirectory(staging);
                try {
                    int index = 0;
                    foreach (var entry in archive.Entries) {
                        string path = Path.GetFullPath(Path.Combine(root, entry.FullName.Replace('/', '\\')));
                        if (!path.StartsWith(root + "\\", StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("安装包路径无效。");
                        if (entry.Name.Length == 0) { if (!verify) Directory.CreateDirectory(path); continue; }
                        using (var source = entry.Open()) {
                            if (verify) {
                                using (var installed = File.OpenRead(path)) {
                                    if (installed.Length != entry.Length || Hash(installed) != Hash(source))
                                        throw new InvalidDataException("已有 " + ReleaseTag + " 程序文件与发行包不同。请退出工作台，移走安装目录后再安装：" + destination);
                                }
                            } else {
                                Directory.CreateDirectory(Path.GetDirectoryName(path));
                                using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None)) source.CopyTo(output);
                            }
                        }
                        if (++index % 4000 == 0) Console.WriteLine("已处理 {0} 个文件…", index);
                    }
                    if (!verify) Directory.Move(staging, destination);
                } finally {
                    if (!verify && Directory.Exists(staging)) Directory.Delete(staging, true);
                }
            }
        }
    }

    static void StartMenu(string directory) {
        var programs = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        Directory.CreateDirectory(programs);
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell", true));
        dynamic link = shell.CreateShortcut(Path.Combine(programs, Release + ".lnk"));
        link.TargetPath = Path.Combine(directory, Exe);
        link.WorkingDirectory = directory;
        link.Save();
    }

    [STAThread] static int Main(string[] args) {
        AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling", false);
        AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);
        bool installOnly = args.Length == 1 && args[0] == "--install-only";
        using (var installLock = new Mutex(false, @"Local\AJAZZ-Workbench-" + ReleaseTag + "-Install")) {
            try {
                Console.OutputEncoding = new UTF8Encoding(false);
                if (!Environment.Is64BitOperatingSystem || Environment.OSVersion.Version.Build < 19045)
                    throw new PlatformNotSupportedException("需要 Windows 10 22H2 x64 或更新的兼容系统。");
                try { if (!installLock.WaitOne(0)) throw new IOException("另一个 " + ReleaseTag + " 安装窗口正在运行。"); } catch (AbandonedMutexException) { }
                var local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                if (String.IsNullOrEmpty(local) || local.StartsWith(@"\\") || new DriveInfo(Path.GetPathRoot(local)).DriveType != DriveType.Fixed)
                    throw new IOException("当前用户的本地应用目录必须位于 Windows 本地固定磁盘。");
                string directory = Path.Combine(local, "AJAZZ", ReleaseTag);
                Console.WriteLine("正在校验并安装到 {0}，请保留此窗口。", directory);
                Install(directory);
                string executable = Path.Combine(directory, Exe);
                try { StartMenu(directory); } catch (Exception) { Console.WriteLine("开始菜单快捷方式未创建。请从此路径打开：" + executable); }
                Console.WriteLine("安装完成：" + executable);
                if (!installOnly) Process.Start(new ProcessStartInfo(executable) { WorkingDirectory = directory, UseShellExecute = true });
                return 0;
            } catch (Exception error) {
                Console.Error.WriteLine(error.Message);
                if (!installOnly) MessageBox.Show(error.Message, Release + " 安装", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }
    }
}
