# 把安裝檔靜默裝到這台，確認使用者資料沒有被動到。會跳出 UAC，要由使用者按「是」。
# 安裝會重啟輸入法後端，先把打到一半的字送出。
#
#   pwsh -File tests\real_input\install_and_compare.ps1 -Installer installer\WIME-<版本>-...-setup.exe
#   ... -Sha256 <GitHub Release 上的值>          # 不符就不安裝
#   ... -Backup D:\wime-data                      # 安裝前先備份使用者資料
#
# 備份含使用者打過的詞和加密的 API 金鑰：不要放進專案資料夾，也不要給別人。
param([Parameter(Mandatory)][string]$Installer, [string]$Sha256, [string]$Backup)
$ErrorActionPreference = "Stop"
$exe = (Resolve-Path $Installer).Path
$hash = (Get-FileHash $exe).Hash
"SHA-256 $($hash.ToLower())"
if ($Sha256 -and $hash -ne $Sha256) { throw "SHA-256 不符，沒有安裝" }

$user = Join-Path $env:APPDATA "PIME"
function Get-UserFileState { if (Test-Path $user) { Get-ChildItem $user -Recurse -File | ForEach-Object { "$($_.FullName)`t$((Get-FileHash $_.FullName).Hash)" } } }
if ($Backup) {
    if (Test-Path $Backup) { throw "備份資料夾已經存在：$Backup" }
    if (Test-Path $user) { Copy-Item $user $Backup -Recurse; "已備份到 $Backup" }
}
$before = @(Get-UserFileState)
$p = Start-Process $exe -ArgumentList "/S" -Verb RunAs -Wait -PassThru
# 2＝安裝目錄還有重開機才會刪的檔案，安裝程式不動手：先重開機
"安裝程式結束碼：$($p.ExitCode)"
$changed = @(Compare-Object $before @(Get-UserFileState) | ForEach-Object { ($_.InputObject -split "`t")[0] } | Sort-Object -Unique)
"動到的使用者檔案：$($changed.Count)"; $changed
"安裝的版本：$((Get-Content "${env:ProgramFiles(x86)}\PIME\version.txt" -Raw).Trim())"
if ($p.ExitCode -ne 0 -or $changed.Count) { exit 1 }
