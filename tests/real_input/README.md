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
