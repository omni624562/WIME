# 跑 cases.tsv 的所有真實輸入案例，印出結果表，有失敗時結束碼為 1。
# 需要：已安裝 WIME、有互動桌面（不能在 CI 或遠端無畫面的工作階段跑）、執行期間不動鍵盤滑鼠。
# 會改寫剪貼簿。
#
#   pwsh -File tests\real_input\run_cases.ps1                  # 全部
#   pwsh -File tests\real_input\run_cases.ps1 -Profile dayi    # 只跑大易
#   pwsh -File tests\real_input\run_cases.ps1 -Match "\^v"     # 按鍵符合規則運算式的案例
param(
    [string]$Cases = "$PSScriptRoot\cases.tsv",
    [string]$Profile = "",
    [string]$Match = "",
    [string]$OutDir = (Join-Path ([IO.Path]::GetTempPath()) "wime_real_input")
)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $OutDir | Out-Null
$runner = Join-Path $PSScriptRoot "type_into_box.ps1"

# 鎖定畫面、登出或沒有互動桌面時 SendInput 打不進去，輸入法也切不過去：先講清楚
Add-Type -Name Desktop -Namespace WimeRealInput -MemberDefinition @'
[DllImport("user32.dll")] public static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
[DllImport("user32.dll")] public static extern bool CloseDesktop(IntPtr h);
'@
$desk = [WimeRealInput.Desktop]::OpenInputDesktop(0, $false, 0x0100)  # DESKTOP_SWITCHDESKTOP
if ($desk -eq [IntPtr]::Zero) {
    Write-Error "沒有可用的互動桌面（畫面鎖定中或工作階段沒有畫面），請解除鎖定後再跑" -ErrorAction Continue
    exit 2
}
[WimeRealInput.Desktop]::CloseDesktop($desk) | Out-Null

# 第一次切到輸入法時會啟動後端、載入碼表，先暖身一次，避免第一個案例被拖慢
& pwsh -NoProfile -STA -File $runner -Profile chewing -Keys "s u 3 wait ESC" -Box edit -Out (Join-Path $OutDir "warmup.txt")

$n = 0; $fail = 0; $rows = @()
foreach ($line in Get-Content $Cases -Encoding utf8) {
    if ($line.Trim() -eq "" -or $line.StartsWith("#")) { continue }
    $f = $line -split "`t"
    $prof, $keys, $want = $f[0], $f[1], $f[2]
    $boxes = if ($f.Count -gt 3 -and $f[3] -ne "") { $f[3] -split "," } else { @("edit", "rich") }
    $note = if ($f.Count -gt 4) { $f[4] } else { "" }
    if ($Profile -and $prof -ne $Profile) { continue }
    if ($Match -and $keys -notmatch $Match) { continue }
    foreach ($box in $boxes) {
        $n++
        $out = Join-Path $OutDir ("case_{0:D3}.txt" -f $n)
        & pwsh -NoProfile -STA -File $runner -Profile $prof -Keys $keys -Box $box -Out $out
        $r = Get-Content $out -Encoding utf8
        $status = $r[1] -replace '^status=', ''
        $got = $r[2] -replace '^text=\[(.*)\]$', '$1'
        $ok = ($status -eq "done") -and ($got -eq $want)
        if (-not $ok) { $fail++ }
        $rows += [pscustomobject]@{
            result = if ($ok) { "OK" } elseif ($status -ne "done") { "ABORT" } else { "FAIL" }
            profile = $prof; box = $box; keys = $keys; want = $want; got = $got
            note = if ($status -ne "done") { $status } else { $note }
        }
    }
}
$rows | Format-Table -AutoSize -Wrap | Out-String -Width 200
"{0} 個案例，{1} 個失敗；每個案例的逐鍵紀錄在 {2}" -f $n, $fail, $OutDir
if ($fail -gt 0) { exit 1 }
