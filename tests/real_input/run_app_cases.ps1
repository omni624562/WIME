# 跑 app_cases.tsv：在 Edge、Chrome 和 Windows Terminal 的 Claude Code 裡實際打字。
# 有案例失敗或中止時結束碼為 1；沒有可用的桌面或有人正在用鍵盤滑鼠時為 2。
#
#   pwsh -STA -File tests\real_input\run_app_cases.ps1                  # 全部，約 3 分鐘
#   pwsh -STA -File tests\real_input\run_app_cases.ps1 -Match "^wt"     # 只跑 Windows Terminal
#   pwsh -STA -File tests\real_input\run_app_cases.ps1 -Match "dayi"    # 只跑大易
param(
    [string]$Match = "",
    [string]$OutDir = (Join-Path ([IO.Path]::GetTempPath()) "wime_real_input_app")
)
$ErrorActionPreference = "Stop"
Add-Type -Name Input -Namespace WimeAppRun -MemberDefinition @'
[StructLayout(LayoutKind.Sequential)] public struct LASTINPUT { public uint cb, time; }
[DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LASTINPUT l);
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
public static uint IdleMs() { var l = new LASTINPUT(); l.cb = 8; GetLastInputInfo(ref l); return (uint)Environment.TickCount - l.time; }
'@
# 遠端桌面中斷、縮到最小或畫面鎖定時沒有前景視窗，按鍵打不進去
if ([WimeAppRun.Input]::GetForegroundWindow() -eq [IntPtr]::Zero) {
    Write-Error "桌面沒有前景視窗：請解除鎖定，或把遠端桌面視窗打開放在前面" -ErrorAction Continue; exit 2
}
for ($n = 0; $n -lt 30 -and [WimeAppRun.Input]::IdleMs() -lt 5000; $n++) { Start-Sleep 1 }
if ([WimeAppRun.Input]::IdleMs() -lt 5000) { Write-Error "有人正在用鍵盤滑鼠，沒有開始測" -ErrorAction Continue; exit 2 }

# 打字會讓輸入法記錄使用次數和詞：列出動到哪些檔案，不讀也不複製內容
$user = Join-Path $env:APPDATA "PIME"
function Get-UserFileState { if (Test-Path $user) { Get-ChildItem $user -Recurse -File | ForEach-Object { "$($_.FullName)`t$((Get-FileHash $_.FullName).Hash)" } } }
$before = @(Get-UserFileState)

$rows = foreach ($line in Get-Content "$PSScriptRoot\app_cases.tsv" -Encoding utf8) {
    if ($line.Trim() -eq "" -or $line.StartsWith("#")) { continue }
    $f = $line -split "`t"
    if ($Match -and $f[0] -notmatch $Match) { continue }
    $a = @{ Name = $f[0]; App = $f[1]; Profile = $f[2]; Keys = $f[3]; OutDir = $OutDir }
    if ($f[1] -ne "wt") { $a.Want = $f[4] }
    try { $r = & "$PSScriptRoot\type_into_app.ps1" @a }
    catch { $r = [pscustomobject]@{ result = "ABORT"; name = $f[0]; status = "$_"; text = $null; want = $f[4]; shots = @() } }
    $r | Add-Member note $f[5] -PassThru
}
$rows = @($rows)
if ($rows.Count -eq 0) { Write-Error "沒有符合的案例" -ErrorAction Continue; exit 1 }
$rows | Format-Table result, name, text, want, status, note -AutoSize -Wrap | Out-String -Width 200
$shots = @($rows | ForEach-Object { $_.shots })
if ($shots.Count) { "LOOK：讀不到文字，請依說明的順序看圖"; $shots }
"動到的使用者檔案："
Compare-Object $before @(Get-UserFileState) | ForEach-Object { ($_.InputObject -split "`t")[0] } | Sort-Object -Unique
if ($rows | Where-Object { $_.result -in "FAIL", "ABORT" }) { exit 1 }
exit 0
