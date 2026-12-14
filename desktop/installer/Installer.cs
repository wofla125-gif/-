using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class Installer
{
    private const string RuntimeUrl = "https://developer.microsoft.com/en-us/microsoft-edge/webview2/#download-section";
    internal static Options options;
    [STAThread]
    private static int Main(string[] args)
    {
        AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling", false);
        AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);
        try { options = Options.Parse(args); }
        catch (Exception ex) { MessageBox.Show(ex.Message, "규모검토 설치"); return 2; }
        bool first;
        using (var mutex = new Mutex(true, @"Local\SitePlanner.Public.Installer.v1", out first)) {
            if (!first) { if (!options.Quiet) MessageBox.Show("다른 규모검토 설치가 진행 중입니다.", "규모검토 설치"); return 3; }
            try {
                if (options.Quiet) {
                    var report = Install(delegate { });
                    SaveReport(report);
                    return 0;
                }
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                using (var form = new InstallWindow()) Application.Run(form);
                return Environment.ExitCode;
            }
            catch (Exception ex) {
                SaveReport(new Dictionary<string, object> { { "ok", false }, { "error", ex.Message } });
                if (!options.Quiet) MessageBox.Show("설치를 마치지 못했습니다.\n" + ex.Message, "규모검토 설치", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
            finally { mutex.ReleaseMutex(); }
        }
    }

    internal static Dictionary<string, object> Install(Action<string> progress)
    {
        progress("설치 파일을 확인하고 있습니다…");
        var report = new Dictionary<string, object>();
        using (Stream payload = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip")) {
            if (payload == null) throw new InvalidDataException("설치 본문이 없습니다.");
            string digest;
            using (var hash = SHA256.Create()) digest = Hex(hash.ComputeHash(payload));
            if (!String.Equals(digest, PayloadInfo.Sha256, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("설치 본문 무결성 확인에 실패했습니다.");
            payload.Position = 0;
            using (var zip = new ZipArchive(payload, ZipArchiveMode.Read, true)) {
                List<ZipArchiveEntry> entries = ValidateArchive(zip);
                report["payload_sha256"] = digest;
                report["entries"] = entries.Count;
                report["webview2_runtime_present"] = RuntimePresent();
                if (options.VerifyOnly) { report["ok"] = true; report["verified_only"] = true; return report; }
                string installBase = options.InstallBase ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "SitePlanningWorkspacePublic");
                installBase = Path.GetFullPath(installBase);
                RejectReparseAncestors(installBase);
                Directory.CreateDirectory(installBase);
                // Keep library paths below the legacy Windows path limit. The
                // full archive digest and every installed byte are still verified.
                string destination = Path.Combine(installBase, digest.Substring(0, 16));
                bool reused = Directory.Exists(destination);
                if (reused) {
                    progress("기존 설치 파일을 확인하고 있습니다…");
                    VerifyExisting(destination, entries);
                }
                else {
                    string staging = Path.Combine(installBase, ".s-" + Guid.NewGuid().ToString("N").Substring(0, 12));
                    Directory.CreateDirectory(staging);
                    // A failed extraction is retained for diagnosis. Prior installations
                    // are neither overwritten nor deleted, and nothing outside staging is written.
                    int index = 0;
                    foreach (var entry in entries) {
                        string target = SafeTarget(staging, entry.FullName);
                        if (entry.FullName.EndsWith("/", StringComparison.Ordinal)) Directory.CreateDirectory(target);
                        else {
                            Directory.CreateDirectory(Path.GetDirectoryName(target));
                            using (Stream source = entry.Open())
                            using (var output = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None)) {
                                byte[] buffer = new byte[81920]; long written = 0; int count;
                                while ((count = source.Read(buffer, 0, buffer.Length)) != 0) {
                                    written = checked(written + count);
                                    if (written > entry.Length) throw new InvalidDataException("설치 파일의 실제 용량이 기록과 다릅니다.");
                                    output.Write(buffer, 0, count);
                                }
                                output.Flush(true);
                            }
                            if (new FileInfo(target).Length != entry.Length) throw new InvalidDataException("파일 크기를 확인하지 못했습니다: " + entry.FullName);
                        }
                        index++;
                        if (index % 200 == 0) progress("앱 파일을 설치하고 있습니다… " + index + " / " + entries.Count);
                    }
                    File.WriteAllText(Path.Combine(staging, ".payload-sha256"), digest, new UTF8Encoding(false));
                    PublishDirectory(staging, destination);
                }
                report["install_directory"] = destination;
                report["reused_verified_installation"] = reused;
                report["shortcut_created"] = false;
                if (options.InstallBase == null) { CreateShortcut(destination, installBase); report["shortcut_created"] = true; }
                report["ok"] = true;
                report["launched"] = false;
                report["runtime_download_url"] = RuntimeUrl;
            }
        }
        return report;
    }

    private static void PublishDirectory(string staging, string destination)
    {
        // A Windows scanner can briefly hold a newly written executable open.
        // Retry only sharing/access errors on the same per-user staging path.
        for (int attempt = 0; ; attempt++) {
            try { Directory.Move(staging, destination); return; }
            catch (Exception error) {
                int code = error.HResult & 0xffff;
                if (!(error is IOException || error is UnauthorizedAccessException) ||
                    (code != 5 && code != 32 && code != 33) || attempt >= 9 || Directory.Exists(destination)) throw;
            }
            Thread.Sleep(150 * (attempt + 1));
        }
    }

    internal static void Finish(Dictionary<string, object> report)
    {
        if (!options.NoLaunch) {
            if (!(bool)report["webview2_runtime_present"]) {
                if (MessageBox.Show("앱 설치를 마쳤습니다. 화면을 열려면 Microsoft Edge WebView2 Runtime이 필요합니다.\n공식 다운로드 페이지를 열까요? 설치 후 규모검토를 다시 실행해 주세요.\n\n" + RuntimeUrl, "규모검토 설치", MessageBoxButtons.YesNo, MessageBoxIcon.Information) == DialogResult.Yes)
                    Process.Start(new ProcessStartInfo(RuntimeUrl) { UseShellExecute = true });
            }
            else {
                string directory = (string)report["install_directory"];
                Process.Start(new ProcessStartInfo(Path.Combine(directory, "SitePlanner.exe")) { WorkingDirectory = directory, UseShellExecute = true });
                report["launched"] = true;
            }
        }
        SaveReport(report);
    }

    internal static void SaveReport(Dictionary<string, object> report)
    {
        if (!String.IsNullOrWhiteSpace(options.ReportPath)) File.WriteAllText(options.ReportPath, new JavaScriptSerializer().Serialize(report), new UTF8Encoding(false));
    }

    private static List<ZipArchiveEntry> ValidateArchive(ZipArchive zip)
    {
        if (zip.Entries.Count == 0 || zip.Entries.Count > 150000) throw new InvalidDataException("설치 파일 개수가 올바르지 않습니다.");
        long total = 0;
        var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var entries = new List<ZipArchiveEntry>();
        var required = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { "SitePlanner.exe", "SitePlanner.exe.config", "Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll", "runtime/pythonw.exe", "app/desktop_server.py" };
        foreach (var entry in zip.Entries) {
            string name = entry.FullName;
            if (String.IsNullOrEmpty(name) || String.Equals(name.TrimEnd('/'), ".payload-sha256", StringComparison.OrdinalIgnoreCase) || name.IndexOf('\\') >= 0 || name.StartsWith("/", StringComparison.Ordinal) || name.IndexOf(':') >= 0 || name.IndexOf('\0') >= 0) throw new InvalidDataException("안전하지 않은 설치 경로입니다.");
            string[] segments = name.TrimEnd('/').Split('/');
            foreach (string segment in segments) {
                string stem = segment.Split('.')[0].ToUpperInvariant();
                if (String.IsNullOrEmpty(segment) || segment == "." || segment == ".." || segment.EndsWith(".", StringComparison.Ordinal) || segment.EndsWith(" ", StringComparison.Ordinal) || segment.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 || stem == "CON" || stem == "PRN" || stem == "AUX" || stem == "NUL" || (stem.Length == 4 && (stem.StartsWith("COM", StringComparison.Ordinal) || stem.StartsWith("LPT", StringComparison.Ordinal)) && stem[3] >= '0' && stem[3] <= '9')) throw new InvalidDataException("올바르지 않은 설치 경로입니다.");
            }
            uint attributes = unchecked((uint)entry.ExternalAttributes);
            uint unixType = (attributes >> 16) & 0xf000;
            if ((attributes & 0x400) != 0 || (unixType != 0 && unixType != 0x8000 && unixType != 0x4000)) throw new InvalidDataException("설치 파일의 링크/장치 항목은 허용하지 않습니다.");
            if (!names.Add(name.TrimEnd('/'))) throw new InvalidDataException("중복 설치 경로입니다.");
            total = checked(total + entry.Length);
            if (entry.Length > 1073741824L || total > 4294967296L) throw new InvalidDataException("설치 파일 용량 한도를 초과했습니다.");
            required.Remove(name);
            entries.Add(entry);
        }
        if (required.Count != 0) throw new InvalidDataException("필수 앱 파일이 빠져 있습니다: " + String.Join(", ", required));
        return entries;
    }

    private static string SafeTarget(string root, string name)
    {
        string target = Path.GetFullPath(Path.Combine(root, name.Replace('/', Path.DirectorySeparatorChar)));
        if (!target.StartsWith(Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("설치 폴더 밖 경로가 차단되었습니다.");
        return target;
    }

    private static void RejectReparseAncestors(string path)
    {
        for (var current = new DirectoryInfo(path); current != null; current = current.Parent)
            if (current.Exists && (current.Attributes & FileAttributes.ReparsePoint) != 0) throw new IOException("링크가 아닌 일반 폴더에 설치해 주세요.");
    }

    private static void VerifyExisting(string destination, List<ZipArchiveEntry> entries)
    {
        RejectReparseAncestors(destination);
        foreach (var entry in entries) {
            string target = SafeTarget(destination, entry.FullName);
            RejectReparseAncestors(Path.GetDirectoryName(target));
            if (entry.FullName.EndsWith("/", StringComparison.Ordinal)) continue;
            var file = new FileInfo(target);
            if (!file.Exists || (file.Attributes & FileAttributes.ReparsePoint) != 0 || file.Length != entry.Length) throw new InvalidDataException("기존 설치 파일이 변경되어 덮어쓰지 않았습니다. 새 설치 위치를 사용해 주세요.");
            using (var hash = SHA256.Create())
            using (var expected = entry.Open())
            using (var actual = File.OpenRead(target)) {
                byte[] expectedHash = hash.ComputeHash(expected);
                byte[] actualHash = hash.ComputeHash(actual);
                if (!String.Equals(Hex(expectedHash), Hex(actualHash), StringComparison.Ordinal)) throw new InvalidDataException("기존 설치 파일이 손상되어 덮어쓰지 않았습니다.");
            }
        }
    }

    private static void CreateShortcut(string directory, string installBase)
    {
        string path = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "규모검토 공개판.lnk");
        if (File.Exists(path)) File.Copy(path, Path.Combine(installBase, "previous-shortcut-" + DateTime.UtcNow.ToString("yyyyMMddHHmmssfff") + ".lnk"));
        Type shellType = Type.GetTypeFromProgID("WScript.Shell");
        object shell = Activator.CreateInstance(shellType);
        object shortcut = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { path });
        Type shortcutType = shortcut.GetType();
        shortcutType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[] { Path.Combine(directory, "SitePlanner.exe") });
        shortcutType.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, shortcut, new object[] { directory });
        shortcutType.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, new object[] { "대지 선택과 배치·주차 규모검토" });
        shortcutType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
        System.Runtime.InteropServices.Marshal.FinalReleaseComObject(shortcut);
        System.Runtime.InteropServices.Marshal.FinalReleaseComObject(shell);
    }

    private static bool RuntimePresent()
    {
        string subkey = @"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
        foreach (RegistryHive hive in new RegistryHive[] { RegistryHive.LocalMachine, RegistryHive.CurrentUser })
            foreach (RegistryView view in new RegistryView[] { RegistryView.Registry32, RegistryView.Registry64 })
                try {
                    using (var root = RegistryKey.OpenBaseKey(hive, view))
                    using (var key = root.OpenSubKey(subkey)) {
                        Version version;
                        if (key != null && Version.TryParse(key.GetValue("pv") as string, out version) && version > new Version(0, 0, 0, 0)) return true;
                    }
                } catch (System.Security.SecurityException) { }
        return false;
    }

    private static string Hex(byte[] value) { return BitConverter.ToString(value).Replace("-", "").ToLowerInvariant(); }
}

internal sealed class InstallWindow : Form
{
    private readonly Label status = new Label();
    internal InstallWindow()
    {
        Text = "규모검토 설치"; Size = new Size(520, 190); FormBorderStyle = FormBorderStyle.FixedDialog; MaximizeBox = false; MinimizeBox = false; ControlBox = false; StartPosition = FormStartPosition.CenterScreen;
        status.Dock = DockStyle.Fill; status.TextAlign = ContentAlignment.MiddleCenter; status.Font = new Font("맑은 고딕", 11); status.Text = "설치를 준비하고 있습니다…"; Controls.Add(status);
        Shown += async delegate {
            try {
                var report = await Task.Run(() => Installer.Install(message => BeginInvoke((Action)(() => status.Text = message))));
                Installer.Finish(report);
            }
            catch (Exception ex) {
                Environment.ExitCode = 1;
                Installer.SaveReport(new Dictionary<string, object> { { "ok", false }, { "error", ex.Message } });
                MessageBox.Show("설치를 마치지 못했습니다.\n" + ex.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            finally { Close(); }
        };
    }
}

internal sealed class Options
{
    internal bool VerifyOnly, NoLaunch;
    internal string InstallBase, ReportPath;
    internal bool Quiet { get { return VerifyOnly || NoLaunch; } }
    internal static Options Parse(string[] args)
    {
        var result = new Options();
        for (int i = 0; i < args.Length; i++) {
            if (args[i] == "--verify-only") result.VerifyOnly = true;
            else if (args[i] == "--no-launch") result.NoLaunch = true;
            else if ((args[i] == "--install-dir" || args[i] == "--report") && i + 1 < args.Length) {
                string flag = args[i++];
                string path = args[i];
                if (!Path.IsPathRooted(path) || path.StartsWith(@"\\", StringComparison.Ordinal)) throw new ArgumentException("로컬 절대 경로를 지정해 주세요.");
                if (flag == "--install-dir") result.InstallBase = Path.GetFullPath(path); else result.ReportPath = Path.GetFullPath(path);
            }
            else throw new ArgumentException("지원하지 않는 설치 인수입니다: " + args[i]);
        }
        return result;
    }
}
