# WIME

[![Build](https://github.com/omni624562/WIME/actions/workflows/ci.yaml/badge.svg?branch=master)](https://github.com/omni624562/WIME/actions/workflows/ci.yaml?query=branch%3Amaster)
[![Latest tag](https://img.shields.io/github/v/tag/omni624562/WIME?sort=date&label=latest)](https://github.com/omni624562/WIME/tags)

## 使用者看這裡

WIME 是 Windows 10／11 的繁體中文輸入法，包含**大易**、**新酷音**（注音）、**酷倉**（倉頡），以及查大易字根用的**注音**（送出字後提示大易字根）。

**安裝**
1. 到 [Releases](https://github.com/omni624562/WIME/releases) 下載最新的 `WIME-…-dayi-chewing-checj-setup.exe` 並執行（需要系統管理員權限）。已安裝舊版時直接執行即可升級。
2. 安裝檔沒有數位簽章，Windows 可能顯示「Windows 已保護您的電腦」：按「其他資訊」→「仍要執行」。
3. 裝好後按 <kbd>Win</kbd>+<kbd>空白鍵</kbd>，切換到名稱有「(WIME)」的輸入法，例如「大易輸入法 (WIME)」。清單裡沒有的話，到「設定 → 時間與語言 → 語言與地區 → 中文（台灣）→ 語言選項 → 新增鍵盤」加入。

**設定與資料**
- 各輸入法的設定在開始功能表的「WIME」資料夾裡，也可以從工作列的輸入法圖示打開。
- 設定與學過的詞存在 `%APPDATA%\PIME`。要搬到另一台電腦，在沒有使用輸入法時把整個資料夾複製過去即可。解除安裝不會刪除它。
- 升級後，已經開著的程式要重新開啟（或登出再登入）才會用到新版。

**遇到問題**

請到 [Issues](https://github.com/omni624562/WIME/issues) 回報，寫下 WIME 版本（設定頁上可看到，或在「設定 → 應用程式」的 WIME 項目裡）、Windows 版本、使用的輸入法，以及在哪個程式、按了哪些鍵。

以下是給開發者的說明（英文）。

Implement input methods easily for Windows via Text Services Framework:
*   LibIME contains a library which aims to be a simple wrapper for Windows Text Service Framework (TSF).
*   PIMETextService contains an backbone implementation of Windows text service for using libIME.
*   The input methods (Dayi, New Cangjie and New Chewing) and their settings tools are Rust programs in `cinbase-rs` (`wime-cinbase.exe`, `wime-config.exe`); the installed WIME contains no Python. The Python sources under `python/` remain the reference implementation the tests compare against (they run on the embedded `python/python3`).

All parts are licensed under GNU LGPL v2.1 license.

## Improvements in this fork

WIME is based on the original PIME project and includes the following fixes and performance improvements:

> Naming note: WIME is the public project name of this fork. Many low-level names intentionally remain PIME for compatibility, including `PIMETextService.dll`, `PIMELauncher.exe`, IPC prefixes, registry entries, and the default install/config paths.

For a detailed Traditional Chinese summary of the changes made after the project references were renamed from PIME to WIME, see [docs/WIME_CHANGES.md](docs/WIME_CHANGES.md).

**Modern candidate window**
*   Added a modern candidate window UI with a stable header/body layout. It is now the only candidate window: the classic window, its separate message popup, and the "use the new candidate window" setting were removed.
*   Moved Dayi/CIN composition roots into the candidate window header instead of the active input field.
*   Added configurable themes, selection-key styles, font size, minimum width, maximum-width wrapping, edge avoidance, and no-candidate message styles.
*   Reworked Dayi, New Chewing, and New Cangjie settings pages toward live preview / WYSIWYG configuration.
*   Fixed Chewing candidate-window behavior, config tab switching, and candidate commit flow regressions.

**Dayi smart selection**
*   Added conservative smart candidate ranking for Dayi based on recent selections and previous-character context.
*   Added persistence for learned ranking data with compatibility handling for older formats.
*   Added long-term-use safeguards for learned data size, write frequency, and candidate sorting cost.

**Installer**
*   The installer contains Dayi, New Chewing, New Cangjie and Phonetic only (the full build with PIME's Python input methods was removed):

        makensis installer\installer.nsi

*   The limited installer is Traditional-Chinese-focused and no longer packages Simplified Chinese output conversion, OpenCC data, Simplified status icons, Rime, Pinyin, or Quick.

**Bug fixes**
*   Fixed extra space inserted after character selection in cinbase-based input methods.
*   Fixed `[json.exception.type_error.302]` crash when backend response arrives before C++ timeout — all `ret["return"].get<bool>()` calls now use `ret.value("return", false)` to handle absent fields safely.
*   Fixed `updateCandidateList` crash when `showCandidates` field is absent in response JSON.

**Performance improvements**
*   Added `PYTHONUNBUFFERED=1` when spawning Python backends — eliminates 8 KB block-buffering delay that was the root cause of all input lag.
*   Added `flush=True` to all `print()` calls in `python/server.py` as a secondary safeguard.
*   Redirected debug/error prints in `server.py` from stdout to stderr, preventing protocol pollution.
*   `BackendManager::get_backend_input()` in PIMELauncher checks, spawns and registers a backend under one lock (spawning does not wait for the process, so this never blocked other clients); releasing the lock before spawning let simultaneous first connections start duplicate backends that restarted python.exe every second.
*   Increased pipe read buffer from 1 KB to 8 KB in PIMEClient to reduce syscall round-trips for large candidate-list responses.
*   Reduced `connectPipe` timeout from 30 s × 5 attempts to 3 s × 3 attempts to prevent UI freeze when PIMELauncher is unavailable.
*   Changed watchdog tick logging from `info!` to `debug!` level to reduce console noise.
*   Optimised `parse_backend_output()` in protocol.rs to use `strip_prefix`/`find` instead of `splitn().collect()`, avoiding heap allocation per message.

# Development

## Tool Requirements
*   [CMake](http://www.cmake.org/) >= 3.0
*   [Visual Studio 2022](https://visualstudio.microsoft.com/vs)
*   [Rust Toolchain](https://rustup.rs/) (Stable channel with `i686-pc-windows-msvc` target)
*   [git](http://windows.github.com/)

## How to Build
*   Get source from github.

        git clone https://github.com/omni624562/WIME.git
        cd WIME
        git submodule update --init

*   Ensure the 32-bit Rust target is installed:

        rustup target add i686-pc-windows-msvc

*   Use `build.bat` to build everything, or use the following CMake commands to generate Visual Studio project.

        cmake . -Bbuild -G "Visual Studio 17 2022" -A Win32
        cmake --build build --config Release

        # For 64-bit Text Service (Required for 64-bit apps)
        cmake . -Bbuild64 -G "Visual Studio 17 2022" -A x64
        cmake --build build64 --config Release --target PIMETextService

*   The generated installer will be in the `installer` folder after running `makensis`.

## TSF References
*   [Text Services Framework](http://msdn.microsoft.com/en-us/library/windows/desktop/ms629032%28v=vs.85%29.aspx)
*   [Guidelines and checklist for IME development (Windows Store apps)](http://msdn.microsoft.com/en-us/library/windows/apps/hh967425.aspx)
*   [Input Method Editors (Windows Store apps)](http://msdn.microsoft.com/en-us/library/windows/apps/hh967426.aspx)
*   [Third-party input method editors](http://msdn.microsoft.com/en-us/library/windows/desktop/hh848069%28v=vs.85%29.aspx)
*   [Strategies for App Communication between Windows 8 UI and Windows 8 Desktop](http://software.intel.com/en-us/articles/strategies-for-app-communication-between-windows-8-ui-and-windows-8-desktop)
*   [TSF Aware, Dictation, Windows Speech Recognition, and Text Services Framework. (blog)](http://blogs.msdn.com/b/tsfaware/?Redirected=true)
*   [Win32 and COM for Windows Store apps](http://msdn.microsoft.com/en-us/library/windows/apps/br205757.aspx)
*   [Input Method Editor (IME) sample supporting Windows 8](http://code.msdn.microsoft.com/windowsdesktop/Input-Method-Editor-IME-b1610980)

## Windows ACL (Access Control List) references
*   [The Windows Access Control Model Part 1](http://www.codeproject.com/Articles/10042/The-Windows-Access-Control-Model-Part-1#SID)
*   [The Windows Access Control Model: Part 2](http://www.codeproject.com/Articles/10200/The-Windows-Access-Control-Model-Part-2#SidFun)
*   [Windows 8 App Container Security Notes - Part 1](http://recxltd.blogspot.tw/2012/03/windows-8-app-container-security-notes.html)
*   [How AccessCheck Works](http://msdn.microsoft.com/en-us/library/windows/apps/aa446683.aspx)
*   [GetAppContainerNamedObjectPath function (enable accessing object outside app containers using ACL)](http://msdn.microsoft.com/en-us/library/windows/desktop/hh448493)
*   [Creating a DACL](http://msdn.microsoft.com/en-us/library/windows/apps/ms717798.aspx)

# Install
*   (For development only: users install with the setup program from the Releases page.)
*   Copy `PIMETextService.dll` to C:\Program Files (X86)\PIME\x86\.
*   Copy `PIMETextService.dll` to C:\Program Files (X86)\PIME\x64\.
*   Use the installer (`installer/installer.nsi`). Its layout: `cinbase_rs\` holds `wime-cinbase.exe`, `wime-config.exe` and `input_methods\<ime>\ime.json`; `data\` holds the tables, data files, icons and settings pages (see `cinbase-rs/src/paths.rs`).
*   Use `regsvr32` to register `PIMETextService.dll`. 64-bit system need to register both 32-bit and 64-bit `PIMETextService.dll`

        regsvr32 "C:\Program Files (X86)\PIME\x86\PIMETextService.dll" (run as administrator)
        regsvr32 "C:\Program Files (X86)\PIME\x64\PIMETextService.dll" (run as administrator)

*   NOTICE: the `regsvr32` command needs to be run as Administrator. Otherwise you'll get access denied error.
*   In Windows 8, if you put the dlls in places other than C:\Windows or C:\Program Files, they will not be accessible in metro apps.

# Uninstall
*   Use `regsvr32` to unregister `PIMETextService.dll`. 64-bit system need to unregister both 32-bit and 64-bit `PIMETextService.dll`

        regsvr32 /u "C:\Program Files (X86)\PIME\x86\PIMETextService.dll" (run as administrator)
        regsvr32 /u "C:\Program Files (X86)\PIME\x64\PIMETextService.dll" (run as administrator)
*   Remove `C:\Program Files (X86)\PIME`

*   NOTICE: the `regsvr32` command needs to be run as Administrator. Otherwise you'll get access denied error.

# Bug Report
Please report any issue to [here](https://github.com/omni624562/WIME/issues).

# Debugging
If you encounter issues, you can run PIMELauncher.exe with the /console argument:

    PIMELauncher.exe /console

This opens a console window which displays debug logs, making it easier to
troubleshoot backend communication and other internal events.
