using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static class Program
{
    internal const string Title = "규모검토";
    [STAThread]
    private static void Main()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        bool first;
        using (var singleton = new Mutex(true, @"Local\SitePlanner.Public.Desktop.v1", out first))
        {
            if (!first)
            {
                MessageBox.Show("규모검토가 이미 실행 중입니다. 작업 표시줄의 규모검토 창을 확인해 주세요.", Title);
                return;
            }
            Application.ThreadException += delegate(object s, ThreadExceptionEventArgs e) {
                MessageBox.Show("화면을 처리하지 못했습니다. 앱을 다시 시작해 주세요.\n" + e.Exception.GetType().Name, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
                Application.Exit();
            };
            using (var window = new PlannerWindow()) Application.Run(window);
            singleton.ReleaseMutex();
        }
    }
}

internal sealed class PlannerWindow : Form
{
    private readonly Label status = new Label();
    private readonly WebView2 browser = new WebView2();
    private readonly OwnedBackend backend = new OwnedBackend();
    private Uri origin;
    private bool closing;
    private bool failed;
    internal PlannerWindow()
    {
        Text = Program.Title;
        Size = new Size(1440, 940);
        MinimumSize = new Size(1000, 700);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(245, 247, 250);
        status.Text = "규모검토를 준비하고 있습니다…";
        status.Dock = DockStyle.Fill;
        status.TextAlign = ContentAlignment.MiddleCenter;
        status.Font = new Font("맑은 고딕", 13);
        browser.Dock = DockStyle.Fill;
        browser.Visible = false;
        Controls.Add(browser);
        Controls.Add(status);
        Shown += async delegate { await StartAsync(); };
        FormClosing += delegate { closing = true; backend.Dispose(); };
        FormClosed += delegate { browser.Dispose(); };
    }

    private async Task StartAsync()
    {
        try
        {
            origin = await backend.StartAsync();
            if (closing) return;
            status.Text = "작업 화면을 여는 중입니다…";
            string profile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SitePlanningWorkspacePublic", "WebView2");
            var options = new CoreWebView2EnvironmentOptions("--disable-features=msEdgeSidebarV2");
            var environment = await CoreWebView2Environment.CreateAsync(null, profile, options);
            await browser.EnsureCoreWebView2Async(environment);
            if (closing) return;
            var core = browser.CoreWebView2;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.Settings.AreBrowserAcceleratorKeysEnabled = false;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.Settings.IsWebMessageEnabled = false;
            core.Settings.IsPasswordAutosaveEnabled = false;
            core.Settings.IsGeneralAutofillEnabled = false;
            // Only the private app origin receives the launch token. Map tiles and official
            // external resources never receive it. Nothing secret is put into a URL or DOM.
            core.AddWebResourceRequestedFilter(origin.GetLeftPart(UriPartial.Authority) + "/*", CoreWebView2WebResourceContext.All);
            core.WebResourceRequested += delegate(object sender, CoreWebView2WebResourceRequestedEventArgs e) {
                if (IsSameOrigin(e.Request.Uri)) e.Request.Headers.SetHeader("X-Site-Desktop", backend.Token);
            };
            core.NavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs e) {
                if (!IsSameOrigin(e.Uri)) { e.Cancel = true; OpenOfficialLink(e.Uri); }
            };
            core.FrameNavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs e) {
                if (!IsSameOrigin(e.Uri)) e.Cancel = true;
            };
            core.NewWindowRequested += delegate(object sender, CoreWebView2NewWindowRequestedEventArgs e) {
                e.Handled = true;
                if (IsSameOrigin(e.Uri)) core.Navigate(e.Uri); else OpenOfficialLink(e.Uri);
            };
            core.PermissionRequested += delegate(object sender, CoreWebView2PermissionRequestedEventArgs e) { e.State = CoreWebView2PermissionState.Deny; };
            core.ProcessFailed += delegate { ShowFailure("화면 엔진이 종료되었습니다. 앱을 다시 시작해 주세요."); };
            core.NavigationCompleted += async delegate(object sender, CoreWebView2NavigationCompletedEventArgs e) {
                if (!e.IsSuccess && !closing) ShowFailure("작업 화면에 연결하지 못했습니다. 앱을 다시 시작해 주세요.");
                else if (!closing) {
                    status.Visible = false; browser.Visible = true; browser.BringToFront();
#if NATIVE_VERIFICATION
                    await VerifyNativeAsync();
#else
                    await Task.FromResult(0);
#endif
                }
            };
            backend.Exited += delegate { if (!closing && IsHandleCreated) BeginInvoke((Action)(() => ShowFailure("내부 계산 서버가 종료되었습니다. 앱을 닫고 다시 시작해 주세요."))); };
            core.Navigate(origin.AbsoluteUri);
        }
        catch (Exception ex)
        {
            if (!closing) ShowFailure(ex is WebView2RuntimeNotFoundException
                ? "Microsoft Edge WebView2 Runtime이 필요합니다. 설치 프로그램을 다시 실행해 주세요."
                : "규모검토를 시작하지 못했습니다. 설치 프로그램을 다시 실행하거나 앱을 재시작해 주세요.\n" + ex.Message);
            backend.Dispose();
        }
    }

    private bool IsSameOrigin(string address)
    {
        Uri uri;
        return origin != null && Uri.TryCreate(address, UriKind.Absolute, out uri) && uri.Scheme == origin.Scheme && uri.Host == origin.Host && uri.Port == origin.Port && String.IsNullOrEmpty(uri.UserInfo);
    }

    internal static bool IsOfficialLink(string address)
    {
        Uri uri;
        if (!Uri.TryCreate(address, UriKind.Absolute, out uri) || uri.Scheme != "https" || !String.IsNullOrEmpty(uri.UserInfo) || !uri.IsDefaultPort) return false;
        string host = uri.DnsSafeHost.ToLowerInvariant();
        // Only the exact official Codex authorization endpoint is accepted as an
        // account-login fallback. Other OpenAI hosts/paths are not navigation targets.
        bool login = host == "auth.openai.com" && uri.AbsolutePath == "/oauth/authorize";
        return login || host.EndsWith(".go.kr", StringComparison.Ordinal) || host.EndsWith(".lh.or.kr", StringComparison.Ordinal) || host == "lh.or.kr" || host == "www.i-sh.co.kr" || host == "www.gh.or.kr";
    }

    private void OpenOfficialLink(string address)
    {
        if (!IsOfficialLink(address)) return;
        try { Process.Start(new ProcessStartInfo(address) { UseShellExecute = true }); }
        catch { MessageBox.Show("공식자료 링크를 열지 못했습니다. 기본 브라우저 설정을 확인해 주세요.", Program.Title); }
    }

    private void ShowFailure(string message)
    {
        if (closing || failed) return;
#if NATIVE_VERIFICATION
        string output = Environment.GetEnvironmentVariable("SITE_NATIVE_VERIFY_OUT");
        if (!String.IsNullOrEmpty(output)) File.WriteAllText(output + ".error.txt", message);
#endif
        failed = true;
        browser.Visible = false;
        status.Text = message;
        status.Visible = true;
        status.BringToFront();
    }

#if NATIVE_VERIFICATION
    private async Task VerifyNativeAsync()
    {
        string output = Environment.GetEnvironmentVariable("SITE_NATIVE_VERIFY_OUT");
        if (String.IsNullOrWhiteSpace(output)) return;
        var result = new Dictionary<string, object>();
        result["native_window"] = IsHandleCreated;
        result["webview2_initialized"] = browser.CoreWebView2 != null;
        result["official_link_allowed"] = IsOfficialLink("https://www.law.go.kr/법령/건축법");
        result["official_oauth_allowed"] = IsOfficialLink("https://auth.openai.com/oauth/authorize?client_id=synthetic") && !IsOfficialLink("https://auth.openai.com/other") && !IsOfficialLink("https://auth.openai.com.evil.example/oauth/authorize");
        result["untrusted_link_blocked"] = !IsOfficialLink("https://evil.example/") && !IsOfficialLink("https://law.go.kr.evil.example/") && !IsOfficialLink("file:///C:/Windows/win.ini");
        result["same_origin"] = IsSameOrigin(origin.AbsoluteUri) && !IsSameOrigin("http://127.0.0.1:8765/");
        result["backend_pid"] = backend.ProcessId;
        if (Environment.GetEnvironmentVariable("SITE_NATIVE_VERIFY_APP") == "1") {
            var watch = Stopwatch.StartNew();
            Dictionary<string, object> app = null;
            while (watch.Elapsed < TimeSpan.FromSeconds(20)) {
                string json = await browser.CoreWebView2.ExecuteScriptAsync("(()=>{const h=document.querySelector('#desktop-accounts'),a=document.querySelector('#desktop-account-select'),m=document.querySelector('#desktop-model-select'),f=document.querySelector('#desktop-fast'),s=document.querySelector('#desktop-account-status');return {ready:!!(h&&!h.hidden&&a&&m&&f&&s&&s.textContent.includes('로그인 필요')),account_visible:!!(h&&!h.hidden),account_status:s?.textContent||'',account_options:a?.options.length||0,model_present:!!m,model_label:m?.selectedOptions[0]?.textContent||'',fast_present:!!f,fast_label:f?.textContent||'',fast_disabled:f?.disabled,login_button_present:!!document.querySelector('#desktop-account-add')}})()");
                app = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(json);
                if (app.ContainsKey("ready") && (bool)app["ready"]) break;
                await Task.Delay(200);
            }
            result["empty_start_address"] = await browser.CoreWebView2.ExecuteScriptAsync("document.querySelector('#address')?.value === ''") == "true";
            result["application"] = app;
            result["application_ready"] = app != null && app.ContainsKey("ready") && (bool)app["ready"];
            await browser.CoreWebView2.ExecuteScriptAsync("(()=>{const menu=document.querySelector('#desktop-accounts details');if(menu)menu.open=true})()");
            string screenshot = Environment.GetEnvironmentVariable("SITE_NATIVE_VERIFY_SCREENSHOT");
            if (!String.IsNullOrEmpty(screenshot)) {
                using (var file = File.Create(screenshot)) await browser.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, file);
                result["screenshot"] = screenshot;
            }
        }
        else {
            await Task.Delay(400);
            result["page_result"] = await browser.CoreWebView2.ExecuteScriptAsync("document.body.innerText");
        }
        File.WriteAllText(output, new JavaScriptSerializer().Serialize(result), new UTF8Encoding(false));
        if (Environment.GetEnvironmentVariable("SITE_NATIVE_VERIFY_HOLD") != "1") Close();
    }
#endif
}

internal sealed class OwnedBackend : IDisposable
{
    private IntPtr job;
    private Process process;
    private string sessionDirectory;
    private bool disposed;
    internal string Token { get; private set; }
    internal int ProcessId { get { return process == null ? 0 : process.Id; } }
    internal event EventHandler Exited;

    internal async Task<Uri> StartAsync()
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(root, "runtime", "pythonw.exe");
        string arguments = "-B -X utf8 -m app.desktop_server";
#if SITE_WORKSPACE
        string settingsPath = Path.Combine(root, "workspace-launch.json");
        var settings = new JavaScriptSerializer().Deserialize<Dictionary<string,string>>(File.ReadAllText(settingsPath, Encoding.UTF8));
        root = Path.GetFullPath(settings["workspace"]);
        string installation = Path.GetFullPath(settings["installation"]);
        string allowed = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "SitePlanningWorkspacePublic") + Path.DirectorySeparatorChar;
        if (!installation.StartsWith(allowed, StringComparison.OrdinalIgnoreCase) || !File.Exists(Path.Combine(installation,"payload-manifest.json"))) throw new InvalidOperationException("설치한 실행 환경을 찾을 수 없습니다.");
        python = Path.Combine(installation,"runtime","pythonw.exe");
        string bootstrap = Path.Combine(root,"desktop","run_workspace.py");
        if (!File.Exists(bootstrap)) throw new InvalidOperationException("연결된 규모검토 작업 폴더가 없습니다. 작업 폴더 연결을 다시 실행해 주세요.");
        arguments = "-B -X utf8 \"" + bootstrap + "\"";
#endif
        if (!File.Exists(python) || !File.Exists(Path.Combine(root, "app", "desktop_server.py"))) throw new InvalidOperationException("앱 구성 파일이 없습니다.");
        byte[] random = new byte[32];
        using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(random);
        Token = BitConverter.ToString(random).Replace("-", "").ToLowerInvariant();
        sessionDirectory = Path.Combine(Path.GetTempPath(), "SitePlanner-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(sessionDirectory);
        string readyPath = Path.Combine(sessionDirectory, "ready.json");
        var start = new ProcessStartInfo(python, arguments);
        start.WorkingDirectory = root;
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.EnvironmentVariables["SITE_DESKTOP_TOKEN"] = Token;
        start.EnvironmentVariables["SITE_DESKTOP_READY"] = readyPath;
        start.EnvironmentVariables["SITE_DESKTOP_HOST_PID"] = Process.GetCurrentProcess().Id.ToString();
        start.EnvironmentVariables["SITE_DESKTOP_DATA"] = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "SitePlanningWorkspacePublic", "desktop");
        start.EnvironmentVariables.Remove("VWORLD_DOMAIN");
        // Do not import API secrets from the launching terminal into the application.
        foreach (string name in new string[] { "OPENAI_API_KEY", "VWORLD_API_KEY", "VWORLD_KEY", "LAW_API_KEY", "EUM_API_KEY", "SITE_AI_API_KEY", "KOREAN_LAW_MCP_API_KEY", "LAW_API_OC", "CODEX_ACCESS_TOKEN", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID" }) start.EnvironmentVariables.Remove(name);
        job = Native.CreateKillOnCloseJob();
        process = Native.StartInJob(start, job);
        if (process == null) throw new InvalidOperationException("내부 서버 프로세스를 만들지 못했습니다.");
        process.EnableRaisingEvents = true;
        process.Exited += delegate { var callback = Exited; if (callback != null) callback(this, EventArgs.Empty); };
        var watch = Stopwatch.StartNew();
        while (watch.Elapsed < TimeSpan.FromSeconds(75))
        {
            if (disposed) throw new OperationCanceledException();
            if (process.HasExited) throw new InvalidOperationException("내부 서버가 준비 전에 종료되었습니다. (" + process.ExitCode + ")");
            if (File.Exists(readyPath)) {
                string content = File.ReadAllText(readyPath, Encoding.UTF8);
                if (content.Length > 4096) throw new InvalidOperationException("내부 서버 시작 응답이 올바르지 않습니다.");
                var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(content);
                Uri url;
                if (data == null || !data.ContainsKey("token") || !String.Equals(data["token"] as string, Token, StringComparison.Ordinal) || !data.ContainsKey("url") || !Uri.TryCreate(data["url"] as string, UriKind.Absolute, out url) || url.Scheme != "http" || url.Host != "127.0.0.1" || url.Port <= 0 || url.AbsolutePath != "/" || url.Query.Length != 0 || url.Fragment.Length != 0 || url.UserInfo.Length != 0) throw new InvalidOperationException("내부 서버 시작 인증을 확인하지 못했습니다.");
                return url;
            }
            await Task.Delay(150);
        }
        throw new TimeoutException("내부 서버 준비 시간이 초과되었습니다.");
    }

    public void Dispose()
    {
        if (disposed) return;
        disposed = true;
        // Closing our non-inheritable job handle ends only this launch's backend tree,
        // including Codex login children. An unrelated user's server is never touched.
        if (job != IntPtr.Zero) { Native.CloseHandle(job); job = IntPtr.Zero; }
        if (process != null) { process.Dispose(); process = null; }
        if (sessionDirectory != null) { try { Directory.Delete(sessionDirectory, true); } catch { } }
    }
}

internal static class Native
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] private struct STARTUPINFO { public uint cb; public string lpReserved, lpDesktop, lpTitle; public uint dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags; public short wShowWindow, cbReserved2; public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError; }
    [StructLayout(LayoutKind.Sequential)] private struct PROCESS_INFORMATION { public IntPtr hProcess, hThread; public uint processId, threadId; }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] private static extern bool CreateProcess(string application, StringBuilder commandLine, IntPtr processAttributes, IntPtr threadAttributes, bool inheritHandles, uint flags, IntPtr environment, string directory, ref STARTUPINFO startup, out PROCESS_INFORMATION information);
    [DllImport("kernel32.dll", SetLastError = true)] private static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll", SetLastError = true)] private static extern bool TerminateProcess(IntPtr process, uint code);
    [StructLayout(LayoutKind.Sequential)] internal struct IO_COUNTERS { public ulong a, b, c, d, e, f; }
    [StructLayout(LayoutKind.Sequential)] internal struct BASIC_LIMIT { public long PerProcessUserTimeLimit, PerJobUserTimeLimit; public uint LimitFlags; public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize; public uint ActiveProcessLimit; public UIntPtr Affinity; public uint PriorityClass, SchedulingClass; }
    [StructLayout(LayoutKind.Sequential)] internal struct EXTENDED_LIMIT { public BASIC_LIMIT BasicLimitInformation; public IO_COUNTERS IoInfo; public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed; }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] private static extern IntPtr CreateJobObject(IntPtr attributes, string name);
    [DllImport("kernel32.dll", SetLastError = true)] private static extern bool SetInformationJobObject(IntPtr job, int informationClass, ref EXTENDED_LIMIT information, uint length);
    [DllImport("kernel32.dll", SetLastError = true)] internal static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll", SetLastError = true)] internal static extern bool CloseHandle(IntPtr handle);
    internal static Process StartInJob(ProcessStartInfo start, IntPtr job)
    {
        // Suspend before the first Python instruction so no child can escape the job
        // between process creation and assignment, even if the host dies at startup.
        var variables = new List<string>();
        foreach (string key in start.EnvironmentVariables.Keys) variables.Add(key + "=" + start.EnvironmentVariables[key]);
        variables.Sort(StringComparer.OrdinalIgnoreCase);
        IntPtr environment = Marshal.StringToHGlobalUni(String.Join("\0", variables.ToArray()) + "\0\0");
        PROCESS_INFORMATION info = new PROCESS_INFORMATION();
        try {
            var startup = new STARTUPINFO(); startup.cb = (uint)Marshal.SizeOf(startup);
            if (!CreateProcess(start.FileName, new StringBuilder("\"" + start.FileName + "\" " + start.Arguments), IntPtr.Zero, IntPtr.Zero, false, 0x08000000 | 0x00000400 | 0x00000004, environment, start.WorkingDirectory, ref startup, out info)) throw new InvalidOperationException("내부 서버 프로세스를 만들지 못했습니다. (" + Marshal.GetLastWin32Error() + ")");
            if (!AssignProcessToJobObject(job, info.hProcess)) { TerminateProcess(info.hProcess, 1); throw new InvalidOperationException("내부 서버 종료 보호를 설정하지 못했습니다."); }
            if (ResumeThread(info.hThread) == UInt32.MaxValue) { TerminateProcess(info.hProcess, 1); throw new InvalidOperationException("내부 서버를 실행하지 못했습니다."); }
            return Process.GetProcessById((int)info.processId);
        }
        finally {
            Marshal.FreeHGlobal(environment);
            if (info.hThread != IntPtr.Zero) CloseHandle(info.hThread);
            if (info.hProcess != IntPtr.Zero) CloseHandle(info.hProcess);
        }
    }
    internal static IntPtr CreateKillOnCloseJob()
    {
        IntPtr job = CreateJobObject(IntPtr.Zero, null);
        if (job == IntPtr.Zero) throw new InvalidOperationException("내부 서버 보호를 만들지 못했습니다.");
        var limits = new EXTENDED_LIMIT();
        limits.BasicLimitInformation.LimitFlags = 0x2000;
        if (!SetInformationJobObject(job, 9, ref limits, (uint)Marshal.SizeOf(limits))) { CloseHandle(job); throw new InvalidOperationException("내부 서버 보호를 설정하지 못했습니다."); }
        return job;
    }
}
