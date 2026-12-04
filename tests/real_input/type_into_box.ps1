# 真實輸入測試：開一個 WinForms 視窗，用 TSF ActivateProfile 把這個行程的輸入法切成
# 已安裝的 WIME 輸入法，剪貼簿放入 -Clip，再用 SendInput 對文字框打一串按鍵，最後
# 把文字框內容寫到 -Out。按鍵經過 Windows、TSF／CUAS、WIME 的 DLL、啟動器和後端，
# 跟使用者實際打字一樣；單元測試和 diffharness 都測不到這一段。
#
# 只在測試視窗是前景視窗時送鍵；被別的視窗搶走焦點就停止（status=aborted），
# 不會把按鍵打進別的程式。執行期間不要動鍵盤滑鼠。
#
# 用法：
#   pwsh -STA -File type_into_box.ps1 -Profile chewing -Keys "s u 3 c l 3 wait ^v wait" -Box edit -Out result.txt
# 按鍵記號（空白分隔）：
#   a z 0 9          一般按鍵（字母自動轉成虛擬鍵碼）
#   ; = , . / [ ]    符號鍵
#   ^x  !x           Ctrl+x、Alt+x（x 可以是上面任何一個，也可以是 LEFT 這類名稱）
#   SPACE ENTER ESC BACK TAB LEFT RIGHT UP DOWN HOME END DEL
#   wait             等 1 秒（讓後端、候選窗、CUAS 的訊息跑完）
# -Box：edit（Win32 Edit，經 CUAS，組字中的字不在 Text 裡）或 rich（RichEdit，組字會出現在 Text）
# 輸出檔：第 1 行參數、第 2 行 status=done|aborted:...、第 3 行 text=[...]、第 4 行 activate hr、
# 之後每放開一個鍵記一行「虛擬鍵碼 -> [當時的文字]」
param(
    [ValidateSet("chewing", "dayi", "checj", "phonetic")]
    [string]$Profile = "chewing",
    [string]$Keys = "s u 3 c l 3 ^v",
    [ValidateSet("edit", "rich")]
    [string]$Box = "edit",
    [string]$Out = "$env:TEMP\wime_real_input_result.txt",
    [string]$Clip = "ABC"
)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class WimeTsf {
    [ComImport, Guid("71c6e74c-0f28-11d8-a82a-00065b84435c"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ITfInputProcessorProfileMgr {
        [PreserveSig] int ActivateProfile(uint dwProfileType, ushort langid, ref Guid clsid, ref Guid guidProfile, IntPtr hkl, uint dwFlags);
    }
    [ComImport, Guid("33C53A50-F456-4884-B049-85FD643ECFED")] class InputProcessorProfiles {}
    public static int Activate(Guid clsid, Guid profile) {
        var mgr = (ITfInputProcessorProfileMgr)new InputProcessorProfiles();
        // TF_PROFILETYPE_INPUTPROCESSOR, zh-TW, TF_IPPMF_FORPROCESS | TF_IPPMF_DONTCARECURRENTINPUTLANGUAGE
        return mgr.ActivateProfile(1, 0x0404, ref clsid, ref profile, IntPtr.Zero, 0x10000000 | 0x4);
    }
}
public static class WimeKb {
    [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Explicit, Size = 40)] struct INPUT { [FieldOffset(0)] public uint type; [FieldOffset(8)] public KEYBDINPUT ki; }
    [DllImport("user32.dll", SetLastError = true)] static extern uint SendInput(uint n, INPUT[] inputs, int size);
    [DllImport("user32.dll")] static extern uint MapVirtualKey(uint code, uint type);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, IntPtr pid);
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool attach);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    public static void Key(ushort vk, bool up, bool extended) {
        var i = new INPUT[1];
        i[0].type = 1;
        i[0].ki.wVk = vk;
        i[0].ki.wScan = (ushort)MapVirtualKey(vk, 0);
        i[0].ki.dwFlags = (up ? 2u : 0u) | (extended ? 1u : 0u);
        SendInput(1, i, Marshal.SizeOf(typeof(INPUT)));
    }
    public static bool Focus(IntPtr h) {
        var fg = GetForegroundWindow();
        uint a = GetWindowThreadProcessId(fg, IntPtr.Zero), b = GetCurrentThreadId();
        AttachThreadInput(b, a, true);
        bool ok = SetForegroundWindow(h);
        AttachThreadInput(b, a, false);
        return ok;
    }
}
"@

# installer/installer.nsi 註冊的 WIME 語言設定檔
$clsid = [Guid]"{35F67E9D-A54D-4177-9697-8B0AB71A9E04}"
$profiles = @{
    chewing  = "{F80736AA-28DB-423A-92C9-5540F501C939}"
    dayi     = "{E6943374-70F5-4540-AA0F-3205C7DCCA84}"
    checj    = "{F828D2DC-81BE-466E-9CFE-24BB03172693}"
    phonetic = "{EC866AD1-A8F1-4845-858F-04942FFAF6CD}"
}

# 名稱 -> 虛擬鍵碼；方向鍵等是延伸鍵
$named = @{ SPACE = 0x20; ENTER = 0x0D; ESC = 0x1B; BACK = 0x08; TAB = 0x09
    LEFT = 0x25; UP = 0x26; RIGHT = 0x27; DOWN = 0x28; HOME = 0x24; END = 0x23; DEL = 0x2E }
$extended = @(0x25, 0x26, 0x27, 0x28, 0x24, 0x23, 0x2E)
$symbols = @{ ";" = 0xBA; "=" = 0xBB; "," = 0xBC; "-" = 0xBD; "." = 0xBE; "/" = 0xBF; "``" = 0xC0
    "[" = 0xDB; "\" = 0xDC; "]" = 0xDD; "'" = 0xDE }
$events = New-Object System.Collections.Generic.List[object]
foreach ($t in ($Keys -split " ")) {
    if ($t -eq "") { continue }
    if ($t -eq "wait") { $events.Add(@{ wait = $true }); continue }
    $mod = $null
    if ($t.Length -gt 1 -and $t[0] -eq "^") { $mod = 0x11; $t = $t.Substring(1) }
    elseif ($t.Length -gt 1 -and $t[0] -eq "!") { $mod = 0x12; $t = $t.Substring(1) }
    if ($named.ContainsKey($t)) { $vk = $named[$t] }
    elseif ($symbols.ContainsKey($t)) { $vk = $symbols[$t] }
    elseif ($t.Length -eq 1 -and $t -match '[a-zA-Z0-9]') { $vk = [int][char]$t.ToUpper() }
    else { throw "unknown key token: $t" }
    $ext = $extended -contains $vk
    if ($mod) { $events.Add(@{ vk = $mod; up = $false; ext = $false }) }
    $events.Add(@{ vk = $vk; up = $false; ext = $ext })
    $events.Add(@{ vk = $vk; up = $true; ext = $ext })
    if ($mod) { $events.Add(@{ vk = $mod; up = $true; ext = $false }) }
}

[System.Windows.Forms.Clipboard]::SetText($Clip)
$form = New-Object System.Windows.Forms.Form
$form.Text = "WIME real input test"
$form.Width = 600; $form.Height = 200
$form.TopMost = $true
$form.StartPosition = "CenterScreen"
if ($Box -eq "rich") { $tb = New-Object System.Windows.Forms.RichTextBox } else { $tb = New-Object System.Windows.Forms.TextBox }
$tb.Dock = "Fill"
$tb.Font = New-Object System.Drawing.Font("Microsoft JhengHei", 16)
$form.Controls.Add($tb)
$script:i = 0
$script:status = "running"
$script:hr = $null
$script:final = ""
$script:log = New-Object System.Collections.Generic.List[string]
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 120
$timer.Add_Tick({
    if ($script:hr -eq $null) {
        [WimeKb]::Focus($form.Handle) | Out-Null
        $tb.Focus() | Out-Null
        $script:hr = [WimeTsf]::Activate($clsid, [Guid]$profiles[$Profile])
        $script:log.Add("activate hr=0x{0:X8}" -f $script:hr)
        if ($script:hr -ne 0) {
            # 沒切過去就打字，等於在測別的輸入法（例如使用者停用了這個輸入法）
            $script:status = "aborted: input method not activated"
            $timer.Stop(); $form.Close(); return
        }
        $timer.Interval = 1500   # 等輸入法載入
        return
    }
    $timer.Interval = 120
    if ([WimeKb]::GetForegroundWindow() -ne $form.Handle) {
        $script:status = "aborted: test window is not in the foreground"
        foreach ($m in 0x11, 0x12) { [WimeKb]::Key($m, $true, $false) }
        $timer.Stop(); $form.Close(); return
    }
    if ($script:i -ge $events.Count) {
        if ($script:status -eq "running") { $script:status = "settling"; $timer.Interval = 1500; return }
        $script:status = "done"
        $script:final = $tb.Text
        $timer.Stop()
        $form.Close()
        return
    }
    $e = $events[$script:i]
    $script:i++
    if ($e.wait) { $timer.Interval = 1000; return }
    [WimeKb]::Key([uint16]$e.vk, $e.up, $e.ext)
    if ($e.up) { $script:log.Add(("{0:X2} -> [{1}]" -f $e.vk, $tb.Text)) }
})
$form.Add_Shown({ $timer.Start() })
[System.Windows.Forms.Application]::Run($form)
$lines = @("profile=$Profile box=$Box keys=$Keys", "status=$($script:status)", "text=[$($script:final)]") + $script:log
[System.IO.File]::WriteAllLines($Out, $lines, [System.Text.UTF8Encoding]::new($false))
