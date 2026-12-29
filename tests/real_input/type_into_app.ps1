# 真實輸入測試：在 Edge、Chrome 或 Windows Terminal 的 Claude Code 裡打字。
# type_into_box.ps1 測一般文字框；這支測「只有在真的程式裡才會出現」的問題，例如
# beta26 以前 Claude Code 送字後空白、方向、Backspace 全部沒反應（PR #111）。
#
# 只開自己的測試視窗，打每個鍵之前都確認前景與焦點還在那個視窗，否則停止；
# 結束時用 WM_CLOSE 只關那個視窗，並切回原本的輸入法。不要改成結束 WindowsTerminal
# 行程：所有終端機視窗共用同一個行程，會連使用者的一起關掉。
#
#   pwsh -STA -File type_into_app.ps1 -App edge -Profile dayi -Keys "w x f wait SPACE wait" -Want 峰
#   pwsh -STA -File type_into_app.ps1 -App wt -Profile dayi -Keys "w x f wait SPACE wait shot"
#
# 按鍵記號（空白分隔）：一般按鍵 a 0 '、^x（Ctrl+x）、SPACE ENTER ESC BACK LEFT RIGHT UP DOWN SHIFT
#   wait   等 0.8 秒
#   need   候選窗必須開著，否則停止
#   shot   擷取測試視窗上半部
#   cand   擷取候選窗
# Edge、Chrome 的文字會讀回來和 -Want 比對；Windows Terminal 讀不到文字，要看擷取的圖。
#
# wt 的 ENTER 會把輸入框的內容送給 Claude：只有新酷音可以用，而且每個 ENTER 前面都要有
# 自己的 need（候選窗開著＝還在組字，這時 Enter 只會送字），否則整串按鍵都不執行。
# 大易、酷倉送字後的聯想詞也是候選窗，注音選字就送出：這時 Enter 會送給 Claude。
param(
    [Parameter(Mandatory)][ValidateSet("edge", "chrome", "wt")][string]$App,
    [ValidateSet("dayi", "chewing", "checj", "phonetic")][string]$Profile = "dayi",
    [Parameter(Mandatory)][string]$Keys,
    [string]$Want,
    [string]$Name = "$App-$Profile",
    [string]$OutDir = (Join-Path ([IO.Path]::GetTempPath()) "wime_real_input_app")
)
$ErrorActionPreference = "Stop"
$clsid = [Guid]"{35F67E9D-A54D-4177-9697-8B0AB71A9E04}"
$guid = [Guid]@{
    dayi = "{E6943374-70F5-4540-AA0F-3205C7DCCA84}"; chewing = "{F80736AA-28DB-423A-92C9-5540F501C939}"
    checj = "{F828D2DC-81BE-466E-9CFE-24BB03172693}"; phonetic = "{EC866AD1-A8F1-4845-858F-04942FFAF6CD}"
}[$Profile]
$named = @{ SPACE = 0x20; ENTER = 0x0D; ESC = 0x1B; BACK = 0x08; LEFT = 0x25; UP = 0x26; RIGHT = 0x27; DOWN = 0x28; SHIFT = 0x10; "'" = 0xDE }
$words = "wait", "need", "shot", "cand"
$tokens = $Keys.Trim() -split " +"

# 開視窗前先檢查整串按鍵
$composing = $false
foreach ($t in $tokens) {
    if ($t -cin $words) { if ($t -ceq "need") { $composing = $true }; continue }
    $k = $t -replace '^\^(?=.)', ''
    if (-not $named.ContainsKey($k) -and $k -notmatch '^[A-Za-z0-9]$') { throw "看不懂的按鍵記號：$t" }
    if ($App -eq "wt" -and ($k -eq "ENTER" -or $t -match '^\^[mj]$')) {
        if ($t -ne "ENTER" -or -not $composing -or $Profile -ne "chewing") { throw "wt 的 ENTER 只能用在新酷音，而且前面要有 need，否則可能把內容送給 Claude" }
        $composing = $false
    } elseif ($t -notmatch '^[0-9]$') { $composing = $false }  # need 和 ENTER 之間只能選字
}

Add-Type -AssemblyName System.Drawing
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class WimeAppTsf {
    [StructLayout(LayoutKind.Sequential)] public struct PROF { public uint type; public ushort langid; public Guid clsid; public Guid profile; public Guid catid; public IntPtr hklSub; public uint caps; public IntPtr hkl; public uint flags; }
    [ComImport, Guid("71c6e74c-0f28-11d8-a82a-00065b84435c"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMgr {
        [PreserveSig] int ActivateProfile(uint t, ushort lang, ref Guid clsid, ref Guid prof, IntPtr hkl, uint flags);
        [PreserveSig] int DeactivateProfile(uint t, ushort lang, ref Guid clsid, ref Guid prof, IntPtr hkl, uint flags);
        [PreserveSig] int GetProfile(uint t, ushort lang, ref Guid clsid, ref Guid prof, IntPtr hkl, out PROF p);
        [PreserveSig] int EnumProfiles(ushort lang, out IntPtr e);
        [PreserveSig] int ReleaseInputProcessor(ref Guid clsid, uint flags);
        [PreserveSig] int RegisterProfile(ref Guid a, ushort b, ref Guid c, IntPtr d, uint e, IntPtr f, uint g, ref Guid h, IntPtr i, uint j, int k, uint l);
        [PreserveSig] int UnregisterProfile(ref Guid a, ushort b, ref Guid c, uint d);
        [PreserveSig] int GetActiveProfile(ref Guid catid, out PROF p);
    }
    [ComImport, Guid("33C53A50-F456-4884-B049-85FD643ECFED")] class InputProcessorProfiles {}
    static IMgr M() { return (IMgr)new InputProcessorProfiles(); }
    public static PROF Active() { var c = new Guid("34745C63-B2F0-4784-8B67-5E12C8701A31"); PROF p; M().GetActiveProfile(ref c, out p); return p; }
    public static int Activate(PROF p) { return M().ActivateProfile(p.type, p.langid, ref p.clsid, ref p.profile, p.hkl, 0x20000000 | 0x4); }
    public static int ActivateTip(Guid clsid, Guid prof) { return M().ActivateProfile(1, 0x0404, ref clsid, ref prof, IntPtr.Zero, 0x20000000 | 0x4); }
}
public static class WimeAppKb {
    [StructLayout(LayoutKind.Sequential)] public struct GTI { public int cb; public int flags; public IntPtr act, foc, cap, menu, move, caret; public int l,t,r,b; }
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int l, t, r, b; }
    [DllImport("user32.dll")] static extern bool GetGUIThreadInfo(uint t, ref GTI g);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern short GetKeyState(int k);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
    public static uint Pid(IntPtr h) { uint p; GetWindowThreadProcessId(h, out p); return p; }
    public static uint FocusPid() { var g = new GTI(); g.cb = Marshal.SizeOf(g); if (!GetGUIThreadInfo(0, ref g) || g.foc == IntPtr.Zero) return 0; return Pid(g.foc); }

    [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Explicit, Size = 40)] struct INPUT { [FieldOffset(0)] public uint type; [FieldOffset(8)] public KEYBDINPUT ki; }
    [DllImport("user32.dll")] static extern uint SendInput(uint n, INPUT[] i, int s);
    [DllImport("user32.dll")] static extern uint MapVirtualKey(uint c, uint t);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    delegate bool EP(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(EP f, IntPtr l);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    public static string Title(IntPtr h) { var sb = new StringBuilder(32768); GetWindowText(h, sb, 32768); return sb.ToString(); }
    public static IntPtr Find(string prefix) { IntPtr r = IntPtr.Zero; EnumWindows((h, l) => { if (IsWindowVisible(h) && Title(h).StartsWith(prefix)) { r = h; return false; } return true; }, IntPtr.Zero); return r; }
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    public static IntPtr FindCand(uint pid) { IntPtr r = IntPtr.Zero; EnumWindows((h, l) => { var s = new StringBuilder(64); GetClassName(h, s, 64); if (IsWindowVisible(h) && s.ToString() == "LibImeWindow" && Pid(h) == pid) { r = h; return false; } return true; }, IntPtr.Zero); return r; }
    public static void Key(ushort vk, bool up, bool ext) { var i = new INPUT[1]; i[0].type = 1; i[0].ki.wVk = vk; i[0].ki.wScan = (ushort)MapVirtualKey(vk, 0); i[0].ki.dwFlags = (up ? 2u : 0u) | (ext ? 1u : 0u); SendInput(1, i, Marshal.SizeOf(typeof(INPUT))); }
}
"@

New-Item -ItemType Directory -Force $OutDir | Out-Null
$prefix = "WIME-TEST|$($App.ToUpper())"
$shots = [Collections.Generic.List[string]]::new()
$h = [IntPtr]::Zero; $own = 0; $browserData = $null; $activated = $false
$status = "done"; $text = $null

function Mine { [WimeAppKb]::GetForegroundWindow() -eq $h -and [WimeAppKb]::FocusPid() -eq $own }
function Front {
    # 先按一下 Alt，Windows 才允許這個行程把視窗帶到前景
    [WimeAppKb]::Key(0x12, $false, $false); [WimeAppKb]::Key(0x12, $true, $false)
    [void][WimeAppKb]::SetForegroundWindow($h); Start-Sleep -Milliseconds 600
}
function Capture([IntPtr]$w, [int]$maxHeight) {
    $r = New-Object WimeAppKb+RECT; [void][WimeAppKb]::GetWindowRect($w, [ref]$r)
    $b = New-Object Drawing.Bitmap ($r.r - $r.l), ([Math]::Min($r.b - $r.t, $maxHeight))
    $g = [Drawing.Graphics]::FromImage($b); $g.CopyFromScreen($r.l, $r.t, 0, 0, $b.Size); $g.Dispose()
    $file = Join-Path $OutDir ("{0}-{1:D2}.png" -f $Name, ($shots.Count + 1))
    $b.Save($file); $b.Dispose(); $shots.Add($file)
}

if ([WimeAppKb]::Find($prefix) -ne [IntPtr]::Zero) { throw "已經有一個 $prefix 測試視窗，先把它關掉" }
$prev = [WimeAppTsf]::Active()
try {
    if ($App -ne "wt") {
        $exe = @{ edge = "Microsoft\Edge\Application\msedge.exe"; chrome = "Google\Chrome\Application\chrome.exe" }[$App]
        $browser = $env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA | ForEach-Object { "$_\$exe" } | Where-Object { Test-Path $_ } | Select-Object -First 1
        if (-not $browser) { throw "找不到 $App" }
        # 全新的暫存設定檔：不碰使用者的瀏覽器
        $browserData = Join-Path ([IO.Path]::GetTempPath()) ("wime-browser-" + [guid]::NewGuid().ToString("N"))
        $url = ([Uri](Join-Path $PSScriptRoot "app_box.html")).AbsoluteUri + "?" + $App.ToUpper()
        Start-Process $browser -ArgumentList "--user-data-dir=`"$browserData`"", "--no-first-run", $(if ($App -eq "edge") { "--inprivate" } else { "--incognito" }), "--disable-sync", "--no-default-browser-check", "--app=$url"
    } else {
        $claude = (Get-Command claude.exe -ErrorAction Ignore).Source
        if (-not $claude) { $claude = "$env:USERPROFILE\.local\bin\claude.exe" }
        if (-not (Test-Path $claude)) { throw "找不到 claude.exe，請先安裝 Claude Code 並登入" }
        $repo = Split-Path (Split-Path $PSScriptRoot)
        Start-Process wt.exe -ArgumentList "-w", "new", "--title", "`"$prefix`"", "--suppressApplicationTitle", "-d", "`"$repo`"", "`"$claude`""
    }
    for ($n = 0; $n -lt 300 -and $h -eq [IntPtr]::Zero; $n++) { Start-Sleep -Milliseconds 200; $h = [WimeAppKb]::Find($prefix) }
    if ($h -eq [IntPtr]::Zero) { throw "測試視窗沒有出現" }
    $own = [WimeAppKb]::Pid($h)
    Start-Sleep -Milliseconds $(if ($App -eq "wt") { 9000 } else { 800 })  # 等 Claude Code 畫好輸入框
    Front
    $activated = $true
    $hr = [WimeAppTsf]::ActivateTip($clsid, $guid)
    Start-Sleep -Milliseconds 1500
    if (-not (Mine)) { Front }
    # 停用的輸入法切不過去，Windows 會留在別的輸入法：不能照打
    if ([WimeAppTsf]::Active().profile -ne $guid) { $status = "aborted: 輸入法切不過去（0x{0:X8}）" -f $hr }
    else {
        foreach ($t in $tokens) {
            if ($t -ceq "wait") { Start-Sleep -Milliseconds 800; continue }
            if (-not (Mine)) { $status = "aborted: 做 $t 之前測試視窗失去焦點"; break }
            if ($t -ceq "shot") { Capture $h 300; continue }
            if ($t -cin "need", "cand") {
                $w = [WimeAppKb]::FindCand($own)
                if ($w -eq [IntPtr]::Zero) { $status = "aborted: 沒有候選窗（$t）"; break }
                if ($t -ceq "cand") { Capture $w 600 }
                continue
            }
            $ctrl = $t.Length -gt 1 -and $t[0] -eq "^"
            $k = if ($ctrl) { $t.Substring(1) } else { $t }
            $vk = if ($named.ContainsKey($k)) { $named[$k] } else { [int][char]$k.ToUpper() }
            $ext = $vk -in 0x25, 0x26, 0x27, 0x28
            if ($ctrl) { [WimeAppKb]::Key(0x11, $false, $false) }
            [WimeAppKb]::Key($vk, $false, $ext); Start-Sleep -Milliseconds 70; [WimeAppKb]::Key($vk, $true, $ext)
            if ($ctrl) { [WimeAppKb]::Key(0x11, $true, $false) }
            Start-Sleep -Milliseconds 150
        }
    }
    Start-Sleep -Milliseconds 600
    if ($App -ne "wt") { $text = ([WimeAppKb]::Title($h) -split '\|')[2] }
} finally {
    if ($activated) { [void][WimeAppTsf]::Activate($prev) }
    if ($h -eq [IntPtr]::Zero) { $h = [WimeAppKb]::Find($prefix) }  # 逾時後才出現的視窗也要關
    if ($h -ne [IntPtr]::Zero) {
        [void][WimeAppKb]::PostMessage($h, 0x10, [IntPtr]::Zero, [IntPtr]::Zero)
        for ($n = 0; $n -lt 25 -and [WimeAppKb]::Find($prefix) -ne [IntPtr]::Zero; $n++) { Start-Sleep -Milliseconds 200 }
    }
    if ($browserData) {
        # 瀏覽器關閉後還會佔用檔案一下子
        for ($n = 0; $n -lt 15 -and (Test-Path $browserData); $n++) { Start-Sleep -Milliseconds 400; Remove-Item $browserData -Recurse -Force -ErrorAction Ignore }
    }
}
$result = if ($status -ne "done") { "ABORT" } elseif ($App -eq "wt") { "LOOK" } elseif (-not $PSBoundParameters.ContainsKey("Want") -or $text -ceq $Want) { "OK" } else { "FAIL" }
[pscustomobject]@{ result = $result; name = $Name; status = $status; text = $text; want = $Want; shots = $shots.ToArray() }
