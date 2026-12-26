!define LANG "TRADCHINESE" ; Must be the lang name define by NSIS

!insertmacro LANG_STRING INSTALLER_LANGUAGE_TITLE "安裝程式語言"
!insertmacro LANG_STRING INSTALL_LANGUAGE_MESSAGE "請選擇安裝程式語言"

!insertmacro LANG_STRING PRODUCT_NAME "WIME 輸入法"

!insertmacro LANG_STRING MB_REBOOT_REQUIRED "解除安裝已完成，但有些檔案還在使用中，重新開機後才會清掉。$\r$\n要現在重新開機嗎？（選「否」可以稍後再自行重新開機）"
!insertmacro LANG_STRING PRODUCT_PAGE "WIME 專案網頁"
!insertmacro LANG_STRING PRODUCT_PUBLISHER "WIME 開發團隊"
!insertmacro LANG_VERSION_KEY ProductName "WIME 輸入法"
!insertmacro LANG_VERSION_KEY CompanyName "WIME 開發團隊"
!insertmacro LANG_VERSION_KEY FileDescription "WIME 輸入法安裝程式"
!insertmacro LANG_STRING FINISH_TEXT "$(PRODUCT_NAME)已安裝完成。$\r$\n$\r$\n按 Win+空白鍵，切換到名稱有「(WIME)」的輸入法，例如「大易輸入法 (WIME)」。$\r$\n$\r$\n清單裡沒有的話，到 Windows「設定 > 時間與語言 > 語言」（Windows 11 是「語言與地區」）新增「中文 (台灣)」語言，或在它的語言選項裡新增鍵盤。$\r$\n$\r$\n設定工具在開始功能表的「${START_MENU_FOLDER}」資料夾裡。$\r$\n$\r$\n更新時：已經開著的程式要重新開啟（或登出再登入）才會用到新版。"

!insertmacro LANG_STRING LICENSE_TOP "WIME 是自由軟體，可以免費使用。以下是授權條款 LGPL 2.1 的英文全文。"
!insertmacro LANG_STRING LICENSE_BOTTOM "使用 WIME 不需要同意這份授權；修改或散布 WIME 時才需要遵守。"
!insertmacro LANG_STRING LICENSE_NEXT "下一步(&N) >"
!insertmacro LANG_STRING AtLeastWin10_MESSAGE "抱歉，本程式需要 Windows 10 以上版本"
!insertmacro LANG_STRING REBOOT_QUESTION "安裝沒有完成：有檔案正在使用中，無法刪除或覆寫。$\r$\n$\r$\n如果舊版已經移除，WIME 輸入法要等重新安裝後才能使用。請重新開機，再執行一次安裝程式；你的設定和學過的詞都還在。$\r$\n$\r$\n要現在重新開機嗎？（選「否」可以稍後再自行重新開機）"
!insertmacro LANG_STRING INST_FAILED_MESSAGE "安裝沒有完成，可能是有檔案正在使用中，無法刪除或覆寫。$\r$\n$\r$\n如果舊版已經移除，WIME 輸入法要等重新安裝後才能使用。請重新開機，再執行一次安裝程式；你的設定和學過的詞都還在。"
!insertmacro LANG_STRING PENDING_DELETE_MESSAGE "先前的解除安裝或升級已排定在下次開機時刪除 WIME 的檔案。若現在安裝，新裝的檔案會在下次開機時被刪掉。$\r$\n請先重新開機，再執行安裝程式。"
!insertmacro LANG_STRING UNINSTALL_OLD "這台電腦已經安裝 WIME $R1，要改裝 ${PRODUCT_VERSION} 嗎？$\r$\n$\r$\n你的設定和學過的詞都會保留。按下「安裝」之前取消，不會有任何變更。$\r$\n$\r$\n選「否」會結束安裝程式。"
!insertmacro LANG_STRING REMOVING_OLD_VERSION "正在移除舊版…"

!insertmacro LANG_STRING SECTION_MAIN "WIME 主程式（必要）"
!insertmacro LANG_STRING IME_SECTION_GROUP "輸入法"

!insertmacro LANG_STRING CHEWING 新酷音
!insertmacro LANG_STRING CHECJ 酷倉
!insertmacro LANG_STRING CHEDAYI 大易
!insertmacro LANG_STRING CHEPHONETIC "注音（查大易字根）"


!insertmacro LANG_STRING SecMain_DESC "輸入法共用的程式，一定要安裝。"
!insertmacro LANG_STRING IME_SECTION_GROUP_DESC "選擇要安裝的輸入法：新酷音、酷倉、大易、注音。"
!insertmacro LANG_STRING chewing_DESC "用注音打字，會依前後文自動選字。"
!insertmacro LANG_STRING checj_DESC "用倉頡字根打字，內含多種倉頡碼表。"
!insertmacro LANG_STRING chedayi_DESC "用大易字根打字，內含三碼和四碼碼表。"
!insertmacro LANG_STRING chephonetic_DESC "打注音找字，送出後提示大易字根，適合學大易時查字根。平常用注音打字請選新酷音。"

!insertmacro LANG_STRING SET_CHEWING "設定新酷音輸入法"
!insertmacro LANG_STRING SET_CHEWING_PHRASES "編輯新酷音使用者詞庫"

!insertmacro LANG_STRING SET_CHECJ "設定酷倉輸入法"
!insertmacro LANG_STRING SET_CHEDAYI "設定大易輸入法"
!insertmacro LANG_STRING SET_CHEPHONETIC "設定注音輸入法"

!insertmacro LANG_STRING UNINSTALL_PIME "解除安裝 WIME"
!insertmacro LANG_STRING REPORT_ISSUE "回報問題"
!insertmacro LANG_STRING UNINSTALL_KEEPS_DATA "你的設定和學過的詞會保留，重新安裝後可以沿用。要一併清除的話，解除安裝後按 Win+R，輸入 %APPDATA%\PIME 再按 Enter，刪除打開的資料夾。"