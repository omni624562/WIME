#! python3
# This library is free software; you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation; either
# version 2.1 of the License, or (at your option) any later version.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public
# License along with this library; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301  USA

from keycodes import *  # for VK_XXX constants
from textService import COMMAND_LEFT_CLICK, COMMAND_MENU
import os.path
import time

import io
import sys
import math
import copy
import ctypes
import winsound
import threading
from ctypes import windll
from .cin import Cin
from .rcin import RCin
from .hcin import HCin
from .swkb import swkb
from .symbols import symbols
from .dsymbols import dsymbols
from .fsymbols import fsymbols
from .msymbols import msymbols
from .flangs import flangs
from .phrase import phrase
from .userphrase import userphrase
from .emoji import emoji
from .extendtable import extendtable
from . import compositionbuffer
from . import menu
from . import pager
from . import selkeys
from .config import SWITCH_LANG_WITH_BOTH_SHIFT, SWITCH_LANG_WITH_LEFT_SHIFT, SWITCH_LANG_WITH_RIGHT_SHIFT
from .config import RCIN_FILE_LIST

CHINESE_MODE = 1
ENGLISH_MODE = 0
FULLSHAPE_MODE = 1
HALFSHAPE_MODE = 0
DEBUG_MODE = False

# 「只有一個候選字時自動送出」送出後，緊接著按下的空白鍵在這段時間（秒）內會被忽略：
# 以前要按空白選字，手指習慣多按一下，結果在文件裡多打出一個空白。習慣性的那一下
# 多半在 0.1～0.5 秒內；太長會連刻意要打的空白（或滑鼠移動游標後的空白）也吃掉
AUTO_COMMIT_SPACE_GRACE = 1.0

# shift + space 熱鍵的 GUID
SHIFT_SPACE_GUID = "{f1dae0fb-8091-44a7-8a0c-3082a1515447}"
TF_MOD_SHIFT = 0x0004

# 選單項目和語言列按鈕的 command ID
ID_SWITCH_LANG = 1
ID_SWITCH_SHAPE = 2
ID_SETTINGS = 3
ID_MODE_ICON = 4
ID_WEBSITE = 5
ID_BUGREPORT = 6
# 7 是已移除的「WIME 討論區」：和錯誤回報開同一頁（專案沒有 GitHub Discussions）
ID_MOEDICT = 8
ID_DICT = 9
ID_SIMPDICT = 10
ID_LITTLEDICT = 11
ID_PROVERBDICT = 12
ID_OUTPUT_SIMP_CHINESE = 13
ID_CLEAR_LEARNED = 14  # 清除個人聯想詞（只有 Rust 後端實作）

# 系統匣模式圖示提示文字裡的輸入法名稱（與各 ime.json 的名稱相同，不含「輸入法 (WIME)」）
IME_SHORT_NAMES = {
    "chedayi": "大易", "checj": "酷倉", "chearray": "行列", "cheliu": "蝦米",
    "cheez": "輕鬆", "chephonetic": "注音", "chepinyin": "拼音", "chesimplex": "速成",
}

# 鍵盤掃描碼（set 1）：左、右 Shift 的虛擬鍵都是 VK_SHIFT，只能靠掃描碼分辨
LEFT_SHIFT_SCAN_CODE = 0x2A
RIGHT_SHIFT_SCAN_CODE = 0x36

# 碼表載入失敗（檔案缺失、損毀）後，多久才再試一次。checkConfigChange 每個
# 請求都會檢查，不節流的話失敗期間每個按鍵都會開一條執行緒重新解析碼表
TABLE_RETRY_INTERVAL = 5.0


def tableIndex(value, count):
    """設定裡的碼表索引 -> 合法索引；型別錯、負數（Python 會從尾端取）或超出
    清單都回 0。"""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < count:
        return 0
    return value


def tableLoadRecentlyFailed(table):
    return time.time() - getattr(table, 'lastLoadFailure', 0.0) < TABLE_RETRY_INTERVAL


def readDataText(path):
    """使用者可編輯的 .dat 檔：設定頁存成 UTF-8，但手動編輯的舊檔可能是 ANSI
    （zh-TW 為 cp950）；以前一律用 UTF-8 解碼，失敗就讓整批表格載入中斷。"""
    with open(path, 'rb') as f:
        raw = f.read()
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('mbcs', errors='replace')
    return io.StringIO(text, newline=None)


# 候選窗主題共用邏輯已抽出到頂層 candidate_theme 模組（重構 B）。
# 在此 re-export，維持既有 cinbase.resolveCandidateTheme 等引用路徑不變。
from candidate_theme import (
    LEGACY_LIGHT_CANDIDATE_COLORS,
    systemPrefersLightTheme,
    resolveCandidateTheme,
    candidateColorsForTheme,
)


class CinBase:
    def __init__(self):
        self.cinbasecurdir = os.path.abspath(os.path.dirname(__file__))
        self.icondir = os.path.join(os.path.dirname(__file__), "icons")

        with io.open(os.path.join(os.path.dirname(__file__), "data", "emoji.json"), 'r', encoding='utf8') as fs:
            self.emoji = emoji(fs)

        # 依位置對應 emoji.json 的各組（menutype 7）。第一類以前也叫「表情符號」，跟主選單
        # 項目同名；「其他」統一用這個寫法（特殊符號頁也是「其他符號」）
        self.emojimenulist = ["表情與手勢", "圖形符號", "其他符號", "雜錦符號", "交通運輸", "調色盤"]
        self.imeNameList = ["checj", "chephonetic", "chearray", "chedayi", "cheez", "chepinyin", "chesimplex", "cheliu"]
        self.hcinFileList = ["thphonetic.json", "CnsPhonetic.json", "bpmf.json"]

    # 初始化輸入行為設定
    def initTextService(self, cbTS, TextService):
        cbTS.TextService = TextService
        # 選字鍵狀態（per-client）一律由 selkeys 模組管理
        selkeys.initSelKeys(cbTS)

        cbTS.keyboardLayout = 0
        cbTS.selKeys = "1234567890"
        cbTS.langMode = -1
        cbTS.shapeMode = -1
        cbTS.switchPageWithSpace = False
        cbTS.playSoundWhenNonCand = False
        cbTS.directShowCand = False
        cbTS.autoCommitSingleCandidate = False
        cbTS.directCommitSymbol = False
        cbTS.directCommitSymbolList = ["，", "。", "、", "；", "？", "！"]
        cbTS.bracketSymbolList = ["「」", "『』", "［］", "【】", "〖〗", "〔〕", "﹝﹞", "（）", "﹙﹚", "〈〉", "《》", "＜＞", "﹤﹥", "｛｝", "﹛﹜"]
        cbTS.ignorePrivateUseArea = True
        cbTS.directOutMSymbols = True
        cbTS.fullShapeSymbols = False
        cbTS.directOutFSymbols = False
        cbTS.easySymbolsWithShift = False
        cbTS.showPhrase = False
        cbTS.sortByPhrase = False
        cbTS.intelligentSelect = False
        cbTS.intelligentSelectRecent = False
        cbTS.intelligentSelectContext = False
        cbTS.intelligentSelectFrequency = False
        cbTS.hideComposition = False
        cbTS.hideCompositionLabel = ''
        cbTS.imeDisplayName = ''
        cbTS.compositionBufferMode = False
        cbTS.autoMoveCursorInBrackets = False
        cbTS.imeReverseLookup = False
        cbTS.homophoneQuery = False
        cbTS.userExtendTable = False
        cbTS.reLoadTable = False
        cbTS.priorityExtendTable = False

        cbTS.selDayiSymbolCharType = 0
        cbTS.lastKeyDownCode = 0
        cbTS.lastKeyDownTime = 0.0

        cbTS.menucandidates = []
        cbTS.smenucandidates = []
        cbTS.wildcardcandidates = []
        cbTS.wildcardpagecandidates = []
        cbTS.wildcardcompositionChar = ""
        cbTS.currentCandPage = 0

        cbTS.emojitype = 0
        cbTS.prevmenutypelist = []
        cbTS.prevmenucandlist = []

        cbTS.compositionBufferString = ""
        cbTS.compositionBufferCursor = 0
        cbTS.compositionBufferType = "default"
        cbTS.compositionBufferChar = {}
        cbTS.compositionBufferMenuItem = ""
        cbTS.tempengcandidates = []
        cbTS.keyUsedState = False
        cbTS.selcandmode = False

        cbTS.initCinBaseState = False
        cbTS.showmenu = False
        cbTS.switchmenu = False
        cbTS.closemenu = True
        cbTS.tempEnglishMode = False
        cbTS.multifunctionmode = False
        cbTS.menumode = False
        cbTS.emojimenumode = False
        cbTS.menusymbolsmode = False
        cbTS.ctrlsymbolsmode = False
        cbTS.fullsymbolsmode = False
        cbTS.phrasemode = False
        cbTS.isSelKeysChanged = False
        cbTS.isWildcardChardefs = False
        cbTS.isLangModeChanged = False
        cbTS.isShapeModeChanged = False
        cbTS.shiftSpaceKeyAdded = False
        cbTS.isShowCandidates = False
        cbTS.isShowPhraseCandidates = False
        cbTS.isShowMessage = False
        cbTS.canSetCommitString = True
        cbTS.canSetPhraseCommitString = False
        cbTS.canUseSelKey = True
        cbTS.canUseSpaceAsPageKey = True
        cbTS.endKeyList = []
        cbTS.useEndKey = False
        cbTS.useDayiSymbols = False
        cbTS.dayisymbolsmode = False
        cbTS.autoShowCandWhenMaxChar = False
        cbTS.lastCommitString = ""
        cbTS.lastCompositionCharLength = 0
        cbTS.menutype = 0
        cbTS.resetMenuCand = False
        cbTS.keepComposition = False
        cbTS.keepType = ""

        cbTS.homophonemode = False
        cbTS.homophoneselpinyinmode = False
        cbTS.homophoneChar = ""
        cbTS.homophoneStr = ""
        cbTS.isHomophoneChardefs = False
        cbTS.homophonecandidates = []

        cbTS.showMessageOnKeyUp = False
        cbTS.hideMessageOnKeyUp = False
        cbTS.onKeyUpMessage = ""
        cbTS.reLoadCinTable = False
        cbTS.RCinFileNotExist = False
        cbTS.capsStates = True if self.getKeyState(VK_CAPITAL) else False

        cbTS.bopomofolist = []
        for i in range(0x3105,0x311A):
            cbTS.bopomofolist.append(chr(i))
        for i in range(0x3127,0x312A):
            cbTS.bopomofolist.append(chr(i))
        for i in range(0x311A,0x3127):
            cbTS.bopomofolist.append(chr(i))
        cbTS.bopomofolist.append(chr(0x02D9))
        cbTS.bopomofolist.append(chr(0x02CA))
        cbTS.bopomofolist.append(chr(0x02C7))
        cbTS.bopomofolist.append(chr(0x02CB))

        if DEBUG_MODE:
            # 只在除錯模式才載入：debug.py 會匯入 tools/cpuinfo.py，後者一載入就用 WMI
            # 查詢 CPU，以前每次啟動後端都白白多花約 100 ms
            from .debug import Debug
            cbTS.debug = Debug(cbTS.imeDirName)
            cbTS.debugLog = cbTS.debug.loadDebugLog()


    # 輸入法被使用者啟用
    def onActivate(self, cbTS):
        cfg = cbTS.cfg
        # 建立時（initCinBaseContext、applyConfig）排進去的 changeButton 還在 currentReply：
        # server.py 的 init 不回傳它們，會跟這個回覆一起送出，C++ 端先套用 addButton、
        # 再套用 changeButton。那時還沒啟用，以前把「預設以停用輸入法模式啟動」的停用
        # 圖示蓋回「中」，鍵盤原本就關著時不會再有 onKeyboardStatusChanged 改回來。
        # 下面的 addButton 已帶完整狀態
        cbTS.currentReply.pop("changeButton", None)
        keyboardWillOpen = getattr(cbTS, "keyboardOpen", True)
        if cbTS.client.isWindows8Above:
            keyboardWillOpen = not cfg.disableOnStartup
        self.restoreChineseModeOnKeyboardOpen(cbTS, keyboardWillOpen, updateButtons=False)

        # 向系統宣告 Shift + Space 這個組合為特殊用途 (全半形切換)
        self.updateShiftSpaceKey(cbTS, activated=True)

        # 切換中英文
        icon_name = "chi.ico" if cbTS.langMode == CHINESE_MODE else "eng.ico"
        cbTS.addButton("switch-lang",
            icon=os.path.join(self.icondir, icon_name),
            tooltip="中英文切換",
            commandId=ID_SWITCH_LANG
        )

        # Windows 8 以上已取消語言列功能，改用 systray IME mode icon
        if cbTS.client.isWindows8Above:
            # 啟動時預設停用中文輸入（先設好，模式圖示一開始就顯示停用狀態）
            cbTS.setKeyboardOpen(not cfg.disableOnStartup)

            icon_path, tooltip = self.modeIconState(cbTS)
            cbTS.addButton("windows-mode-icon",
                icon=icon_path,
                tooltip=tooltip,
                commandId=ID_MODE_ICON
            )

        # 切換全半形
        icon_name = "full.ico" if cbTS.shapeMode == FULLSHAPE_MODE else "half.ico"
        cbTS.addButton("switch-shape",
            icon = os.path.join(self.icondir, icon_name),
            tooltip = "全形/半形切換",
            commandId = ID_SWITCH_SHAPE
        )

        # 設定
        cbTS.addButton("settings",
            icon = os.path.join(self.icondir, "config.ico"),
            tooltip = "設定",
            type = "menu"
        )
        self.customizeCandidateUI(cbTS, force=True)


    @staticmethod
    def unicodeInputCodePoint(hexDigits):
        """`U 輸入的十六進位字串 → 可送出的碼位；不合法（非十六進位、超出 U+10FFFF、
        代理字元 D800-DFFF、C0 控制字元與 DEL）回傳 None。"""
        try:
            codePoint = int(hexDigits, 16)
        except ValueError:
            return None
        if codePoint < 0x20 or codePoint == 0x7F or 0xD800 <= codePoint <= 0xDFFF or codePoint > 0x10FFFF:
            return None
        return codePoint

    def clampCandidatePosition(self, cbTS, pagecandidates, currentCandPage, candCursor):
        """頁碼與游標沿用上一個按鍵的值，但候選清單可能已經變了（新打的字根、
        Ctrl/Shift 符號、聯想字、選單內容或每頁數量改變…）。超出範圍就回到第一頁、
        第一個候選，否則 pagecandidates[currentCandPage] / candidateList[candCursor]
        會 IndexError——例外讓 server 回 success:false，C++ 端整條管道被重置。
        回傳 (pagecandidates, currentCandPage, candCursor)。"""
        if not pagecandidates:
            pagecandidates = [[]]
        if not 0 <= currentCandPage < len(pagecandidates):
            currentCandPage = 0
            cbTS.setCandidatePage(0)
        if not 0 <= candCursor < max(1, len(pagecandidates[currentCandPage])):
            candCursor = 0
            cbTS.setCandidateCursor(0)
        return pagecandidates, currentCandPage, candCursor

    def setModernCandidatePageInfo(self, cbTS, currentCandPage, pagecandidates):
        totalPages = len(pagecandidates) if pagecandidates else 0
        if totalPages > 0:
            cbTS.currentReply["candidatePageInfo"] = f"{currentCandPage + 1}/{totalPages}"
        else:
            cbTS.currentReply["candidatePageInfo"] = ""

    def ensureModernCandidateHeader(self, cbTS):
        if cbTS.currentReply.get("showCandidates") is False:
            return

        wantsCandidateWindow = (
            cbTS.currentReply.get("showCandidates") is True or
            "candidateList" in cbTS.currentReply or
            "candidateMessage" in cbTS.currentReply
        )
        if not wantsCandidateWindow or cbTS.currentReply.get("candidateHeader"):
            return

        headerCompositionLabels = {
            "chedayi": "大易",
            "checj": "酷倉",
            "cheliu": "蝦米",
        }
        label = cbTS.imeDisplayName or headerCompositionLabels.get(cbTS.imeDirName, "")
        headerText = cbTS.compositionString or self.compositionHeaderText(cbTS)
        if label and headerText:
            cbTS.currentReply["candidateHeader"] = label + " " + headerText
        else:
            cbTS.currentReply["candidateHeader"] = label or headerText

        if "candidatePageInfo" not in cbTS.currentReply:
            cbTS.currentReply["candidatePageInfo"] = ""


    # 使用者離開輸入法
    def onDeactivate(self, cbTS):
        cbTS.lastKeyDownCode = 0
        # 向系統宣告移除 Shift + Space 這個組合鍵用途 (全半形切換)
        self.updateShiftSpaceKey(cbTS, activated=False)

        cbTS.removeButton("switch-lang")
        cbTS.removeButton("switch-shape")
        cbTS.removeButton("settings")
        if cbTS.client.isWindows8Above:
            cbTS.removeButton("windows-mode-icon")

        if hasattr(cbTS, 'swkb'):
            del cbTS.swkb
        if hasattr(cbTS, 'symbols'):
            del cbTS.symbols
        if hasattr(cbTS, 'fsymbols'):
            del cbTS.fsymbols
        if hasattr(cbTS, 'flangs'):
            del cbTS.flangs
        if hasattr(cbTS, 'userphrase'):
            del cbTS.userphrase
        if hasattr(cbTS, 'msymbols'):
            del cbTS.msymbols
        if hasattr(cbTS, 'extendtable'):
            del cbTS.extendtable
        if hasattr(cbTS, 'dsymbols'):
            del cbTS.dsymbols

        # 碼表載入失敗時 cin 是 None
        if getattr(cbTS, 'cin', None) is not None:
            cbTS.cin.saveCountFile(force=True)


    # 使用者按下按鍵，在 app 收到前先過濾那些鍵是輸入法需要的。
    # return True，系統會呼叫 onKeyDown() 進一步處理這個按鍵
    # return False，表示我們不需要這個鍵，系統會原封不動把按鍵傳給應用程式
    def filterKeyDown(self, cbTS, keyEvent, CinTable, RCinTable, HCinTable):
        charCode = keyEvent.charCode
        charStr = chr(charCode)
        charStrLow = charStr.lower()

        # 紀錄最後一次按下的鍵和按下的時間，在 filterKeyUp() 中要用
        cbTS.lastKeyDownCode = keyEvent.keyCode
        if cbTS.lastKeyDownTime == 0.0:
            cbTS.lastKeyDownTime = time.time()

        if self.isSpaceAfterAutoCommit(cbTS, keyEvent):
            return True   # onKeyDown 吃掉它，什麼都不做

        if CinTable.loading or not getattr(cbTS, 'cin', None):
            # 碼表還沒就緒（背景重載中，或檔案缺失/損毀而載入失敗）：只攔下
            # 中文模式下會拿來組字的可見字元，onKeyDown 顯示「正在載入」。
            # 以前一律攔下，載入失敗時連 Ctrl+C、Enter、方向鍵都送不到應用程式
            if cbTS.isComposing() or cbTS.showCandidates:
                return True
            if keyEvent.isKeyDown(VK_MENU) or keyEvent.isKeyDown(VK_CONTROL):
                return False
            return cbTS.langMode == CHINESE_MODE and keyEvent.isPrintableChar()

        # 只開著聯想字清單（沒有組字）時，應用程式的 Ctrl/Alt 快捷鍵（Ctrl+S、Alt+F4）
        # 要關掉清單並交給應用程式；以前清單算「候選窗開著」一律攔下，快捷鍵被吃掉、
        # 清單還留著。Ctrl+符號鍵在中文模式仍是輸入法的符號輸入
        if (cbTS.showPhrase and cbTS.phrasemode and cbTS.isShowPhraseCandidates and cbTS.compositionString == ""
                and (keyEvent.isKeyDown(VK_MENU) or keyEvent.isKeyDown(VK_CONTROL))
                and not (keyEvent.isKeyDown(VK_CONTROL) and self.isCtrlSymbolsChar(keyEvent.keyCode)
                         and cbTS.langMode == CHINESE_MODE)):
            cbTS.phrasemode = False
            cbTS.isShowPhraseCandidates = False
            cbTS.setCandidateList([])
            cbTS.setShowCandidates(False)
            return False

        # 組字中按 Ctrl/Alt 快捷鍵：交給應用程式。Ctrl/Alt 加英文字母（Ctrl+V 貼上、
        # Ctrl+P 列印、Alt+F）先送出組字區看得到的字（見 commitForShortcut）：以前
        # 組字留著就交出去，程式把剪貼簿貼在還沒送出的字上，或結束組字，打好的字就
        # 不見了。C++ 端在這個按鍵的 edit session 裡先送字，再把按鍵交給程式；不能
        # 回 True 改在 onKeyDown 送字，攔下的按鍵回不去程式 (CUAS 變成 VK_PROCESSKEY)
        if ((cbTS.isComposing() or cbTS.showCandidates)
                and (keyEvent.isKeyDown(VK_MENU) or keyEvent.isKeyDown(VK_CONTROL))
                and not (keyEvent.isKeyDown(VK_CONTROL) and self.isCtrlSymbolsChar(keyEvent.keyCode)
                         and cbTS.langMode == CHINESE_MODE)):
            if self.isAppShortcut(cbTS, keyEvent):
                self.commitForShortcut(cbTS)
            return False

        # 使用者開始輸入，還沒送出前的編輯區內容稱 composition string
        # isComposing() 是 False，表示目前編輯區是空的
        # 若正在編輯中文，則任何按鍵我們都需要送給輸入法處理，直接 return True
        # 另外，若使用 "`" key 輸入特殊符號，可能會有編輯區是空的
        # 但選字清單開啟，輸入法需要處理的情況
        if cbTS.isComposing() or cbTS.showCandidates:
            return True

        if cbTS.showPhrase and cbTS.phrasemode and cbTS.isShowPhraseCandidates:
            return True

        # --------------   以下都是「沒有」正在輸入中文的狀況   --------------

        # 如果按下 Alt，可能是應用程式熱鍵，輸入法不做處理
        if keyEvent.isKeyDown(VK_MENU):
            if cbTS.isShowMessage:
                cbTS.hideMessageOnKeyUp = True
            return False

        # 如果按下 Ctrl 鍵
        if keyEvent.isKeyDown(VK_CONTROL):
            # 若按下的是指定的符號鍵，輸入法需要處理此按鍵
            if self.isCtrlSymbolsChar(keyEvent.keyCode) and cbTS.langMode == CHINESE_MODE:
                return True
            else:
                if cbTS.isShowMessage:
                    cbTS.hideMessageOnKeyUp = True
                return False

        # 若按下 Shift 鍵
        if keyEvent.isKeyDown(VK_SHIFT):
            if cbTS.langMode == CHINESE_MODE and not keyEvent.isKeyDown(VK_CONTROL):
                # 若開啟 Shift 快速輸入符號，輸入法需要處理此按鍵
                if cbTS.easySymbolsWithShift and self.isLetterChar(keyEvent.keyCode):
                    return True
                # 若開啟 Shift 輸入全形標點，輸入法需要處理此按鍵
                if cbTS.fullShapeSymbols and (self.isSymbolsChar(keyEvent.keyCode) or self.isNumberChar(keyEvent.keyCode)):
                    return True
                # 若萬用字元使用*，輸入法需要處理*按鍵
                if self.isWildcardInputKey(cbTS, charStr, keyEvent):
                    return True
                if not cbTS.isComposing() and cbTS.compositionBufferMode and not cbTS.directShowCand and cbTS.shapeMode == HALFSHAPE_MODE:
                    return False

        # 數字鍵盤 * 沒有 Shift 狀態，也要能作為萬用字元。
        if cbTS.langMode == CHINESE_MODE and self.isWildcardInputKey(cbTS, charStr, keyEvent):
            return True

        # 不論中英文模式，NumPad 都允許直接輸入數字，輸入法不處理
        if keyEvent.isKeyToggled(VK_NUMLOCK): # NumLock is on
            # if this key is Num pad 0-9, +, -, *, /, pass it back to the system
            if keyEvent.keyCode >= VK_NUMPAD0 and keyEvent.keyCode <= VK_DIVIDE:
                if cbTS.isShowMessage:
                    cbTS.hideMessageOnKeyUp = True
                return False # bypass IME

        # 不管中英文模式，只要是全形可見字元或空白，輸入法都需要進一步處理(半形轉為全形)
        if cbTS.shapeMode == FULLSHAPE_MODE:
            if keyEvent.isPrintableChar() or keyEvent.keyCode == VK_SPACE:
                return True
            else:
                if cbTS.isShowMessage and not keyEvent.isKeyDown(VK_SHIFT):
                    cbTS.hideMessageOnKeyUp = True
                return False


        # --------------   以下皆為半形模式   --------------

        # 如果是英文半形模式，輸入法不做任何處理
        if cbTS.langMode == ENGLISH_MODE:
            if cbTS.isShowMessage and not keyEvent.isKeyDown(VK_SHIFT):
                cbTS.hideMessageOnKeyUp = True
            return False


        # --------------   以下皆為中文模式   --------------
        if cbTS.imeDirName == "chepinyin":
            if len(cbTS.compositionChar) == 0 and charStr in cbTS.endKeyList:
                return False

        # 中文模式下，當中文編輯區是空的，輸入法只需處理倉頡字根
        # 檢查按下的鍵是否為倉頡字根
        if cbTS.cin.isInKeyName(chr(keyEvent.charCode).lower()):
            return True

        # 中文模式下，當中文編輯區是空的，且不是預設鍵盤,輸入法需處理其它鍵盤所定義的字根
        # 檢查按下的鍵是否為其它鍵盤定義的字根
        if not cbTS.keyboardLayout == 0:
            if chr(keyEvent.charCode).lower() in cbTS.kbtypelist[cbTS.keyboardLayout]:
                return True

        # 中文模式下，若按下 ` 鍵，讓輸入法進行處理
        if keyEvent.isKeyDown(VK_OEM_3):
            return True


        if cbTS.useDayiSymbols:
            if cbTS.selDayiSymbolCharType == 0:
                if keyEvent.isKeyDown(VK_OEM_PLUS):
                    return True
            else:
                if keyEvent.isKeyDown(VK_OEM_7):
                    return True

        # 其餘狀況一律不處理，原按鍵輸入直接送還給應用程式
        if cbTS.isShowMessage and not keyEvent.isKeyDown(VK_SHIFT):
            cbTS.hideMessageOnKeyUp = True
        return False

    def _fillMSymbolsBufferChar(self, cbTS, commitStrList, compositionCharOffset=0):
        """Resolve commitStr from the buffer, then fill compositionBufferChar entries.

        Used by msymbols and ctrlsymbols paths that need to backfill char→key
        mappings after committing a one- or two-character symbol string.
        Uses enumerate so duplicate characters in commitStr get the correct index.
        """
        cur = cbTS.compositionBufferCursor
        buf = cbTS.compositionBufferString
        if buf[cur - 1] in commitStrList:
            commitStr = buf[cur - 1]
        elif buf[cur - 2] + buf[cur - 1] in commitStrList:
            commitStr = buf[cur - 2] + buf[cur - 1]
        else:
            return
        base = cur - len(commitStr)
        for i, _ in enumerate(commitStr):
            cChar = cbTS.compositionChar[i + compositionCharOffset]
            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cChar, base + i + 1)

    def _handleMSymbolsInMultifunctionMode(self, cbTS, keyEvent, charStr, cin_has_charStrLow):
        """Handle the msymbols display and directCommitSymbol logic for multifunctionmode.

        Called from inside the ``if cbTS.multifunctionmode:`` block.
        Returns ``(should_early_return, updated_candidates_or_None)``.
        """
        candidates = None

        # Display / commit msymbols candidate while composing with backtick prefix
        if cbTS.msymbols.isInCharDef(cbTS.compositionChar[1:]) and cbTS.closemenu and len(cbTS.compositionChar) >= 2:
            candidates = cbTS.msymbols.getCharDef(cbTS.compositionChar[1:])
            if cbTS.compositionBufferMode:
                if charStr == '`' and cbTS.menusymbolsmode:
                    cbTS.compositionBufferType = "msymbols"
                    compositionCharOffset = 1 if cbTS.compositionChar[0] == "`" else 0
                    self._fillMSymbolsBufferChar(cbTS, candidates, compositionCharOffset)
                    self.resetComposition(cbTS)
                    cbTS.menusymbolsmode = False
                    cbTS.multifunctionmode = True
                    cbTS.compositionChar = "`"
                    self.setCompositionBufferString(cbTS, charStr, 1 if cbTS.directShowCand and not cbTS.directOutMSymbols else 0)
                else:
                    if len(cbTS.compositionBufferString) >= 2:
                        prevStr = (cbTS.compositionBufferString[cbTS.compositionBufferCursor - 2]
                                   + cbTS.compositionBufferString[cbTS.compositionBufferCursor - 1])
                        if prevStr == candidates[0]:
                            self.removeCompositionBufferString(cbTS, 1, True)
                    cbTS.compositionBufferType = "msymbols"
                    self.setCompositionBufferString(cbTS, candidates[0], 1)
            else:
                if charStr == '`' and cbTS.menusymbolsmode:
                    commitStr = cbTS.compositionString
                    self.resetComposition(cbTS)
                    if cbTS.directOutMSymbols:
                        cbTS.setCommitString(commitStr)
                        cbTS.keepComposition = True
                        cbTS.keepType = "menusymbols"
                    cbTS.menusymbolsmode = False
                    cbTS.multifunctionmode = True
                    cbTS.compositionChar = "`"
                    cbTS.setCompositionString("`")
                    if cbTS.directOutMSymbols:
                        return True, None
                else:
                    cbTS.setCompositionString(candidates[0])
                cbTS.setCompositionCursor(len(cbTS.compositionString))

        # directCommitSymbol: update menusymbolsmode / auto-commit on next CIN key
        # (cbTS.multifunctionmode is True at call site)
        if not cbTS.menusymbolsmode and cbTS.directCommitSymbol:
            if cbTS.msymbols.isInCharDef(cbTS.compositionChar[1:]):
                cbTS.menusymbolsmode = True
        elif cbTS.menusymbolsmode and cbTS.directCommitSymbol and keyEvent.isPrintableChar():
            if not cbTS.msymbols.isInCharDef(cbTS.compositionChar[1:] + charStr) and cin_has_charStrLow:
                if not cbTS.compositionBufferMode:
                    cbTS.setCommitString(cbTS.compositionString)
                    self.resetComposition(cbTS)
                    cbTS.keepComposition = True
                else:
                    cbTS.compositionBufferType = "msymbols"
                    commitStrList = cbTS.msymbols.getCharDef(cbTS.compositionChar[1:])
                    compositionCharOffset = 1 if cbTS.compositionChar[0] == "`" else 0
                    self._fillMSymbolsBufferChar(cbTS, commitStrList, compositionCharOffset)
                    self.resetComposition(cbTS)
                    cbTS.menusymbolsmode = False
        elif not cbTS.menusymbolsmode and not cbTS.directCommitSymbol:
            if cbTS.msymbols.isInCharDef(cbTS.compositionChar[1:]):
                cbTS.menusymbolsmode = True

        return False, candidates

    def _handleCtrlSymbols(self, cbTS, keyEvent, charStr, keyCode, cin_has_charStrLow):
        """Handle all ctrlsymbolsmode state transitions: entry on Ctrl+symbol,
        commit on Enter, and auto-commit when the next CIN key arrives."""
        # Ctrl+symbol key: enter / advance / wrap ctrlsymbolsmode
        if cbTS.langMode == CHINESE_MODE and keyEvent.isKeyDown(VK_CONTROL):
            if self.isCtrlSymbolsChar(keyCode):
                if cbTS.msymbols.isInCharDef(charStr) and cbTS.closemenu and not cbTS.multifunctionmode:
                    if cbTS.homophoneQuery and cbTS.homophonemode:
                        self.resetHomophoneMode(cbTS)
                    if not cbTS.compositionBufferMode:
                        if not cbTS.ctrlsymbolsmode:
                            cbTS.ctrlsymbolsmode = True
                            cbTS.compositionChar = charStr
                        elif cbTS.msymbols.isInCharDef(cbTS.compositionChar + charStr):
                            cbTS.compositionChar += charStr
                        elif cbTS.ctrlsymbolsmode and cbTS.compositionChar != '':
                            commitStr = cbTS.compositionString
                            self.resetComposition(cbTS)
                            if cbTS.directOutMSymbols:
                                cbTS.setCommitString(commitStr)
                                cbTS.keepComposition = True
                                cbTS.keepType = "ctrlsymbols"
                                cbTS.ctrlsymbolsmode = True
                            cbTS.compositionChar = charStr
                        candidates = cbTS.msymbols.getCharDef(cbTS.compositionChar)
                        cbTS.setCompositionString(candidates[0])
                    else:
                        if not cbTS.ctrlsymbolsmode and cbTS.compositionChar == '':
                            cbTS.ctrlsymbolsmode = True
                            cbTS.compositionChar = charStr
                            candidates = cbTS.msymbols.getCharDef(cbTS.compositionChar)
                            self.setCompositionBufferString(cbTS, candidates[0], 0)
                        elif cbTS.msymbols.isInCharDef(cbTS.compositionChar + charStr):
                            candidates = cbTS.msymbols.getCharDef(cbTS.compositionChar)
                            self.removeCompositionBufferString(cbTS, len(candidates[0]), True)
                            cbTS.compositionChar += charStr
                            candidates = cbTS.msymbols.getCharDef(cbTS.compositionChar)
                            self.setCompositionBufferString(cbTS, candidates[0], 0)
                        elif cbTS.ctrlsymbolsmode and cbTS.compositionChar != '':
                            RemoveStringLength = self.calcRemoveStringLength(cbTS) if cbTS.directShowCand and not cbTS.directOutMSymbols else 0
                            cbTS.compositionBufferType = "msymbols"
                            commitStrList = cbTS.msymbols.getCharDef(cbTS.compositionChar)
                            self._fillMSymbolsBufferChar(cbTS, commitStrList)
                            cbTS.compositionChar = charStr
                            candidates = cbTS.msymbols.getCharDef(cbTS.compositionChar)
                            self.setCompositionBufferString(cbTS, candidates[0], RemoveStringLength)
                    # 換上另一組符號清單：游標與頁碼從頭開始。onKeyDown 後段「按下其它鍵
                    # 就歸零」的邏輯在 ctrlsymbolsmode 下會略過，沿用舊游標會指到新清單
                    # 範圍外（Enter/空白鍵選字時 IndexError）。
                    cbTS.setCandidateCursor(0)
                    cbTS.setCandidatePage(0)
                    if cbTS.imeDirName == "chedayi":
                        if charStr in "'[]-\\":
                            cbTS.canUseSelKey = False

        # Enter commits current ctrlsymbols composition
        if cbTS.ctrlsymbolsmode and keyCode == VK_RETURN and cbTS.isComposing() and not cbTS.showCandidates:
            cbTS.setCommitString(cbTS.compositionString)
            self.resetComposition(cbTS)
            self.resetCompositionBuffer(cbTS)

        # Non-Ctrl CIN key when directCommitSymbol: auto-commit and exit ctrlsymbolsmode
        if cbTS.ctrlsymbolsmode and cbTS.directCommitSymbol and not keyEvent.isKeyDown(VK_CONTROL) and keyEvent.isPrintableChar():
            if not cbTS.msymbols.isInCharDef(cbTS.compositionChar + charStr) and cin_has_charStrLow:
                if not cbTS.compositionBufferMode:
                    cbTS.setCommitString(cbTS.compositionString)
                    self.resetComposition(cbTS)
                    cbTS.keepComposition = True
                else:
                    cbTS.compositionBufferType = "msymbols"
                    commitStrList = cbTS.msymbols.getCharDef(cbTS.compositionChar)
                    self._fillMSymbolsBufferChar(cbTS, commitStrList)
                    self.resetComposition(cbTS)
                cbTS.ctrlsymbolsmode = False

    def _handleMenuMode(self, cbTS, keyEvent, charStr, charCode, keyCode, candidates):
        """Handle the `M/`E function-menu mode: build the menu, navigate,
        toggle switches and execute items. Returns the (possibly updated)
        candidates list."""
        if not (cbTS.langMode == CHINESE_MODE and (cbTS.compositionChar == "`M" or cbTS.compositionChar == "`E")):
            return candidates

        # 功能開關清單（含目前 ☑/☐ 狀態）由 menu 模組建構
        cbTS.smenucandidates, cbTS.smenuitems = menu.buildToggleItems(cbTS)

        if not cbTS.closemenu:
            cbTS.setCandidateCursor(0)
            cbTS.setCandidatePage(0)

            # 大易須更換選字鍵（功能選單用數字鍵）
            if cbTS.imeDirName == "chedayi":
                if selkeys.applyDefaultSelKeys(cbTS):
                    cbTS.isShowCandidates = True

            if not cbTS.emojimenumode:
                cbTS.menutype = 0
                menu.resetPath(cbTS)
                cbTS.setCandidateList(menu.mainMenuLabels())
            else:
                cbTS.menutype = 7
                menu.resetPath(cbTS)
                menu.pushPath(cbTS, "表情符號")
                cbTS.setCandidateList(menu.withBack(self.emojimenulist))

            cbTS.menucandidates = cbTS.candidateList
            cbTS.prevmenutypelist = []
            cbTS.prevmenucandlist = []
            cbTS.showmenu = True

        if cbTS.showmenu:
            cbTS.menumode = True
            cbTS.closemenu = False
            candidates = cbTS.menucandidates
            candCursor = cbTS.candidateCursor  # 目前的游標位置
            candCount = len(cbTS.candidateList)  # 目前選字清單項目數
            currentCandPageCount = pager.pageCount(len(candidates), cbTS.candPerPage) # 目前的選字清單總頁數
            currentCandPage = cbTS.currentCandPage # 目前的選字清單頁數

            # 候選清單分頁
            pagecandidates = pager.paginate(candidates, cbTS.candPerPage)
            pagecandidates, currentCandPage, candCursor = self.clampCandidatePosition(
                cbTS, pagecandidates, currentCandPage, candCursor)
            cbTS.setCandidateList(pagecandidates[currentCandPage])
            candCount = len(cbTS.candidateList)
            # 選字鍵剛換掉也直接顯示：C++ 端先套用 setSelKeys 再畫候選清單
            cbTS.setShowCandidates(True)
            cbTS.resetMenuCand = False
            itemName = ""

            # 選單按鍵處理
            if keyCode == VK_UP:  # 游標上移
                if (candCursor - cbTS.candPerRow) < 0:
                    if currentCandPage > 0:
                        currentCandPage -= 1
                        candCursor = 0
                else:
                    if (candCursor - cbTS.candPerRow) >= 0:
                        candCursor = candCursor - cbTS.candPerRow
            elif keyCode == VK_DOWN:  # 游標下移
                if (candCursor + cbTS.candPerRow) >= cbTS.candPerPage:
                    if (currentCandPage + 1) < currentCandPageCount:
                        currentCandPage += 1
                        candCursor = 0
                else:
                    if (candCursor + cbTS.candPerRow) < len(pagecandidates[currentCandPage]):
                        candCursor = candCursor + cbTS.candPerRow
            elif keyCode == VK_LEFT:  # 游標左移
                if candCursor > 0:
                    candCursor -= 1
                else:
                    if currentCandPage > 0:
                        currentCandPage -= 1
                        candCursor = 0
            elif keyCode == VK_RIGHT:  # 游標右移
                if (candCursor + 1) < candCount:
                    candCursor += 1
                else:
                    if (currentCandPage + 1) < currentCandPageCount:
                        currentCandPage += 1
                        candCursor = 0
            elif keyCode == VK_HOME:  # Home 鍵
                candCursor = 0
            elif keyCode == VK_END:  # End 鍵
                candCursor = len(pagecandidates[currentCandPage]) - 1
            elif keyCode == VK_PRIOR:  # Page UP 鍵
                if currentCandPage > 0:
                    currentCandPage -= 1
                    candCursor = 0
            elif keyCode == VK_NEXT:  # Page Down 鍵
                if (currentCandPage + 1) < currentCandPageCount:
                    currentCandPage += 1
                    candCursor = 0
            elif keyCode == VK_ESCAPE: # ESC 鍵
                candCursor = 0
                currentCandPage = 0
                cbTS.showmenu = False
                cbTS.emojimenumode = False
                cbTS.menutype = 0
                cbTS.prevmenutypelist = []
                cbTS.prevmenucandlist = []
                menu.resetPath(cbTS)
                if cbTS.compositionBufferMode:
                    self.removeCompositionBufferString(cbTS, len(cbTS.compositionChar), True)
                self.resetComposition(cbTS)
            elif self.isInSelKeys(cbTS, charCode) and not keyEvent.isKeyDown(VK_SHIFT): # 使用選字鍵執行項目或輸出候選字
                if cbTS.selKeys.index(charStr) < cbTS.candPerPage and cbTS.selKeys.index(charStr) < len(cbTS.candidateList):
                    candCursor = cbTS.selKeys.index(charStr)
                    itemName = cbTS.candidateList[candCursor]
                    cbTS.switchmenu = True
            elif keyCode == VK_RETURN:  # 按下 Enter 鍵
                itemName = cbTS.candidateList[candCursor]
                cbTS.switchmenu = True
            elif keyCode == VK_SPACE: # 按下空白鍵
                if cbTS.switchPageWithSpace:
                    if (currentCandPage + 1) < currentCandPageCount:
                        currentCandPage += 1
                        candCursor = 0
                    else:
                        currentCandPage = 0
                        candCursor = 0
                else:
                    itemName = cbTS.candidateList[candCursor]
                    cbTS.switchmenu = True
            elif keyCode == VK_BACK:
                backpages = self.menuNavigateBack(cbTS)
                if backpages is not None:
                    pagecandidates = backpages

            # 選單切換及執行
            if cbTS.switchmenu and not itemName == "":
                cbTS.switchmenu = False
                if itemName == menu.BACK_ITEM: # 「↩ 返回」與 Backspace 同義
                    backpages = self.menuNavigateBack(cbTS)
                    if backpages is not None:
                        pagecandidates = backpages
                elif cbTS.menutype == 0 and menu.mainMenuId(itemName) == "toggles": # 切至功能開關頁面
                    cbTS.menucandidates = menu.withBack(cbTS.smenucandidates)
                    pagecandidates = pager.paginate(cbTS.menucandidates, cbTS.candPerPage)
                    menu.pushPath(cbTS, menu.TOGGLES_PAGE_TITLE)
                    cbTS.resetMenuCand = self.switchMenuType(cbTS, 1, ["0," + str(candCursor) + "," + str(currentCandPage)])
                elif cbTS.menutype == 0 and menu.mainMenuId(itemName) == "symbols": # 切至特殊符號頁面
                    cbTS.menucandidates = menu.withBack(cbTS.symbols.getKeyNames())
                    pagecandidates = pager.paginate(cbTS.menucandidates, cbTS.candPerPage)
                    menu.pushPath(cbTS, "特殊符號")
                    cbTS.resetMenuCand = self.switchMenuType(cbTS, 2, ["0," + str(candCursor) + "," + str(currentCandPage)])
                elif cbTS.menutype == 0 and menu.mainMenuId(itemName) == "bopomofo": # 切至注音符號頁面
                    cbTS.menucandidates = menu.withBack(cbTS.bopomofolist)
                    pagecandidates = pager.paginate(cbTS.menucandidates, cbTS.candPerPage)
                    menu.pushPath(cbTS, "注音符號")
                    cbTS.resetMenuCand = self.switchMenuType(cbTS, 4, ["0," + str(candCursor) + "," + str(currentCandPage)])
                elif cbTS.menutype == 0 and menu.mainMenuId(itemName) == "flangs": # 切至外語文字頁面
                    cbTS.menucandidates = menu.withBack(cbTS.flangs.getKeyNames())
                    pagecandidates = pager.paginate(cbTS.menucandidates, cbTS.candPerPage)
                    menu.pushPath(cbTS, "外語文字")
                    cbTS.resetMenuCand = self.switchMenuType(cbTS, 5, ["0," + str(candCursor) + "," + str(currentCandPage)])
                elif cbTS.menutype == 0 and menu.mainMenuId(itemName) == "emoji": # 切至表情符號頁面
                    cbTS.menucandidates = menu.withBack(self.emojimenulist)
                    pagecandidates = pager.paginate(cbTS.menucandidates, cbTS.candPerPage)
                    menu.pushPath(cbTS, "表情符號")
                    if not cbTS.emojimenumode:
                        cbTS.resetMenuCand = self.switchMenuType(cbTS, 7, ["0," + str(candCursor) + "," + str(currentCandPage)])
                    else:
                        cbTS.resetMenuCand = self.switchMenuType(cbTS, 7, [])
                elif cbTS.menutype == 0 and menu.mainMenuId(itemName) == "settings": # 開啟設定視窗
                    self.onMenuCommand(cbTS, 0, 0)
                    if cbTS.compositionBufferMode:
                        self.removeCompositionBufferString(cbTS, len(cbTS.compositionChar), True)
                    cbTS.resetMenuCand = self.closeMenuCand(cbTS)
                elif cbTS.menutype == 1: # 切換功能開關（留在本頁，更新 ☑/☐）
                    i = menu.toggleIndex(cbTS.smenucandidates, itemName)
                    if i is not None:
                        self.onMenuCommand(cbTS, i, 1)
                    cbTS.smenucandidates, cbTS.smenuitems = menu.buildToggleItems(cbTS)
                    cbTS.menucandidates = menu.withBack(cbTS.smenucandidates)
                    pagecandidates = pager.paginate(cbTS.menucandidates, cbTS.candPerPage)
                elif cbTS.menutype == 2 and cbTS.symbols.isLeaf(itemName): # 最上層的單一符號直接送出
                    self.commitMenuItem(cbTS, itemName, "menusymbols", itemName)
                elif cbTS.menutype == 2: # 切至特殊符號子頁面
                    if cbTS.compositionBufferMode:
                        cbTS.compositionBufferMenuItem = itemName
                    cbTS.menucandidates = menu.withBack(cbTS.symbols.getCharDef(itemName))
                    pagecandidates = pager.paginate(cbTS.menucandidates, cbTS.candPerPage)
                    menu.pushPath(cbTS, itemName)
                    cbTS.resetMenuCand = self.switchMenuType(cbTS, 3, ["2," + str(candCursor) + "," + str(currentCandPage)])
                elif cbTS.menutype == 3: # 執行特殊符號子頁面項目
                    self.commitMenuItem(cbTS, cbTS.candidateList[candCursor], "menusymbols", cbTS.compositionBufferMenuItem)
                elif cbTS.menutype == 4: # 執行注音符號頁面項目
                    if cbTS.compositionBufferMode:
                        self.removeCompositionBufferString(cbTS, len(cbTS.compositionChar), True)
                        self.setCompositionBufferString(cbTS, cbTS.candidateList[candCursor], 0)
                        cbTS.compositionBufferType = "menubopomofo"
                        self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, 'none', cbTS.compositionBufferCursor)
                    else:
                        cbTS.setCommitString(cbTS.candidateList[candCursor])
                    cbTS.resetMenuCand = self.closeMenuCand(cbTS)
                elif cbTS.menutype == 5 and cbTS.flangs.isLeaf(itemName): # 最上層的單一文字直接送出
                    self.commitMenuItem(cbTS, itemName, "menuflangs", itemName)
                elif cbTS.menutype == 5: # 切至外語文字子頁面
                    if cbTS.compositionBufferMode:
                        cbTS.compositionBufferMenuItem = itemName
                    cbTS.menucandidates = menu.withBack(cbTS.flangs.getCharDef(itemName))
                    pagecandidates = pager.paginate(cbTS.menucandidates, cbTS.candPerPage)
                    menu.pushPath(cbTS, itemName)
                    cbTS.resetMenuCand = self.switchMenuType(cbTS, 6, ["5," + str(candCursor) + "," + str(currentCandPage)])
                elif cbTS.menutype == 6: # 執行外語文字子頁面項目
                    self.commitMenuItem(cbTS, cbTS.candidateList[candCursor], "menuflangs", cbTS.compositionBufferMenuItem)
                elif cbTS.menutype == 7: # 切換至表情符號分類頁面
                    menutype = 8
                    i = self.emojimenulist.index(itemName)
                    if i == 0:
                        cbTS.emojitype = 0
                        cbTS.menucandidates = menu.withBack(self.emoji.emoticons_keynames)
                    elif i == 1:
                        cbTS.emojitype = 1
                        cbTS.menucandidates = menu.withBack(self.emoji.pictographs_keynames)
                    elif i == 2:
                        cbTS.emojitype = 2
                        cbTS.menucandidates = menu.withBack(self.emoji.miscellaneous_keynames)
                    elif i == 3:
                        cbTS.emojitype = 3
                        cbTS.menucandidates = menu.withBack(self.emoji.dingbats_keynames)
                    elif i == 4:
                        cbTS.emojitype = 4
                        cbTS.menucandidates = menu.withBack(self.emoji.transport_keynames)
                    elif i == 5:
                        cbTS.emojitype = 5
                        cbTS.menucandidates = menu.withBack(self.emoji.modifiercolor)
                        menutype = 9
                    pagecandidates = pager.paginate(cbTS.menucandidates, cbTS.candPerPage)
                    menu.pushPath(cbTS, itemName)
                    cbTS.resetMenuCand = self.switchMenuType(cbTS, menutype, ["7," + str(candCursor) + "," + str(currentCandPage)])
                elif cbTS.menutype == 8: # 切換至表情符號分類子頁面
                    emojiGroups = {0: "emoticons", 1: "pictographs", 2: "miscellaneous", 3: "dingbats", 4: "transport"}
                    group = emojiGroups.get(cbTS.emojitype)
                    if group is not None:
                        if cbTS.compositionBufferMode:
                            cbTS.compositionBufferMenuItem = group + "," + itemName
                        cbTS.menucandidates = menu.withBack(self.emoji.getCharDef(group, itemName))
                    pagecandidates = pager.paginate(cbTS.menucandidates, cbTS.candPerPage)
                    menu.pushPath(cbTS, itemName)
                    cbTS.resetMenuCand = self.switchMenuType(cbTS, 9, ["8," + str(candCursor) + "," + str(currentCandPage)])
                elif cbTS.menutype == 9: # 執行表情符號分類子頁面項目
                    if cbTS.compositionBufferMode:
                        self.removeCompositionBufferString(cbTS, len(cbTS.compositionChar), True)
                        self.setCompositionBufferString(cbTS, cbTS.candidateList[candCursor], 0)
                        cbTS.compositionBufferType = "menuemoji"
                        self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cbTS.compositionBufferMenuItem, cbTS.compositionBufferCursor)
                    else:
                        cbTS.setCommitString(cbTS.candidateList[candCursor])
                    cbTS.resetMenuCand = self.closeMenuCand(cbTS)

            if cbTS.prevmenucandlist:
                candCursor = cbTS.prevmenucandlist[0]
                currentCandPage = cbTS.prevmenucandlist[1]
                cbTS.prevmenucandlist = []

            if cbTS.resetMenuCand:
                candCursor = 0
                currentCandPage = 0

            # 更新選字視窗游標位置
            cbTS.setCandidateCursor(candCursor)
            cbTS.setCandidatePage(currentCandPage)
            cbTS.setCandidateList(pagecandidates[currentCandPage])
            if cbTS.showmenu:
                # header 顯示「選單」徽章與目前層級麵包屑
                cbTS.currentReply["candidateHeader"] = menu.headerText(cbTS)
        return candidates

    def onKeyDown(self, cbTS, keyEvent, CinTable, RCinTable, HCinTable):
        charCode = keyEvent.charCode
        keyCode = keyEvent.keyCode
        charStr = chr(charCode)
        charStrLow = charStr.lower()

        if self.isSpaceAfterAutoCommit(cbTS, keyEvent):
            cbTS.skipSpaceDeadline = 0.0   # 只吃一下
            return True

        if CinTable.loading or not getattr(cbTS, 'cin', None):
            if not cbTS.client.isUiLess:
                if not getattr(cbTS, 'cin', None) and getattr(CinTable, 'loadFailed', False):
                    # 碼表檔缺失或損毀：背景每 TABLE_RETRY_INTERVAL 秒仍會重試，但以前
                    # 一直顯示「正在載入」，使用者只會乾等。重試進行中（loading）也維持
                    # 這個訊息，免得文字在兩者間跳來跳去
                    messagestr = '輸入法碼表載入失敗，請重新安裝 WIME 或檢查碼表檔案'
                else:
                    messagestr = '正在載入輸入法碼表，請稍候...'
                cbTS.isShowMessage = True
                cbTS.showMessage(messagestr)
            return True

        # NumPad 某些狀況允許輸入法處理
        if keyEvent.isKeyToggled(VK_NUMLOCK): # NumLock is on
            # if this key is Num pad 0-9, +, -, *, /, pass it back to the system
            if keyEvent.keyCode >= VK_NUMPAD0 and keyEvent.keyCode <= VK_DIVIDE:
                if self.isWildcardInputKey(cbTS, charStr, keyEvent):
                    pass
                else:
                    handled = self.numpadWhileComposing(cbTS, RCinTable, charStr)
                    if handled is not None:
                        return handled
                    if not cbTS.compositionBufferMode or cbTS.showCandidates:
                        return True # 功能選單、符號輸入等特殊模式維持原本：輸入法吃掉

        if cbTS.compositionBufferMode and not cbTS.isComposing():
            cbTS.compositionBufferType = "default"
            cbTS.compositionBufferChar = {}

        if cbTS.langMode == ENGLISH_MODE:
            if cbTS.isComposing() or cbTS.showCandidates:
                cbTS.tempEnglishMode = True
        else:
            cbTS.tempEnglishMode = False

        if cbTS.tempEnglishMode:
            if not cbTS.showCandidates and keyEvent.isPrintableChar() and not keyEvent.isKeyDown(VK_CONTROL):
                if cbTS.shapeMode == HALFSHAPE_MODE:
                    cbTS.compositionBufferType = "english"
                    self.setCompositionBufferString(cbTS, charStr, 0)
                else:
                    if self.isSymbolsChar(keyCode) or self.isNumberChar(keyCode):
                        cStr = self.SymbolscharCodeToFullshape(charCode)
                    else:
                        cStr = self.charCodeToFullshape(cbTS, charCode, keyCode)
                    cbTS.compositionBufferType = "fullshape"
                    self.setCompositionBufferString(cbTS, cStr, 0)
                self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor)

        # 鍵盤對映 (注音)
        if not cbTS.keyboardLayout == 0 and charStr.lower() in cbTS.kbtypelist[cbTS.keyboardLayout] and not cbTS.tempEnglishMode:
            if not keyEvent.isKeyDown(VK_SHIFT) and not keyEvent.isKeyDown(VK_CONTROL):
                charIndex = cbTS.kbtypelist[cbTS.keyboardLayout].index(charStr.lower())
                charStr = cbTS.kbtypelist[0][charIndex]
                charStrLow = charStr.lower()

        # charStrLow is final after keyboard remapping; cache isInKeyName for this event
        cin_has_charStrLow = cbTS.cin.isInKeyName(charStrLow)

        # 檢查選字鍵
        if not cbTS.imeDirName == "chedayi":
            selkeys.applyDefaultSelKeys(cbTS)

        if cbTS.autoMoveCursorInBrackets:
            if cbTS.compositionBufferMode and keyEvent.isPrintableChar() and not keyEvent.isKeyDown(VK_SPACE):
                if len(cbTS.compositionBufferString) >= 2 and cbTS.compositionBufferCursor >= 2:
                    self.moveCursorInBrackets(cbTS)

        candidates = []
        cbTS.isWildcardChardefs = False
        cbTS.canSetCommitString = True
        cbTS.keyUsedState = False

        # 聯想字清單開著（字已送出、還沒開始組字）時，不是在清單上操作的鍵先把清單關掉，
        # 讓按鍵照一般路徑處理。以前這些鍵由後面的聯想字區塊自己處理，跟一般路徑不一致：
        # ` 被當成字根（大易的「巷」）而進不了功能選單；組字緩衝模式下 Enter 只關清單
        # 不送出緩衝、= 之後的大易符號會蓋掉緩衝裡前一個字；Backspace 則被吃掉
        self.closePhraseListForKey(cbTS, keyEvent)

        if cbTS.isShowMessage:
            cbTS.isShowMessage = False
            cbTS.hideMessage()

        # 多功能前導字元 ---------------------------------------------------------
        if cbTS.multifunctionmode:
            cbTS.canUseSelKey = True

        if cbTS.langMode == CHINESE_MODE and not cbTS.showmenu:
            if len(cbTS.compositionChar) == 0 and charStr == '`' and not cbTS.imeDirName == "cheez":
                cbTS.compositionChar += charStr
                if cbTS.compositionBufferMode:
                    self.setCompositionBufferString(cbTS, cbTS.compositionChar, 0)
                else:
                    cbTS.setCompositionString(cbTS.compositionChar)
                cbTS.multifunctionmode = True
            elif len(cbTS.compositionChar) == 1 and cbTS.multifunctionmode:
                if charStrLow == 'm' or charStrLow == 'u' or charStrLow == 'e':
                    cbTS.compositionChar += charStr.upper()
                    if cbTS.compositionBufferMode:
                        self.setCompositionBufferString(cbTS, charStr.upper(), 0)
                    else:
                        cbTS.setCompositionString(cbTS.compositionChar)
                    if charStrLow == 'm':
                        cbTS.multifunctionmode = False
                        cbTS.closemenu = False
                    elif charStrLow == 'e':
                        cbTS.multifunctionmode = False
                        cbTS.closemenu = False
                        cbTS.emojimenumode = True
                elif self.isSymbolsChar(keyCode) or self.isNumberChar(keyCode):
                    if cbTS.imeDirName == "chedayi":
                        if charStr in "'[]-\\":
                            cbTS.canUseSelKey = False
                    else:
                        if self.isNumberChar(keyCode):
                            cbTS.canUseSelKey = False
                    cbTS.compositionChar += charStr
            elif len(cbTS.compositionChar) > 1 and cbTS.multifunctionmode:
                if cbTS.msymbols.isInCharDef(cbTS.compositionChar[1:] + charStr):
                    if cbTS.imeDirName == "chedayi":
                        if charStr in "'[]-\\":
                            cbTS.canUseSelKey = False
                    cbTS.menusymbolsmode = False
                    cbTS.compositionChar += charStr
                elif cbTS.compositionChar[:2] == '`U':
                    # 只收十六進位字元；以 keyCode 判斷會把 Shift+數字（!@#…，同為 0x31…）
                    # 也收進來，送出時 int(…, 16) 就 ValueError
                    if len(charStr) == 1 and charStr.upper() in "0123456789ABCDEF":
                        cbTS.compositionChar += charStr.upper()
                        if cbTS.compositionBufferMode:
                            self.setCompositionBufferString(cbTS, charStr.upper(), 0)
                        else:
                            cbTS.setCompositionString(cbTS.compositionChar)
                elif cbTS.compositionChar[:2] == '``':
                    if keyCode == VK_OEM_3:
                        cbTS.compositionChar += charStr

            if len(cbTS.compositionChar) == 3 and cbTS.multifunctionmode:
                if cbTS.compositionChar == '```':
                    cbTS.compositionChar = '`M'
                    if cbTS.compositionBufferMode:
                        self.setCompositionBufferString(cbTS, cbTS.compositionChar, 1)
                    else:
                        cbTS.setCompositionString(cbTS.compositionChar)
                    cbTS.multifunctionmode = False
                    cbTS.closemenu = False

        if cbTS.multifunctionmode:
            # 按下 ESC 鍵
            if keyCode == VK_ESCAPE and (cbTS.showCandidates or len(cbTS.compositionChar) > 0):
                if cbTS.compositionBufferMode:
                    removeStringLength = len(cbTS.compositionChar) - 1 if cbTS.menusymbolsmode else len(cbTS.compositionChar)
                    self.removeCompositionBufferString(cbTS, removeStringLength, True)
                self.resetComposition(cbTS)
                return True
            # 刪掉一個字根
            elif keyCode == VK_BACK:
                if cbTS.compositionString != '':
                    if cbTS.compositionBufferMode:
                        removeStringLength = len(cbTS.compositionChar) - 1 if cbTS.menusymbolsmode else 1
                        self.removeCompositionBufferString(cbTS, removeStringLength, True)
                        cbTS.compositionChar = cbTS.compositionChar[:-len(cbTS.compositionChar)] if cbTS.menusymbolsmode else cbTS.compositionChar[:-1]
                    else:
                        cbTS.setCompositionString(cbTS.compositionString[:-1])
                        cbTS.compositionChar = cbTS.compositionChar[:-1]
                    cbTS.setCandidateCursor(0)
                    cbTS.setCandidatePage(0)
                    if cbTS.compositionChar == '':
                        self.resetComposition(cbTS)
                        return True
            elif keyCode == VK_RETURN and cbTS.menusymbolsmode and cbTS.isComposing() and not cbTS.showCandidates:
                cbTS.setCommitString(cbTS.compositionString)
                self.resetComposition(cbTS)
                self.resetCompositionBuffer(cbTS)

            # Unicode 編碼字元超過 6 + 2 個
            if cbTS.compositionChar[:2] == '`U' and len(cbTS.compositionChar) > 8:
                if cbTS.compositionBufferMode:
                    self.removeCompositionBufferString(cbTS, 1, True)
                else:
                    cbTS.setCompositionString(cbTS.compositionString[:-1])
                cbTS.compositionChar = cbTS.compositionChar[:-1]

            early_ret, new_cands = self._handleMSymbolsInMultifunctionMode(cbTS, keyEvent, charStr, cin_has_charStrLow)
            if early_ret:
                return True
            if new_cands is not None:
                candidates = new_cands

        # 輕鬆輸入法進入選單模式
        if cbTS.langMode == CHINESE_MODE and cbTS.imeDirName == "cheez" and cbTS.compositionChar + charStrLow == 'menu':
            cbTS.compositionChar = '`M'
            if cbTS.compositionBufferMode:
                self.setCompositionBufferString(cbTS, cbTS.compositionChar, 3)
            else:
                cbTS.setCompositionString(cbTS.compositionChar)
            cbTS.multifunctionmode = False
            cbTS.closemenu = False


        # 功能選單 ----------------------------------------------------------------
        candidates = self._handleMenuMode(cbTS, keyEvent, charStr, charCode, keyCode, candidates)

        # 按鍵處理 ----------------------------------------------------------------
        # 某些狀況須要特別處理或忽略
        # 如果輸入編輯區為空且選單未開啟過，不處理 Enter 及 Backspace 鍵
        if not cbTS.isComposing() and cbTS.closemenu and not cbTS.multifunctionmode:
            if keyCode == VK_RETURN or keyCode == VK_BACK:
                return False

        # 若按下 Shift 鍵,且沒有按下其它的按鍵（或是輸入法不處理的鍵，如 Shift+Insert）。
        # 組字中的 Shift+Backspace/Enter/Esc/方向鍵要照一般按鍵處理：以前一律放行，
        # 候選窗還開著時應用程式就刪了字或換了行
        if keyEvent.isKeyDown(VK_SHIFT) and not keyEvent.isPrintableChar():
            if not (cbTS.isComposing() and keyCode in (
                    VK_BACK, VK_RETURN, VK_ESCAPE, VK_DELETE, VK_LEFT, VK_RIGHT,
                    VK_UP, VK_DOWN, VK_HOME, VK_END, VK_PRIOR, VK_NEXT)):
                return False

        # 若按下 Ctrl 鍵
        self._handleCtrlSymbols(cbTS, keyEvent, charStr, keyCode, cin_has_charStrLow)

        # 大易須換回選字鍵
        if not cbTS.showmenu:
            if cbTS.imeDirName == "chedayi":
                selkeys.applyDayiSelKeys(cbTS)

        if self.shouldRestartNoCandidateComposition(cbTS, charStrLow, keyEvent):
            # 組字緩衝模式下字根也顯示在緩衝裡，重新組字前要一併拿掉（Esc 那條路
            # 有做），否則查無字的字根會留在緩衝、之後跟著 Enter 一起送出
            if cbTS.compositionBufferMode:
                self.removeCompositionBufferString(cbTS, self.calcRemoveStringLength(cbTS), True)
            self.resetComposition(cbTS)

        # pre-compute shared guard used by the three-way input dispatch below
        in_normal_input_mode = (
            cbTS.closemenu and not cbTS.multifunctionmode
            and not keyEvent.isKeyDown(VK_CONTROL) and not cbTS.ctrlsymbolsmode
            and not cbTS.dayisymbolsmode and not cbTS.selcandmode
            and not cbTS.tempEnglishMode and not cbTS.phrasemode
        )

        # 按下萬用字元鍵。大易常用 Shift+8 或數字鍵盤 * 輸入 *。
        if self.isWildcardInputKey(cbTS, charStr, keyEvent) and in_normal_input_mode:
            self.appendWildcardComposition(cbTS)
        # 按下的鍵為 CIN 內有定義的字根
        elif cin_has_charStrLow and in_normal_input_mode:
            # 若按下 Shift 鍵
            if keyEvent.isKeyDown(VK_SHIFT) and cbTS.langMode == CHINESE_MODE and not cbTS.imeDirName == "cheez":
                CommitStr = charStr
                # 如果按鍵及萬用字元為*
                if self.isWildcardInputKey(cbTS, charStr, keyEvent):
                    self.appendWildcardComposition(cbTS)
                # 使用 Shift 鍵做全形輸入 (easy symbol input)
                # 這裡的 easy symbol input，是定義在 swkb.dat 設定檔中的符號
                elif cbTS.easySymbolsWithShift and self.isLetterChar(keyCode):
                    if cbTS.swkb.isInCharDef(charStr.upper()):
                        candidates = cbTS.swkb.getCharDef(charStr.upper())
                        CommitStr = candidates[0]
                        candidates = []
                    else: # 不在快速符號表裡
                        if cbTS.shapeMode == FULLSHAPE_MODE: # 全形模式
                            CommitStr = self.charCodeToFullshape(cbTS, charCode, keyCode)
                        else:
                            if cbTS.outputSmallLetterWithShift:
                                CommitStr = charStr.upper() if cbTS.capsStates else charStr.lower()
                    if cbTS.compositionBufferMode:
                        RemoveStringLength = 0
                        if not cbTS.compositionChar == '':
                            RemoveStringLength = self.calcRemoveStringLength(cbTS)
                        self.setCompositionBufferString(cbTS, CommitStr, RemoveStringLength)

                        if cbTS.swkb.isInCharDef(charStr.upper()):
                            cbTS.compositionBufferType = "swkb"
                            for char in CommitStr:
                                self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor - CommitStr.index(char))
                        else:
                            cbTS.compositionBufferType = "fullshape" if cbTS.shapeMode == FULLSHAPE_MODE else "english"
                            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor)
                    else:
                        cbTS.setCommitString(CommitStr)
                    self.resetComposition(cbTS)
                # 如果啟用 Shift 輸入全形標點
                elif cbTS.fullShapeSymbols:
                    # 如果是符號或數字，將字串轉為全形再輸出
                    if self.isSymbolsChar(keyCode) or self.isNumberChar(keyCode):
                        if cbTS.fsymbols.isInCharDef(charStr):
                            self.setOutputFSymbols(cbTS, charStr)
                        else:
                            if cin_has_charStrLow: # 如果是 CIN 所定義的字根
                                RemoveStringLength = 0
                                if cbTS.compositionBufferMode:
                                    if not cbTS.compositionChar == '':
                                        RemoveStringLength = self.calcRemoveStringLength(cbTS)

                                cbTS.compositionChar = charStrLow
                                keyname = cbTS.cin.getKeyName(charStrLow)

                                if cbTS.compositionBufferMode:
                                    self.setCompositionBufferString(cbTS, keyname, RemoveStringLength)
                                    if not cbTS.directShowCand:
                                        self.resetComposition(cbTS)
                                else:
                                    cbTS.setCompositionString(keyname)
                                    cbTS.setCompositionCursor(len(cbTS.compositionString))
                            else:
                                if cbTS.shapeMode == FULLSHAPE_MODE: # 全形模式
                                    CommitStr = self.SymbolscharCodeToFullshape(charCode)
                                if cbTS.compositionBufferMode:
                                    RemoveStringLength = 0
                                    if not cbTS.compositionChar == '':
                                        RemoveStringLength = self.calcRemoveStringLength(cbTS)
                                    self.setCompositionBufferString(cbTS, CommitStr, RemoveStringLength)
                                    cbTS.compositionBufferType = "fullshape"
                                    self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor)
                                else:
                                    cbTS.setCommitString(CommitStr)
                                self.resetComposition(cbTS)
                    else: #如果是字母
                        if cbTS.shapeMode == FULLSHAPE_MODE: # 全形模式
                            CommitStr = self.charCodeToFullshape(cbTS, charCode, keyCode)
                        else:
                            if cbTS.outputSmallLetterWithShift:
                                CommitStr = charStr.upper() if cbTS.capsStates else charStr.lower()
                        if cbTS.compositionBufferMode:
                            RemoveStringLength = 0
                            if not cbTS.compositionChar == '':
                                RemoveStringLength = self.calcRemoveStringLength(cbTS)
                            self.setCompositionBufferString(cbTS, CommitStr, RemoveStringLength)
                            cbTS.compositionBufferType = "fullshape" if cbTS.shapeMode == FULLSHAPE_MODE else "english"
                            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor)
                        else:
                            cbTS.setCommitString(CommitStr)
                        self.resetComposition(cbTS)
                else: # 如果未使用 SHIFT 輸入快速符號或全形標點
                    if cin_has_charStrLow and (self.isSymbolsChar(keyCode) or self.isNumberChar(keyCode)): # 如果是 CIN 所定義的字根
                        cbTS.compositionChar = charStrLow
                        keyname = cbTS.cin.getKeyName(charStrLow)
                        if cbTS.compositionBufferMode:
                            self.setCompositionBufferString(cbTS, keyname, 0)
                        else:
                            cbTS.setCompositionString(keyname)
                            cbTS.setCompositionCursor(len(cbTS.compositionString))
                    else:
                        if cbTS.shapeMode == FULLSHAPE_MODE: # 全形模式
                            # 如果是符號或數字，將字串轉為全形再輸出
                            if self.isSymbolsChar(keyCode) or self.isNumberChar(keyCode):
                                CommitStr = self.SymbolscharCodeToFullshape(charCode)
                            else:
                                CommitStr = self.charCodeToFullshape(cbTS, charCode, keyCode)
                        else:
                            if self.isLetterChar(keyCode) and cbTS.outputSmallLetterWithShift:
                                CommitStr = charStr.upper() if cbTS.capsStates else charStr.lower()
                        if cbTS.compositionBufferMode and cbTS.isComposing():
                            RemoveStringLength = 0
                            if not cbTS.compositionChar == '':
                                RemoveStringLength = self.calcRemoveStringLength(cbTS)
                            self.setCompositionBufferString(cbTS, CommitStr, RemoveStringLength)
                            cbTS.compositionBufferType = "fullshape" if cbTS.shapeMode == FULLSHAPE_MODE else "english"
                            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor)
                        else:
                            cbTS.setCommitString(CommitStr)
                        self.resetComposition(cbTS)
            else: # 若沒按下 Shift 鍵
                # 如果是英文全形模式，將字串轉為全形再輸出
                if cbTS.shapeMode == FULLSHAPE_MODE and cbTS.langMode == ENGLISH_MODE:
                    # 如果是符號或數字，將字串轉為全形再輸出
                    if self.isSymbolsChar(keyCode) or self.isNumberChar(keyCode):
                        CommitStr = self.SymbolscharCodeToFullshape(charCode)
                    else:
                        CommitStr = self.charCodeToFullshape(cbTS, charCode, keyCode)
                    cbTS.setCommitString(CommitStr)
                    if cbTS.compositionBufferMode:
                        self.resetCompositionBuffer(cbTS)
                    self.resetComposition(cbTS)
                else: # 送出 CIN 所定義的字根
                    if not cbTS.directShowCand and cbTS.showCandidates and self.isInSelKeys(cbTS, charCode):
                        # 不送出 CIN 所定義的字根
                        cbTS.compositionChar = cbTS.compositionChar
                    elif cbTS.imeDirName == "chedayi" and cbTS.showCandidates and self.isInSelKeys(cbTS, charCode):
                        # 不送出 CIN 所定義的字根
                        cbTS.compositionChar = cbTS.compositionChar
                    else:
                        # 如果是注音輸入法
                        if cbTS.imeDirName == "chephonetic":
                            if not cbTS.keyboardLayout == 0 and not chr(charCode).lower() in cbTS.kbtypelist[cbTS.keyboardLayout]:
                                cbTS.compositionChar = cbTS.compositionChar
                            else:
                                if len(cbTS.compositionChar) > 0:
                                    cbTS.updateCompositionChar(charStrLow)
                                else:
                                    cbTS.compositionChar += charStrLow
                                    keyname = cbTS.cin.getKeyName(charStrLow)
                                    if cbTS.compositionBufferMode:
                                        self.setCompositionBufferString(cbTS, keyname, 0)
                                    else:
                                        cbTS.setCompositionString(cbTS.compositionString + keyname)
                                        cbTS.setCompositionCursor(len(cbTS.compositionString))
                        else:
                            if not cbTS.menusymbolsmode:
                                cbTS.compositionChar += charStrLow
                                keyname = cbTS.cin.getKeyName(charStrLow)

                                if cbTS.compositionBufferMode:
                                    if (len(cbTS.compositionChar) <= cbTS.maxCharLength):
                                        self.setCompositionBufferString(cbTS, keyname, 0)
                                    else:
                                        cbTS.compositionChar = cbTS.compositionChar[:-1]
                                else:
                                    cbTS.setCompositionString(cbTS.compositionString + keyname)
                                    cbTS.setCompositionCursor(len(cbTS.compositionString))
                            else:
                                cbTS.menusymbolsmode = False
        # 按下的鍵不存在於 CIN 所定義的字根
        elif not cin_has_charStrLow and in_normal_input_mode:
            # 若按下 Shift 鍵（加可見字元；Shift+Backspace/Enter 等往下照一般按鍵處理，
            # 不能在這裡把控制字元當成符號送出）
            if keyEvent.isKeyDown(VK_SHIFT) and cbTS.langMode == CHINESE_MODE and keyEvent.isPrintableChar():
                # 如果按鍵及萬用字元為*
                if self.isWildcardInputKey(cbTS, charStr, keyEvent):
                    self.appendWildcardComposition(cbTS)
                # 如果停用 Shift 輸入全形標點
                elif not cbTS.fullShapeSymbols:
                    # 如果是全形模式，將字串轉為全形再輸出
                    if cbTS.shapeMode == FULLSHAPE_MODE:
                        # 如果是符號或數字，將字串轉為全形再輸出
                        if self.isSymbolsChar(keyCode) or self.isNumberChar(keyCode):
                            CommitStr = self.SymbolscharCodeToFullshape(charCode)
                        else:
                            CommitStr = self.charCodeToFullshape(cbTS, charCode, keyCode)
                        if cbTS.compositionBufferMode:
                            RemoveStringLength = 0
                            if not cbTS.compositionChar == '':
                                RemoveStringLength = self.calcRemoveStringLength(cbTS)
                            self.setCompositionBufferString(cbTS, CommitStr, RemoveStringLength)
                            cbTS.compositionBufferType = "fullshape"
                            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor)
                        else:
                            cbTS.setCommitString(CommitStr)
                        self.resetComposition(cbTS)
                    else: # 半形模式直接輸出不作處理
                        CommitStr = charStr
                        if self.isLetterChar(keyCode) and cbTS.outputSmallLetterWithShift:
                            CommitStr = charStr.upper() if cbTS.capsStates else charStr.lower()
                        if cbTS.compositionBufferMode:
                            RemoveStringLength = 0
                            if not cbTS.compositionChar == '':
                                RemoveStringLength = self.calcRemoveStringLength(cbTS)
                            self.setCompositionBufferString(cbTS, CommitStr, RemoveStringLength)
                            cbTS.compositionBufferType = "english"
                            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor)
                        else:
                            cbTS.setCommitString(CommitStr)
                        self.resetComposition(cbTS)
                else: # 如果啟用 Shift 輸入全形標點
                    # 如果是符號或數字鍵，將字串轉為全形再輸出
                    if self.isSymbolsChar(keyCode) or self.isNumberChar(keyCode):
                        # 如果該鍵有定義在 fsymbols
                        if cbTS.fsymbols.isInCharDef(charStr):
                            self.setOutputFSymbols(cbTS, charStr)
                        else: # 沒有定義在 fsymbols 裡
                            if self.isSymbolsChar(keyCode) or self.isNumberChar(keyCode):
                                CommitStr = self.SymbolscharCodeToFullshape(charCode)
                            else:
                                CommitStr = self.charCodeToFullshape(cbTS, charCode, keyCode)
                            if cbTS.compositionBufferMode:
                                RemoveStringLength = 0
                                if not cbTS.compositionChar == '':
                                    RemoveStringLength = self.calcRemoveStringLength(cbTS)
                                self.setCompositionBufferString(cbTS, CommitStr, RemoveStringLength)
                                cbTS.compositionBufferType = "fullshape"
                                self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor)
                            else:
                                cbTS.setCommitString(CommitStr)
                            self.resetComposition(cbTS)
            else: # 若沒按下 Shift 鍵
                # 如果是全形模式，將字串轉為全形再輸出
                if cbTS.shapeMode == FULLSHAPE_MODE and len(cbTS.compositionChar) == 0:
                    if keyEvent.isPrintableChar():
                        if not(cbTS.phrasemode and (self.isNumberChar(keyCode) or keyCode == VK_SPACE)):
                            if self.isSymbolsChar(keyCode) or self.isNumberChar(keyCode):
                                CommitStr = self.SymbolscharCodeToFullshape(charCode)
                            else:
                                CommitStr = self.charCodeToFullshape(cbTS, charCode, keyCode)

                            if not cbTS.compositionBufferMode:
                                cbTS.setCommitString(CommitStr)
                                self.resetComposition(cbTS)
                            else:
                                # 如果是英文全形模式，將字串轉為全形再輸出
                                if cbTS.langMode == ENGLISH_MODE:
                                    cbTS.setCommitString(CommitStr)
                                    self.resetCompositionBuffer(cbTS)
                                else:
                                    self.setCompositionBufferString(cbTS, CommitStr, 0)
                                    cbTS.compositionBufferType = "fullshape"
                                    self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor)
                                self.resetComposition(cbTS)
                else: # 半形模式
                    if cbTS.compositionBufferMode:
                        if cbTS.isComposing() and keyEvent.isPrintableChar() and not cbTS.showCandidates and cbTS.compositionChar == '':
                            self.setCompositionBufferString(cbTS, charStr, 0)
                            cbTS.compositionBufferType = "english"
                            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor)
                            self.resetComposition(cbTS)

        if cbTS.langMode == CHINESE_MODE and len(cbTS.compositionChar) >= 1 and not cbTS.menumode and not cbTS.multifunctionmode:
            cbTS.showmenu = False
            # 功能選單會暫時改用數字選字鍵；回到一般大易組字候選時，
            # 必須在同一包候選回覆內切回大易選字鍵，避免候選窗殘留 1/2/3。
            if cbTS.imeDirName == "chedayi":
                selkeys.applyDayiSelKeys(cbTS)
            if not cbTS.directShowCand and not cbTS.selcandmode:
                if not cbTS.lastCompositionCharLength == len(cbTS.compositionChar):
                    cbTS.lastCompositionCharLength = len(cbTS.compositionChar)
                    cbTS.isShowCandidates = False
                    cbTS.setShowCandidates(False)

            # 按下 ESC 鍵
            if keyCode == VK_ESCAPE and (cbTS.showCandidates or len(cbTS.compositionChar) > 0):
                cbTS.lastCompositionCharLength = 0
                if not cbTS.directShowCand:
                    cbTS.isShowCandidates = False
                if cbTS.compositionBufferMode:
                    if cbTS.compositionChar != "":
                        if not cbTS.selcandmode:
                            keyLength = self.shownCompositionLength(cbTS)
                            self.removeCompositionBufferString(cbTS, keyLength, True)
                        self.resetComposition(cbTS)
                        cbTS.keyUsedState = True
                else:
                    self.resetComposition(cbTS)

            # 刪掉一個字根
            if keyCode == VK_BACK:
                if cbTS.homophoneQuery and cbTS.homophonemode:
                    self.resetHomophoneMode(cbTS)

                # 大易符號（＝ 加一個鍵）的組字區顯示的是查到的符號本身，不是字根名稱，
                # 不能照字根名稱長度裁切：以前第一次 Backspace 就把組字區裁成空字串，
                # 之後 compositionString 為空、Backspace 全部失效，只能按 Esc；組字
                # 緩衝模式下則會多刪掉緩衝裡前一個字
                dayiSymbolBack = cbTS.dayisymbolsmode and cbTS.compositionChar != "" and not cbTS.selcandmode
                if not cbTS.compositionBufferMode:
                    if dayiSymbolBack:
                        cbTS.setCompositionString(cbTS.DayiSymbolString if len(cbTS.compositionChar) > 1 else "")
                        cbTS.keyUsedState = True
                    elif cbTS.compositionString != "":
                        if cbTS.cin.isInKeyName(cbTS.compositionChar[len(cbTS.compositionChar)-1:]):
                            keyLength = len(cbTS.cin.getKeyName(cbTS.compositionChar[len(cbTS.compositionChar)-1:]))
                        else:
                            keyLength = 1
                        cbTS.setCompositionString(cbTS.compositionString[:-keyLength])
                        cbTS.keyUsedState = True
                else:
                    if dayiSymbolBack and cbTS.compositionBufferString != "":
                        if len(cbTS.compositionChar) > 1:
                            self.setCompositionBufferString(cbTS, cbTS.DayiSymbolString, 1)   # 符號換回「＝」
                        else:
                            self.removeCompositionBufferString(cbTS, len(cbTS.DayiSymbolString), True)
                        cbTS.keyUsedState = True
                    elif cbTS.compositionBufferString != "" and cbTS.compositionChar != "":
                        if not cbTS.selcandmode:
                            if cbTS.cin.isInKeyName(cbTS.compositionChar[len(cbTS.compositionChar)-1:]):
                                keyLength = len(cbTS.cin.getKeyName(cbTS.compositionChar[len(cbTS.compositionChar)-1:]))
                            else:
                                keyLength = 1
                            self.removeCompositionBufferString(cbTS, keyLength, True)
                            cbTS.keyUsedState = True

                if cbTS.keyUsedState:
                    cbTS.compositionChar = cbTS.compositionChar[:-1]
                    cbTS.lastCompositionCharLength = cbTS.lastCompositionCharLength - 1
                    cbTS.setCandidateCursor(0)
                    cbTS.setCandidatePage(0)
                    cbTS.wildcardcandidates = []
                    cbTS.wildcardpagecandidates = []
                    if not cbTS.directShowCand:
                        cbTS.isShowCandidates = False
                        cbTS.setShowCandidates(False)
                    if cbTS.compositionChar == '':
                        self.resetComposition(cbTS)

            # 組字字根超過最大值
            if len(cbTS.compositionChar) > cbTS.maxCharLength:
                if cbTS.cin.isInKeyName(cbTS.compositionChar[len(cbTS.compositionChar)-1:]):
                    keyLength = len(cbTS.cin.getKeyName(cbTS.compositionChar[len(cbTS.compositionChar)-1:]))
                else:
                    keyLength = 1
                if cbTS.compositionBufferMode:
                    self.removeCompositionBufferString(cbTS, keyLength, False)
                else:
                    cbTS.setCompositionString(cbTS.compositionString[:-keyLength])
                cbTS.compositionChar = cbTS.compositionChar[:-1]

            if cbTS.homophoneQuery and cbTS.homophonemode and cbTS.homophoneChar == cbTS.compositionChar:
                candidates = cbTS.homophonecandidates
            elif cbTS.cin.isInCharDef(cbTS.compositionChar) and cbTS.closemenu and not cbTS.ctrlsymbolsmode and not cbTS.dayisymbolsmode:
                candidates = cbTS.cin.getCharDef(cbTS.compositionChar)
                if cbTS.sortByPhrase and candidates:
                    candidates = self.sortByPhrase(cbTS, list(candidates))
                candidates = self.sortByIntelligentSelect(cbTS, cbTS.compositionChar, candidates)
                if cbTS.compositionBufferMode and not cbTS.selcandmode:
                    cbTS.compositionBufferType = "default"
            elif cbTS.imeDirName == "chepinyin" and cbTS.cinFileList[tableIndex(cbTS.cfg.selCinType, len(cbTS.cinFileList))] == "thpinyin.json" and not cbTS.ctrlsymbolsmode:
                if cbTS.cin.isInCharDef(cbTS.compositionChar + "1") and cbTS.closemenu and not cbTS.ctrlsymbolsmode:
                    candidates = cbTS.cin.getCharDef(cbTS.compositionChar + '1')
                    if cbTS.sortByPhrase and candidates:
                        candidates = self.sortByPhrase(cbTS, list(candidates))
                    candidates = self.sortByIntelligentSelect(cbTS, cbTS.compositionChar + "1", candidates)
                    if cbTS.compositionBufferMode and not cbTS.selcandmode:
                        cbTS.compositionBufferType = "default"
            elif cbTS.fullShapeSymbols and cbTS.fsymbols.isInCharDef(cbTS.compositionChar) and cbTS.closemenu:
                candidates = cbTS.fsymbols.getCharDef(cbTS.compositionChar)
                if cbTS.compositionBufferMode and not cbTS.selcandmode:
                    cbTS.compositionBufferType = "fsymbols"
            elif cbTS.msymbols.isInCharDef(cbTS.compositionChar) and cbTS.closemenu and cbTS.ctrlsymbolsmode:
                candidates = cbTS.msymbols.getCharDef(cbTS.compositionChar)
                if cbTS.compositionBufferMode and not cbTS.selcandmode:
                    cbTS.compositionBufferType = "msymbols"
            elif cbTS.dayisymbolsmode and cbTS.closemenu:
                if cbTS.dsymbols.isInCharDef(cbTS.compositionChar[1:]):
                    candidates = cbTS.dsymbols.getCharDef(cbTS.compositionChar[1:])
                    if cbTS.compositionBufferMode and not cbTS.selcandmode:
                        self.setCompositionBufferString(cbTS, candidates[0], 1)
                        cbTS.compositionBufferType = "dayisymbols"
                    else:
                        cbTS.setCompositionString(candidates[0])
            elif cbTS.supportWildcard and cbTS.selWildcardChar in cbTS.compositionChar and cbTS.closemenu:
                if cbTS.wildcardcandidates and cbTS.wildcardcompositionChar == cbTS.compositionChar:
                    candidates = cbTS.wildcardcandidates
                else:
                    cbTS.setCandidateCursor(0)
                    cbTS.setCandidatePage(0)
                    cbTS.wildcardcandidates = cbTS.cin.getWildcardCharDefs(
                        cbTS.compositionChar,
                        cbTS.selWildcardChar,
                        cbTS.candMaxItems,
                        self.isVariableWildcardQuery(cbTS)
                    )
                    if cbTS.imeDirName == "chepinyin" and cbTS.cinFileList[tableIndex(cbTS.cfg.selCinType, len(cbTS.cinFileList))] == "thpinyin.json":
                        if not cbTS.wildcardcandidates:
                            cbTS.wildcardcandidates = cbTS.cin.getWildcardCharDefs(cbTS.compositionChar + "1", cbTS.selWildcardChar, cbTS.candMaxItems)
                    cbTS.wildcardpagecandidates = []
                    cbTS.wildcardcompositionChar = cbTS.compositionChar
                    candidates = cbTS.wildcardcandidates
                    if cbTS.compositionBufferMode and not cbTS.selcandmode:
                        cbTS.compositionBufferType = "default"
                cbTS.isWildcardChardefs = True
                if cbTS.sortByPhrase and candidates:
                    candidates = self.sortByPhrase(cbTS, list(candidates))
                candidates = self.sortByIntelligentSelect(cbTS, cbTS.compositionChar, candidates)

        # 組字編輯模式
        if cbTS.compositionBufferMode and cbTS.isComposing() and cbTS.compositionChar == "" and cbTS.closemenu and not cbTS.multifunctionmode and not cbTS.phrasemode and not cbTS.selcandmode:
            changelastCommitString = False
            if keyCode == VK_LEFT:
                if cbTS.compositionBufferCursor > 0:
                    cbTS.compositionBufferCursor -= 1
                    cbTS.setCompositionCursor(cbTS.compositionBufferCursor)
                    changelastCommitString = True
            elif keyCode == VK_RIGHT:
                if cbTS.compositionBufferCursor < len(cbTS.compositionBufferString):
                    cbTS.compositionBufferCursor += 1
                    cbTS.setCompositionCursor(cbTS.compositionBufferCursor)
                    changelastCommitString = True
            elif keyCode == VK_HOME:
                cbTS.compositionBufferCursor = 0
                cbTS.setCompositionCursor(cbTS.compositionBufferCursor)
                changelastCommitString = True
            elif keyCode == VK_END:
                cbTS.compositionBufferCursor = len(cbTS.compositionBufferString)
                cbTS.setCompositionCursor(cbTS.compositionBufferCursor)
                changelastCommitString = True
            elif keyCode == VK_BACK:
                if cbTS.compositionBufferCursor != 0 and cbTS.compositionBufferString != "" and not cbTS.keyUsedState:
                    compositionbuffer.dropCharAt(cbTS, cbTS.compositionBufferCursor - 1)
                    self.removeCompositionBufferString(cbTS, 1, True)
                    changelastCommitString = True
                if cbTS.compositionBufferString == '':
                    cbTS.compositionBufferChar = {}
                    self.resetComposition(cbTS)
                    self.resetCompositionBuffer(cbTS)
                    cbTS.tempEnglishMode = False
            elif keyCode == VK_DELETE:
                if cbTS.compositionBufferCursor != len(cbTS.compositionBufferString) and cbTS.compositionBufferString != "":
                    compositionbuffer.dropCharAt(cbTS, cbTS.compositionBufferCursor)
                    self.removeCompositionBufferString(cbTS, 1, False)
                    changelastCommitString = True
                if cbTS.compositionBufferString == '':
                    cbTS.compositionBufferChar = {}
                    self.resetComposition(cbTS)
                    self.resetCompositionBuffer(cbTS)
                    cbTS.tempEnglishMode = False
            elif keyCode == VK_ESCAPE and not cbTS.keyUsedState:
                self.resetComposition(cbTS)
                self.resetCompositionBuffer(cbTS)
                cbTS.compositionBufferChar = {}
                cbTS.tempEnglishMode = False
            elif keyCode == VK_RETURN:
                cbTS.setCommitString(cbTS.compositionBufferString)
                self.resetComposition(cbTS)
                self.resetCompositionBuffer(cbTS)
                cbTS.compositionBufferChar = {}
                cbTS.tempEnglishMode = False
            elif keyCode == VK_DOWN:
                cbTS.tempengcandidates = []
                selStringPos = cbTS.compositionBufferCursor if cbTS.compositionBufferCursor <= len(cbTS.compositionBufferString) - 1 else cbTS.compositionBufferCursor - 1

                if selStringPos in cbTS.compositionBufferChar:
                    sellist = cbTS.compositionBufferChar[selStringPos]
                    if sellist[0] == 'msymbols':
                        cbTS.compositionChar = sellist[1] if sellist[1][0] != "`" else sellist[1][1:]
                        candidates = cbTS.msymbols.getCharDef(cbTS.compositionChar)
                        cbTS.selcandmode = True
                    elif sellist[0] == 'dayisymbols':
                        cbTS.compositionChar = sellist[1]
                        candidates = cbTS.dsymbols.getCharDef(sellist[1][1:])
                        cbTS.selcandmode = True
                    elif sellist[0] == 'fsymbols':
                        cbTS.compositionChar = 'none'
                        candidates = cbTS.fsymbols.getCharDef(sellist[1])
                        cbTS.selcandmode = True
                    elif sellist[0] == 'menusymbols':
                        cbTS.compositionChar = 'none'
                        candidates = cbTS.symbols.getCharDef(sellist[1])
                        cbTS.selcandmode = True
                    elif sellist[0] == 'menubopomofo':
                        cbTS.compositionChar = 'none'
                        candidates = cbTS.bopomofolist
                        cbTS.selcandmode = True
                    elif sellist[0] == 'menuflangs':
                        cbTS.compositionChar = 'none'
                        candidates = cbTS.flangs.getCharDef(sellist[1])
                        cbTS.selcandmode = True
                    elif sellist[0] == 'menuemoji':
                        cbTS.compositionChar = 'none'
                        elist = sellist[1].split(',', 2)
                        candidates = self.emoji.getCharDef(elist[0], elist[1])
                        cbTS.selcandmode = True
                    elif sellist[0] == 'default':
                        if cbTS.cin.isInCharDef(sellist[1]):
                            cbTS.compositionChar = sellist[1]
                            candidates = cbTS.cin.getCharDef(sellist[1])
                            if cbTS.sortByPhrase and candidates:
                                candidates = self.sortByPhrase(cbTS, list(candidates))
                            candidates = self.sortByIntelligentSelect(cbTS, cbTS.compositionChar, candidates)
                            cbTS.selcandmode = True
                    else:
                        # 用上面已處理過「游標在最末端」的 selStringPos；直接用游標會在
                        # 末端時 IndexError
                        if cbTS.cin.isHaveKey(cbTS.compositionBufferString[selStringPos]):
                            cbTS.compositionChar = cbTS.cin.getKey(cbTS.compositionBufferString[selStringPos])
                            candidates = cbTS.cin.getCharDef(cbTS.compositionChar)
                            if cbTS.sortByPhrase and candidates:
                                candidates = self.sortByPhrase(cbTS, list(candidates))
                            candidates = self.sortByIntelligentSelect(cbTS, cbTS.compositionChar, candidates)
                            cbTS.selcandmode = True
                        else:
                            cbTS.selcandmode = False
                            if not cbTS.client.isUiLess:
                                cbTS.isShowMessage = True
                                cbTS.showMessage("沒有候選字...")

                    if cbTS.selcandmode:
                        cbTS.isShowCandidates = True
                        cbTS.canSetCommitString = False
                        cbTS.tempengcandidates = list(candidates)

            if changelastCommitString and cbTS.compositionBufferString != '':
                if cbTS.compositionBufferCursor > 0:
                    cbTS.lastCommitString = cbTS.compositionBufferString[cbTS.compositionBufferCursor - 1]

        if cbTS.selcandmode and cbTS.compositionChar != '':
            candidates = cbTS.tempengcandidates

        # 候選清單處理
        if (cbTS.langMode == CHINESE_MODE and len(cbTS.compositionChar) >= 1 and not cbTS.menumode) or (cbTS.tempEnglishMode and cbTS.isComposing()):
            # 如果字根首字是符號就直接輸出
            if cbTS.directCommitSymbol and not cbTS.tempEnglishMode and not cbTS.phrasemode and not cbTS.selcandmode:
                # 如果是全形標點
                if cbTS.fullShapeSymbols and cbTS.fullsymbolsmode:
                    if len(cbTS.compositionChar) >= 2 and cbTS.fsymbols.isInCharDef(cbTS.compositionChar[0]):
                        cbTS.fullsymbolsmode = False
                        if not cbTS.cin.isInCharDef(cbTS.compositionChar):
                            if cbTS.compositionBufferMode:
                                self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cbTS.compositionChar[0], cbTS.compositionBufferCursor - 1)
                                cbTS.compositionChar = cbTS.compositionChar[1:]
                            else:
                                cbTS.keepComposition = True
                                commitStr = cbTS.compositionString[:1]
                                compositionStr = cbTS.compositionString[1:]
                                compositionChar = cbTS.compositionChar[1:]
                                cbTS.setCommitString(commitStr)
                                cbTS.compositionChar = compositionChar
                                cbTS.setCompositionString(compositionStr)
                                cbTS.setCompositionCursor(len(cbTS.compositionString))
                            if cbTS.cin.isInCharDef(cbTS.compositionChar):
                                candidates = cbTS.cin.getCharDef(cbTS.compositionChar)
                                if cbTS.sortByPhrase and candidates:
                                    candidates = self.sortByPhrase(cbTS, list(candidates))
                                candidates = self.sortByIntelligentSelect(cbTS, cbTS.compositionChar, candidates)
                # 如果是碼表標點
                if cbTS.cin.isInKeyName(cbTS.compositionChar[0]):
                    if cbTS.cin.getKeyName(cbTS.compositionChar[0]) in cbTS.directCommitSymbolList:
                        if not cbTS.cin.isInCharDef(cbTS.compositionChar):
                            if cbTS.compositionBufferMode:
                                cursorPos = cbTS.compositionBufferCursor
                                if cbTS.cin.isInCharDef(cbTS.compositionChar[:-1]):
                                    cursorPos = cbTS.compositionBufferCursor - len(cbTS.compositionChar[:-1])
                                cbTS.compositionBufferType = "default"
                                self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cbTS.compositionChar[0], cursorPos)
                                cbTS.compositionChar = cbTS.compositionChar[1:]
                            else:
                                if len(cbTS.compositionChar) >= 2 and not cbTS.cin.getKeyName(cbTS.compositionChar[1]) in cbTS.directCommitSymbolList:
                                    cbTS.keepComposition = True
                                    commitStr = cbTS.cin.getKeyName(cbTS.compositionChar[:1])
                                    compositionStr = cbTS.compositionString[1:]
                                    compositionChar = cbTS.compositionChar[1:]
                                    cbTS.setCommitString(commitStr)
                                    cbTS.compositionChar = compositionChar
                                    cbTS.setCompositionString(compositionStr)
                                    cbTS.setCompositionCursor(len(cbTS.compositionString))
                            if cbTS.cin.isInCharDef(cbTS.compositionChar):
                                candidates = cbTS.cin.getCharDef(cbTS.compositionChar)
                                if cbTS.sortByPhrase and candidates:
                                    candidates = self.sortByPhrase(cbTS, list(candidates))
                                candidates = self.sortByIntelligentSelect(cbTS, cbTS.compositionChar, candidates)

            if cbTS.langMode == CHINESE_MODE and cbTS.dayisymbolsmode and len(cbTS.compositionChar) == 1 and (keyCode == VK_SPACE or keyCode == VK_RETURN) and cbTS.cin.isInCharDef(cbTS.compositionChar):
                candidates = cbTS.cin.getCharDef(cbTS.compositionChar)
                if cbTS.compositionBufferMode and cbTS.directShowCand:
                    self.removeCompositionBufferString(cbTS, 1, True)

            autoCommittedSingleCandidate = False
            if candidates and not cbTS.phrasemode and self.shouldAutoCommitSingleCandidate(cbTS, candidates):
                self.commitSingleCandidate(cbTS, RCinTable, candidates[0])
                candCursor = 0
                currentCandPage = 0
                autoCommittedSingleCandidate = True
                self.ignoreNextSpace(cbTS)

            if candidates and not cbTS.phrasemode and not autoCommittedSingleCandidate:
                if not cbTS.selcandmode:
                    if not cbTS.directShowCand:
                        # EndKey 處理 (拼音、注音)
                        if cbTS.useEndKey:
                            if charStr in cbTS.endKeyList and len(cbTS.compositionChar) > 1:
                                if not cbTS.isShowCandidates:
                                    if cbTS.compositionBufferMode:
                                        commitStr = candidates[0]
                                        cbTS.lastCommitString = commitStr
                                        self.setOutputString(cbTS, RCinTable, commitStr)
                                        if cbTS.showPhrase and not cbTS.selcandmode:
                                            cbTS.phrasemode = True
                                        self.resetComposition(cbTS)
                                        candCursor = 0
                                        currentCandPage = 0
                                        cbTS.canSetCommitString = True
                                        cbTS.isShowCandidates = False
                                    else:
                                        cbTS.isShowCandidates = True
                                        cbTS.canUseSelKey = False
                                else:
                                    cbTS.canUseSelKey = True
                            else:
                                if cbTS.isShowCandidates:
                                    cbTS.canUseSelKey = True

                        # 字滿及符號處理 (大易、注音、輕鬆)
                        if cbTS.autoShowCandWhenMaxChar or cbTS.dayisymbolsmode:
                            if len(cbTS.compositionChar) == cbTS.maxCharLength or cbTS.dayisymbolsmode:
                                if not cbTS.isShowCandidates:
                                    if cbTS.compositionBufferMode:
                                        if cbTS.dayisymbolsmode and not len(cbTS.compositionChar) == 1:
                                            commitStr = candidates[0]
                                            cbTS.lastCommitString = commitStr

                                            self.setOutputString(cbTS, RCinTable, commitStr)
                                            if cbTS.showPhrase and not cbTS.selcandmode:
                                                cbTS.phrasemode = True
                                            self.resetComposition(cbTS)
                                            candCursor = 0
                                            currentCandPage = 0
                                            cbTS.canSetCommitString = True
                                            cbTS.isShowCandidates = False
                                    else:
                                        cbTS.isShowCandidates = True
                                        cbTS.canUseSelKey = False
                                else:
                                    if not cbTS.imeDirName == "chephonetic":
                                        cbTS.canUseSelKey = True
                            else:
                                if cbTS.isShowCandidates:
                                    if not cbTS.imeDirName == "chephonetic":
                                        cbTS.canUseSelKey = True

                        if (keyCode == VK_SPACE or keyCode == VK_DOWN) and not cbTS.isShowCandidates:  # 按下空白鍵和向下鍵
                            # 如果只有一個候選字就直接出字或組字編輯模式未啟用直接顯示候選清單
                            if cbTS.compositionBufferMode and not cbTS.directShowCand:
                                if keyCode == VK_SPACE:
                                    commitStr = candidates[0]
                                    cbTS.lastCommitString = commitStr
                                    cbTS.canUseSpaceAsPageKey = False

                                    # 如果使用萬用字元解碼
                                    if cbTS.isWildcardChardefs:
                                        if not cbTS.client.isUiLess:
                                            cbTS.isShowMessage = True
                                            cbTS.showMessageOnKeyUp = True
                                            cbTS.onKeyUpMessage = cbTS.cin.getCharEncode(commitStr)
                                        cbTS.wildcardcandidates = []
                                        cbTS.wildcardpagecandidates = []
                                        cbTS.isWildcardChardefs = False

                                    if cbTS.imeReverseLookup:
                                        if RCinTable.cin is not None:
                                            message = RCinTable.cin.getCharEncode(commitStr)
                                            if message != '查無字根...' and not cbTS.client.isUiLess:
                                                cbTS.isShowMessage = True
                                                if not cbTS.client.isMetroApp:
                                                    cbTS.showMessageOnKeyUp = True
                                                    cbTS.onKeyUpMessage = message
                                                else:
                                                    cbTS.showMessage(message)
                                        else:
                                            if not cbTS.client.isUiLess:
                                                cbTS.isShowMessage = True
                                                cbTS.showMessageOnKeyUp = True
                                                if getattr(RCinTable, 'fileNotExist', cbTS.RCinFileNotExist):
                                                    cbTS.onKeyUpMessage = "反查字根碼表檔案不存在！"
                                                else:
                                                    cbTS.onKeyUpMessage = "反查字根碼表尚在載入中！"

                                    if cbTS.compositionBufferMode:
                                        RemoveStringLength = 0
                                        if not cbTS.menusymbolsmode:
                                            for char in cbTS.compositionChar:
                                                if cbTS.cin.isInKeyName(char):
                                                    RemoveStringLength += len(cbTS.cin.getKeyName(char))
                                                else:
                                                    RemoveStringLength += 1
                                        else:
                                            RemoveStringLength = len(cbTS.compositionChar) - 1
                                            cbTS.menusymbolsmode = False
                                        self.setCompositionBufferString(cbTS, commitStr, RemoveStringLength)
                                        self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cbTS.compositionChar, cbTS.compositionBufferCursor)
                                    else:
                                        cbTS.setCommitString(commitStr)

                                    if cbTS.showPhrase:
                                        cbTS.phrasemode = True
                                    self.resetComposition(cbTS)
                                    candCursor = 0
                                    currentCandPage = 0
                                    cbTS.isShowCandidates = False
                                    cbTS.canSetCommitString = True
                                else:
                                    cbTS.isShowCandidates = True
                                    cbTS.canSetCommitString = False
                            else:
                                cbTS.isShowCandidates = True
                                cbTS.canSetCommitString = False
                                if keyCode == VK_SPACE:
                                    cbTS.canUseSpaceAsPageKey = False
                    else:
                        if len(candidates) == 1 and not cbTS.selcandmode and not cbTS.multifunctionmode and len(cbTS.compositionChar) >= cbTS.maxCharLength and getattr(cbTS, 'autoCommitSingleCandidate', False):
                            commitStr = candidates[0]
                            self.addIntelligentSelectCount(cbTS, cbTS.compositionChar, commitStr)
                            cbTS.lastCommitString = commitStr
                            self.setOutputString(cbTS, RCinTable, commitStr)
                            if cbTS.showPhrase and not cbTS.selcandmode:
                                cbTS.phrasemode = True
                            self.resetComposition(cbTS)
                            candCursor = 0
                            currentCandPage = 0
                            self.ignoreNextSpace(cbTS)
                        else:
                            cbTS.isShowCandidates = True
                            cbTS.canSetCommitString = True

                if cbTS.isShowCandidates:
                    candCursor = cbTS.candidateCursor  # 目前的游標位置
                    candCount = len(cbTS.candidateList)  # 目前選字清單項目數
                    currentCandPageCount = pager.pageCount(len(candidates), cbTS.candPerPage) # 目前的選字清單總頁數
                    currentCandPage = cbTS.currentCandPage # 目前的選字清單頁數

                    # 候選清單分頁
                    if cbTS.isWildcardChardefs:
                        if cbTS.wildcardpagecandidates:
                            pagecandidates = cbTS.wildcardpagecandidates
                        else:
                            cbTS.wildcardpagecandidates = pager.paginate(candidates, cbTS.candPerPage)
                            pagecandidates = cbTS.wildcardpagecandidates
                    else:
                        pagecandidates = pager.paginate(candidates, cbTS.candPerPage)
                    pagecandidates, currentCandPage, candCursor = self.clampCandidatePosition(
                        cbTS, pagecandidates, currentCandPage, candCursor)
                    cbTS.setCandidateList(pagecandidates[currentCandPage])
                    candCount = len(cbTS.candidateList)

                    # 選字鍵剛換掉也在這裡就顯示（C++ 端先套用 setSelKeys 再畫清單）。
                    # 以前留到 onKeyUp 才顯示，按鍵按下時送出的清單沒有 showCandidates，
                    # C++ 端照樣把視窗秀出來卻沒記成「顯示中」，切到別的程式也不會收掉
                    cbTS.setShowCandidates(True)

                    self.setModernCandidatePageInfo(cbTS, currentCandPage, pagecandidates)

                # 多功能前導字元
                if cbTS.multifunctionmode and cbTS.directCommitSymbol and not cbTS.selcandmode:
                    if len(candidates) == 1:
                        cand = candidates[0]
                        if cbTS.compositionBufferMode:
                            self.setCompositionBufferString(cbTS, cand, 0)
                        else:
                            cbTS.setCommitString(cand)
                        self.resetComposition(cbTS)
                        candCursor = 0
                        currentCandPage = 0

                if cbTS.isShowCandidates:
                    # 使用選字鍵執行項目或輸出候選字
                    if self.isInSelKeys(cbTS, charCode) and not keyEvent.isKeyDown(VK_SHIFT) and cbTS.canUseSelKey:
                        if not cbTS.homophoneselpinyinmode:
                            if cbTS.imeDirName == "chedayi":
                                i = cbTS.selKeys.index(charStr) + 1
                            else:
                                i = cbTS.selKeys.index(charStr)
                            if i < cbTS.candPerPage and i < len(cbTS.candidateList):
                                commitStr = cbTS.candidateList[i]
                                self.addIntelligentSelectCount(cbTS, cbTS.compositionChar, commitStr)
                                cbTS.lastCommitString = commitStr
                                self.setOutputString(cbTS, RCinTable, commitStr)
                                if cbTS.showPhrase and not cbTS.selcandmode:
                                    cbTS.phrasemode = True
                                self.resetComposition(cbTS)
                                candCursor = 0
                                currentCandPage = 0

                                if not cbTS.directShowCand:
                                    cbTS.canSetCommitString = True
                                    cbTS.isShowCandidates = False
                        else:
                            # 與上面選字相同：大易的第一個選字鍵對應第 2 個項目（第 1 個用空白鍵），
                            # 且要加上頁數位移；以前兩者都沒算，大易按 ' 選到第 1 個讀音、
                            # 讀音超過一頁（如「和」）時第 2 頁永遠選到第 1 頁的讀音
                            local = cbTS.selKeys.index(charStr) + (1 if cbTS.imeDirName == "chedayi" else 0)
                            i = currentCandPage * cbTS.candPerPage + local
                            # 讀音清單長度可能小於選字鍵數量（多數多音字只有 2-4 個讀音），
                            # 未做邊界檢查會在使用者按下超出範圍的選字鍵時丟出 IndexError，
                            # 且下面幾行狀態已切換到 homophonemode，會讓輸入法卡在不一致狀態。
                            if (HCinTable.cin is not None and local < len(cbTS.candidateList)
                                    and i < len(HCinTable.cin.getKeyList(cbTS.homophoneStr))):
                                candCursor = 0
                                currentCandPage = 0
                                cbTS.homophoneselpinyinmode = False
                                cbTS.homophonemode = True
                                cbTS.homophoneChar = cbTS.compositionChar
                                cbTS.isHomophoneChardefs = True
                                cbTS.homophonecandidates = HCinTable.cin.getCharDef(HCinTable.cin.getKeyList(cbTS.homophoneStr)[i])
                                pagecandidates = pager.paginate(cbTS.homophonecandidates, cbTS.candPerPage)
                                cbTS.setCandidateList(pagecandidates[currentCandPage])
                    elif keyCode == VK_UP:  # 游標上移
                        if (candCursor - cbTS.candPerRow) < 0:
                            if currentCandPage > 0:
                                currentCandPage -= 1
                                candCursor = 0
                        else:
                            if (candCursor - cbTS.candPerRow) >= 0:
                                candCursor = candCursor - cbTS.candPerRow
                    elif keyCode == VK_DOWN and cbTS.canSetCommitString:  # 游標下移
                        if (candCursor + cbTS.candPerRow) >= cbTS.candPerPage:
                            if (currentCandPage + 1) < currentCandPageCount:
                                currentCandPage += 1
                                candCursor = 0
                        else:
                            if (candCursor + cbTS.candPerRow) < len(pagecandidates[currentCandPage]):
                                candCursor = candCursor + cbTS.candPerRow
                    elif keyCode == VK_LEFT:  # 游標左移
                        if candCursor > 0:
                            candCursor -= 1
                        else:
                            if currentCandPage > 0:
                                currentCandPage -= 1
                                candCursor = 0
                    elif keyCode == VK_RIGHT:  # 游標右移
                        if (candCursor + 1) < candCount:
                            candCursor += 1
                        else:
                            if (currentCandPage + 1) < currentCandPageCount:
                                currentCandPage += 1
                                candCursor = 0
                    elif keyCode == VK_HOME:  # Home 鍵
                        candCursor = 0
                    elif keyCode == VK_END:  # End 鍵
                        candCursor = len(pagecandidates[currentCandPage]) - 1
                    elif keyCode == VK_PRIOR:  # Page UP 鍵
                        if currentCandPage > 0:
                            currentCandPage -= 1
                            candCursor = 0
                    elif keyCode == VK_NEXT:  # Page Down 鍵
                        if (currentCandPage + 1) < currentCandPageCount:
                            currentCandPage += 1
                            candCursor = 0
                    elif cbTS.homophoneQuery and not cbTS.homophonemode and not cbTS.multifunctionmode and not cbTS.fullsymbolsmode and keyCode == VK_OEM_3 and not menu.homophoneKeyIsRoot(cbTS): # 同音字查詢啟用下按下`鍵
                        if HCinTable.cin is not None:
                            commitStr = cbTS.candidateList[candCursor]
                            if HCinTable.cin.isHaveKey(commitStr):
                                candCursor = 0
                                currentCandPage = 0
                                if len(HCinTable.cin.getKeyList(commitStr)) > 1:
                                    cbTS.homophonemode = True
                                    cbTS.homophoneselpinyinmode = True
                                    cbTS.homophoneChar = cbTS.compositionChar
                                    cbTS.homophoneStr = commitStr
                                    cbTS.homophonecandidates = HCinTable.cin.getKeyNameList(HCinTable.cin.getKeyList(commitStr))
                                    pagecandidates = pager.paginate(cbTS.homophonecandidates, cbTS.candPerPage)
                                    cbTS.setCandidateList(pagecandidates[currentCandPage])
                                else:
                                    cbTS.homophonemode = True
                                    cbTS.homophoneChar = cbTS.compositionChar
                                    cbTS.isHomophoneChardefs = True
                                    cbTS.homophonecandidates = HCinTable.cin.getCharDef(HCinTable.cin.getKey(commitStr))
                                    pagecandidates = pager.paginate(cbTS.homophonecandidates, cbTS.candPerPage)
                                    cbTS.setCandidateList(pagecandidates[currentCandPage])
                        elif not cbTS.client.isUiLess:
                            # 以前什麼都不做，使用者不知道為什麼同音字查詢沒反應
                            cbTS.isShowMessage = True
                            cbTS.showMessageOnKeyUp = True
                            if getattr(HCinTable, 'fileNotExist', False):
                                cbTS.onKeyUpMessage = "同音字碼表檔案不存在！"
                            else:
                                cbTS.onKeyUpMessage = "同音字碼表尚在載入中！"
                    elif (keyCode == VK_RETURN or (keyCode == VK_SPACE and not cbTS.switchPageWithSpace)) and cbTS.canSetCommitString:  # 按下 Enter 鍵或空白鍵
                        if not cbTS.homophoneselpinyinmode:
                            # 找出目前游標位置的選字鍵 (1234..., asdf...等等)
                            commitStr = cbTS.candidateList[candCursor]
                            self.addIntelligentSelectCount(cbTS, cbTS.compositionChar, commitStr)
                            cbTS.lastCommitString = commitStr
                            self.setOutputString(cbTS, RCinTable, commitStr)
                            if cbTS.showPhrase and not cbTS.selcandmode:
                                cbTS.phrasemode = True
                                if keyCode == VK_SPACE:
                                    cbTS.canUseSpaceAsPageKey = False
                            self.resetComposition(cbTS)
                            candCursor = 0
                            currentCandPage = 0

                            if not cbTS.directShowCand:
                                cbTS.isShowCandidates = False
                        else:
                            # candCursor 只是目前頁內的游標（0..candPerPage-1），跨頁時必須加上
                            # currentCandPage 的位移才是讀音清單裡的絕對索引，否則第 2 頁以後會
                            # 選到錯誤的讀音；同時補邊界檢查避免 IndexError。
                            i = currentCandPage * cbTS.candPerPage + candCursor
                            if HCinTable.cin is not None and i < len(HCinTable.cin.getKeyList(cbTS.homophoneStr)):
                                cbTS.homophoneselpinyinmode = False
                                cbTS.homophonemode = True
                                cbTS.homophoneChar = cbTS.compositionChar
                                cbTS.isHomophoneChardefs = True
                                cbTS.homophonecandidates = HCinTable.cin.getCharDef(HCinTable.cin.getKeyList(cbTS.homophoneStr)[i])
                                candCursor = 0
                                currentCandPage = 0
                                pagecandidates = pager.paginate(cbTS.homophonecandidates, cbTS.candPerPage)
                                cbTS.setCandidateList(pagecandidates[currentCandPage])
                    elif keyCode == VK_SPACE and cbTS.switchPageWithSpace: # 按下空白鍵
                        if cbTS.canUseSpaceAsPageKey:
                            if (currentCandPage + 1) < currentCandPageCount:
                                currentCandPage += 1
                                candCursor = 0
                            else:
                                currentCandPage = 0
                                candCursor = 0
                    else: # 按下其它鍵，先將候選字游標位址及目前頁數歸零
                        if not cbTS.ctrlsymbolsmode:
                            candCursor = 0
                            currentCandPage = 0
                    # 更新選字視窗游標位置及頁數
                    cbTS.setCandidateCursor(candCursor)
                    cbTS.setCandidatePage(currentCandPage)
                    cbTS.setCandidateList(pagecandidates[currentCandPage])
                    self.setModernCandidatePageInfo(cbTS, currentCandPage, pagecandidates)
            elif not autoCommittedSingleCandidate: # 沒有候選字
                keepNoCandidateMessageInCandidateWindow = False
                # 按下空白鍵或 Enter 鍵
                if (keyCode == VK_SPACE or keyCode == VK_RETURN) and not cbTS.tempEnglishMode:
                    if len(candidates) == 0:
                        if cbTS.multifunctionmode:
                            if cbTS.compositionChar == '`':
                                if cbTS.compositionBufferMode:
                                    cbTS.compositionBufferType = "english"
                                    self.setCompositionBufferString(cbTS, cbTS.compositionChar, 1)
                                    self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cbTS.compositionChar, cbTS.compositionBufferCursor)
                                else:
                                    cbTS.setCommitString(cbTS.compositionChar)
                                self.resetComposition(cbTS)
                            else:
                                if cbTS.compositionChar[:2] == '`U':
                                    codePoint = self.unicodeInputCodePoint(cbTS.compositionChar[2:])
                                    if len(cbTS.compositionChar) > 2 and codePoint is None:
                                        # 超出 U+10FFFF、代理字元（無法編成 UTF-8 送給 C++）或控制字元：
                                        # 保留組字讓使用者用 Backspace 修正
                                        if not cbTS.client.isUiLess:
                                            cbTS.isShowMessage = True
                                            cbTS.showMessage("無效的 Unicode 編碼...")
                                    elif len(cbTS.compositionChar) > 2:
                                        commitStr = chr(codePoint)
                                        cbTS.lastCommitString = commitStr
                                        if not cbTS.client.isUiLess:
                                            cbTS.isShowMessage = True
                                            cbTS.showMessageOnKeyUp = True
                                            cbTS.onKeyUpMessage = cbTS.cin.getCharEncode(commitStr)

                                        if cbTS.compositionBufferMode:
                                            cbTS.compositionBufferType = "menuunicode"
                                            self.setCompositionBufferString(cbTS, commitStr, len(cbTS.compositionChar))
                                            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cbTS.compositionChar[2:], cbTS.compositionBufferCursor)
                                        else:
                                            cbTS.setCommitString(commitStr)

                                        if cbTS.showPhrase:
                                            cbTS.phrasemode = True
                                        self.resetComposition(cbTS)
                                    else:
                                        if not cbTS.client.isUiLess:
                                            cbTS.isShowMessage = True
                                            cbTS.showMessage("請輸入 Unicode 編碼...")
                        else:
                            keepNoCandidateMessageInCandidateWindow = self.shouldKeepNoCandidateMessageInCandidateWindow(cbTS)
                            if keepNoCandidateMessageInCandidateWindow:
                                self.setNoCandidateMessageInCandidateWindow(cbTS, confirmed=True)
                            elif not cbTS.client.isUiLess:
                                cbTS.isShowMessage = True
                                cbTS.showMessage("查無組字...")
                            if cbTS.playSoundWhenNonCand:
                                winsound.PlaySound('alert', winsound.SND_ASYNC)
                elif cbTS.useEndKey and charStr in cbTS.endKeyList:
                    if len(candidates) == 0:
                        if not len(cbTS.compositionChar) == 1 and not cbTS.compositionChar == charStrLow:
                            keepNoCandidateMessageInCandidateWindow = self.shouldKeepNoCandidateMessageInCandidateWindow(cbTS)
                            if keepNoCandidateMessageInCandidateWindow:
                                self.setNoCandidateMessageInCandidateWindow(cbTS, confirmed=True)
                            elif not cbTS.client.isUiLess:
                                cbTS.isShowMessage = True
                                cbTS.showMessage("查無組字...")
                            if cbTS.playSoundWhenNonCand:
                                winsound.PlaySound('alert', winsound.SND_ASYNC)

                if not keepNoCandidateMessageInCandidateWindow:
                    cbTS.setShowCandidates(False)
                    cbTS.isShowCandidates = False

        # 聯想字模式
        if PhraseData.phrase is None:
            cbTS.phrasemode = False

        if cbTS.showPhrase and cbTS.phrasemode:
            if self.isNumberChar(keyCode) and keyEvent.isKeyDown(VK_SHIFT) and not cbTS.imeDirName == "chedayi":
                charCode = keyCode
                charStr = chr(charCode)
            # 每個按鍵都重算完整清單（原本只在顯示後的第一個按鍵合併內建詞庫，
            # 之後清單縮成只剩使用者詞，選第 3 個以後的鍵就被吃掉）
            phrasecandidates = self.phraseSuggestions(cbTS, cbTS.lastCommitString)

            if phrasecandidates:
                candCursor = cbTS.candidateCursor  # 目前的游標位置
                candCount = len(cbTS.candidateList)  # 目前選字清單項目數
                currentCandPageCount = pager.pageCount(len(phrasecandidates), cbTS.candPerPage) # 目前的選字清單總頁數
                currentCandPage = cbTS.currentCandPage # 目前的選字清單頁數

                if cbTS.isShowPhraseCandidates:
                    cbTS.canSetPhraseCommitString = True
                else:
                    cbTS.canSetPhraseCommitString = False

                # 候選清單分頁
                pagecandidates = pager.paginate(phrasecandidates, cbTS.candPerPage)
                pagecandidates, currentCandPage, candCursor = self.clampCandidatePosition(
                    cbTS, pagecandidates, currentCandPage, candCursor)
                cbTS.setCandidateList(pagecandidates[currentCandPage])
                candCount = len(cbTS.candidateList)
                cbTS.setShowCandidates(True)

                # 使用選字鍵執行項目或輸出候選字
                if (self.isInSelKeys(cbTS, charCode) and keyEvent.isKeyDown(VK_SHIFT) and not cbTS.imeDirName == "chedayi") or (self.isInSelKeys(cbTS, charCode) and not keyEvent.isKeyDown(VK_SHIFT) and cbTS.imeDirName == "chedayi"):
                    if cbTS.isShowPhraseCandidates:
                        if cbTS.imeDirName == "chedayi":
                            i = cbTS.selKeys.index(charStr) + 1
                        else:
                            i = cbTS.selKeys.index(charStr) 
                        if i < cbTS.candPerPage and i < len(cbTS.candidateList):
                            commitStr = cbTS.candidateList[i]
                            cbTS.compositionBufferType = "phrase"
                            self.setOutputString(cbTS, RCinTable, commitStr)

                            cbTS.phrasemode = False
                            cbTS.isShowPhraseCandidates = False

                            self.resetComposition(cbTS)
                            candCursor = 0
                            currentCandPage = 0

                            if not cbTS.directShowCand:
                                cbTS.canSetCommitString = True
                                cbTS.isShowCandidates = False
                    else:
                        cbTS.isShowPhraseCandidates = True
                elif keyCode == VK_UP:  # 游標上移
                    if (candCursor - cbTS.candPerRow) < 0:
                        if currentCandPage > 0:
                            currentCandPage -= 1
                            candCursor = 0
                    else:
                        if (candCursor - cbTS.candPerRow) >= 0:
                            candCursor = candCursor - cbTS.candPerRow
                elif keyCode == VK_DOWN and cbTS.canSetCommitString:  # 游標下移
                    if (candCursor + cbTS.candPerRow) >= cbTS.candPerPage:
                        if (currentCandPage + 1) < currentCandPageCount:
                            currentCandPage += 1
                            candCursor = 0
                    else:
                        if (candCursor + cbTS.candPerRow) < len(pagecandidates[currentCandPage]):
                            candCursor = candCursor + cbTS.candPerRow
                elif keyCode == VK_LEFT:  # 游標左移
                    if candCursor > 0:
                        candCursor -= 1
                    else:
                        if currentCandPage > 0:
                            currentCandPage -= 1
                            candCursor = 0
                elif keyCode == VK_RIGHT:  # 游標右移
                    if (candCursor + 1) < candCount:
                        candCursor += 1
                    else:
                        if (currentCandPage + 1) < currentCandPageCount:
                            currentCandPage += 1
                            candCursor = 0
                elif keyCode == VK_HOME:  # Home 鍵
                    candCursor = 0
                elif keyCode == VK_END:  # End 鍵
                    candCursor = len(pagecandidates[currentCandPage]) - 1
                elif keyCode == VK_PRIOR:  # Page UP 鍵
                    if currentCandPage > 0:
                        currentCandPage -= 1
                        candCursor = 0
                elif keyCode == VK_NEXT:  # Page Down 鍵
                    if (currentCandPage + 1) < currentCandPageCount:
                        currentCandPage += 1
                        candCursor = 0
                elif keyCode == VK_SPACE and not cbTS.switchPageWithSpace:  # 按下空白鍵
                    if cbTS.isShowPhraseCandidates:
                        # 找出目前游標位置的選字鍵 (1234..., asdf...等等)
                        commitStr = cbTS.candidateList[candCursor]
                        cbTS.compositionBufferType = "phrase"
                        self.setOutputString(cbTS, RCinTable, commitStr)

                        cbTS.phrasemode = False
                        cbTS.isShowPhraseCandidates = False

                        self.resetComposition(cbTS)
                        candCursor = 0
                        currentCandPage = 0

                        if not cbTS.directShowCand:
                            cbTS.isShowCandidates = False
                elif keyCode == VK_SPACE and cbTS.switchPageWithSpace: # 按下空白鍵(換頁)
                    if cbTS.canUseSpaceAsPageKey:
                        if (currentCandPage + 1) < currentCandPageCount:
                            currentCandPage += 1
                            candCursor = 0
                        else:
                            currentCandPage = 0
                            candCursor = 0
                else: # 按下其它鍵，先將候選字游標位址及目前頁數歸零
                    if cbTS.canSetPhraseCommitString or cbTS.multifunctionmode or keyCode == VK_ESCAPE:
                        cbTS.phrasemode = False
                        cbTS.isShowPhraseCandidates = False
                        self.resetComposition(cbTS)
                        candCursor = 0
                        currentCandPage = 0

                        if keyCode != VK_ESCAPE and cin_has_charStrLow and not keyEvent.isKeyDown(VK_SHIFT):
                            cbTS.compositionChar = charStrLow
                            keyname = cbTS.cin.getKeyName(charStrLow)

                            if cbTS.imeDirName == "chedayi":
                                if cbTS.selDayiSymbolCharType == 0:
                                    if cbTS.compositionChar == '=':
                                        keyname = cbTS.DayiSymbolString
                                        cbTS.dayisymbolsmode = True
                                else:
                                    if cbTS.compositionChar == "'":
                                        keyname = cbTS.DayiSymbolString
                                        cbTS.dayisymbolsmode = True

                            if not cbTS.compositionBufferMode:
                                cbTS.setCompositionString(keyname)
                                cbTS.setCompositionCursor(len(cbTS.compositionString))

                            if cbTS.directShowCand and not cbTS.dayisymbolsmode:
                                if cbTS.cin.isInCharDef(cbTS.compositionChar):
                                    candidates = cbTS.cin.getCharDef(cbTS.compositionChar)
                                    if cbTS.sortByPhrase and candidates:
                                        candidates = self.sortByPhrase(cbTS, list(candidates))
                                    candidates = self.sortByIntelligentSelect(cbTS, cbTS.compositionChar, candidates)
                                if candidates:
                                    pagecandidates = pager.paginate(candidates, cbTS.candPerPage)
                                    cbTS.setCandidateList(pagecandidates[currentCandPage])
                                    self.setModernCandidatePageInfo(cbTS, currentCandPage, pagecandidates)
                                    cbTS.setShowCandidates(True)
                        elif len(cbTS.compositionChar) == 0 and charStr == '`':
                            cbTS.compositionChar += charStr
                            cbTS.multifunctionmode = True
                            if not cbTS.compositionBufferMode:
                                cbTS.setCompositionString(cbTS.compositionChar)
                        elif keyEvent.isPrintableChar() and not keyEvent.isKeyDown(VK_SHIFT) and cbTS.shapeMode == HALFSHAPE_MODE:
                            if cbTS.compositionBufferMode:
                                self.setCompositionBufferString(cbTS, charStr, 0)
                            else:
                                cbTS.setCommitString(charStr)

                # 更新選字視窗游標位置及頁數。已離開聯想字模式（選了字，或按字根開始
                # 新的組字）就不能再把聯想字清單送回去：以前新組字底下仍顯示上一輪
                # 的聯想字（直接顯示候選字關閉時），且可以被選字鍵選走
                if cbTS.phrasemode:
                    cbTS.setCandidateCursor(candCursor)
                    cbTS.setCandidatePage(currentCandPage)
                    cbTS.setCandidateList(pagecandidates[currentCandPage])
                    self.setModernCandidatePageInfo(cbTS, currentCandPage, pagecandidates)

                if cbTS.showPhrase and cbTS.phrasemode:
                    cbTS.isShowPhraseCandidates = True
            else:
                cbTS.phrasemode = False
                cbTS.isShowPhraseCandidates = False

        if cbTS.langMode == CHINESE_MODE and cbTS.isComposing() and not cbTS.showCandidates:
            if cbTS.closemenu and not cbTS.multifunctionmode and not cbTS.phrasemode and not cbTS.selcandmode:
                if keyCode == VK_RETURN:
                    if cbTS.cin.isInKeyName(cbTS.compositionChar) and len(cbTS.compositionChar) == 1 and self.isSymbolsAndNumberChar(cbTS.compositionChar):
                        cbTS.setCommitString(cbTS.compositionString)
                        self.resetComposition(cbTS)
                        self.resetCompositionBuffer(cbTS)

        if cbTS.autoMoveCursorInBrackets:
            if cbTS.compositionBufferMode:
                if keyCode == VK_SPACE or keyCode == VK_RETURN:
                    moveCursor = False
                    if cbTS.lastCommitString in cbTS.bracketSymbolList:
                        moveCursor = True
                    elif len(cbTS.compositionBufferString) >= 2 and cbTS.compositionBufferCursor >= 2:
                        bracketStr = cbTS.compositionBufferString[cbTS.compositionBufferCursor - 2] + cbTS.compositionBufferString[cbTS.compositionBufferCursor - 1]
                        if bracketStr in cbTS.bracketSymbolList:
                            moveCursor = True
                    if moveCursor:
                        cbTS.compositionBufferCursor -= 1
                        cbTS.setCompositionCursor(cbTS.compositionBufferCursor)
                        self.resetComposition(cbTS)
                        cbTS.lastCommitString = ''
                elif len(cbTS.compositionBufferString) >= 2 and cbTS.compositionBufferCursor >= 2 and not cbTS.showCandidates and not keyCode == VK_RIGHT:
                    self.moveCursorInBrackets(cbTS)

        if not cbTS.canUseSpaceAsPageKey:
            cbTS.canUseSpaceAsPageKey = True

        if not cbTS.closemenu:
            cbTS.closemenu = True
        #print('DurationTime: ' + str(time.time() - cbTS.lastKeyDownTime))
        #print('Cursor = ' + str(cbTS.compositionBufferCursor))
        #print('Type = ' + cbTS.compositionBufferType)
        #print(cbTS.compositionBufferChar)

        # 特定拆碼輸入法的組字內容要固定顯示在候選窗上方，而不是輸入欄位內。
        # 即使使用者設定檔缺少 hideComposition，也要保留這個 UI 契約。
        headerCompositionLabels = {
            "chedayi": "大易",
            "checj": "酷倉",
            "cheliu": "蝦米",
        }
        forceHeaderComposition = cbTS.imeDirName in headerCompositionLabels
        if cbTS.hideComposition or forceHeaderComposition:
            headerText = cbTS.compositionString or self.compositionHeaderText(cbTS)
            if headerText:
                cbTS.currentReply["compositionString"] = ""
                cbTS.currentReply["compositionCursor"] = 0
                if forceHeaderComposition:
                    label = cbTS.imeDisplayName or headerCompositionLabels[cbTS.imeDirName]
                else:
                    label = cbTS.hideCompositionLabel
                # 功能選單已設定麵包屑 header（「選單 路徑」）時不覆寫
                if not cbTS.currentReply.get("candidateHeader"):
                    cbTS.currentReply["candidateHeader"] = (label + ' ' if label else '') + headerText
                if "candidateList" not in cbTS.currentReply:
                    if forceHeaderComposition and not self.isCompositionCharPrefix(cbTS):
                        if "candidateMessage" not in cbTS.currentReply:
                            self.setNoCandidateMessageInCandidateWindow(cbTS, confirmed=False)
                        cbTS.setCandidateList([])
                    else:
                        # 沒有候選清單時，也送出清單更新，讓 C++ 同步刷新 header。
                        cbTS.setCandidateList(cbTS.candidateList if cbTS.showCandidates and cbTS.candidateList else [])
                cbTS.setShowCandidates(True)
                if not cbTS.currentReply.get("candidatePageInfo"):
                    cbTS.currentReply["candidatePageInfo"] = ""

        self.ensureModernCandidateHeader(cbTS)

        if "candidateList" in cbTS.currentReply or "showCandidates" in cbTS.currentReply:
            self.customizeCandidateUI(cbTS)

        return True

    # 使用者放開按鍵，在 app 收到前先過濾那些鍵是輸入法需要的。
    # return True，系統會呼叫 onKeyUp() 進一步處理這個按鍵
    # return False，表示我們不需要這個鍵，系統會原封不動把按鍵傳給應用程式
    def filterKeyUp(self, cbTS, keyEvent):
        if keyEvent.keyCode == VK_SPACE:
            cbTS.skipSpaceDeadline = 0.0
        # 若啟用使用 Shift 鍵切換中英文模式
        if cbTS.cfg.switchLangWithShift:
            # 剛才最後一個按下的鍵，和現在放開的鍵，都是 Shift
            if cbTS.lastKeyDownCode == VK_SHIFT and keyEvent.keyCode == VK_SHIFT:
                # 檢查使用者當前的設定，是使用哪一邊的 Shift 來切換中英文模式
                if cbTS.cfg.switchLangWithWhichShift == SWITCH_LANG_WITH_BOTH_SHIFT:
                    pass
                elif cbTS.cfg.switchLangWithWhichShift == SWITCH_LANG_WITH_LEFT_SHIFT and not self.isShiftSide(keyEvent, VK_LSHIFT):
                    cbTS.lastKeyDownCode = 0
                    cbTS.lastKeyDownTime = 0.0
                    return False
                elif cbTS.cfg.switchLangWithWhichShift == SWITCH_LANG_WITH_RIGHT_SHIFT and not self.isShiftSide(keyEvent, VK_RSHIFT):
                    cbTS.lastKeyDownCode = 0
                    cbTS.lastKeyDownTime = 0.0
                    return False

                pressedDuration = time.time() - cbTS.lastKeyDownTime
                # 按下和放開的時間相隔 < 0.5 秒
                if pressedDuration < 0.5:
                    cbTS.isLangModeChanged = True

        # 不管中英文模式，只要放開 CapsLock 鍵，輸入法都須要處理
        if cbTS.lastKeyDownCode == VK_CAPITAL and keyEvent.keyCode == VK_CAPITAL:
            return True

        cbTS.lastKeyDownCode = 0
        cbTS.lastKeyDownTime = 0.0


        # 若切換中英文模式
        if cbTS.isLangModeChanged:
            return True

        # 若切換全形/半形模式
        if cbTS.isShapeModeChanged:
            return True

        if cbTS.isSelKeysChanged:
            return True

        if cbTS.showPhrase and cbTS.phrasemode and cbTS.isShowPhraseCandidates:
            return True

        if cbTS.showMessageOnKeyUp:
            return True

        if cbTS.hideMessageOnKeyUp:
            return True

        return False


    def onKeyUp(self, cbTS, keyEvent):
        charCode = keyEvent.charCode
        keyCode = keyEvent.keyCode
        cbTS.lastKeyDownCode = 0
        cbTS.lastKeyDownTime = 0.0

        # 若放開 Shift 鍵,且觸發中英文切換
        if cbTS.isLangModeChanged and keyCode == VK_SHIFT:
            self.toggleLanguageMode(cbTS)  # 切換中英文模式
            cbTS.isLangModeChanged = False
            self.abandonComposition(cbTS)

        # 若放開 CapsLock 鍵
        if keyEvent.keyCode == VK_CAPITAL:
            self.updateLangButtons(cbTS)

        if cbTS.isShapeModeChanged:
            cbTS.isShapeModeChanged = False
            self.abandonComposition(cbTS)

        if cbTS.isSelKeysChanged:
            # 按下時的回覆已帶 setSelKeys 與候選清單，C++ 端也先換選字鍵再畫清單，
            # 這裡只要清掉旗標。以前在這裡重送清單：頁碼（1/2）被 header 補成空字串
            # 而消失；候選窗沒在顯示時（` 選單按 Esc、第一個鍵就送出字）重送的清單
            # 沒有 showCandidates，C++ 端照樣秀出一個收不掉的空候選窗
            cbTS.isSelKeysChanged = False

        if cbTS.showPhrase and cbTS.phrasemode and cbTS.isShowPhraseCandidates:
            cbTS.setShowCandidates(True)

        if cbTS.showMessageOnKeyUp:
            if not cbTS.onKeyUpMessage == "" and not cbTS.client.isUiLess:
                cbTS.showMessage(cbTS.onKeyUpMessage)
            cbTS.showMessageOnKeyUp = False
            cbTS.onKeyUpMessage = ""

        if cbTS.hideMessageOnKeyUp:
            cbTS.hideMessage()
            cbTS.isShowMessage = False
            cbTS.hideMessageOnKeyUp = False

        self.ensureModernCandidateHeader(cbTS)

        if "candidateList" in cbTS.currentReply or "showCandidates" in cbTS.currentReply:
            self.customizeCandidateUI(cbTS)


    def onPreservedKey(self, cbTS, guid):
        cbTS.lastKeyDownCode = 0;
        # some preserved keys registered are pressed
        if guid == SHIFT_SPACE_GUID: # 使用者按下 shift + space
            # 鍵盤關閉（Ctrl+Space、預設停用輸入法）時系統照樣送來這個鍵：以前也切換，
            # 吃掉英文裡的空白，重新開啟後才發現變成全形。停用這個快速鍵時也不處理
            # （設定剛關掉、宣告還沒取消的那一下）。兩種情況都交給應用程式
            if not getattr(cbTS, "keyboardOpen", True) or not cbTS.cfg.enableShiftSpace:
                return False
            cbTS.isShapeModeChanged = True
            self.toggleShapeMode(cbTS)  # 切換全半形
            return True
        return False


    # 「Shift + 空白鍵切換全形/半形」（enableShiftSpace）開著才向系統宣告這個組合鍵；
    # 關掉時取消宣告，Shift + 空白照常交給應用程式（例如 Excel 的選取整列）。
    # 啟用、停用輸入法與套用設定時呼叫，記住宣告了沒有，同一個 GUID 不重複宣告
    def updateShiftSpaceKey(self, cbTS, activated=None):
        if activated is None:
            activated = cbTS.isActivated
        wanted = bool(activated and cbTS.cfg.enableShiftSpace)
        if wanted and not cbTS.shiftSpaceKeyAdded:
            # 當 Shift + Space 被按下的時候，onPreservedKey() 會被呼叫
            cbTS.addPreservedKey(VK_SPACE, TF_MOD_SHIFT, SHIFT_SPACE_GUID)
        elif not wanted and cbTS.shiftSpaceKeyAdded:
            cbTS.removePreservedKey(SHIFT_SPACE_GUID)
        cbTS.shiftSpaceKeyAdded = wanted


    def onCommand(self, cbTS, commandId, commandType):
        # 用滑鼠或語言列切換中英文、全半形等不會送出按鍵，自動送字後要忽略的空白也一併取消
        cbTS.skipSpaceDeadline = 0.0
        # 語言列按鈕的左鍵，或右鍵選單的「中文模式」「全形」（COMMAND_MENU）
        if commandId == ID_SWITCH_LANG and commandType in (COMMAND_LEFT_CLICK, COMMAND_MENU):  # 切換中英文模式
            self.abandonComposition(cbTS)
            if commandType == COMMAND_MENU and self.keyboardClosed(cbTS):
                # 鍵盤關著時「中文模式」沒打勾，選它就是要打中文：開啟輸入法並切到中文
                cbTS.langMode = CHINESE_MODE
                self.reopenKeyboard(cbTS)
            else:
                self.toggleLanguageMode(cbTS)
        elif commandId == ID_SWITCH_SHAPE and commandType in (COMMAND_LEFT_CLICK, COMMAND_MENU):  # 切換全形/半形
            self.abandonComposition(cbTS)
            self.toggleShapeMode(cbTS)
        elif commandId == ID_SETTINGS:  # 開啟設定工具
            tool_name = "config"
            config_tool = '"{0}" {1} {2}'.format(os.path.join(self.cinbasecurdir, "configtool.py"), tool_name, cbTS.imeDirName)
            python_exe = sys.executable  # 找到 python 執行檔
            # 使用我們自帶的 python runtime exe 執行 config tool
            # 此處也可以用 subprocess，不過使用 windows API 比較方便
            r = windll.shell32.ShellExecuteW(None, "open", python_exe, config_tool, self.cinbasecurdir, 0)  # SW_HIDE = 0 (hide the window)
        # windows 8 mode icon：只有左鍵切換。右鍵本來開選單，onMenu 失敗（後端卡住、
        # 管道剛斷）時 C++ 端改送 COMMAND_RIGHT_CLICK，以前也切換，右鍵一下就默默變英文
        elif commandId == ID_MODE_ICON and commandType == COMMAND_LEFT_CLICK:
            self.abandonComposition(cbTS)
            if self.keyboardClosed(cbTS):
                # 鍵盤關著（Ctrl+空白鍵、預設以停用輸入法模式啟動）時點圖示是要重新開啟：
                # 以前照樣切換中英文，輸入仍是英文，圖示卻在中、英之間跳
                self.reopenKeyboard(cbTS)
            else:
                self.toggleLanguageMode(cbTS)  # 切換中英文模式
        elif commandId == ID_WEBSITE: # visit chewing website
            os.startfile("https://github.com/omni624562/WIME")
        elif commandId == ID_BUGREPORT: # visit bug tracker page
            os.startfile("https://github.com/omni624562/WIME/issues")
        elif commandId == ID_MOEDICT: # a very awesome online Chinese dictionary
            os.startfile("https://www.moedict.tw/")
        # 教育部辭典 2021 年改版後的網址。舊的 http 路徑：成語典 /cydic/ 是 404，
        # 其他幾個要先經過明碼 http 轉址
        elif commandId == ID_DICT: # online Chinese dictonary
            os.startfile("https://dict.revised.moe.edu.tw/")
        elif commandId == ID_SIMPDICT: # a simplified version of the online dictonary
            os.startfile("https://dict.concised.moe.edu.tw/")
        elif commandId == ID_LITTLEDICT: # a simplified dictionary for little children
            os.startfile("https://dict.mini.moe.edu.tw/")
        elif commandId == ID_PROVERBDICT: # a dictionary for proverbs
            os.startfile("https://dict.idioms.moe.edu.tw/")

    # 開啟語言列按鈕選單
    def onMenu(self, cbTS, buttonId):
        # 設定按鈕 (windows 8 mode icon 按鈕也使用同一個選單)
        if buttonId == "settings" or buttonId == "windows-mode-icon":
            # 用 json 語法表示選單結構
            # 個人聯想詞（大易、酷倉）只有 Rust 後端實作；選單和它一樣，差異測試才對得上
            learned = [{"text": "清除個人聯想詞（目前沒有）", "id": ID_CLEAR_LEARNED, "enabled": False}, {}]                 if cbTS.imeDirName in ("chedayi", "checj") else []
            return self.modeMenuItems(cbTS) + [
                {"text": "參觀 WIME 官方網站(&W)", "id": ID_WEBSITE},
                {},
                {"text": "WIME 錯誤回報(&B)", "id": ID_BUGREPORT},
                {},
                {"text": "設定輸入法模組(&C)", "id": ID_SETTINGS},
                {},
            ] + learned + [
                {"text": "網路辭典 (&D)", "submenu": [
                    {"text": "萌典 (moedict)", "id": ID_MOEDICT},
                    {},
                    {"text": "教育部國語辭典", "id": ID_DICT},
                    {"text": "教育部國語辭典簡編本", "id": ID_SIMPDICT},
                    {"text": "教育部國語小字典", "id": ID_LITTLEDICT},
                    {"text": "教育部成語典", "id": ID_PROVERBDICT},
                ]}
            ]
        return None


    # 右鍵選單最上面的「中文模式」「全形」，打勾表示目前狀態。Win10/11 預設不顯示
    # 語言列，「中英文切換」「全形/半形切換」兩個按鈕看不到：以前選單裡沒有這兩項，
    # 不小心按到 Shift+空白鍵變成全形後，只能再按一次快速鍵切回來
    def modeMenuItems(self, cbTS):
        cfg = cbTS.cfg
        langKey = ""
        if cfg.switchLangWithShift:
            langKey = {SWITCH_LANG_WITH_LEFT_SHIFT: "左 Shift",
                       SWITCH_LANG_WITH_RIGHT_SHIFT: "右 Shift"}.get(cfg.switchLangWithWhichShift, "Shift")
        return [
            {"text": "中文模式" + ("（%s）" % langKey if langKey else ""), "id": ID_SWITCH_LANG,
             "checked": cbTS.langMode == CHINESE_MODE and not self.keyboardClosed(cbTS)},
            {"text": "全形" + ("（Shift+空白鍵）" if cfg.enableShiftSpace else ""), "id": ID_SWITCH_SHAPE,
             "checked": cbTS.shapeMode == FULLSHAPE_MODE},
            {},
        ]


    # 鍵盤開啟/關閉時會被呼叫 (在 Windows 10 Ctrl+Space 時)
    def onKeyboardStatusChanged(self, cbTS, opened):
        cbTS.skipSpaceDeadline = 0.0
        if opened: # 鍵盤開啟
            self.abandonComposition(cbTS)
            self.resetCompositionBuffer(cbTS)
            self.restoreChineseModeOnKeyboardOpen(cbTS, opened, updateButtons=False)
        else: # 鍵盤關閉，輸入法停用
            self.abandonComposition(cbTS)
            self.resetCompositionBuffer(cbTS)

        # Windows 8 systray IME mode icon：關閉時改成英文圖示、提示「已停用」。
        # 以前只把圖示設成 disabled，照樣顯示「中」，而且點了也不會重新開啟
        self.updateLangButtons(cbTS)


    def keyboardClosed(self, cbTS):
        # keyboardOpen 只在啟用期間有意義：TextService 建立時是 False，onActivate 才帶入
        return cbTS.isActivated and not cbTS.keyboardOpen


    # 從系統匣圖示或選單重新開啟鍵盤。C++ 端套用 openKeyboard 後會再送來
    # onKeyboardStatusChanged(True)，這裡先切回中文、更新圖示，不必等它
    def reopenKeyboard(self, cbTS):
        cbTS.setKeyboardOpen(True)
        self.restoreChineseModeOnKeyboardOpen(cbTS, True, updateButtons=False)
        self.updateLangButtons(cbTS)


    # 當中文編輯結束時會被呼叫。若中文編輯不是正常結束，而是因為使用者
    # 切換到其他應用程式或其他原因，導致我們的輸入法被強制關閉，此時
    # forced 參數會是 True，在這種狀況下，要清除一些 buffer
    def onCompositionTerminated(self, cbTS, forced):
        if forced:
            cbTS.skipSpaceDeadline = 0.0
            # 焦點離開或組字被外部中斷：游標多半已移動，
            # 「前一字上下文」不再可靠，避免加權到不相干的位置
            cbTS.lastCommitString = ""
            # 焦點離開時功能選單也要關閉。原本 showmenu 會留著：回到視窗後舊選單
            # 再冒出、下一個鍵被吃掉；鍵盤關閉再開啟後 ` 永遠被吞；組字緩衝模式下
            # 緩衝已被清空，退出選單時再扣組字長度會讓緩衝游標變負數。
            if cbTS.showmenu:
                self.closeMenuCand(cbTS)

        if not cbTS.showmenu and not cbTS.keepComposition:
            self.resetComposition(cbTS)

        if cbTS.compositionBufferMode:
            self.resetCompositionBuffer(cbTS)

        if cbTS.keepComposition:
            cbTS.keepComposition = False

            if cbTS.keepType != "":
                if cbTS.keepType == "menusymbols":
                    if cbTS.compositionChar == "`":
                        self.resetComposition(cbTS)
                        cbTS.multifunctionmode = True
                        cbTS.compositionChar = "`"
                        cbTS.setCompositionString("`")
                if cbTS.keepType == "fullShapeSymbols":
                    if cbTS.fsymbols.isInCharDef(cbTS.compositionChar):
                        fullShapeSymbolsList = cbTS.fsymbols.getCharDef(cbTS.compositionChar)
                        cbTS.fullsymbolsmode = True
                        cbTS.setCompositionString(fullShapeSymbolsList[0])
                if cbTS.keepType == "ctrlsymbols":
                    if cbTS.msymbols.isInCharDef(cbTS.compositionChar):
                        ctrlSymbolsList = cbTS.msymbols.getCharDef(cbTS.compositionChar)
                        cbTS.ctrlsymbolsmode = True
                        cbTS.setCompositionString(ctrlSymbolsList[0])
                cbTS.keepType = ""
            else:
                for cStr in cbTS.compositionChar:
                    if cbTS.cin.isInKeyName(cStr):
                        cbTS.compositionString += cbTS.cin.getKeyName(cStr)
                    elif cbTS.supportWildcard and cbTS.selWildcardChar == "*" and cStr == "*":
                        cbTS.compositionString += "＊"
            cbTS.setCompositionCursor(len(cbTS.compositionString))


    # 切換中英文/全半形、鍵盤開關時放棄進行中的組字、功能選單與聯想字詞。
    # 以前只有 Shift 切換會清：從語言列或系統匣圖示切到英數時組字還在，之後
    # 每個鍵都被吃掉；聯想字詞狀態也沒清，切換後空的候選窗又冒出來，鍵盤
    # 關閉再開啟後按選字鍵會送出看不見的聯想字
    def abandonComposition(self, cbTS):
        if cbTS.showCandidates or len(cbTS.compositionChar) > 0 or len(cbTS.compositionBufferString) > 0:
            if cbTS.compositionBufferMode and not cbTS.selcandmode and getattr(cbTS, 'cin', None) is not None:
                RemoveStringLength = self.calcRemoveStringLength(cbTS)
                self.removeCompositionBufferString(cbTS, RemoveStringLength, True)
            self.resetComposition(cbTS)
        if cbTS.showmenu:
            self.closeMenuCand(cbTS)
        cbTS.multifunctionmode = False
        cbTS.phrasemode = False
        cbTS.isShowPhraseCandidates = False


    # 切換中英文模式
    def toggleLanguageMode(self, cbTS):
        if cbTS.langMode == CHINESE_MODE:
            cbTS.langMode = ENGLISH_MODE
        elif cbTS.langMode == ENGLISH_MODE:
            cbTS.langMode = CHINESE_MODE
        self.updateLangButtons(cbTS)


    def restoreChineseModeOnKeyboardOpen(self, cbTS, opened=None, updateButtons=True):
        if opened is None:
            opened = getattr(cbTS, "keyboardOpen", True)
        if not opened or cbTS.langMode != ENGLISH_MODE or cbTS.cfg.defaultEnglish:
            return False
        cbTS.langMode = CHINESE_MODE
        if updateButtons:
            self.updateLangButtons(cbTS)
        return True


    # 切換全形/半形
    def toggleShapeMode(self, cbTS):
        if cbTS.shapeMode == HALFSHAPE_MODE:
            cbTS.shapeMode = FULLSHAPE_MODE
        elif cbTS.shapeMode == FULLSHAPE_MODE:
            cbTS.shapeMode = HALFSHAPE_MODE
        self.updateLangButtons(cbTS)


    # 依照目前輸入法狀態，更新語言列顯示
    def updateLangButtons(self, cbTS):
        # 如果中英文模式發生改變
        icon_name = "chi.ico" if cbTS.langMode == CHINESE_MODE else "eng.ico"
        icon_path = os.path.join(self.icondir, icon_name)
        cbTS.changeButton("switch-lang", icon=icon_path)
        cbTS.capsStates = True if self.getKeyState(VK_CAPITAL) else False

        if cbTS.client.isWindows8Above:  # windows 8 mode icon
            icon_path, tooltip = self.modeIconState(cbTS)
            cbTS.changeButton("windows-mode-icon", icon=icon_path, tooltip=tooltip)

        # 如果全形半形模式改變
        icon_name = "full.ico" if cbTS.shapeMode == FULLSHAPE_MODE else "half.ico"
        icon_path = os.path.join(self.icondir, icon_name)
        cbTS.changeButton("switch-shape", icon=icon_path)


    # 系統匣模式圖示的 (圖示路徑, 提示文字)。提示文字寫出輸入法名稱與目前狀態：
    # 大易、酷倉共用同一組圖示，以前提示也一律是「中英文切換」，看不出是哪個輸入法、
    # 現在是中文還是英文、全形還是半形（全形、半形只差在圖示右半邊是不是灰色）
    def modeIconState(self, cbTS):
        name = cbTS.imeDisplayName or IME_SHORT_NAMES.get(cbTS.imeDirName, "")
        prefix = name + "：" if name else ""
        if self.keyboardClosed(cbTS):
            # 鍵盤關閉時打的是英文：顯示英文半形圖示（eng.ico 是白字透明底，淺色工作列
            # 上看不見）。關閉期間按鍵不會送到後端，CapsLock 變了也無從更新，不分大小寫
            return (os.path.join(self.icondir, "eng_half_capsoff.ico"),
                    prefix + "已關閉（按一下或按 Ctrl+空白鍵開啟）")
        chinese = cbTS.langMode == CHINESE_MODE
        full = cbTS.shapeMode == FULLSHAPE_MODE
        icon_name = "%s_%s_%s.ico" % ("chi" if chinese else "eng", "full" if full else "half",
                                       "capson" if cbTS.capsStates else "capsoff")
        tooltip = "%s%s、%s（按一下切換中英文）" % (prefix, "中文" if chinese else "英文",
                                              "全形" if full else "半形")
        return os.path.join(self.icondir, icon_name), tooltip


    # 按下「`」鍵的選單命令
    def onMenuCommand(self, cbTS, commandId, commandType):
        if commandType == 0:
            if commandId == 0:
                tool_name = "config"
                config_tool = '"{0}" {1} {2}'.format(os.path.join(self.cinbasecurdir, "configtool.py"), tool_name, cbTS.imeDirName)
                python_exe = sys.executable  # 找到 python 執行檔
                # 使用我們自帶的 python runtime exe 執行 config tool
                # 此處也可以用 subprocess，不過使用 windows API 比較方便
                r = windll.shell32.ShellExecuteW(None, "open", python_exe, config_tool, self.cinbasecurdir, 0)  # SW_HIDE = 0 (hide the window)
        elif commandType == 1: # 功能開關
            commandItem = cbTS.smenuitems[commandId]
            if commandItem == "fullShapeSymbols":
                cbTS.fullShapeSymbols = not cbTS.fullShapeSymbols
            elif commandItem == "easySymbolsWithShift":
                cbTS.easySymbolsWithShift = not cbTS.easySymbolsWithShift
            elif commandItem == "supportWildcard":
                cbTS.supportWildcard = not cbTS.supportWildcard
            elif commandItem == "playSoundWhenNonCand":
                cbTS.playSoundWhenNonCand = not cbTS.playSoundWhenNonCand
            elif commandItem == "showPhrase":
                cbTS.showPhrase = not cbTS.showPhrase
            elif commandItem == "sortByPhrase":
                cbTS.sortByPhrase = not cbTS.sortByPhrase
            elif commandItem == "intelligentSelect":
                cbTS.intelligentSelect = not cbTS.intelligentSelect
            elif commandItem == "intelligentSelectRecent":
                cbTS.intelligentSelectRecent = not cbTS.intelligentSelectRecent
            elif commandItem == "intelligentSelectContext":
                cbTS.intelligentSelectContext = not cbTS.intelligentSelectContext
            elif commandItem == "imeReverseLookup":
                cbTS.imeReverseLookup = not cbTS.imeReverseLookup
            elif commandItem == "homophoneQuery":
                cbTS.homophoneQuery = not cbTS.homophoneQuery


    def menuNavigateBack(self, cbTS):
        """返回上一層選單；無上層時回主選單。回傳新的分頁清單或 None。"""
        if cbTS.prevmenutypelist:
            prevmenutype = len(cbTS.prevmenutypelist) - 1
            prevmenulist = cbTS.prevmenutypelist[prevmenutype].split(',', 2)
            cbTS.menutype = int(prevmenulist[0], 10)
            cbTS.prevmenucandlist = []
            cbTS.prevmenucandlist.append(int(prevmenulist[1], 10))
            cbTS.prevmenucandlist.append(int(prevmenulist[2], 10))
            cbTS.prevmenutypelist.remove(cbTS.prevmenutypelist[prevmenutype])
            menu.popPath(cbTS)
            return self.switchMenuCand(cbTS, cbTS.menutype)
        if cbTS.menutype != 0:
            # 沒有紀錄的上層（例如 `E 直接進表情符號）：回主選單
            cbTS.menutype = 0
            menu.resetPath(cbTS)
            cbTS.prevmenucandlist = [0, 0]
            return self.switchMenuCand(cbTS, 0)
        return None

    def switchMenuType(self, cbTS, menutype, prevmenutypelist):
        cbTS.menutype = menutype
        if menutype == 0:
            cbTS.prevmenutypelist = prevmenutypelist
        else:
            if prevmenutypelist:
                cbTS.prevmenutypelist.append(prevmenutypelist[0])
            else:
                cbTS.prevmenutypelist = prevmenutypelist
        return True


    # 送出選單裡選到的符號並關閉選單。組字緩衝模式下改放進緩衝區，記下來源
    # （bufferType、bufferMenuItem），之後游標移回這個字按 ↓ 時才列得出同一組候選
    def commitMenuItem(self, cbTS, text, bufferType, bufferMenuItem):
        if cbTS.compositionBufferMode:
            self.removeCompositionBufferString(cbTS, len(cbTS.compositionChar), True)
            self.setCompositionBufferString(cbTS, text, 0)
            cbTS.compositionBufferType = bufferType
            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, bufferMenuItem, cbTS.compositionBufferCursor)
        else:
            cbTS.setCommitString(text)
        cbTS.resetMenuCand = self.closeMenuCand(cbTS)


    def closeMenuCand(self, cbTS):
        cbTS.showmenu = False
        cbTS.emojimenumode = False
        cbTS.menutype = 0
        cbTS.prevmenutypelist = []
        menu.resetPath(cbTS)
        self.resetComposition(cbTS)
        return True


    def switchMenuCand(self, cbTS, menutype):
        if menutype == 0:
            cbTS.menucandidates = menu.mainMenuLabels()
        if menutype == 1:
            cbTS.menucandidates = menu.withBack(cbTS.smenucandidates)
        if menutype == 2:
            cbTS.menucandidates = menu.withBack(cbTS.symbols.getKeyNames())
        if menutype == 5:
            cbTS.menucandidates = menu.withBack(cbTS.flangs.getKeyNames())
        if menutype == 7:
            cbTS.menucandidates = menu.withBack(self.emojimenulist)
        if menutype == 8:
            if cbTS.emojitype == 0:
                cbTS.menucandidates = menu.withBack(self.emoji.emoticons_keynames)
            elif cbTS.emojitype == 1:
                cbTS.menucandidates = menu.withBack(self.emoji.pictographs_keynames)
            elif cbTS.emojitype == 2:
                cbTS.menucandidates = menu.withBack(self.emoji.miscellaneous_keynames)
            elif cbTS.emojitype == 3:
                cbTS.menucandidates = menu.withBack(self.emoji.dingbats_keynames)
            elif cbTS.emojitype == 4:
                cbTS.menucandidates = menu.withBack(self.emoji.transport_keynames)
            elif cbTS.emojitype == 5:
                cbTS.menucandidates = menu.withBack(self.emoji.modifiercolor)

        pagecandidates = pager.paginate(cbTS.menucandidates, cbTS.candPerPage)
        return pagecandidates


    # 重置輸入的字根
    def resetComposition(self, cbTS):
        cbTS.compositionChar = ''
        if not cbTS.compositionBufferMode:
            cbTS.setCompositionString('')
        cbTS.isShowCandidates = False
        cbTS.setCandidateCursor(0)
        cbTS.setCandidatePage(0)
        cbTS.setCandidateList([])
        cbTS.setShowCandidates(False)
        cbTS.wildcardcandidates = []
        cbTS.wildcardpagecandidates = []
        cbTS.menumode = False
        cbTS.multifunctionmode = False
        cbTS.menusymbolsmode = False
        cbTS.ctrlsymbolsmode = False
        cbTS.fullsymbolsmode = False
        cbTS.dayisymbolsmode = False
        cbTS.keepComposition = False
        cbTS.homophonemode = False
        cbTS.homophoneselpinyinmode = False
        cbTS.homophoneChar = ''
        cbTS.homophoneStr = ''
        cbTS.isHomophoneChardefs = False
        cbTS.homophonecandidates = []
        cbTS.selcandmode = False
        cbTS.lastCompositionCharLength = 0

    # 重置輸入的字根
    def resetCompositionBuffer(self, cbTS):
        if cbTS.compositionBufferMode:
            cbTS.compositionBufferCursor = 0
            cbTS.compositionBufferString = ''
            cbTS.setCompositionString('')

    # 重置同音字模式
    def resetHomophoneMode(self, cbTS):
        cbTS.homophonemode = False
        cbTS.homophoneselpinyinmode = False
        cbTS.homophoneChar = ''
        cbTS.homophoneStr = ''
        cbTS.isHomophoneChardefs = False
        cbTS.homophonecandidates = []

    # 判斷數字鍵?
    def isNumberChar(self, keyCode):
        return keyCode >= 0x30 and keyCode <= 0x39

    # 判斷符號鍵?
    def isSymbolsChar(self, keyCode):
        return keyCode >= 0xBA and keyCode <= 0xDF

    # 判斷 Ctrl 符號鍵?
    def isCtrlSymbolsChar(self, keyCode):
        return keyCode >= 0xBA and keyCode <= 0xDF and keyCode != 0xBB and keyCode != 0xBD and keyCode != 0xC0

    # 判斷字母鍵?
    def isLetterChar(self, keyCode):
        return keyCode >= 0x41 and keyCode <= 0x5A

    # 程式的快捷鍵：Ctrl 或 Alt 加英文字母
    def isAppShortcut(self, cbTS, keyEvent):
        return ((keyEvent.isKeyDown(VK_CONTROL) or keyEvent.isKeyDown(VK_MENU))
                and self.isLetterChar(keyEvent.keyCode))

    # 組字區模式下，正在打的那一段在緩衝裡（游標前）佔幾個字。大易符號（＝ 加一個鍵）
    # 顯示的是「＝」或查到的符號，只有一個字 (見 setOutputString、Backspace)；以前照
    # 字根名稱算成兩個，Esc 會連前一個已選好的字一起刪掉
    def shownCompositionLength(self, cbTS):
        if cbTS.dayisymbolsmode and cbTS.compositionChar != '':
            return len(cbTS.DayiSymbolString) if len(cbTS.compositionChar) == 1 else 1
        return self.calcRemoveStringLength(cbTS)

    # 組字中按程式的快捷鍵：組字區裡看得到的字送出，組字結束。Ctrl 符號、大易符號
    # 顯示的就是符號本身，一起送出；字根、選單標記丟掉 (跟 Esc 一樣)
    def commitForShortcut(self, cbTS):
        symbolShown = not cbTS.selcandmode and (
            cbTS.ctrlsymbolsmode or (cbTS.dayisymbolsmode and len(cbTS.compositionChar) > 1))
        if cbTS.compositionBufferMode:
            if cbTS.compositionChar != '' and not cbTS.selcandmode and not symbolShown:
                self.removeCompositionBufferString(cbTS, self.shownCompositionLength(cbTS), True)
            if cbTS.compositionBufferString != '':
                cbTS.setCommitString(cbTS.compositionBufferString)
        elif symbolShown and cbTS.compositionString != '':
            cbTS.setCommitString(cbTS.compositionString)
        self.resetComposition(cbTS)
        self.resetCompositionBuffer(cbTS)
        cbTS.compositionBufferChar = {}
        cbTS.tempEnglishMode = False
        cbTS.phrasemode = False
        cbTS.isShowPhraseCandidates = False
        cbTS.setCompositionString('')
        cbTS.setCompositionCursor(0)

    # 判斷符號及數字字元?
    def isSymbolsAndNumberChar(self, char):
        return (ord(char) >= 33 and ord(char) <= 64) or (ord(char) >= 91 and ord(char) <= 96) or (ord(char) >= 123 and ord(char) <= 126)

    # 判斷選字鍵?
    def isInSelKeys(self, cbTS, charCode):
        for key in cbTS.selKeys:
            if ord(key) == charCode:
                return True
        return False

    # 聯想字清單開著（沒有組字）？
    def isPhraseListOpen(self, cbTS):
        return cbTS.showPhrase and cbTS.phrasemode and cbTS.isShowPhraseCandidates and cbTS.compositionChar == ""

    # 聯想字清單開著時由清單處理的鍵：選字鍵（大易不加 Shift，其它加 Shift）、游標與
    # 換頁鍵、空白鍵、Esc
    def isPhraseListKey(self, cbTS, keyEvent, charCode, keyCode):
        if keyCode in (VK_UP, VK_DOWN, VK_LEFT, VK_RIGHT, VK_HOME, VK_END, VK_PRIOR, VK_NEXT, VK_SPACE, VK_ESCAPE):
            return True
        shift = keyEvent.isKeyDown(VK_SHIFT)
        if cbTS.imeDirName == "chedayi":
            return not shift and self.isInSelKeys(cbTS, charCode)
        if shift and self.isNumberChar(keyCode):
            charCode = keyCode
        return shift and self.isInSelKeys(cbTS, charCode)

    def closePhraseList(self, cbTS):
        cbTS.phrasemode = False
        cbTS.isShowPhraseCandidates = False
        cbTS.setCandidateList([])
        cbTS.setShowCandidates(False)

    # 聯想字清單開著時，不是在清單上操作的可見字元鍵、Enter、Backspace、Delete 先把清單
    # 關掉，按鍵再照一般路徑處理（見 onKeyDown）。大易的 onKeyDown 在 cinbase 之前先看
    # 符號前導鍵「=」，所以也要先呼叫這裡，否則清單開著時 = 會被當成一般字根
    def closePhraseListForKey(self, cbTS, keyEvent):
        # NumLock 開著的數字鍵盤由 numpadWhileComposing 處理（關掉清單、按鍵交給應用程式）
        if keyEvent.isKeyToggled(VK_NUMLOCK) and VK_NUMPAD0 <= keyEvent.keyCode <= VK_DIVIDE:
            return
        if self.isPhraseListOpen(cbTS) and not self.isPhraseListKey(cbTS, keyEvent, keyEvent.charCode, keyEvent.keyCode):
            if keyEvent.isPrintableChar() or keyEvent.keyCode in (VK_RETURN, VK_BACK, VK_DELETE):
                self.closePhraseList(cbTS)

    # 一般字元轉全形
    def charCodeToFullshape(self, cbTS, charCode, keyCode):
        if cbTS.langMode == CHINESE_MODE and cbTS.outputSmallLetterWithShift and self.isLetterChar(keyCode):
            char = chr(charCode).upper() if cbTS.capsStates else chr(charCode).lower()
            charCode = ord(char)

        # ASCII 以外（英、德、法鍵盤的 £、ä…）沒有對應的全形字，原樣輸出；
        # 以前少了 return，照樣 +0xFEE0，£ 變成半形片假名 ﾃ
        if charCode < 0x0020 or charCode > 0x7e:
            return chr(charCode)
        if charCode == 0x0020: # Spacebar
            charStr = chr(0x3000)
        else:
            charCode += 0xfee0
            charStr = chr(charCode)
        return charStr

    # 符號字元轉全形
    def SymbolscharCodeToFullshape(self, charCode):
        charStr = ''
        if charCode < 0x0020 or charCode > 0x7e:
            return chr(charCode)
        if charCode == 0x0020: # Spacebar
            charStr = chr(0x3000)
        elif charCode == 0x0022: # char(") to char(、)
            charStr = chr(0x3001)
        elif charCode == 0x0027: # char(') to char(、)
            charStr = chr(0x3001)
        elif charCode == 0x002e: # char(.) to char(。)
            charStr = chr(0x3002)
        elif charCode == 0x003c: # char(<) to char(，)
            charStr = chr(0xff0c)
        elif charCode == 0x003e: # char(>) to char(。)
            charStr = chr(0x3002)
        elif charCode == 0x005f: # char(_) to char(－)
            charStr = chr(0xff0d)
        else:
            charCode += 0xfee0
            charStr = chr(charCode)
        return charStr

    def getIntelligentSelectPreviousChar(self, cbTS):
        lastCommitString = getattr(cbTS, 'lastCommitString', '')
        if not isinstance(lastCommitString, str) or not lastCommitString:
            return ''
        return lastCommitString[-1:]

    def sortByIntelligentSelect(self, cbTS, key, candidates):
        if not getattr(cbTS, 'intelligentSelect', False) or not candidates:
            return candidates
        return cbTS.cin.sortByCount(
            key,
            candidates,
            self.getIntelligentSelectPreviousChar(cbTS),
            getattr(cbTS, 'intelligentSelectRecent', True),
            getattr(cbTS, 'intelligentSelectContext', True),
            getattr(cbTS, 'intelligentSelectFrequency', False)
        )

    def addIntelligentSelectCount(self, cbTS, key, commitStr):
        if getattr(cbTS, 'intelligentSelect', False) and key:
            cbTS.cin.addCount(key, commitStr, self.getIntelligentSelectPreviousChar(cbTS))

    def isVariableWildcardQuery(self, cbTS):
        compositionChar = getattr(cbTS, 'compositionChar', '')
        wildcardChar = getattr(cbTS, 'selWildcardChar', '')
        return (
            getattr(cbTS, 'imeDirName', '') == "chedayi" and
            wildcardChar == "*" and
            compositionChar.count(wildcardChar) == 1 and
            not compositionChar.startswith(wildcardChar) and
            not compositionChar.endswith(wildcardChar)
        )

    def isWildcardInputKey(self, cbTS, charStr, keyEvent):
        if not getattr(cbTS, 'supportWildcard', False):
            return False
        wildcardChar = getattr(cbTS, 'selWildcardChar', '')
        if not wildcardChar:
            return False
        if charStr == wildcardChar:
            return True
        if wildcardChar == "*" and keyEvent.keyCode == VK_MULTIPLY:
            return True
        if wildcardChar == "*" and keyEvent.keyCode == 0x38 and keyEvent.isKeyDown(VK_SHIFT):
            return True
        return False

    def appendWildcardComposition(self, cbTS):
        wildcardChar = getattr(cbTS, 'selWildcardChar', '')
        if not wildcardChar:
            return False
        keyname = '＊' if wildcardChar == '*' else wildcardChar
        if cbTS.compositionBufferMode:
            if len(cbTS.compositionChar) >= cbTS.maxCharLength:
                return False
            cbTS.compositionChar += wildcardChar
            self.setCompositionBufferString(cbTS, keyname, 0)
        else:
            cbTS.compositionChar += wildcardChar
            cbTS.setCompositionString(cbTS.compositionString + keyname)
            cbTS.setCompositionCursor(len(cbTS.compositionString))
        return True

    def filterExcludedPhrases(self, cbTS, leadChar, phraselist):
        """過濾使用者排除的聯想字詞；一律回傳新清單，避免污染詞庫內部資料。"""
        exclude = getattr(cbTS, 'excludephrase', None)
        excluded = set()
        if phraselist and exclude is not None and exclude.isInCharDef(leadChar):
            excluded = set(exclude.getCharDef(leadChar))
        return [p for p in phraselist if p not in excluded]

    def phraseSuggestions(self, cbTS, leadChar):
        """leadChar 之後的聯想詞：使用者詞（userphrase.dat）在前、內建詞庫接在後並去重，
        再套用排除清單。內建詞庫由背景執行緒載入，載入中或載入失敗時
        PhraseData.phrase 為 None——此時只用使用者詞，不可拋例外（每個按鍵都會走到）。"""
        suggestions = []
        userphrase = getattr(cbTS, 'userphrase', None)
        if userphrase is not None and userphrase.isInCharDef(leadChar):
            suggestions = list(userphrase.getCharDef(leadChar))
        phraseTable = PhraseData.phrase
        if phraseTable is not None and phraseTable.isInCharDef(leadChar):
            seen = set(suggestions)
            for pstr in phraseTable.getCharDef(leadChar):
                if pstr not in seen:
                    suggestions.append(pstr)
                    seen.add(pstr)
        return self.filterExcludedPhrases(cbTS, leadChar, suggestions)

    def sortByPhrase(self, cbTS, candidates):
        sortbyphraselist = self.phraseSuggestions(cbTS, cbTS.lastCommitString)
        if not sortbyphraselist:
            return candidates

        # 把詞庫建議字搬到最前面；用 set 過濾避免 remove/insert 的 O(n*m) 重排
        candidateSet = set(candidates)
        front = []
        frontSet = set()
        for pStr in sortbyphraselist:
            if pStr in candidateSet and pStr not in frontSet:
                front.append(pStr)
                frontSet.add(pStr)
        if not front:
            return candidates
        moved = set()
        rest = []
        for candidate in candidates:
            # 與原本 list.remove() 行為一致：每個建議字只移走第一個出現位置
            if candidate in frontSet and candidate not in moved:
                moved.add(candidate)
                continue
            rest.append(candidate)
        return front + rest

    def shouldAutoCommitSingleCandidate(self, cbTS, candidates):
        if not getattr(cbTS, 'autoCommitSingleCandidate', False):
            return False
        if len(candidates) != 1:
            return False
        if not cbTS.compositionChar or not cbTS.cin.isInCharDef(cbTS.compositionChar):
            return False
        if cbTS.cin.hasLongerCharDefPrefix(cbTS.compositionChar):
            return False
        return not (
            cbTS.selcandmode or cbTS.multifunctionmode or cbTS.tempEnglishMode or cbTS.phrasemode or
            cbTS.ctrlsymbolsmode or cbTS.dayisymbolsmode or cbTS.fullsymbolsmode or
            cbTS.homophonemode or cbTS.isWildcardChardefs
        )

    # 數字鍵盤不論中英文都直接輸入數字（filterKeyDown 沒在組字時直接交給應用程式）。
    # 組字中按下時：先送出游標所在的候選字（候選窗沒開則是組字的第一個候選字，查無字
    # 就放棄字根），再輸出按下的字元；只開著聯想字清單時關掉清單、交給應用程式。
    # 以前組字中一律吃掉，按了沒有任何反應。回傳 onKeyDown 的回傳值，None 表示不適用
    def numpadWhileComposing(self, cbTS, RCinTable, charStr):
        if not charStr.isprintable():
            return None
        if cbTS.compositionChar == "" and cbTS.phrasemode and cbTS.isShowPhraseCandidates:
            cbTS.phrasemode = False
            cbTS.isShowPhraseCandidates = False
            cbTS.setCandidateList([])
            cbTS.setShowCandidates(False)
            return False
        inNormalComposition = (
            cbTS.compositionChar != "" and cbTS.langMode == CHINESE_MODE and cbTS.closemenu
            and not (cbTS.multifunctionmode or cbTS.menumode or cbTS.ctrlsymbolsmode or cbTS.dayisymbolsmode
                     or cbTS.fullsymbolsmode or cbTS.homophonemode or cbTS.selcandmode
                     or cbTS.tempEnglishMode or cbTS.phrasemode)
        )
        if not inNormalComposition:
            return None

        commitStr = self.highlightedCandidate(cbTS)
        if commitStr:
            if cbTS.compositionBufferMode:
                cbTS.compositionBufferType = "default"
            self.commitSingleCandidate(cbTS, RCinTable, commitStr)
        else:
            if cbTS.compositionBufferMode:
                self.removeCompositionBufferString(cbTS, self.calcRemoveStringLength(cbTS), True)
            self.resetComposition(cbTS)

        if cbTS.compositionBufferMode:
            self.setCompositionBufferString(cbTS, charStr, 0)
            cbTS.compositionBufferType = "english"
            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, charStr, cbTS.compositionBufferCursor)
        else:
            cbTS.setCommitString(cbTS.currentReply.get("commitString", "") + charStr)
        # 打了數字之後，剛送出那個字的聯想字詞與「前一字」脈絡都不再適用
        cbTS.phrasemode = False
        cbTS.isShowPhraseCandidates = False
        cbTS.lastCommitString = charStr
        return True

    # 游標所在的候選字；候選窗沒開時（直接顯示候選字關閉）依顯示時的排序取第一個
    def highlightedCandidate(self, cbTS):
        if cbTS.showCandidates and cbTS.candidateList:
            cursor = cbTS.candidateCursor if 0 <= cbTS.candidateCursor < len(cbTS.candidateList) else 0
            return cbTS.candidateList[cursor]
        key = cbTS.compositionChar
        if cbTS.supportWildcard and cbTS.selWildcardChar in key:
            candidates = cbTS.cin.getWildcardCharDefs(key, cbTS.selWildcardChar, cbTS.candMaxItems,
                                                      self.isVariableWildcardQuery(cbTS))
        elif cbTS.cin.isInCharDef(key):
            candidates = cbTS.cin.getCharDef(key)
        else:
            return ""
        if cbTS.sortByPhrase and candidates:
            candidates = self.sortByPhrase(cbTS, list(candidates))
        candidates = self.sortByIntelligentSelect(cbTS, key, candidates)
        return candidates[0] if candidates else ""

    # 自動送出唯一候選字之後，使用者常習慣再按一下空白（以前要按空白選字），那一下
    # 會在文件裡多打出一個空白。送出後 AUTO_COMMIT_SPACE_GRACE 秒內、中間沒有按別的
    # 鍵，緊接著的那一下空白就忽略；停頓一下再按、或先按了別的鍵，空白照常輸出
    def ignoreNextSpace(self, cbTS):
        cbTS.skipSpaceDeadline = time.monotonic() + AUTO_COMMIT_SPACE_GRACE

    def isSpaceAfterAutoCommit(self, cbTS, keyEvent):
        """按下的鍵是不是剛自動送字後要忽略的那一下空白。filterKeyDown 與 onKeyDown
        都會問（TSF 可能先測試同一個鍵好幾次），所以只在 onKeyDown 真的吃掉時才清除；
        按下任何其他的鍵就取消。"""
        deadline = getattr(cbTS, 'skipSpaceDeadline', 0.0)
        if not deadline:
            return False
        if (keyEvent.keyCode != VK_SPACE or time.monotonic() > deadline
                or cbTS.langMode != CHINESE_MODE
                or keyEvent.isKeyDown(VK_SHIFT) or keyEvent.isKeyDown(VK_CONTROL)
                or keyEvent.isKeyDown(VK_MENU)):
            cbTS.skipSpaceDeadline = 0.0
            return False
        return True

    def commitSingleCandidate(self, cbTS, RCinTable, commitStr):
        self.addIntelligentSelectCount(cbTS, cbTS.compositionChar, commitStr)
        cbTS.lastCommitString = commitStr
        self.setOutputString(cbTS, RCinTable, commitStr)
        if cbTS.showPhrase and not cbTS.selcandmode:
            cbTS.phrasemode = True
        self.resetComposition(cbTS)

    def compositionHeaderText(self, cbTS):
        compositionChar = getattr(cbTS, 'compositionChar', '')
        if not compositionChar:
            return ''

        if getattr(cbTS, 'imeDirName', '') == "chedayi":
            dayiSymbolChar = getattr(cbTS, 'DayiSymbolChar', '')
            if getattr(cbTS, 'dayisymbolsmode', False) and compositionChar == dayiSymbolChar:
                return getattr(cbTS, 'DayiSymbolString', compositionChar)

        text = ''
        cin = getattr(cbTS, 'cin', None)
        for cStr in compositionChar:
            if cin is not None and cin.isInKeyName(cStr):
                text += cin.getKeyName(cStr)
            elif getattr(cbTS, 'supportWildcard', False) and getattr(cbTS, 'selWildcardChar', '') == "*" and cStr == "*":
                text += "＊"
            else:
                text += cStr
        return text

    def isCompositionCharPrefix(self, cbTS):
        compositionChar = getattr(cbTS, 'compositionChar', '')
        if not compositionChar:
            return False

        cin = getattr(cbTS, 'cin', None)
        if cin is None:
            return True

        return cin.isCharDefPrefix(compositionChar)

    def shouldKeepNoCandidateMessageInCandidateWindow(self, cbTS):
        return cbTS.imeDirName in ("chedayi", "checj", "cheliu") and not self.isCompositionCharPrefix(cbTS)

    def shouldRestartNoCandidateComposition(self, cbTS, charStrLow, keyEvent):
        if getattr(cbTS, 'imeDirName', '') not in ("chedayi", "checj", "cheliu"):
            return False
        compositionChar = getattr(cbTS, 'compositionChar', '')
        if not compositionChar:
            return False
        wildcardChar = getattr(cbTS, 'selWildcardChar', '')
        if getattr(cbTS, 'supportWildcard', False) and wildcardChar and wildcardChar in compositionChar:
            return False
        if self.isCompositionCharPrefix(cbTS):
            return False

        if (
            not cbTS.closemenu or cbTS.multifunctionmode or cbTS.ctrlsymbolsmode or
            cbTS.dayisymbolsmode or cbTS.selcandmode or cbTS.tempEnglishMode or cbTS.phrasemode
        ):
            return False
        if keyEvent.isKeyDown(VK_CONTROL) or keyEvent.isKeyDown(VK_MENU) or keyEvent.isKeyDown(VK_SHIFT):
            return False

        cin = getattr(cbTS, 'cin', None)
        return cin is not None and cin.isInKeyName(charStrLow)

    def setNoCandidateMessageInCandidateWindow(self, cbTS, confirmed=False):
        cbTS.currentReply["candidateMessage"] = "查無組字"
        cbTS.currentReply["candidatePageInfo"] = ""
        if (
            not confirmed and
            getattr(cbTS.cfg, 'candidateMessageBehavior', 'progressive') == 'progressive'
        ):
            cbTS.currentReply["candidateMessageStyle"] = "dot"
        else:
            cbTS.currentReply.pop("candidateMessageStyle", None)
        cbTS.isShowCandidates = True

    def getKeyState(self, keyCode):
        # 用已快取的 windll.user32（與 isPressed 一致），避免每次呼叫重新載入 User32.dll
        return windll.user32.GetKeyState(keyCode)

    # https://docs.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getasynckeystate
    # 當 keyCode 對應的按鍵、曾被按下觸發過，GetAsyncKeyState() 的回傳值會 >= 1
    def isPressed(self, keyCode):
        return windll.user32.GetAsyncKeyState(keyCode) >= 1

    # 放開的 Shift 是不是 sideVk（VK_LSHIFT/VK_RSHIFT）那一邊。優先用按鍵事件的掃描碼
    # （左 0x2A、右 0x36）：以前只靠 isPressed()，放開時鍵已彈起，只剩 GetAsyncKeyState
    # 的「上次查詢後按過」位元，微軟文件說它不可靠——用左 Shift 打過大寫後，「只用左
    # Shift 切換」模式下按右 Shift 也會切換。掃描碼不是這兩個值（舊版 DLL 一律傳 0、
    # SendInput 模擬的按鍵）時退回原本的判斷
    def isShiftSide(self, keyEvent, sideVk):
        scanCode = getattr(keyEvent, 'scanCode', 0)
        if scanCode in (LEFT_SHIFT_SCAN_CODE, RIGHT_SHIFT_SCAN_CODE):
            return scanCode == (LEFT_SHIFT_SCAN_CODE if sideVk == VK_LSHIFT else RIGHT_SHIFT_SCAN_CODE)
        return self.isPressed(sideVk)

    # 組字編輯緩衝的實作集中在 compositionbuffer 模組；保留薄委派維持呼叫端 API
    def setCompositionBufferString(self, cbTS, compositionString, removeStringLength):
        compositionbuffer.insertString(cbTS, compositionString, removeStringLength)

    def setCompositionBufferChar(self, cbTS, compositionType, compositionChar, compositionCursor):
        compositionbuffer.recordChar(cbTS, compositionType, compositionChar, compositionCursor)

    def removeCompositionBufferString(self, cbTS, removeStringLength, removeBefore):
        compositionbuffer.removeString(cbTS, removeStringLength, removeBefore)

    def setOutputString(self, cbTS, RCinTable, commitStr):
        # 如果使用萬用字元解碼
        if cbTS.isWildcardChardefs:
            if not cbTS.client.isUiLess:
                cbTS.isShowMessage = True
                cbTS.showMessageOnKeyUp = True
                cbTS.onKeyUpMessage = cbTS.cin.getCharEncode(commitStr)
            cbTS.wildcardcandidates = []
            cbTS.wildcardpagecandidates = []
            cbTS.isWildcardChardefs = False

        if cbTS.imeReverseLookup:
            if RCinTable.cin is not None:
                message = RCinTable.cin.getCharEncode(commitStr)
                if message != '查無字根...' and not cbTS.client.isUiLess:
                    cbTS.isShowMessage = True
                    if not cbTS.client.isMetroApp:
                        cbTS.showMessageOnKeyUp = True
                        cbTS.onKeyUpMessage = message
                    else:
                        cbTS.showMessage(message)
            else:
                if not cbTS.client.isUiLess:
                    cbTS.isShowMessage = True
                    cbTS.showMessageOnKeyUp = True
                    if getattr(RCinTable, 'fileNotExist', cbTS.RCinFileNotExist):
                        cbTS.onKeyUpMessage = "反查字根碼表檔案不存在！"
                    else:
                        cbTS.onKeyUpMessage = "反查字根碼表尚在載入中！"

        if cbTS.homophoneQuery and cbTS.isHomophoneChardefs:
            cbTS.isHomophoneChardefs = False
            if not cbTS.client.isUiLess:
                cbTS.isShowMessage = True
                cbTS.showMessageOnKeyUp = True
                cbTS.onKeyUpMessage = cbTS.cin.getCharEncode(commitStr)

        if not cbTS.compositionBufferMode:
            cbTS.setCommitString(commitStr)
        else:
            RemoveStringLength = 0
            if not cbTS.selcandmode:
                if cbTS.menusymbolsmode:
                    RemoveStringLength = len(cbTS.compositionChar) - 1
                    cbTS.menusymbolsmode = False
                elif cbTS.dayisymbolsmode:
                    RemoveStringLength = self.calcRemoveStringLength(cbTS) - 1
                else:
                    RemoveStringLength = self.calcRemoveStringLength(cbTS)
            else:
                self.removeCompositionBufferString(cbTS, 1, False if cbTS.compositionBufferCursor < len(cbTS.compositionBufferString) else True)
            self.setCompositionBufferString(cbTS, commitStr, RemoveStringLength)
            if not cbTS.selcandmode:
                strLength = len(commitStr)
                if strLength > 1:
                    for cStr in commitStr:
                        strLength -= 1
                        if cbTS.compositionBufferType == "msymbols":
                            cChar = cbTS.compositionChar[commitStr.index(cStr)] if cbTS.compositionChar[0] != "`" else cbTS.compositionChar[commitStr.index(cStr) + 1]
                            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cChar, cbTS.compositionBufferCursor - strLength)
                        else:
                            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cbTS.compositionChar, cbTS.compositionBufferCursor - strLength)
                else:
                    self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cbTS.compositionChar, cbTS.compositionBufferCursor)

    def setOutputFSymbols(self, cbTS, charStr):
        if cbTS.homophoneQuery and cbTS.homophonemode:
            self.resetHomophoneMode(cbTS)

        cbTS.compositionBufferType = "fsymbols"
        if cbTS.compositionBufferMode and cbTS.directShowCand and cbTS.directOutFSymbols and cbTS.fullsymbolsmode:
            self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cbTS.compositionChar, cbTS.compositionBufferCursor)
            self.resetComposition(cbTS)

        RemoveStringLength = 0
        if cbTS.compositionBufferMode:
            if not cbTS.compositionChar == '':
                RemoveStringLength = self.calcRemoveStringLength(cbTS)

        cbTS.compositionChar = charStr
        fullShapeSymbolsList = cbTS.fsymbols.getCharDef(cbTS.compositionChar)

        if cbTS.compositionBufferMode:
            self.setCompositionBufferString(cbTS, fullShapeSymbolsList[0], RemoveStringLength)
            if not cbTS.directShowCand:
                self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cbTS.compositionChar, cbTS.compositionBufferCursor)
                self.resetComposition(cbTS)
        else:
            commitStr = cbTS.compositionString

            if cbTS.directOutFSymbols and cbTS.fullsymbolsmode:
                cbTS.setCommitString(commitStr)
                cbTS.keepComposition = True
                cbTS.keepType = "fullShapeSymbols"

            cbTS.compositionChar = charStr
            cbTS.setCompositionString(fullShapeSymbolsList[0])
            cbTS.setCompositionCursor(len(cbTS.compositionString))
        cbTS.fullsymbolsmode = True

    def calcRemoveStringLength(self, cbTS):
        RemoveStringLength = 0
        if not cbTS.compositionChar == '':
            if cbTS.menusymbolsmode:
                if cbTS.msymbols.isInCharDef(cbTS.compositionChar[1:]):
                    RemoveStringLength = len(cbTS.msymbols.getCharDef(cbTS.compositionChar[1:])[0])
            else:
                for char in cbTS.compositionChar:
                    if cbTS.cin.isInKeyName(char):
                        RemoveStringLength += len(cbTS.cin.getKeyName(char))
                    else:
                        RemoveStringLength += 1
        return RemoveStringLength

    def moveCursorInBrackets(self, cbTS):
        bracketStr = cbTS.compositionBufferString[cbTS.compositionBufferCursor - 2] + cbTS.compositionBufferString[cbTS.compositionBufferCursor - 1]
        if bracketStr in cbTS.bracketSymbolList and cbTS.compositionChar != "":
            strLength = len(bracketStr)
            if cbTS.compositionBufferType == "msymbols" and cbTS.compositionChar[0] == "`":
                compChar = cbTS.compositionChar[1:]
            else:
                compChar = cbTS.compositionChar
            if ((cbTS.cin.isInCharDef(cbTS.compositionChar) and bracketStr in cbTS.cin.getCharDef(cbTS.compositionChar)) or
                (cbTS.msymbols.isInCharDef(compChar) and bracketStr in cbTS.msymbols.getCharDef(compChar))):
                for bStr in bracketStr:
                    strLength -= 1
                    if cbTS.compositionBufferType == "msymbols":
                        cChar = cbTS.compositionChar[bracketStr.index(bStr)] if cbTS.compositionChar[0] != "`" else cbTS.compositionChar[bracketStr.index(bStr) + 1]
                        self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, cChar, cbTS.compositionBufferCursor - strLength)
                    else:
                        self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, compChar, cbTS.compositionBufferCursor - strLength)
            else:
                self.setCompositionBufferChar(cbTS, cbTS.compositionBufferType, compChar, cbTS.compositionBufferCursor)
            cbTS.compositionBufferCursor -= 1
            cbTS.setCompositionCursor(cbTS.compositionBufferCursor)
            self.resetComposition(cbTS)
        elif bracketStr in cbTS.bracketSymbolList and cbTS.compositionBufferType == "fsymbols":
            cbTS.compositionBufferCursor -= 1
            cbTS.setCompositionCursor(cbTS.compositionBufferCursor)
            self.resetComposition(cbTS)


    ################################################################
    # config 相關
    ################################################################
    # 初始化 CinBase 輸入法引擎
    def initCinBaseContext(self, cbTS):
        cfg = cbTS.cfg # 所有 TextService 共享一份設定物件

        if not cbTS.initCinBaseState:
            # 預設英數 or 中文模式
            cbTS.langMode = ENGLISH_MODE if cfg.defaultEnglish else CHINESE_MODE

            # 預設全形 or 半形
            cbTS.shapeMode = FULLSHAPE_MODE if cfg.defaultFullSpace else HALFSHAPE_MODE

            self.updateLangButtons(cbTS)

        # 所有 CheCJTextService 共享一份輸入法碼表
        cbTS.selCinType = cfg.selCinType

        if hasattr(cbTS, 'swkb'):
            del cbTS.swkb
        if hasattr(cbTS, 'symbols'):
            del cbTS.symbols
        if hasattr(cbTS, 'fsymbols'):
            del cbTS.fsymbols
        if hasattr(cbTS, 'flangs'):
            del cbTS.flangs
        if hasattr(cbTS, 'userphrase'):
            del cbTS.userphrase
        if hasattr(cbTS, 'msymbols'):
            del cbTS.msymbols
        if hasattr(cbTS, 'extendtable'):
            del cbTS.extendtable
        if hasattr(cbTS, 'dsymbols'):
            del cbTS.dsymbols

        self.applyConfig(cbTS) # 套用其餘的使用者設定

        # 上面已刪掉舊表格，這裡每個都必須重新給值：以前任一檔解析失敗（例如
        # ANSI 編碼的 symbols.dat）就中斷，後面的表格全都不存在，之後每個用到
        # 它們的按鍵都丟 AttributeError
        cbTS.swkb = self.loadDataFile(cfg, "swkb.dat", swkb)
        cbTS.symbols = self.loadDataFile(cfg, "symbols.dat", symbols)
        cbTS.fsymbols = self.loadDataFile(cfg, "fsymbols.dat", fsymbols)
        cbTS.flangs = self.loadDataFile(cfg, "flangs.dat", flangs)
        cbTS.userphrase = self.loadDataFile(cfg, "userphrase.dat", userphrase)
        # 排除聯想字詞（內建詞庫裡不想看到的詞，如人名）；語法與詞庫相同
        cbTS.excludephrase = self.loadDataFile(cfg, "excludephrase.dat", userphrase)
        cbTS.msymbols = self.loadDataFile(cfg, "msymbols.json", msymbols, empty="{}")
        cbTS.extendtable = self.loadDataFile(cfg, "extendtable.dat", extendtable)

        if cbTS.useDayiSymbols:
            cbTS.dsymbols = self.loadDataFile(cfg, "dsymbols.json", dsymbols, empty="{}")

        if not PhraseData.phrase and not PhraseData.loading:
            loadPhraseData = LoadPhraseData(cbTS, PhraseData)
            loadPhraseData.start()

        cbTS.initCinBaseState = True


    def loadDataFile(self, cfg, name, parser, empty=""):
        """解析使用者資料夾的 name，失敗就改用內建的那份，都失敗則給空表格。"""
        for datadir in (cfg.getConfigDir(), cfg.getDataDir()):
            path = os.path.join(datadir, name)
            if os.path.exists(path):
                try:
                    return parser(readDataText(path))
                except Exception:
                    pass
        return parser(io.StringIO(empty))


    def customizeCandidateUI(self, cbTS, force=False):
        cfg = cbTS.cfg # 所有 TextService 共享一份設定物件
        ui_args = {
            "candFontSize": cfg.fontSize,
            "candFontName": 'Microsoft JhengHei',
            "candPerRow": cbTS.candPerRow,
            "candUseCursor": cfg.cursorCandList,
            "candidateLayout": getattr(cfg, 'candidateLayout', 'horizontal'),
            "candidatePerRow": getattr(cfg, 'candidatePerRow', 6),
            "candidateEdgeAvoidance": getattr(cfg, 'candidateEdgeAvoidance', True),
            "candidatePositionMode": getattr(cfg, 'candidatePositionMode', 0),
            "candidateOpacity": getattr(cfg, 'candidateOpacity', 100),
            "candidateTheme": resolveCandidateTheme(cfg),
            "candidateKeyStyle": getattr(cfg, 'candidateKeyStyle', 'word-first'),
            "candidateHeaderStyle": getattr(cfg, 'candidateHeaderStyle', 'accent'),
            "candidateMessageStyle": getattr(cfg, 'candidateMessageStyle', 'badge'),
            "candidateColors": candidateColorsForTheme(cfg),
            "candidateStyle": getattr(cfg, 'candidateStyle', {}),
            "candidateStableWidth": getattr(cfg, 'candidateStableWidth', False),
            "candidateMinWidth": getattr(cfg, 'candidateMinWidth', 0),
            "candidateWrapToMaxWidth": getattr(cfg, 'candidateWrapToMaxWidth', True),
            "candidateMaxWidth": getattr(cfg, 'candidateMaxWidth', 320),
        }
        if not force and getattr(cbTS, '_lastCandidateUIArgs', None) == ui_args:
            return
        cbTS._lastCandidateUIArgs = copy.deepcopy(ui_args)
        cbTS.customizeUI(**ui_args)

    @staticmethod
    def maxCandPerPage(imeDirName):
        return pager.maxCandPerPage(imeDirName)

    def applyConfig(self, cbTS):
        cfg = cbTS.cfg # 所有 TextService 共享一份設定物件
        cbTS.configVersion = cfg.getVersion()

        # 每列顯示幾個候選字
        if getattr(cfg, 'candidateLayout', 'horizontal') == 'vertical':
            cbTS.candPerRow = 1
        else:
            cbTS.candPerRow = getattr(cfg, 'candidatePerRow', 6)

        # 如果程式為 UiLess 模式就取代設定
        if cbTS.client.isUiLess:
            cbTS.candPerRow = 1

        # 每頁顯示幾個候選字
        cbTS.candPerPage = cfg.candPerPage
        if getattr(cfg, 'candidateLayout', 'horizontal') == 'horizontal':
            cbTS.candPerPage = cbTS.candPerRow
        # 每頁候選數不可超過選字鍵數，否則多出來的候選沒有鍵可選，
        # C++ 端也會以超出選字鍵長度的索引取鍵字元
        cbTS.candPerPage = pager.clampCandPerPage(cbTS.candPerPage, cbTS.imeDirName)

        # 設定 UI 外觀
        self.customizeCandidateUI(cbTS, force=True)

        # 設定選字按鍵 (123456..., asdf.... 等)
        # if cbTS.cin.getSelection():
        #     cbTS.setSelKeys(cbTS.cin.getSelection())

        # 押住 Shift 輸出英文時預設小寫?
        cbTS.outputSmallLetterWithShift = cfg.outputSmallLetterWithShift

        # 使用空白鍵作為候選清單換頁鍵?
        cbTS.switchPageWithSpace = cfg.switchPageWithSpace

        # Shift + 空白鍵切換全形/半形?（建立時還沒啟用，不會宣告）
        self.updateShiftSpaceKey(cbTS)

        # Shift 輸入全形標點?
        cbTS.fullShapeSymbols = cfg.fullShapeSymbols

        # 直接輸出全形標點首個候選符號?
        cbTS.directOutFSymbols = cfg.directOutFSymbols

        # Shift 快速輸入符號?
        cbTS.easySymbolsWithShift = cfg.easySymbolsWithShift

        # 輸出字串後顯示聯想字詞?
        cbTS.showPhrase = cfg.showPhrase

        # 優先以聯想字詞排序候選清單?
        cbTS.sortByPhrase = cfg.sortByPhrase

        # 智慧選字?（純上下文預測：在同一個前一字之後選過的字才排到前面，沒有前一字
        # 紀錄時維持碼表順序，不依全域選字次數重排。近期選字優先只在這些字之間比先後；
        # 關掉前一字上下文就不再重排，但仍會記錄選字。見 cin.sortByCount）
        cbTS.intelligentSelect = getattr(cfg, 'intelligentSelect', True)
        cbTS.intelligentSelectRecent = getattr(cfg, 'intelligentSelectRecent', True)
        cbTS.intelligentSelectContext = getattr(cfg, 'intelligentSelectContext', True)
        cbTS.intelligentSelectFrequency = getattr(cfg, 'intelligentSelectFrequency', False)

        # 隱藏組字串 (打字根時不在欄位顯示字根，選字後才 commit)?
        cbTS.hideComposition = getattr(cfg, 'hideComposition', False)
        cbTS.hideCompositionLabel = getattr(cfg, 'hideCompositionLabel', '')
        cbTS.imeDisplayName = getattr(cfg, 'imeDisplayName', '')

        # 系統匣模式圖示的提示寫出上面的顯示名稱，要在它之後更新：以前排在前面，
        # 啟用中改了名稱，提示要等到下次切換中英、全半形才換
        self.updateLangButtons(cbTS)

        # 拆錯字碼時發出警告嗶聲提示?
        cbTS.playSoundWhenNonCand  = cfg.playSoundWhenNonCand 

        # 直接顯示候選字清單 (不須按空白鍵)?
        cbTS.directShowCand = cfg.directShowCand

        # 只有一個候選字時自動送出?
        cbTS.autoCommitSingleCandidate = getattr(cfg, 'autoCommitSingleCandidate', False)

        # 標點符號自動確認輸入?
        cbTS.directCommitSymbol = cfg.directCommitSymbol

        # 允許內建符號輸入方式連續輸入?
        cbTS.directOutMSymbols = cfg.directOutMSymbols

        # 支援以萬用字元代替組字字根?
        cbTS.supportWildcard = cfg.supportWildcard

        # 使用的萬用字元?
        # 只有 0（z）與 1（*）；以前其他值讓 selWildcardChar 從未設定，打字時 AttributeError
        cbTS.selWildcardChar = '*' if cfg.selWildcardType == 1 else 'z'

        # 最大候選字個數?
        cbTS.candMaxItems = cfg.candMaxItems

        # 啟用組字編輯模式?
        cbTS.compositionBufferMode = cfg.compositionBufferMode

        # 自動移動組字游標至括號中間?
        cbTS.autoMoveCursorInBrackets = cfg.autoMoveCursorInBrackets

        # 反查輸入法字根
        cbTS.imeReverseLookup = cfg.imeReverseLookup
        cbTS.selRCinType = cfg.selRCinType

        # 同音字查詢
        cbTS.homophoneQuery = cfg.homophoneQuery
        cbTS.selHCinType = cfg.selHCinType

        # 載入碼表時忽略 Unicode 私用區?
        cbTS.ignorePrivateUseArea = cfg.ignorePrivateUseArea

        # 擴充碼表?
        cbTS.userExtendTable = cfg.userExtendTable
        cbTS.reLoadTable = cfg.reLoadTable
        cbTS.priorityExtendTable = cfg.priorityExtendTable

        if cbTS.imeDirName == "chedayi":
            cbTS.selDayiSymbolCharType = cfg.selDayiSymbolCharType


    # 共用的碼表是否和這個實例的設定不同（只看已載入、沒在載入、也不是剛載入失敗的表）
    def sharedTablesDisagree(self, cbTS, CinTable, RCinTable, HCinTable):
        cfg = cbTS.cfg
        if (CinTable.curCinType is not None and not CinTable.loading
                and not tableLoadRecentlyFailed(CinTable)):
            if (CinTable.curCinType != tableIndex(cfg.selCinType, len(cbTS.cinFileList))
                    or CinTable.ignorePrivateUseArea != cfg.ignorePrivateUseArea
                    or CinTable.userExtendTable != cfg.userExtendTable
                    or (cfg.userExtendTable and CinTable.priorityExtendTable != cfg.priorityExtendTable)):
                return True
        for table, enabled, selected, fileList in (
                (RCinTable, cfg.imeReverseLookup, cfg.selRCinType, RCIN_FILE_LIST),
                (HCinTable, cfg.homophoneQuery, cfg.selHCinType, self.hcinFileList)):
            if (enabled and table.curCinType is not None and not table.loading
                    and not tableLoadRecentlyFailed(table)
                    and table.curCinType != tableIndex(selected, len(fileList))):
                return True
        return False

    # 檢查設定檔是否有被更改，是否需要套用新設定
    def checkConfigChange(self, cbTS, CinTable, RCinTable, HCinTable):
        cfg = cbTS.cfg # 每個實例各有一份設定副本（ime_base 以 deepcopy 建立）
        # 每份副本各自最多每 3 秒才重讀一次 config.json。共用碼表和這份副本不一致，
        # 多半是別的實例已依新設定換了碼表、這份還沒重讀：先不節流地重讀再判斷。
        # 以前這時會把碼表換回舊的，幾個實例輪流把碼表換來換去、重載好幾次
        if self.sharedTablesDisagree(cbTS, CinTable, RCinTable, HCinTable):
            cfg._lastUpdateTime = 0.0
        cfg.update() # 更新設定檔狀態
        reLoadCinTable = False
        updateExtendTable = False
        # 超出範圍的索引實際載入的是 0 號碼表，比較時要用同樣的值，否則每個實例
        # （每個新開的應用程式）都判定「碼表不符」而重新解析一次
        selCinType = tableIndex(cfg.selCinType, len(cbTS.cinFileList))
        selRCinType = tableIndex(cfg.selRCinType, len(RCIN_FILE_LIST))
        selHCinType = tableIndex(cfg.selHCinType, len(self.hcinFileList))

        if hasattr(cbTS, 'cin'):
            if hasattr(cbTS.cin, 'cincount'):
                cbTS.cin.saveCountFile()

        # 如果有更換輸入法碼表，就重新載入碼表資料
        # （剛載入失敗就先別重試：失敗時下面的條件都還成立，每個請求都會再開一次）
        if not CinTable.loading and not tableLoadRecentlyFailed(CinTable):
            if not CinTable.curCinType == selCinType:
                reLoadCinTable = True

            if not CinTable.ignorePrivateUseArea == cfg.ignorePrivateUseArea:
                reLoadCinTable = True

            if cfg.reLoadTable:
                updateExtendTable = True
                reLoadCinTable = True
                cfg.reLoadTable = False
                cfg.save()

            if not CinTable.userExtendTable == cfg.userExtendTable:
                updateExtendTable = True
                reLoadCinTable = True

            if not CinTable.priorityExtendTable == cfg.priorityExtendTable:
                if cfg.userExtendTable:
                    reLoadCinTable = True

        if cfg.imeReverseLookup or cbTS.imeReverseLookup:
            # 載入反查輸入法碼表
            if not RCinTable.loading and not CinTable.loading and not tableLoadRecentlyFailed(RCinTable):
                if not RCinTable.curCinType == selRCinType or RCinTable.cin is None:
                    loadRCinFile = LoadRCinTable(cbTS, RCinTable)
                    loadRCinFile.start()

        if cfg.homophoneQuery or cbTS.homophoneQuery:
            # 載入同音字碼表
            if not HCinTable.loading and not CinTable.loading and not tableLoadRecentlyFailed(HCinTable):
                if not HCinTable.curCinType == selHCinType or HCinTable.cin is None:
                    loadHCinFile = LoadHCinTable(cbTS, HCinTable)
                    loadHCinFile.start()

        # 比較我們先前存的版本號碼，和目前設定檔的版本號
        if cfg.isFullReloadNeeded(cbTS.configVersion):
            # 資料改變需整個 reload，重建一個新的 checj context
            self.initCinBaseContext(cbTS)
        elif cfg.isConfigChanged(cbTS.configVersion):
            # 只有偵測到設定檔變更，需要套用新設定
            self.applyConfig(cbTS)

        if reLoadCinTable or updateExtendTable:
            if updateExtendTable:
                # 這裡在每個請求處理前執行，丟例外就是該請求失敗、C++ 端重置管道
                cbTS.extendtable = self.loadDataFile(cfg, "extendtable.dat", extendtable)
            if reLoadCinTable:
                cbTS.reLoadCinTable = True
            loadCinFile = LoadCinTable(cbTS, CinTable)
            loadCinFile.start()
        else:
            # cbTS.cin 可能不存在：在碼表載入期間建立的實例不會被 LoadCinTable
            # 回填（它只設定啟動載入的那個實例）。這裡必須用 getattr，否則
            # AttributeError 會讓每個請求在進入處理前就失敗，該實例永久失效
            if not getattr(cbTS, 'cin', None) == CinTable.cin:
                cbTS.cin = CinTable.cin

        if DEBUG_MODE:
            if not cbTS.debugLog == cbTS.debug.debugLog:
                if not CinTable.loading and (not cbTS.imeReverseLookup or not RCinTable.loading) and (not cbTS.homophoneQuery or not HCinTable.loading):
                    cbTS.debug.saveDebugLog(cbTS.debugLog)


CinBase = CinBase()

class PhraseData:
    loading = False
    def __init__(self):
        self.phrase = None
PhraseData = PhraseData()


class LoadPhraseData(threading.Thread):
    def __init__(self, cbTS, PhraseData):
        threading.Thread.__init__(self)
        self.cbTS = cbTS
        self.PhraseData = PhraseData

    def run(self):
        self.PhraseData.loading = True
        try:
            cfg = self.cbTS.cfg
            datadirs = (cfg.getConfigDir(), cfg.getDataDir())

            if hasattr(self.PhraseData.phrase, '__del__'):
                self.PhraseData.phrase.__del__()

            self.PhraseData.phrase = None

            phrasePath = cfg.findFile(datadirs, "phrase.json")
            with io.open(phrasePath, 'r', encoding='utf8') as fs:
                self.PhraseData.phrase = phrase(fs)
        except Exception:
            pass
        finally:
            self.PhraseData.loading = False


class LoadCinTable(threading.Thread):
    def __init__(self, cbTS, CinTable):
        threading.Thread.__init__(self)
        self.cbTS = cbTS
        self.CinTable = CinTable

    def run(self):
        if DEBUG_MODE:
            self.cbTS.debug.setStartTimer("LoadCinTable")

        self.CinTable.loading = True
        selCinFile = None
        cbTS = self.cbTS
        cfg = cbTS.cfg
        try:
            cfg.selCinType = tableIndex(cfg.selCinType, len(cbTS.cinFileList))
            selCinFile = cbTS.cinFileList[cfg.selCinType]
            jsonPath = os.path.join(cbTS.jsondir, selCinFile)

            current = getattr(cbTS, 'cin', None)
            if cbTS.reLoadCinTable or current is None:
                cbTS.reLoadCinTable = False
                # 先解析新碼表，成功才換掉舊的：以前先清掉舊表再讀檔，讀檔失敗後
                # cbTS.cin 是 None，下一次重載呼叫 None.__del__() 就丟例外，
                # 這個實例再也載不回碼表，使用者只看到「正在載入輸入法碼表」
                try:
                    with io.open(jsonPath, 'r', encoding='utf8') as fs:
                        newCin = Cin(fs, cbTS.imeDirName, cbTS.ignorePrivateUseArea)
                except Exception:
                    self.CinTable.lastLoadFailure = time.time()
                    # lastLoadFailure 只是重試節流，每次重試都會覆寫；這個旗標一直
                    # 留到真的載入成功為止，onKeyDown 靠它分辨「載入中」與「載入失敗」
                    self.CinTable.loadFailed = True
                    if current is None:
                        cbTS.cin = self.CinTable.cin   # 還有別的實例載好的表就先用
                    raise

                # 實例與共用的通常是同一個物件，只關閉一次（__del__ 會寫出選字次數）
                for old in {id(table): table for table in (current, self.CinTable.cin) if table is not None}.values():
                    old.__del__()
                cbTS.cin = newCin
                self.CinTable.cin = newCin
                self.CinTable.curCinType = cfg.selCinType
                self.CinTable.lastLoadFailure = 0.0
                self.CinTable.loadFailed = False

            if not hasattr(cbTS, 'extendtable'):
                cbTS.extendtable = CinBase.loadDataFile(cfg, "extendtable.dat", extendtable)
            cbTS.cin.updateCinTable(cfg.userExtendTable, cfg.priorityExtendTable, cbTS.extendtable, cfg.ignorePrivateUseArea)
            self.CinTable.userExtendTable = cfg.userExtendTable
            self.CinTable.priorityExtendTable = cfg.priorityExtendTable
            self.CinTable.ignorePrivateUseArea = cfg.ignorePrivateUseArea
        except Exception:
            pass
        finally:
            self.CinTable.loading = False

        if DEBUG_MODE and selCinFile:
            self.cbTS.debug.setEndTimer("LoadCinTable")
            self.cbTS.debugLog[time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()) + " [C]"] = self.cbTS.debug.info['brand'] + ":「" + self.cbTS.debug.jsonNameDict[selCinFile] + "」碼表載入時間約為 " + self.cbTS.debug.getDurationTime("LoadCinTable") + " 秒"


class LoadRCinTable(threading.Thread):
    def __init__(self, cbTS, RCinTable):
        threading.Thread.__init__(self)
        self.cbTS = cbTS
        self.RCinTable = RCinTable
        self.rcinFileList = RCIN_FILE_LIST

    def run(self):
        if DEBUG_MODE:
            self.cbTS.debug.setStartTimer("LoadRCinTable")

        self.RCinTable.loading = True
        selCinFile = None
        cfg = self.cbTS.cfg
        try:
            cfg.selRCinType = tableIndex(cfg.selRCinType, len(self.rcinFileList))
            selCinFile = self.rcinFileList[cfg.selRCinType]
            jsonPath = os.path.join(self.cbTS.jsondir, selCinFile)

            if self.RCinTable.cin is not None and hasattr(self.RCinTable.cin, '__del__'):
                self.RCinTable.cin.__del__()

            self.RCinTable.cin = None
            # 記錄在共用的表格物件上，所有實例都看得到（以前只設在觸發載入的實例）
            self.RCinTable.fileNotExist = not os.path.exists(jsonPath)
            if self.RCinTable.fileNotExist:
                # 預設安裝只附大易/倉頡系列碼表；缺檔時不要每個請求都再試一次
                self.RCinTable.lastLoadFailure = time.time()
            else:
                try:
                    with io.open(jsonPath, 'r', encoding='utf8') as fs:
                        self.RCinTable.cin = RCin(fs, self.cbTS.imeDirName)
                except Exception:
                    self.RCinTable.lastLoadFailure = time.time()
                    raise
            self.RCinTable.curCinType = cfg.selRCinType
        except Exception:
            pass
        finally:
            self.cbTS.RCinFileNotExist = getattr(self.RCinTable, 'fileNotExist', False)
            self.RCinTable.loading = False

        if DEBUG_MODE and selCinFile:
            self.cbTS.debug.setEndTimer("LoadRCinTable")
            self.cbTS.debugLog[time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()) + " [R]"] = self.cbTS.debug.info['brand'] + ":「" + self.cbTS.debug.jsonNameDict[selCinFile] + "」反查碼表載入時間約為 " + self.cbTS.debug.getDurationTime("LoadRCinTable") + " 秒"


class LoadHCinTable(threading.Thread):
    def __init__(self, cbTS, HCinTable):
        threading.Thread.__init__(self)
        self.cbTS = cbTS
        self.HCinTable = HCinTable

    def run(self):
        if DEBUG_MODE:
            self.cbTS.debug.setStartTimer("LoadHCinTable")

        self.HCinTable.loading = True
        selCinFile = None
        cfg = self.cbTS.cfg
        try:
            cfg.selHCinType = tableIndex(cfg.selHCinType, len(CinBase.hcinFileList))
            selCinFile = CinBase.hcinFileList[cfg.selHCinType]
            jsonPath = os.path.join(self.cbTS.jsondir, selCinFile)

            if self.HCinTable.cin is not None and hasattr(self.HCinTable.cin, '__del__'):
                self.HCinTable.cin.__del__()

            self.HCinTable.cin = None
            self.HCinTable.fileNotExist = not os.path.exists(jsonPath)
            try:
                with io.open(jsonPath, 'r', encoding='utf8') as fs:
                    self.HCinTable.cin = HCin(fs, self.cbTS.imeDirName)
            except Exception:
                # 缺檔或損毀：記下時間，checkConfigChange 過一陣子才重試
                self.HCinTable.lastLoadFailure = time.time()
            self.HCinTable.curCinType = cfg.selHCinType
        except Exception:
            pass
        finally:
            self.HCinTable.loading = False

        if DEBUG_MODE and selCinFile:
            self.cbTS.debug.setEndTimer("LoadHCinTable")
            self.cbTS.debugLog[time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()) + " [H]"] = self.cbTS.debug.info['brand'] + ":「" + self.cbTS.debug.jsonNameDict[selCinFile] + "」同音字碼表載入時間約為 " + self.cbTS.debug.getDurationTime("LoadHCinTable") + " 秒"
