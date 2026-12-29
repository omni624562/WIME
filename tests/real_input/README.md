# 真實輸入測試

單元測試和 diffharness 只測後端；按鍵從 Windows 經過 TSF／CUAS、`PIMETextService.dll`、啟動器到後端，再把結果送回程式的這一段，只有實際打字才測得到。PR #86（組字中 Ctrl+V 弄丟字）就是只有在這一段才看得出來的問題：
- CUAS 會把輸入法吃掉的鍵改成 `VK_PROCESSKEY`
- 送出的字是之後才送來的 IME 訊息

這裡的腳本在測試視窗裡把輸入法切成已安裝的 WIME，用 `SendInput` 打字，再讀文字框內容比對。

## 需求
- 已安裝要測的 WIME 版本（測 DLL 改動要先建安裝檔、裝好）
- 有互動桌面：不能在 CI 跑
- 執行期間不要動鍵盤滑鼠。測試視窗失去前景就會停止，不會把按鍵打進別的程式
- 會改寫剪貼簿（固定放 `ABC`）
- 畫面鎖定時沒有互動桌面，`run_cases.ps1` 直接結束（結束碼 2）
- 輸入法要是啟用的：使用者停用的輸入法（例如 `HKCU\...\CTF\TIP\...\LanguageProfile` 的 `Enable=0`）切不過去，案例會顯示 `ABORT`，不會用別的輸入法亂打

## 用法
```powershell
pwsh -File tests\real_input\run_cases.ps1                 # 全部案例
pwsh -File tests\real_input\run_cases.ps1 -Profile dayi   # 只跑大易
pwsh -File tests\real_input\run_cases.ps1 -Match "\^v"    # 按鍵含 Ctrl+V 的案例
```
單一按鍵串：
```powershell
pwsh -STA -File tests\real_input\type_into_box.ps1 -Profile chewing -Keys "s u 3 c l 3 wait ^v wait" -Box edit -Out result.txt
```
按鍵記號見 `type_into_box.ps1` 開頭。輸出檔每放開一個鍵記一行當時的文字框內容，可以看出字是在哪一鍵出現或消失的。

## 判讀注意
- **Edit 與 RichEdit 不同**：Edit 控制項的 Text 不含組字中的字，RichEdit 含。要確認「已送出」，看 Edit 的結果，或之後再打字確認
- **Alt+字母**在 Edit 控制項不會交給輸入法（Windows 的行為），組字留著
- 單一案例偶發失敗先重跑：剪貼簿可能被其他程式改掉
- 輸入法第一次啟動要載入碼表，`run_cases.ps1` 會先暖身一次

## 新增案例
在 `cases.tsv` 加一行（Tab 分隔）：輸入法、按鍵、預期文字、文字框（可省略）、說明。修 bug 時先用修正前的版本跑一次，確認案例真的會失敗。

# 在真的程式裡打字（Edge、Chrome、Windows Terminal 的 Claude Code）

有些問題連一般文字框都測不到，只在特定程式出現。例如 beta26 以前，大易在 Claude Code 送字後空白、方向、Backspace 全部沒反應：Windows Terminal 在組字中不會把按鍵交給程式，而輸入法留著一個看不見的空組字（PR #111）。用 node 或 python 寫的讀鍵程式重現不了，只有真的 Claude Code 會。

## 需求
- 上面「需求」的每一項（這組腳本不碰剪貼簿）
- 遠端桌面要連線中，而且視窗沒有縮到最小；否則沒有前景視窗，測試不會開始（結束碼 2）
- `wt` 案例要先安裝 Claude Code 並登入

## 安裝要測的版本
```powershell
pwsh -File tests\real_input\install_and_compare.ps1 -Installer installer\WIME-<版本>-dayi-chewing-checj-setup.exe
```
會跳出 UAC，按「是」。裝完會列出有沒有動到使用者資料。加 `-Sha256` 核對發布的檔案，加 `-Backup <專案外的資料夾>` 先備份。

## 用法
```powershell
pwsh -STA -File tests\real_input\run_app_cases.ps1                  # 全部，約 3 分鐘
pwsh -STA -File tests\real_input\run_app_cases.ps1 -Match "^wt"     # 只跑 Windows Terminal
pwsh -STA -File tests\real_input\run_app_cases.ps1 -Match "dayi"    # 只跑大易
```
自己打一串按鍵（記號見 `type_into_app.ps1` 開頭）：
```powershell
pwsh -STA -File tests\real_input\type_into_app.ps1 -App wt -Profile dayi -Keys "w x f wait SPACE wait shot"
```

## 判讀
- `OK`／`FAIL`：瀏覽器的文字和預期相同／不同
- `LOOK`：Windows Terminal 讀不到文字，依「說明」的順序看擷取的圖。**`LOOK` 不等於通過**
- `ABORT`：沒有測完（失去焦點、候選窗沒出現、輸入法停用），原因在 status
- 新酷音組字時，Claude Code 的灰色提示（`Try "…"`）會接在字後面，送字後消失；那不是打進去的字
- 擷取的圖會拍到帳號方案、資料夾路徑和視窗邊緣後面的東西，放上網或貼到 PR 前先看過
- 打字會讓輸入法記錄使用次數和詞（新酷音的 `chewing.dat`、注音的 `cincount.json`），結束時會列出動到的檔案

## 不能放寬的保護
- 每個鍵之前都確認前景和焦點是自己的測試視窗
- `wt` 的 `ENTER` 只能用在新酷音，前面一定要有自己的 `need`：候選窗開著才表示還在組字，否則 Enter 會把內容送給 Claude。大易、酷倉送字後的聯想詞也是候選窗，注音選字就送出，所以都不能用
- 只用 WM_CLOSE 關自己的視窗。不要結束 `WindowsTerminal` 行程，所有終端機視窗共用同一個

## 在 Ubuntu 或其他系統開發
WIME 只能在 Windows 執行，所以分兩邊做：
1. 在開發機改程式、開 PR，GitHub 的 Windows 機器（x64 與 ARM64）跑完整的自動測試
2. 到 Windows 電腦或虛擬機安裝 CI 建好的安裝檔，跑 `run_cases.ps1` 和 `run_app_cases.ps1`

動到 `PIMETextService`、`libIME2`、`PIMELauncher` 或 `cinbase-rs` 裡打字的部分時，第 2 步不能省；只改設定頁、碼表或文件時，自動測試通常就夠了。
