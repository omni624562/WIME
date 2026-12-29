//
//	Copyright (C) 2015 - 2020 Hong Jen Yee (PCMan) <pcman.tw@gmail.com>
//
//	This library is free software; you can redistribute it and/or
//	modify it under the terms of the GNU Library General Public
//	License as published by the Free Software Foundation; either
//	version 2 of the License, or (at your option) any later version.
//
//	This library is distributed in the hope that it will be useful,
//	but WITHOUT ANY WARRANTY; without even the implied warranty of
//	MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
//	Library General Public License for more details.
//
//	You should have received a copy of the GNU Library General Public
//	License along with this library; if not, write to the
//	Free Software Foundation, Inc., 51 Franklin St, Fifth Floor,
//	Boston, MA  02110-1301, USA.
//

#include "PIMEClient.h"
#include "libIME2/src/Utils.h"
#include <algorithm>
#include <nlohmann/json.hpp>

#include "PIMETextService.h"
#include <VersionHelpers.h> // Provided by Windows SDK >= 8.1
#include <Winnls.h> // for IS_HIGH_SURROGATE() macro for checking UTF16 surrogate pairs
#include <aclapi.h> // GetSecurityInfo: the launcher pipe's owner
#include <sddl.h> // ConvertSidToStringSidW: the launcher pipe's name
#include <atomic>
#include <vector>
#include <algorithm>
#include <cctype>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <cwchar>
#include <fstream>
#include <memory>

using namespace std;
using json = nlohmann::json;

namespace PIME {

static constexpr const char* kDayiProfileGuid = "{e6943374-70f5-4540-aa0f-3205c7dcca84}";
static constexpr const char* kChewingProfileGuid = "{f80736aa-28db-423a-92c9-5540f501c939}";
static constexpr const char* kChecjProfileGuid = "{f828d2dc-81be-466e-9cfe-24bb03172693}";
static constexpr const char* kCheliuProfileGuid = "{72844b94-5908-4674-8626-4353755bc5db}";
static constexpr int kKeyEventRpcTimeoutMs = 250;
static constexpr int kWarmKeyEventRpcTimeoutMs = 1000;
// The first key after kColdKeyEventIdleMs of idle, or on a new connection: the
// backend may have been paged out, throttled or be loading its tables, and a
// reply that comes late is still better than a key that is lost (the app's
// input waits meanwhile, so this is bounded).
static constexpr int kColdKeyEventRpcTimeoutMs = 3000;
static constexpr int kKeyEventConnectTimeoutMs = 500;
static constexpr int kKeyEventConnectAttempts = 2;
static constexpr int kLifecycleRpcTimeoutMs = 1000;
static constexpr int kLifecycleConnectTimeoutMs = 750;
static constexpr int kLifecycleConnectAttempts = 2;
static constexpr int kFocusPingRpcTimeoutMs = 750;
static constexpr int kFocusPingConnectTimeoutMs = 750;
static constexpr int kFocusPingConnectAttempts = 2;
static constexpr int kFocusLostRpcTimeoutMs = 250;
static constexpr ULONGLONG kColdKeyEventIdleMs = 30000;
static constexpr ULONGLONG kFocusPingMinIntervalMs = 1000;
// Largest backend reply line accepted. Real replies (candidate lists, menus, UI
// settings) are a few KB, so this only bounds a misbehaving or hostile peer.
static constexpr size_t kMaxRpcReplyBytes = 16 * 1024 * 1024;

static std::string uuidToString(const UUID& uuid) {
	std::string result;
	LPOLESTR buf = nullptr;
	if (SUCCEEDED(::StringFromCLSID(uuid, &buf))) {
		result = utf16ToUtf8(buf);
		::CoTaskMemFree(buf);
		// convert GUID to lwoer case
		transform(result.begin(), result.end(), result.begin(), tolower);
	}
	return result;
}

bool uuidFromString(const char* uuidStr, UUID& result) {
	std::wstring utf16UuidStr = utf8ToUtf16(uuidStr);
	return SUCCEEDED(CLSIDFromString(utf16UuidStr.c_str(), &result));
}

static bool parseHexColor(const json& value, COLORREF& color) {
	if (!value.is_string())
		return false;
	std::string text = value.get<std::string>();
	if (text.size() != 7 || text[0] != '#')
		return false;
	char* end = nullptr;
	unsigned long rgb = std::strtoul(text.c_str() + 1, &end, 16);
	if (end == nullptr || *end != '\0')
		return false;
	color = RGB((rgb >> 16) & 0xff, (rgb >> 8) & 0xff, rgb & 0xff);
	return true;
}

static void parseHexColorMember(const json& object, const char* name, COLORREF& color) {
	auto it = object.find(name);
	if (it != object.end())
		parseHexColor(*it, color);
}

// msg[name] is the boolean true (missing or any other type counts as false)
static bool isTrueMember(const json& msg, const char* name) {
	auto it = msg.find(name);
	return it != msg.end() && it->is_boolean() && it->get<bool>();
}

// msg[name] is a non-empty string
static bool isNonEmptyStringMember(const json& msg, const char* name) {
	auto it = msg.find(name);
	return it != msg.end() && it->is_string() && !it->get_ref<const std::string&>().empty();
}

// msg[name] is the empty string (missing or any other type does not count)
static bool isEmptyStringMember(const json& msg, const char* name) {
	auto it = msg.find(name);
	return it != msg.end() && it->is_string() && it->get_ref<const std::string&>().empty();
}

static std::string normalizedThemeName(const std::string& theme) {
	std::string normalized;
	for (unsigned char ch : theme) {
		if (std::isalnum(ch))
			normalized.push_back((char)std::tolower(ch));
	}
	return normalized;
}

static int candidateKeyStyleValue(const std::string& style) {
	const std::string name = normalizedThemeName(style);
	if (name == "divider" || name == "dividerslim")
		return Ime::CandidateWindow::KeyStyleDivider;
	if (name == "quiet" || name == "quietkey")
		return Ime::CandidateWindow::KeyStyleQuiet;
	if (name == "badge" || name == "badgeminimal")
		return Ime::CandidateWindow::KeyStyleBadgeMinimal;
	if (name == "accentdot")
		return Ime::CandidateWindow::KeyStyleAccentDot;
	if (name == "rail" || name == "railmarker")
		return Ime::CandidateWindow::KeyStyleRail;
	if (name == "monospace" || name == "monospaceslot")
		return Ime::CandidateWindow::KeyStyleMonospaceSlot;
	if (name == "wordfirst")
		return Ime::CandidateWindow::KeyStyleWordFirst;
	if (name == "softcapsule")
		return Ime::CandidateWindow::KeyStyleSoftCapsule;
	if (name == "lefttag")
		return Ime::CandidateWindow::KeyStyleLeftTag;
	if (name == "glow" || name == "glowkey")
		return Ime::CandidateWindow::KeyStyleGlowKey;
	if (name == "microtab")
		return Ime::CandidateWindow::KeyStyleMicroTab;
	if (name == "wordanchor" || name == "underline" || name == "rule" || name == "rulekey")
		return Ime::CandidateWindow::KeyStyleWordAnchor;
	if (name == "keycap")
		return Ime::CandidateWindow::KeyStyleKeycap;
	// unknown names get word-first, the only style the settings pages offer
	return Ime::CandidateWindow::KeyStyleWordFirst;
}

static int candidateMessageStyleValue(const std::string& style) {
	const std::string name = normalizedThemeName(style);
	if (name == "bar")
		return Ime::CandidateWindow::MessageStyleBar;
	if (name == "dot")
		return Ime::CandidateWindow::MessageStyleDot;
	return Ime::CandidateWindow::MessageStyleBadge;
}

static int candidateHeaderStyleValue(const std::string& style) {
	const std::string name = normalizedThemeName(style);
	if (name == "badge" || name == "chip")
		return Ime::CandidateWindow::HeaderLabelBadge;
	if (name == "accent")
		return Ime::CandidateWindow::HeaderLabelAccent;
	if (name == "tag" || name == "outline")
		return Ime::CandidateWindow::HeaderLabelTag;
	if (name == "bar" || name == "accentbar")
		return Ime::CandidateWindow::HeaderLabelBar;
	if (name == "underline")
		return Ime::CandidateWindow::HeaderLabelUnderline;
	return Ime::CandidateWindow::HeaderLabelPlain;
}

// Windows 個人化的深淺色設定（deep/light mode）
static bool systemPrefersLightTheme() {
	DWORD value = 0;
	DWORD size = sizeof(value);
	if (::RegGetValueW(HKEY_CURRENT_USER,
			L"Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",
			L"AppsUseLightTheme", RRF_RT_REG_DWORD, nullptr, &value, &size) == ERROR_SUCCESS) {
		return value != 0;
	}
	return false;
}

static void candidateThemeColors(const std::string& theme,
	COLORREF& panelBackground,
	COLORREF& panelBorder,
	COLORREF& textPrimary,
	COLORREF& textSecondary,
	COLORREF& highlightBackground,
	COLORREF& highlightBorder,
	COLORREF& highlightText) {
	std::string name = normalizedThemeName(theme);
	if (name == "system" || name == "followsystem" || name == "auto") {
		name = systemPrefersLightTheme() ? "light" : "graphite";
	}
	// 舊的 dark / night 別名沿用至新的深色預設 graphite（與 System 深色一致）
	if (name == "graphite" || name == "dark" || name == "night") {
		panelBackground = RGB(18, 20, 26);
		panelBorder = RGB(68, 74, 87);
		textPrimary = RGB(243, 245, 250);
		textSecondary = RGB(174, 181, 196);
		highlightBackground = RGB(65, 105, 215);
		highlightBorder = RGB(111, 146, 235);
		highlightText = RGB(237, 243, 255);
	}
	else if (name == "pureblack" || name == "black" || name == "oled") {
		panelBackground = RGB(0, 0, 0);
		panelBorder = RGB(58, 63, 70);
		textPrimary = RGB(232, 234, 237);
		textSecondary = RGB(154, 162, 172);
		highlightBackground = RGB(31, 111, 99);
		highlightBorder = RGB(63, 156, 141);
		highlightText = RGB(234, 255, 251);
	}
	else if (name == "highcontrast" || name == "contrast") {
		panelBackground = RGB(10, 10, 12);
		panelBorder = RGB(107, 114, 128);
		textPrimary = RGB(255, 255, 255);
		textSecondary = RGB(201, 206, 214);
		highlightBackground = RGB(138, 109, 0);
		highlightBorder = RGB(199, 168, 60);
		highlightText = RGB(255, 248, 220);
	}
	else if (name == "plum") {
		panelBackground = RGB(29, 23, 33);
		panelBorder = RGB(96, 75, 102);
		textPrimary = RGB(251, 244, 255);
		textSecondary = RGB(192, 173, 202);
		highlightBackground = RGB(122, 85, 184);
		highlightBorder = RGB(170, 131, 230);
		highlightText = RGB(251, 243, 255);
	}
	else if (name == "sepiadim" || name == "sepia") {
		panelBackground = RGB(40, 37, 31);
		panelBorder = RGB(93, 86, 74);
		textPrimary = RGB(235, 226, 211);
		textSecondary = RGB(185, 173, 154);
		highlightBackground = RGB(109, 101, 71);
		highlightBorder = RGB(149, 138, 99);
		highlightText = RGB(248, 239, 217);
	}
	else {
		panelBackground = RGB(247, 249, 252);
		panelBorder = RGB(174, 184, 203);
		textPrimary = RGB(24, 34, 53);
		textSecondary = RGB(101, 113, 135);
		highlightBackground = RGB(47, 110, 234);
		highlightBorder = RGB(29, 86, 196);
		highlightText = RGB(255, 255, 255);
	}
}

static bool usesModernCandidateDefault(const std::string& guid) {
	return guid == kDayiProfileGuid ||
		guid == kChewingProfileGuid ||
		guid == kChecjProfileGuid ||
		guid == kCheliuProfileGuid;
}

// Printable keys typed while the backend does not answer are held (not typed as
// raw letters into the document) for this long after it stopped answering --
// a restart takes well under a second. Past that the keys reach the app again:
// they used to be held for as long as the launcher was gone, so nothing at all
// could be typed until the user signed out and in again. (5 s before: one slow
// reply then swallowed several seconds of typing.)
static constexpr ULONGLONG kHoldKeysWhileBackendUnavailableMs = 1000;
// a handshake that took this long before it failed blocked the app; wait this
// long before the next one, and let the keys through to the app meanwhile
constexpr ULONGLONG kSlowHandshakeMs = 500;
constexpr ULONGLONG kHandshakeRetryDelayMs = 3000;

// Diagnostics for keys that went missing: every failed request, recovery and
// held key is appended to %LOCALAPPDATA%\PIME\PIMETextService.log, with the
// app it happened in. At most 20 lines a second; the file starts over past 1 MB.
static void diagnosticLog(const char* format, ...) {
	static std::atomic<ULONGLONG> lastSecond{0};
	static std::atomic<int> linesThisSecond{0};
	ULONGLONG second = ::GetTickCount64() / 1000;
	if (lastSecond.exchange(second) != second)
		linesThisSecond = 0;
	if (++linesThisSecond > 20)
		return;

	wchar_t dir[MAX_PATH];
	DWORD n = ::GetEnvironmentVariableW(L"LOCALAPPDATA", dir, MAX_PATH);
	if (n == 0 || n >= MAX_PATH)
		return;
	std::wstring path = std::wstring(dir) + L"\\PIME";
	::CreateDirectoryW(path.c_str(), NULL);
	path += L"\\PIMETextService.log";

	WIN32_FILE_ATTRIBUTE_DATA attributes;
	bool startOver = ::GetFileAttributesExW(path.c_str(), GetFileExInfoStandard, &attributes) &&
		(attributes.nFileSizeHigh != 0 || attributes.nFileSizeLow > 1024 * 1024);

	char message[512];
	va_list args;
	va_start(args, format);
	vsnprintf_s(message, sizeof(message), _TRUNCATE, format, args);
	va_end(args);

	wchar_t exe[MAX_PATH] = L"";
	::GetModuleFileNameW(NULL, exe, MAX_PATH);
	const wchar_t* exeName = wcsrchr(exe, L'\\');
	exeName = exeName ? exeName + 1 : exe;
	std::string app = utf16ToUtf8(exeName);

	SYSTEMTIME now;
	::GetLocalTime(&now);
	char line[640];
	sprintf_s(line, "%04u-%02u-%02u %02u:%02u:%02u.%03u %s[%lu] %s\n",
		now.wYear, now.wMonth, now.wDay, now.wHour, now.wMinute, now.wSecond, now.wMilliseconds,
		app.c_str(), (unsigned long)::GetCurrentProcessId(), message);

	std::ofstream file(path, startOver ? std::ios::trunc : std::ios::app);
	if (file)
		file << line;
}

Client::Client(TextService* service, REFIID langProfileGuid):
	textService_(service),
	pipe_(INVALID_HANDLE_VALUE),
	nextSeqNum_(0),
	isActivated_(false),
	guid_{ uuidToString(langProfileGuid) },
	shouldWaitConnection_{ true },
	ioEvent_{ CreateEvent(NULL, TRUE, FALSE, NULL) },
	lastSuccessfulRpcTick_{ 0 },
	lastFocusPingTick_{ 0 },
	discardingOrphanedUi_{ false },
	connectionLost_{ false },
	backendUnavailableSinceTick_{ 0 },
	lastConnectError_{ ERROR_SUCCESS } {
	if (usesModernCandidateDefault(guid_)) {
		textService_->setCandPerRow(6);
		textService_->setCandidateEdgeAvoidance(true);
		// 後端回覆設定前的預設主題：跟隨 Windows 深淺色
		COLORREF panelBg, panelBorder, textPrimary, textSecondary, highlightBg, highlightBorder, highlightText;
		candidateThemeColors("system", panelBg, panelBorder, textPrimary, textSecondary, highlightBg, highlightBorder, highlightText);
		textService_->setCandidateTheme(panelBg, panelBorder, textPrimary, textSecondary, highlightBg, highlightBorder, highlightText);
		textService_->setCandidateSpacing(6, 4, 6);
		textService_->setCandidateStableWidth(true, 286);
		// six word-first candidates at 100% need 312 px with 大易's wide select
		// key (306 px with keycap keys: 6 x 44 + 5 x 6 + 2 x 6); 300 wrapped the
		// sixth one onto a row of its own
		textService_->setCandidateMaxWidth(true, 320);
		// 每欄只跟自己的候選字一樣寬（至少一個字），視窗永遠是一整排 6 格的
		// 寬度：3 個和 6 個候選字時大小一樣，長詞只撐寬自己那一格。兩個字一格
		// 在 100% 時要 408 px，超過最大寬度會換行，所以用一個字
		textService_->setCandidateMinCellChars(1);
		// the styles the settings pages preview and save (選字符 word-first,
		// 名稱標籤 accent), so the window matches them before the backend's
		// customizeUI arrives and keeps them for a style it leaves out
		textService_->setCandidateKeyStyle(Ime::CandidateWindow::KeyStyleWordFirst);
		textService_->setCandidateHeaderStyle(Ime::CandidateWindow::HeaderLabelAccent);
	}
}

Client::~Client(void) {
	if (keyReplayWindow_ != nullptr)
		::DestroyWindow(keyReplayWindow_);
	closeRpcConnection();
	resetTextServiceState();
	LangBarButton::clearIconCache();
}

// pack a keyEvent object into a json value
//static
bool Client::shouldHoldKeyWhenBackendUnavailable(Ime::KeyEvent& keyEvent) const {
	if (!usesModernCandidateDefault(guid_))
		return false;

	if (keyEvent.isKeyDown(VK_CONTROL) || keyEvent.isKeyDown(VK_MENU))
		return false;

	// the app already waited a full handshake for nothing: these keys were typed
	// during that wait or after it and must reach the app
	if (::GetTickCount64() < handshakeRetryTick_)
		return false;

	ULONGLONG unavailableForMs = backendUnavailableSinceTick_ != 0 ? ::GetTickCount64() - backendUnavailableSinceTick_ : 0;
	if (backendUnavailableSinceTick_ != 0 && unavailableForMs >= kHoldKeysWhileBackendUnavailableMs)
		return false;

	bool held = keyEvent.charCode() >= 0x20;
	if (held)
		diagnosticLog("held key charCode=0x%X keyCode=0x%X: backend unavailable for %llu ms", keyEvent.charCode(), keyEvent.keyCode(), unavailableForMs);
	return held;
}

void Client::noteBackendAvailable(bool available) {
	if (available) {
		if (backendUnavailableSinceTick_ != 0)
			diagnosticLog("backend answers again after %llu ms", ::GetTickCount64() - backendUnavailableSinceTick_);
		backendUnavailableSinceTick_ = 0;
	}
	else if (backendUnavailableSinceTick_ == 0)
		backendUnavailableSinceTick_ = ::GetTickCount64();
}

void Client::addKeyEventToRpcRequest(json& request, Ime::KeyEvent& keyEvent) {
	request["charCode"] = keyEvent.charCode();
	request["keyCode"] = keyEvent.keyCode();
	request["repeatCount"] = keyEvent.repeatCount();
	request["scanCode"] = keyEvent.scanCode();
	request["isExtended"] = keyEvent.isExtended();
	// Send key states as a sparse {"vk": state} object instead of the legacy
	// 256-element array: only a handful of entries are ever non-zero, and the
	// full array dominated the per-keystroke payload (~900 vs ~130 bytes).
	json keyStates = json::object();
	const BYTE* states = keyEvent.keyStates();
	char vk[4];
	for (int i = 0; i < 256; ++i) {
		if (states[i]) {
			_itoa_s(i, vk, 10);
			keyStates[vk] = states[i];
		}
	}
	request["keyStates"] = keyStates;
}

bool Client::handleRpcResponse(json& msg, Ime::EditSession* session) {
	// Callers invoke this even when the RPC failed and msg is still null.
	// value() throws on non-object json and the exception would escape the
	// TSF COM boundary and terminate the host process, so guard it here.
	if (!msg.is_object())
		return false;
	// value() throws when "success" is there but not a bool, outside the catch below
	bool success = isTrueMember(msg, "success");
	if (success) {
		try {
			updateStatus(msg, session);
		}
		catch (...) {
			// a malformed backend reply must never take down the host app
		}
	}
	return success;
}

void Client::updateUI(json& data) {
	for (auto it = data.begin(); it != data.end(); ++it) {
		const std::string& name = it.key();
		const json& value = it.value();
		if (value.is_string() && name == "candFontName") {
			wstring fontName = utf8ToUtf16(value.get<string>().c_str());
			textService_->setCandFontName(fontName);
		}
		else if (value.is_number_integer() && name == "candFontSize") {
			textService_->setCandFontSize(value.get<int>());
		}
		else if (value.is_number_integer() && name == "candPerRow") {
			textService_->setCandPerRow(value.get<int>());
		}
		else if (value.is_boolean() && name == "candUseCursor") {
			textService_->setCandUseCursor(value.get<bool>());
		}
		else if (value.is_boolean() && name == "candidateEdgeAvoidance") {
			textService_->setCandidateEdgeAvoidance(value.get<bool>());
		}
		else if (value.is_number_integer() && name == "candidatePositionMode") {
			textService_->setCandidatePositionMode(value.get<int>());
		}
		else if (value.is_number_integer() && name == "candidateOpacity") {
			textService_->setCandidateOpacity(value.get<int>());
		}
		else if (value.is_string() && name == "candidateKeyStyle") {
			textService_->setCandidateKeyStyle(candidateKeyStyleValue(value.get<string>()));
		}
		else if (value.is_string() && name == "candidateMessageStyle") {
			textService_->setCandidateMessageStyle(candidateMessageStyleValue(value.get<string>()));
		}
		else if (value.is_string() && name == "candidateHeaderStyle") {
			textService_->setCandidateHeaderStyle(candidateHeaderStyleValue(value.get<string>()));
		}
	}

	// Apply theme colors (preset) with optional per-key overrides from candidateColors
	auto themeIt = data.find("candidateTheme");
	auto colorsIt = data.find("candidateColors");
	if ((themeIt != data.end() && themeIt->is_string()) ||
	    (colorsIt != data.end() && colorsIt->is_object())) {
		COLORREF panelBg, panelBorder, textPrimary, textSecondary, highlightBg, highlightBorder, highlightText;
		std::string theme = (themeIt != data.end() && themeIt->is_string()) ? themeIt->get<std::string>() : "light";
		candidateThemeColors(theme, panelBg, panelBorder, textPrimary, textSecondary, highlightBg, highlightBorder, highlightText);
		if (colorsIt != data.end() && colorsIt->is_object()) {
			parseHexColorMember(*colorsIt, "panelBackground", panelBg);
			parseHexColorMember(*colorsIt, "panelBorder", panelBorder);
			parseHexColorMember(*colorsIt, "textPrimary", textPrimary);
			parseHexColorMember(*colorsIt, "textSecondary", textSecondary);
			parseHexColorMember(*colorsIt, "highlightBackground", highlightBg);
			parseHexColorMember(*colorsIt, "highlightBorder", highlightBorder);
			parseHexColorMember(*colorsIt, "highlightText", highlightText);
		}
		textService_->setCandidateTheme(panelBg, panelBorder, textPrimary, textSecondary, highlightBg, highlightBorder, highlightText);
	}

	// Apply spacing style
	auto styleIt = data.find("candidateStyle");
	if (styleIt != data.end() && styleIt->is_object()) {
		int contentMargin = styleIt->value("contentMargin", 8);
		int textMargin = styleIt->value("textMargin", 6);
		int borderRadius = styleIt->value("borderRadius", 8);
		textService_->setCandidateSpacing(contentMargin, textMargin, borderRadius);
	}

	auto stableIt = data.find("candidateStableWidth");
	auto minWidthIt = data.find("candidateMinWidth");
	if ((stableIt != data.end() && stableIt->is_boolean()) ||
	    (minWidthIt != data.end() && minWidthIt->is_number_integer())) {
		bool stableWidth = stableIt != data.end() && stableIt->is_boolean() ? stableIt->get<bool>() : false;
		int minWidth = minWidthIt != data.end() && minWidthIt->is_number_integer() ? minWidthIt->get<int>() : 0;
		textService_->setCandidateStableWidth(stableWidth, minWidth);
	}

	auto wrapIt = data.find("candidateWrapToMaxWidth");
	auto maxWidthIt = data.find("candidateMaxWidth");
	if ((wrapIt != data.end() && wrapIt->is_boolean()) ||
	    (maxWidthIt != data.end() && maxWidthIt->is_number_integer())) {
		bool wrapToMaxWidth = wrapIt != data.end() && wrapIt->is_boolean() ? wrapIt->get<bool>() : false;
		int maxWidth = maxWidthIt != data.end() && maxWidthIt->is_number_integer() ? maxWidthIt->get<int>() : 0;
		textService_->setCandidateMaxWidth(wrapToMaxWidth, maxWidth);
	}
}

void Client::updateSelectionKeys(json& msg) {
	// set sel keys before update candidates
	auto& setSelKeysVal = msg["setSelKeys"];
	if (setSelKeysVal.is_string()) {
		// keys used to select candidates
		std::wstring selKeys = utf8ToUtf16(setSelKeysVal.get<string>().c_str());
		textService_->setSelKeys(selKeys);
	}
}

// Messages from the backend ("showMessage") are shown inside the candidate window,
// in its message row; there is no separate message window any more (it belonged to
// the removed classic candidate style). The candidate list update applies them, so
// this only rewrites the request, and only for requests with an edit session.
// "duration" is not used: updateStatus() and filterKeyDown() hide the message
// instead (on "hideMessage", when the composition ends, or on the next key the
// backend passes to the app).
void Client::routeMessageToCandidateWindow(json& msg, Ime::EditSession* session) {
	auto& showMessageVal = msg["showMessage"];
	if (showMessageVal.is_object() && session != nullptr) {
		auto& message = showMessageVal["message"];
		if (message.is_string()) {
			msg["candidateMessage"] = message.get<string>();
			msg["showCandidates"] = true;
		}
	}
}

void Client::startOwnComposition(ITfContext* context) {
	textService_->startComposition(context);
	ownComposition_.clear(); // a new range is empty
}

void Client::setOwnCompositionString(Ime::EditSession* session, const wchar_t* str, int len) {
	textService_->setCompositionString(session, str, len);
	ownComposition_.assign(str, len);
}

// 大易／酷倉 show their roots in the candidate header and open the composition
// empty, only to place the candidate window at the caret. Text the app puts at
// an empty composition can end up inside its range: Chromium (browsers, LINE,
// Teams, Claude Desktop) grows it over what is inserted there. Committing or
// clearing the composition (Ctrl+V while a root was typed) then replaced that
// range and deleted the user's text before the caret. Text in the range this
// client did not write is not ours: the composition ends and the text stays.
// The backend still composes the roots, so it is not told; a composition opened
// again for the reply starts at the caret.
void Client::dropForeignComposition(Ime::EditSession* session) {
	if (!textService_->isComposing() || !ownComposition_.empty())
		return;
	std::wstring text = textService_->compositionString(session);
	if (text.empty())
		return;
	diagnosticLog("composition range holds %zu characters this IME did not write: ended, text left as is",
		text.size());
	droppingForeignComposition_ = true;
	textService_->endComposition(session->context());
	droppingForeignComposition_ = false;
	ownComposition_.clear();
}

void Client::updateCommitString(json& msg, Ime::EditSession* session) {
	// handle comosition and commit strings
	auto& commitStringVal = msg["commitString"];
	if (commitStringVal.is_string()) {
		std::wstring commitString = utf8ToUtf16(commitStringVal.get<string>().c_str());
		if (!commitString.empty()) {
			if (!textService_->isComposing()) {
				startOwnComposition(session->context());
			}
			setOwnCompositionString(session, commitString.c_str(), static_cast<int>(commitString.length()));
			// FIXME: update the position of the candidate window when the composition string is changed.
			if (textService_->candidateWindowInUse()) {
				textService_->updateCandidatesWindow(session);
			}
			textService_->endComposition(session->context());
		}
	}
}

void Client::updateComposition(json& msg, Ime::EditSession* session, bool& endComposition) {
	auto& compositionStringVal = msg["compositionString"];
	bool emptyComposition = false;
	bool hasCompositionString = false;
	std::wstring compositionString;
	if (compositionStringVal.is_string()) {
		// composition buffer
		compositionString = utf8ToUtf16(compositionStringVal.get<string>().c_str());
		hasCompositionString = true;
		if (compositionString.empty()) {
			emptyComposition = true;
			if (textService_->isComposing()) {
				setOwnCompositionString(session, L"", 0);
			}
			if (textService_->isComposing() && !textService_->showingCandidates()) {
				// when the composition buffer is empty and we are not showing the candidate list, end composition.
				endComposition = true;
			}
		}
		else {
			if (!textService_->isComposing()) {
				startOwnComposition(session->context());
			}
			setOwnCompositionString(session, compositionString.c_str(), static_cast<int>(compositionString.length()));
		}
		// FIXME: update the position of the candidate window when the composition string is changed.
		if (textService_->candidateWindowInUse()) {
			textService_->updateCandidatesWindow(session);
		}
	}

	auto& compositionCursorVal = msg["compositionCursor"];
	if (compositionCursorVal.is_number_integer()) {
		// composition cursor
		if (!emptyComposition) {
			int compositionCursor = compositionCursorVal.get<int>();
			if (!textService_->isComposing()) {
				startOwnComposition(session->context());
			}
			// Clamp against-trust backend value to prevent out-of-bounds indexing below.
			if (!hasCompositionString)
				compositionString = textService_->compositionString(session);
			compositionCursor = std::min(compositionCursor, static_cast<int>(compositionString.length()));
			// NOTE:
			// This fixes PIME bug #166: incorrect handling of UTF-16 surrogate pairs.
			// The TSF API unfortunately treat a UTF-16 surrogate pair as two characters while
			// they actually represent one unicode character only. To workaround this TSF bug,
			// we get the composition string, and try to move the cursor twice when a UTF-16
			// surrogate pair is found.
			// (compositionString already fetched above for the bounds clamp)
			int fixedCursorPos = 0;
			for (int i = 0; i < compositionCursor; ++i) {
				++fixedCursorPos;
				if (IS_HIGH_SURROGATE(compositionString[i])) // this is the first part of a UTF16 surrogate pair (Windows uses UTF16-LE)
					++fixedCursorPos;
			}
			textService_->setCompositionCursor(session, fixedCursorPos);
		}
	}
	if (endComposition) {
		textService_->endComposition(session->context());
	}
}

void Client::updateLanguageButtons(json& msg) {
	// language buttons
	auto& addButtonVal = msg["addButton"];
	if (addButtonVal.is_array()) {
		for (auto& btn : addButtonVal) {
			// the map is cleared when the connection is lost (resetTextServiceState)
			auto langBtn = Ime::ComPtr<PIME::LangBarButton>::takeover(PIME::LangBarButton::fromJson(textService_, btn));
			if (langBtn != nullptr) {
				// a button added again replaces the old one: emplace() kept the old
				// map entry while the new button was still added to the language
				// bar, which then showed it twice and could never remove the copy
				auto existing = buttons_.find(langBtn->id());
				if (existing != buttons_.end()) {
					textService_->removeButton(existing->second);
					buttons_.erase(existing);
				}
				buttons_.emplace(langBtn->id(), langBtn); // insert into the map
				textService_->addButton(langBtn);
			}
		}
	}

	const auto& removeButtonVal = msg["removeButton"];
	if (removeButtonVal.is_array()) {
		// FIXME: handle windows-mode-icon
		for (const auto& btn : removeButtonVal) {
			if (btn.is_string()) {
				string id = btn.get<string>();
				auto map_it = buttons_.find(id);
				if (map_it != buttons_.end()) {
					textService_->removeButton(map_it->second);
					buttons_.erase(map_it); // remove from the map
				}
			}
		}
	}
	auto& changeButtonVal = msg["changeButton"];
	if (changeButtonVal.is_array()) {
		// FIXME: handle windows-mode-icon
		for (auto& btn : changeButtonVal) {
			// get<string>() on a missing id threw, and the rest of the reply was lost
			if (btn.is_object() && btn["id"].is_string()) {
				string id = btn["id"].get<string>();
				auto map_it = buttons_.find(id);
				if (map_it != buttons_.end()) {
					map_it->second->updateFromJson(btn);
				}
			}
		}
	}
}

void Client::updatePreservedKeys(json& msg) {
	auto& addPreservedKeyVal = msg["addPreservedKey"];
	if (addPreservedKeyVal.is_array()) {
		// preserved keys
		for (auto& key : addPreservedKeyVal) {
			if (key.is_object()) {
				UINT keyCode = key["keyCode"].get<unsigned int>();
				UINT modifiers = key["modifiers"].get<unsigned int>();
				UUID guid = { 0 };
				if (uuidFromString(key["guid"].get<string>().c_str(), guid)) {
					textService_->addPreservedKey(keyCode, modifiers, guid);
				}
			}
		}
	}

	const auto& removePreservedKeyVal = msg["removePreservedKey"];
	if (removePreservedKeyVal.is_array()) {
		for (auto& item : removePreservedKeyVal) {
			if (item.is_string()) {
				UUID guid = { 0 };
				if (uuidFromString(item.get<string>().c_str(), guid)) {
					textService_->removePreservedKey(guid);
				}
			}
		}
	}
}

void Client::updateKeyboardStatus(json& msg) {
	const auto& openKeyboardVal = msg["openKeyboard"];
	if (openKeyboardVal.is_boolean()) {
		textService_->setKeyboardOpen(openKeyboardVal.get<bool>());
	}
}

void Client::updateStatus(json& msg, Ime::EditSession* session) {
	// Clear the per-pass cache of the selection rectangle (one GetTextExt call per pass).
	textService_->clearSelRectCache();

	// We need to handle ordering of some types of the requests.
	// For example, setCompositionCursor() should happen after setCompositionCursor().
	// UI customization must be applied before candidateList creates or refreshes
	// the candidate window; otherwise the first rendered window keeps the old UI.
	auto& customizeUIVal = msg["customizeUI"];
	if (customizeUIVal.is_object()) {
		updateUI(customizeUIVal);
	}

	updateSelectionKeys(msg);

	// what the reply itself asks for, read before routeMessageToCandidateWindow()
	// turns a message into candidateMessage + showCandidates
	const bool replyShowsCandidates = isTrueMember(msg, "showCandidates");
	const bool replySetsComposition = isNonEmptyStringMember(msg, "compositionString");
	const bool replyClearsComposition = isEmptyStringMember(msg, "compositionString");
	const bool replyHidesMessage = isTrueMember(msg, "hideMessage");

	// show message (in the candidate window)
	routeMessageToCandidateWindow(msg, session);
	const bool replyShowsMessage = isNonEmptyStringMember(msg, "candidateMessage");
	bool endComposition = false;

	if (session != nullptr) { // if an edit session is available
		// before anything replaces or clears the composition range
		dropForeignComposition(session);
		const bool wasComposing = textService_->isComposing();

		updateCandidateList(msg, session);

		updateCommitString(msg, session);

		updateComposition(msg, session, endComposition);

		// After this reply the backend composes nothing, but the TSF composition
		// stays open because a message window is up (updateComposition() keeps an
		// empty composition while the window shows, and a message counts as
		// shown). The backend is idle, so keeping it open would send Enter,
		// Backspace and arrows to the app in the middle of an empty composition.
		// Two ways to get here:
		// - a message on its own while nothing was being composed (e.g. the
		//   wildcard root hint sent on the commit key's key-up, or the notice
		//   正在載入輸入法碼表 while the table loads): updateCandidateList()
		//   started a composition only to place the window at the caret;
		// - a reply that empties the composition without committing it, e.g.
		//   新酷音 Esc or Backspace after Ctrl+2 showed 加入：你好, or its
		//   engine-fault notice sent together with the cleared composition.
		// Never when the reply itself shows candidates: 大易/酷倉 compose their
		// roots in the header with an empty composition string and showCandidates.
		// A message window stays where it was placed; filterKeyDown() hides it on
		// the next key the backend does not take.
		const bool backendLeftNothingComposed = wasComposing
			? replyClearsComposition
			: (replyShowsMessage && !replySetsComposition);
		if (backendLeftNothingComposed && !replyShowsCandidates &&
			textService_->isComposing() && textService_->showingMessageOnly()) {
			textService_->endComposition(session->context());
		}

		if (!replyShowsMessage && wasComposing && !textService_->isComposing() &&
			textService_->showingMessageOnly()) {
			// The reply ended the composition (e.g. 新酷音 Enter commits, or Esc
			// clears it, after Ctrl+2 showed 加入：你好) and brought no new
			// message: a window left with only the old message belongs to nothing
			// any more.
			hideCandidateMessage(session);
		}
	}

	// The backend withdraws its message (cinbase does so on the key-up of the
	// next key it passes to the app). Ignored when the same reply shows a new one.
	if (replyHidesMessage && !replyShowsMessage) {
		hideCandidateMessage(session);
	}

	updateLanguageButtons(msg);

	// preserved keys
	updatePreservedKeys(msg);

	// keyboard status
	updateKeyboardStatus(msg);
}

void Client::updateCandidateList(json& msg, Ime::EditSession* session) {
	// handle candidate list
	const auto& showCandidatesVal = msg["showCandidates"];
	const auto& candidateMessageVal = msg["candidateMessage"];
	const auto& candidateMessageStyleVal = msg["candidateMessageStyle"];
	bool hasCandidateMessage = false;
	if (candidateMessageVal.is_string()) {
		std::wstring message = utf8ToUtf16(candidateMessageVal.get<std::string>().c_str());
		hasCandidateMessage = !message.empty();
		if (candidateMessageStyleVal.is_string()) {
			textService_->setCandidateMessageDisplayStyle(candidateMessageStyleValue(candidateMessageStyleVal.get<std::string>()));
		}
		else {
			textService_->resetCandidateMessageDisplayStyle();
		}
		textService_->setCandidateMessage(message);
	}
	else if (showCandidatesVal.is_boolean()) {
		textService_->resetCandidateMessageDisplayStyle();
		textService_->setCandidateMessage(L"");
	}

	const bool wasShowingCandidates = textService_->showingCandidates();
	if (showCandidatesVal.is_boolean()) {
		if (showCandidatesVal.get<bool>() || hasCandidateMessage) {
			// start composition if we are not composing.
			// this is required to get correctly position the candidate window
			if (!textService_->isComposing()) {
				startOwnComposition(session->context());
			}
			textService_->showCandidates(session);
		}
		else {
			textService_->setCandidateMessage(L"");
			textService_->hideCandidates();
		}
	}
	else if (hasCandidateMessage) {
		if (!textService_->isComposing()) {
			startOwnComposition(session->context());
		}
		textService_->showCandidates(session);
	}

	// parse candidateHeader before candidateList so candidateHeader_ is correct
	// when updateCandidates() calls setHeader(candidateHeader_)
	const auto& candidateHeaderVal = msg["candidateHeader"];
	if (candidateHeaderVal.is_string()) {
		std::wstring header = utf8ToUtf16(candidateHeaderVal.get<std::string>().c_str());
		textService_->setCandidateHeader(header);
	}
	else if (showCandidatesVal.is_boolean() && !showCandidatesVal.get<bool>() && !hasCandidateMessage) {
		textService_->setCandidateHeader(L"");
	}

	const auto& candidatePageInfoVal = msg["candidatePageInfo"];
	if (candidatePageInfoVal.is_string()) {
		std::wstring info = utf8ToUtf16(candidatePageInfoVal.get<std::string>().c_str());
		textService_->setCandidatePageInfo(info);
	}
	else if (showCandidatesVal.is_boolean() && !showCandidatesVal.get<bool>() && !hasCandidateMessage) {
		textService_->setCandidatePageInfo(L"");
	}

	// The cursor is remembered with the list it points into, also while nothing is
	// shown, so updateCandidates() can highlight it whenever the list is laid out.
	// 新酷音 keeps its list and cursor when the app ends the composition or the
	// keyboard is toggled, and re-shows the menu with a bare showCandidates:true;
	// the window used to highlight the first item while Enter picked another.
	const auto& candidateCursorVal = msg["candidateCursor"];
	const bool hasCandidateCursor = candidateCursorVal.is_number_integer();
	if (hasCandidateCursor) {
		textService_->candidateCursor_ = candidateCursorVal.get<int>();
	}

	const auto& candidateListVal = msg["candidateList"];
	if (candidateListVal.is_array()) {
		if (!hasCandidateMessage) {
			textService_->setCandidateMessage(L"");
		}
		// handle candidates
		// FIXME: directly access private member is dirty!!!
		vector<wstring>& candidates = textService_->candidates_;
		vector<wstring> newCandidates;
		for (const auto& candidate : candidateListVal) {
			if (candidate.is_string()) {
				newCandidates.emplace_back(utf8ToUtf16(candidate.get<string>().c_str()));
			}
		}
		// A new list starts at its first item unless the reply moves the cursor.
		// The shown list sent again unchanged keeps it: 大易, 酷倉 and 新酷音 do
		// that to refresh the header (新酷音 with every bopomofo key typed in the
		// ` menu) without moving their cursor.
		if (!hasCandidateCursor && newCandidates != candidates) {
			textService_->candidateCursor_ = 0;
		}
		candidates = std::move(newCandidates);
		// Only draw the list into a window that is up, or brought up by this reply
		// (updateCandidates() creates and shows one if needed). Commit replies carry
		// the old list next to showCandidates:false, which used to build a window
		// just to destroy it again; and a list sent without showCandidates while
		// nothing is shown (大易 re-sends it on key-up after switching selection
		// keys) left a window on screen that showingCandidates_ did not know about,
		// so focus loss never hid it. The list is kept for a later show.
		if (textService_->showingCandidates()) {
			textService_->updateCandidates(session);
		}
	}
	else if (hasCandidateMessage) {
		textService_->candidates_.clear();
		textService_->candidateCursor_ = 0;
		// the page indicator belonged to the list just dropped (a commit reply
		// leaves e.g. "1/4" behind, which then showed next to the root hint)
		if (!candidatePageInfoVal.is_string()) {
			textService_->setCandidatePageInfo(L"");
		}
		textService_->updateCandidates(session);
	}
	else if (!wasShowingCandidates && textService_->showingCandidates()) {
		// shown without a new list: lay out the one kept from an earlier reply,
		// highlighting the cursor kept with it
		textService_->updateCandidates(session);
	}

	if (hasCandidateCursor && textService_->candidateWindowInUse()) {
		textService_->candidateWindow_->setCurrentSel(textService_->candidateCursor_);
		textService_->refreshCandidates();
	}
}

// Drop the backend message from the candidate window. A window that showed only
// the message (no candidates, nothing being composed) goes away with it; one that
// also lists candidates or composing roots is redrawn without it, which needs an
// edit session (without one the message row stays until the next refresh).
void Client::hideCandidateMessage(Ime::EditSession* session) {
	if (textService_->candidateMessage_.empty())
		return;
	const bool hideWindow = textService_->showingMessageOnly() && !textService_->isComposing();
	textService_->resetCandidateMessageDisplayStyle();
	textService_->setCandidateMessage(L"");
	if (hideWindow) {
		textService_->hideCandidates();
	}
	else if (textService_->showingCandidates() && session != nullptr) {
		textService_->updateCandidates(session);
	}
}

// handlers for the text service
void Client::onActivate() {
	json req = createRpcRequest("onActivate");
	req["isKeyboardOpen"] = textService_->isKeyboardOpened();

	json ret;
	callRpcMethod(req, ret, kLifecycleRpcTimeoutMs, kLifecycleConnectTimeoutMs, kLifecycleConnectAttempts);
	if (handleRpcResponse(ret)) {
	}
	isActivated_ = true;
}

void Client::onDeactivate() {
	json req = createRpcRequest("onDeactivate");
	json ret;
	callRpcMethod(req, ret, kLifecycleRpcTimeoutMs, kLifecycleConnectTimeoutMs, kLifecycleConnectAttempts);
	if (handleRpcResponse(ret)) {
	}
	LangBarButton::clearIconCache();
	isActivated_ = false;
}

void Client::onSetFocus() {
	if (!usesModernCandidateDefault(guid_))
		return;

	ULONGLONG now = ::GetTickCount64();
	bool shouldPing = (
		pipe_ == INVALID_HANDLE_VALUE ||
		lastSuccessfulRpcTick_ == 0 ||
		now - lastSuccessfulRpcTick_ > kColdKeyEventIdleMs
	);
	if (!shouldPing)
		return;

	if (lastFocusPingTick_ != 0 && now - lastFocusPingTick_ < kFocusPingMinIntervalMs)
		return;
	lastFocusPingTick_ = now;

	// the ping below may reconnect to a fresh backend client (see callKeyRpcMethod())
	if (connectionLost_)
		discardOrphanedUi();

	json req = createRpcRequest("ping");
	json ret;
	if (!callRpcMethod(req, ret, kFocusPingRpcTimeoutMs, kFocusPingConnectTimeoutMs, kFocusPingConnectAttempts)) {
		return;
	}
	if (isRecoverableBackendStateFailure(ret)) {
		closeRpcConnection();
		resetTextServiceState();
		discardOrphanedUi();
		json retryReq = createRpcRequest("ping");
		json retryRet;
		callRpcMethod(retryReq, retryRet, kFocusPingRpcTimeoutMs, kFocusPingConnectTimeoutMs, kFocusPingConnectAttempts);
	}
}

void Client::onKillFocus() {
	if (pipe_ == INVALID_HANDLE_VALUE)
		return;

	json req = createRpcRequest("onKillFocus");
	json ret;
	callRpcMethod(req, ret, kFocusLostRpcTimeoutMs, kKeyEventConnectTimeoutMs, 1);
	if (handleRpcResponse(ret)) {
	}
}

bool Client::filterKeyDown(Ime::KeyEvent& keyEvent) {
	json req = createRpcRequest("filterKeyDown");
	addKeyEventToRpcRequest(req, keyEvent);

	// The same key filtered again before onKeyDown(): CUAS calls OnTestKeyDown and
	// OnKeyDown with different repeat counts in lParam, so libIME2 does not reuse
	// its cached answer. Still eaten, the reply waits for onKeyDown()
	if (hasPendingKeyReply_) {
		if (isPendingKey(keyEvent))
			return true;
		hasPendingKeyReply_ = false;
	}
	json ret;
	callKeyRpcMethod(req, ret);
	// A key the backend lets through after committing the composition (Ctrl+V,
	// Ctrl+P while composing): the application must get the key after the commit.
	// - Answering "not eaten" and committing in this key's edit session puts the
	//   commit in the document, but an application going through CUAS (Edit,
	//   RichEdit controls) gets it as IME messages handled after the key: Ctrl+V
	//   pasted before the committed text.
	// - Answering "eaten" and committing in onKeyDown() loses the key: CUAS has
	//   made it VK_PROCESSKEY, onKeyDown() returning false does not bring it back.
	// So the key is eaten, onKeyDown() applies this reply and posts the key to the
	// focus window again: a posted message comes after the IME messages of the
	// commit, and before the input still queued (the key up of V, Ctrl). The key
	// comes back through filterKeyDown(), which lets it through: nothing is being
	// composed any more. Without a focus window (immersive apps) the commit is
	// applied in this key's edit session instead and the key goes on as it is.
	bool handled = false;
	bool applied = false;
	if (ret.is_object() && isTrueMember(ret, "success") && !isTrueMember(ret, "return")
		&& (isNonEmptyStringMember(ret, "commitString")
			|| (isEmptyStringMember(ret, "compositionString") && textService_->isComposing()))) {
		if (::GetFocus() != nullptr && !textService_->isImmersive()) {
			pendingKeyReply_ = std::move(ret);
			pendingKeyCode_ = keyEvent.keyCode();
			pendingKeyLParam_ = keyEvent.lParam();
			hasPendingKeyReply_ = true;
			return true;
		}
		applied = textService_->runFilterKeyEditSession([&](Ime::EditSession* session) {
			handled = handleRpcResponse(ret, session);
		});
	}
	if (!applied)
		handled = handleRpcResponse(ret);
	if (handled) {
		bool eaten = isTrueMember(ret, "return");
		// The key goes to the app (Esc, Enter, Backspace, arrows, a Shift tap
		// switching to English...): a message window left up while nothing is
		// composed has served its purpose. Done here for every IME rather than
		// relying on each backend to send hideMessage.
		if (!eaten && textService_->showingMessageOnly() && !textService_->isComposing()) {
			hideCandidateMessage(nullptr);
		}
		return eaten;
	}
	return shouldHoldKeyWhenBackendUnavailable(keyEvent);
}

// Posts the key filterKeyDown() took back to the application, after the commit.
// CUAS (Edit, RichEdit controls) turns the commit into IME messages posted after
// onKeyDown() returns: a key posted from onKeyDown() still comes before them and
// Ctrl+V pastes in front of the committed text. So a message to a window of ours
// first; when it comes, the IME messages are queued, and the key posted then
// comes after them. Posted messages come before queued input, so the key still
// arrives before the key up of V and of Ctrl. Returns false when the key had to
// be posted at once (no window).
static const UINT WM_PIME_REPLAY_KEY = WM_APP + 0x51;

LRESULT CALLBACK Client::keyReplayWindowProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
	if (msg == WM_PIME_REPLAY_KEY) {
		auto client = reinterpret_cast<Client*>(::GetWindowLongPtrW(hwnd, GWLP_USERDATA));
		if (client != nullptr && client->replayKeyPending_) {
			client->replayKeyPending_ = false;
			::PostMessageW(client->replayTarget_, client->replayMessage_, client->replayWParam_, client->replayLParam_);
		}
		return 0;
	}
	return ::DefWindowProcW(hwnd, msg, wp, lp);
}

bool Client::postKeyAfterCommit(HWND target, UINT message, WPARAM wParam, LPARAM lParam) {
	if (keyReplayWindow_ == nullptr) {
		// a message-only window; its procedure is ours, no class to register
		keyReplayWindow_ = ::CreateWindowExW(0, L"STATIC", L"", 0, 0, 0, 0, 0, HWND_MESSAGE, NULL, NULL, NULL);
		if (keyReplayWindow_ != nullptr) {
			::SetWindowLongPtrW(keyReplayWindow_, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(this));
			::SetWindowLongPtrW(keyReplayWindow_, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(&Client::keyReplayWindowProc));
		}
	}
	replayTarget_ = target;
	replayMessage_ = message;
	replayWParam_ = wParam;
	replayLParam_ = lParam;
	replayKeyPending_ = true;
	if (keyReplayWindow_ != nullptr && ::PostMessageW(keyReplayWindow_, WM_PIME_REPLAY_KEY, 0, 0))
		return true;
	replayKeyPending_ = false;
	::PostMessageW(target, message, wParam, lParam);
	return false;
}

// the key filterKeyDown() took to commit first: same key, same lParam apart
// from the repeat count (bits 0-15)
bool Client::isPendingKey(Ime::KeyEvent& keyEvent) const {
	return pendingKeyCode_ == keyEvent.keyCode()
		&& (pendingKeyLParam_ & ~LPARAM(0xFFFF)) == (keyEvent.lParam() & ~LPARAM(0xFFFF));
}

bool Client::onKeyDown(Ime::KeyEvent& keyEvent, Ime::EditSession* session) {
	// the key filterKeyDown() took to commit before the application gets it
	if (hasPendingKeyReply_) {
		hasPendingKeyReply_ = false;
		json reply = std::move(pendingKeyReply_);
		if (isPendingKey(keyEvent)) {
			handleRpcResponse(reply, session);
			HWND focus = ::GetFocus();
			if (focus == nullptr)
				return false;
			// lParam bit 29: Alt is down, the key came as WM_SYSKEYDOWN
			const bool alt = (keyEvent.lParam() & (1 << 29)) != 0;
			postKeyAfterCommit(focus, alt ? WM_SYSKEYDOWN : WM_KEYDOWN, keyEvent.keyCode(), keyEvent.lParam());
			return true;
		}
	}
	json req = createRpcRequest("onKeyDown");
	addKeyEventToRpcRequest(req, keyEvent);

	json ret;
	callKeyRpcMethod(req, ret);
	if (handleRpcResponse(ret, session)) {
		return isTrueMember(ret, "return");
	}
	return shouldHoldKeyWhenBackendUnavailable(keyEvent);
}

bool Client::filterKeyUp(Ime::KeyEvent& keyEvent) {
	json req = createRpcRequest("filterKeyUp");
	addKeyEventToRpcRequest(req, keyEvent);

	json ret;
	callKeyRpcMethod(req, ret);
	if (handleRpcResponse(ret)) {
		return isTrueMember(ret, "return");
	}
	return false;
}

bool Client::onKeyUp(Ime::KeyEvent& keyEvent, Ime::EditSession* session) {
	json req = createRpcRequest("onKeyUp");
	addKeyEventToRpcRequest(req, keyEvent);

	json ret;
	callKeyRpcMethod(req, ret);
	if (handleRpcResponse(ret, session)) {
		return isTrueMember(ret, "return");
	}
	return false;
}

void Client::selectCandidate(int index, Ime::EditSession* session) {
	hasPendingKeyReply_ = false;
	json req = createRpcRequest("selectCandidate");
	req["index"] = index;

	json ret;
	callKeyRpcMethod(req, ret);
	handleRpcResponse(ret, session);
}

bool Client::onPreservedKey(const GUID& guid) {
	auto guidStr = uuidToString(guid);
	if (!guidStr.empty()) {
		json req = createRpcRequest("onPreservedKey");
		req["guid"] = std::move(guidStr);

		json ret;
		callRpcMethod(req, ret);
		if (handleRpcResponse(ret)) {
			return isTrueMember(ret, "return");
		}
	}
	return false;
}

bool Client::onCommand(UINT id, Ime::TextService::CommandType type) {
	json req = createRpcRequest("onCommand");
	req["id"] = id;
	req["type"] = type;

	json ret;
	callRpcMethod(req, ret);
	if (handleRpcResponse(ret)) {
		return isTrueMember(ret, "return");
	}
	return false;
}

bool Client::sendOnMenu(std::string button_id, json& result) {
	json req = createRpcRequest("onMenu");
	req["id"] = button_id;

	callRpcMethod(req, result);
	if (handleRpcResponse(result)) {
		return true;
	}
	return false;
}

static bool menuFromJson(ITfMenu* pMenu, json& menuInfo) {
	if (pMenu != nullptr && menuInfo.is_array()) {
		for (auto& item : menuInfo) {
			UINT id = item.value("id", 0);
			std::wstring text = utf8ToUtf16(item.value("text", "").c_str());

			DWORD flags = 0;
			json submenuInfo;
			ITfMenu* submenu = nullptr;
			if (id == 0 && text.empty())
				flags = TF_LBMENUF_SEPARATOR;
			else {
				if (item.value("checked", false))
					flags |= TF_LBMENUF_CHECKED;
				if (!item.value("enabled", true))
					flags |= TF_LBMENUF_GRAYED;

				if (item.contains("submenu") && item["submenu"].is_array()) {
					submenuInfo = item["submenu"];
					flags |= TF_LBMENUF_SUBMENU;
				}
			}
			pMenu->AddMenuItem(id, flags, NULL, NULL, text.c_str(), static_cast<ULONG>(text.length()), flags & TF_LBMENUF_SUBMENU ? &submenu : nullptr);
			if (submenu != nullptr && !submenuInfo.is_null()) {
				menuFromJson(submenu, submenuInfo);
			}
		}
		return true;
	}
	return false;
}

// called when a language bar button needs a menu
// virtual
bool Client::onMenu(LangBarButton* btn, ITfMenu* pMenu) {
	json result;
	if (sendOnMenu(btn->id(), result)) {
		// menuFromJson() calls .value()/.get<T>() on backend-controlled JSON, which
		// throws on a malformed reply (e.g. non-object items or a mistyped "id").
		// This is a raw COM entry point (ITfLangBarItemButton::OnClick), so an
		// uncaught exception here would cross the COM boundary and take down the
		// host process; never let a bad backend reply escape.
		try {
			json& menuInfo = result["return"];
			return menuFromJson(pMenu, menuInfo);
		}
		catch (...) {
		}
	}
	return false;
}

static HMENU menuFromJson(json& menuInfo) {
	if (menuInfo.is_array()) {
		HMENU menu = ::CreatePopupMenu();
		for (auto& item : menuInfo) {
			// a command id, or the submenu handle with MF_POPUP
			UINT_PTR id = item.value("id", 0u);
			std::wstring text = utf8ToUtf16(item.value("text", "").c_str());

			UINT flags = MF_STRING;
			if (id == 0 && text.empty())
				flags = MF_SEPARATOR;
			else {
				if (item.value("checked", false))
					flags |= MF_CHECKED;
				if (!item.value("enabled", true))
					flags |= MF_GRAYED;

				if (item.contains("submenu") && item["submenu"].is_array()) {
					json& subMenuValue = item["submenu"];
					HMENU submenu = menuFromJson(subMenuValue);
					flags |= MF_POPUP;
					id = reinterpret_cast<UINT_PTR>(submenu);
				}
			}
			AppendMenu(menu, flags, id, text.c_str());
		}
		return menu;
	}
	return NULL;
}

// called when a language bar button needs a menu
// virtual
HMENU Client::onMenu(LangBarButton* btn) {
	// a failed request below can release btn along with the other buttons
	const std::string buttonId = btn->id();
	const bool hadConnectedPipe = pipe_ != INVALID_HANDLE_VALUE;
	json result;
	bool success = sendOnMenu(buttonId, result);
	if (hadConnectedPipe) {
		if (pipe_ != INVALID_HANDLE_VALUE && isRecoverableBackendStateFailure(result)) {
			// a restarted backend that no longer knows this client (see callKeyRpcMethod())
			closeRpcConnection();
			resetTextServiceState();
		}
		if (pipe_ == INVALID_HANDLE_VALUE) {
			// The backend client is gone (e.g. a pipe left broken by a launcher
			// restart while the app kept focus) and every language bar button was
			// removed, the 中/英 icon just right-clicked included. Nothing else
			// reconnects before the next key or focus ping, so ask once more, after
			// dropping the old client's UI as callKeyRpcMethod() does: the
			// reconnect's init() and onActivate() put the buttons back, and the menu
			// still opens on this click.
			discardOrphanedUi();
			result = json();
			success = sendOnMenu(buttonId, result);
		}
	}
	if (success) {
		// See the ITfMenu overload above: menuFromJson() can throw on a malformed
		// backend reply, and this is also a raw COM entry point.
		try {
			json& menuInfo = result["return"];
			return menuFromJson(menuInfo);
		}
		catch (...) {
		}
	}
	return NULL;
}

// called when a compartment value is changed
void Client::onCompartmentChanged(const GUID& key) {
	auto guidStr = uuidToString(key);
	if (!guidStr.empty()) {
		json req = createRpcRequest("onCompartmentChanged");
		req["guid"] = std::move(guidStr);

		json ret;
		callRpcMethod(req, ret, kLifecycleRpcTimeoutMs, kLifecycleConnectTimeoutMs, kLifecycleConnectAttempts);
		if (handleRpcResponse(ret)) {
		}
	}
}

// called when the keyboard is opened or closed
void Client::onKeyboardStatusChanged(bool opened) {
	json req = createRpcRequest("onKeyboardStatusChanged");
	req["opened"] = opened;

	json ret;
	callRpcMethod(req, ret, kLifecycleRpcTimeoutMs, kLifecycleConnectTimeoutMs, kLifecycleConnectAttempts);
	if (handleRpcResponse(ret)) {
	}
}

// called just before current composition is terminated for doing cleanup.
void Client::onCompositionTerminated(bool forced) {
	// discardOrphanedUi() ends a composition the lost backend left behind. The
	// new backend client never saw it, and telling it would only make this RPC
	// reconnect first, stalling again if the backend is still unreachable.
	ownComposition_.clear();
	if (discardingOrphanedUi_ || droppingForeignComposition_)
		return;
	json req = createRpcRequest("onCompositionTerminated");
	req["forced"] = forced;

	json ret;
	callRpcMethod(req, ret, kLifecycleRpcTimeoutMs, kLifecycleConnectTimeoutMs, kLifecycleConnectAttempts);
	if (handleRpcResponse(ret)) {
	}
}

bool Client::init() {
	json req = createRpcRequest("init");
	req["id"] = guid_.c_str();  // language profile guid
	req["isWindows8Above"] = ::IsWindows8OrGreater();
	req["isMetroApp"] = textService_->isMetroApp();
	req["isUiLess"] = textService_->isUiLess();
	req["isConsole"] = textService_->isConsole();

	json ret;
	return callRpcMethod(req, ret) && handleRpcResponse(ret);
}


json Client::createRpcRequest(const char* methodName) {
	json request;
	request["method"] = methodName;

	// TODO: add other environment info?
	return request;
}

bool Client::callPipeIO(bool isRead, void *buffer, DWORD size, DWORD *rlen, int timeoutMs) {
	if (!ioEvent_ || ioEvent_ == INVALID_HANDLE_VALUE) {
		ioEvent_ = CreateEvent(NULL, TRUE, FALSE, NULL);
	}
	if (!ioEvent_ || ioEvent_ == INVALID_HANDLE_VALUE) {
		return false;
	}

	OVERLAPPED overlapped = { 0 };
	overlapped.hEvent = ioEvent_;
	ResetEvent(ioEvent_);

	BOOL ok;
	if (isRead)
		ok = ReadFile(pipe_, buffer, size, rlen, &overlapped);
	else
		ok = WriteFile(pipe_, buffer, size, rlen, &overlapped);

	if (!ok && GetLastError() != ERROR_IO_PENDING) {
		return false;
	}

	DWORD wait = WaitForSingleObject(ioEvent_, timeoutMs);
	if (wait == WAIT_OBJECT_0) {
		ok = GetOverlappedResult(pipe_, &overlapped, rlen, FALSE);
	}
	else {
		// timeout or error
		// CancelIo() only requests cancellation; the kernel may still write to
		// the stack OVERLAPPED and signal ioEvent_ after this function returns.
		// Block until the I/O actually completes so the OVERLAPPED stays valid.
		CancelIo(pipe_);
		GetOverlappedResult(pipe_, &overlapped, rlen, TRUE);
		ok = FALSE;
	}

	return ok;
}

bool Client::callRpcPipe(HANDLE pipe, const std::string& serializedRequest, std::string& serializedReply, int timeoutMs) {
	std::string request = serializedRequest;
	if (request.empty() || request.back() != '\n') {
		request += '\n';
	}

	DWORD wlen = 0;
	if (!callPipeIO(false, (void*)request.data(), (DWORD)request.size(), &wlen, timeoutMs)) {
		return false;
	}

	char buf[8192];
	DWORD rlen = 0;
	size_t scanned = 0; // prefix of readBuffer_ already known to contain no newline
	while (true) {
		// Check if we already have a full line in the buffer
		size_t pos = readBuffer_.find('\n', scanned);
		if (pos != std::string::npos) {
			serializedReply = readBuffer_.substr(0, pos); // exclude the newline for easier parsing
			readBuffer_.erase(0, pos + 1);
			return true;
		}
		scanned = readBuffer_.size();

		// A peer that keeps writing without a newline would otherwise grow this
		// buffer without bound inside the host process (explorer, browsers...).
		// Failing makes the caller close the connection, which clears the buffer.
		if (readBuffer_.size() > kMaxRpcReplyBytes) {
			return false;
		}

		if (!callPipeIO(true, buf, sizeof(buf), &rlen, timeoutMs) || rlen == 0) {
			return false;
		}
		readBuffer_.append(buf, rlen);
	}
}

bool Client::isRecoverableBackendStateFailure(const json& response) const {
	auto successIt = response.find("success");
	if (successIt == response.end() || !successIt->is_boolean() || successIt->get<bool>())
		return false;

	// If the launcher restarts the Python backend, the named pipe can remain
	// alive while the backend no longer knows this client id. The backend then
	// replies with only seqNum + success:false; reconnect so init() is sent
	// again instead of eating printable keys until the user switches IMEs.
	return response.contains("seqNum") && response.size() <= 2;
}

int Client::keyEventRpcTimeout() const {
	if (pipe_ == INVALID_HANDLE_VALUE || lastSuccessfulRpcTick_ == 0)
		return kColdKeyEventRpcTimeoutMs;

	ULONGLONG now = ::GetTickCount64();
	if (now - lastSuccessfulRpcTick_ > kColdKeyEventIdleMs)
		return kColdKeyEventRpcTimeoutMs;

	return kKeyEventRpcTimeoutMs;
}

bool Client::recoverStaleBackendClient(json& request, json& response) {
	closeRpcConnection();
	resetTextServiceState();
	discardOrphanedUi();

	response = json();
	bool recovered = callRpcMethod(
		request,
		response,
		kWarmKeyEventRpcTimeoutMs,
		kKeyEventConnectTimeoutMs,
		kKeyEventConnectAttempts);
	diagnosticLog("resent %s on a new backend client: %s", request.value("method", "").c_str(), recovered ? "answered" : "failed");
	return recovered;
}

bool Client::callKeyRpcMethod(json& request, json& response) {
	// An earlier request lost the connection (e.g. onKillFocus or a preserved key
	// timed out). This key goes to a brand-new backend client, reconnected by
	// callRpcMethod() below or already by some request in between, so
	// recoverStaleBackendClient() never sees it. Keys are never sent from inside
	// updateStatus(), so this is a safe place to end the stale composition.
	if (connectionLost_)
		discardOrphanedUi();

	bool hadConnectedPipe = pipe_ != INVALID_HANDLE_VALUE;
	if (!callRpcMethod(
		request,
		response,
		keyEventRpcTimeout(),
		kKeyEventConnectTimeoutMs,
		kKeyEventConnectAttempts)) {
		if (hadConnectedPipe && usesModernCandidateDefault(guid_))
			return recoverStaleBackendClient(request, response);
		return false;
	}

	if (!isRecoverableBackendStateFailure(response))
		return true;

	return recoverStaleBackendClient(request, response);
}

// send the request to the server
// a sequence number will be added to the req object automatically.
bool Client::callRpcMethod(json& request, json & response, int timeoutMs, int connectTimeoutMs, int connectAttempts) {
	if (shouldWaitConnection_ && !waitForRpcConnection(connectTimeoutMs, connectAttempts)) {
		if (::GetTickCount64() < handshakeRetryTick_)
			diagnosticLog("%s: the backend does not answer, waiting before the next try", request.value("method", "").c_str());
		else
			diagnosticLog("%s: no connection to the launcher (error %lu, %d x %d ms)",
				request.value("method", "").c_str(), (unsigned long)lastConnectError_, connectAttempts, connectTimeoutMs);
		noteBackendAvailable(false);
		return false;
	}

	// Add a sequence number for the request.
	auto seqNum = nextSeqNum_++;
	request["seqNum"] = seqNum;

	std::string serializedRequest = request.dump(); // convert the json object to string

	std::string serializedResponse;
	bool success = false;
	ULONGLONG started = ::GetTickCount64();
	if (callRpcPipe(pipe_, serializedRequest, serializedResponse, timeoutMs)) {
		try {
			response = json::parse(serializedResponse);
			success = true;
			if (response["seqNum"].get<unsigned int>() != seqNum) // sequence number mismatch
				success = false;
		}
		catch (...) {
			success = false;
		}
	}
	else {
		success = false;
	}

	if (!success) { // fail to send the request to the server
		diagnosticLog("%s: no reply within %d ms (waited %llu ms%s)", request.value("method", "").c_str(), timeoutMs,
			::GetTickCount64() - started, serializedResponse.empty() ? "" : ", reply unusable");
		closeRpcConnection(); // close the pipe connection since it's broken
		resetTextServiceState();  // since we lost the connection, the state is unknonw so we reset.
		// The launcher drops the backend client with the pipe. Its composition and
		// candidate window are discarded before the next key or focus ping rather
		// than here: this can run inside updateStatus() (e.g. the nested
		// onCompositionTerminated request), in the middle of applying a reply.
		connectionLost_ = true;
		noteBackendAvailable(false);
	}
	else {
		lastSuccessfulRpcTick_ = ::GetTickCount64();
		noteBackendAvailable(true);
	}
	return success;
}

// The current user's SID (TOKEN_USER of this process; an AppContainer token has
// it too). Empty on failure.
static std::vector<BYTE> currentUserSid() {
	std::vector<BYTE> sid;
	HANDLE token = NULL;
	if (!::OpenProcessToken(::GetCurrentProcess(), TOKEN_QUERY, &token))
		return sid;
	DWORD size = 0;
	::GetTokenInformation(token, TokenUser, NULL, 0, &size);
	std::vector<BYTE> buffer(size);
	if (size && ::GetTokenInformation(token, TokenUser, buffer.data(), size, &size)) {
		PSID user = reinterpret_cast<TOKEN_USER*>(buffer.data())->User.Sid;
		if (::IsValidSid(user)) {
			sid.resize(::GetLengthSid(user));
			::CopySid(static_cast<DWORD>(sid.size()), sid.data(), user);
		}
	}
	::CloseHandle(token);
	return sid;
}

// The pipe was created by a process of our own account (PIMELauncher sets the
// owner to its user explicitly, also when it runs elevated; acl.rs).
static bool isPipeOwnedByCurrentUser(HANDLE pipe) {
	std::vector<BYTE> user = currentUserSid();
	if (user.empty())
		return false;
	PSID owner = NULL;
	PSECURITY_DESCRIPTOR sd = NULL;
	if (::GetSecurityInfo(pipe, SE_KERNEL_OBJECT, OWNER_SECURITY_INFORMATION, &owner, NULL, NULL, NULL, &sd) != ERROR_SUCCESS)
		return false;
	bool same = owner != NULL && ::EqualSid(owner, user.data());
	::LocalFree(sd);
	return same;
}

// Anchor used solely to resolve this DLL's own HMODULE via GetModuleHandleExW's
// "from address" lookup below (needs an ordinary, non-member function address).
static void thisModuleAnchor() {
}

// <install dir>\PIMELauncher.exe: this DLL lives in an arch subfolder (x86, x64,
// arm64) of the install directory. Empty on failure.
static std::wstring launcherPath() {
	HMODULE hSelf = NULL;
	if (!::GetModuleHandleExW(
			GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
			reinterpret_cast<LPCWSTR>(&thisModuleAnchor),
			&hSelf) || hSelf == NULL) {
		return std::wstring();
	}
	wchar_t selfPath[MAX_PATH] = { 0 };
	if (::GetModuleFileNameW(hSelf, selfPath, MAX_PATH) == 0) {
		return std::wstring();
	}
	std::wstring dllPath(selfPath);
	size_t archDirSlash = dllPath.find_last_of(L"\\/");
	if (archDirSlash == std::wstring::npos) {
		return std::wstring();
	}
	std::wstring archDir = dllPath.substr(0, archDirSlash);
	size_t installDirSlash = archDir.find_last_of(L"\\/");
	if (installDirSlash == std::wstring::npos) {
		return std::wstring();
	}
	return archDir.substr(0, installDirSlash) + L"\\PIMELauncher.exe";
}

// This process runs at medium integrity, as the launcher should: started from a
// low-integrity or AppContainer host it could not write the user's settings,
// started from an elevated one it would run its backends and the settings tool
// elevated.
static bool isMediumIntegrityProcess() {
	HANDLE token = NULL;
	if (!::OpenProcessToken(::GetCurrentProcess(), TOKEN_QUERY, &token))
		return false;
	DWORD size = 0;
	::GetTokenInformation(token, TokenIntegrityLevel, NULL, 0, &size);
	std::vector<BYTE> buffer(size);
	bool medium = false;
	if (size && ::GetTokenInformation(token, TokenIntegrityLevel, buffer.data(), size, &size)) {
		PSID sid = reinterpret_cast<TOKEN_MANDATORY_LABEL*>(buffer.data())->Label.Sid;
		DWORD rid = *::GetSidSubAuthority(sid, *::GetSidSubAuthorityCount(sid) - 1);
		medium = rid >= SECURITY_MANDATORY_MEDIUM_RID && rid < SECURITY_MANDATORY_HIGH_RID;
	}
	::CloseHandle(token);
	return medium;
}

// No launcher pipe at all: PIMELauncher.exe is not running in this session (it
// was ended, or an upgrade stopped it here and restarted it only for the user
// who ran the installer). Start it, at most once every 10 s per process; its
// single-instance mutex lets only one of several such attempts survive.
static void startLauncherIfMissing() {
	static std::atomic<ULONGLONG> lastAttemptTick{ 0 };
	ULONGLONG now = ::GetTickCount64();
	ULONGLONG last = lastAttemptTick.load();
	if (last != 0 && now - last < 10000)
		return;
	if (!lastAttemptTick.compare_exchange_strong(last, now))
		return;
	if (!isMediumIntegrityProcess())
		return;
	std::wstring path = launcherPath();
	if (path.empty() || ::GetFileAttributesW(path.c_str()) == INVALID_FILE_ATTRIBUTES)
		return;
	std::wstring dir = path.substr(0, path.find_last_of(L'\\'));
	std::wstring commandLine = L"\"" + path + L"\"";
	STARTUPINFOW si = { sizeof(si) };
	PROCESS_INFORMATION pi = {};
	// out of the host's job, if it allows that: a job that ends with the app
	// would take the launcher (and every other app's input method) along
	DWORD flags = CREATE_BREAKAWAY_FROM_JOB | CREATE_NEW_PROCESS_GROUP;
	BOOL started = ::CreateProcessW(path.c_str(), &commandLine[0], NULL, NULL, FALSE, flags, NULL, dir.c_str(), &si, &pi);
	if (!started && ::GetLastError() == ERROR_ACCESS_DENIED) {
		flags &= ~CREATE_BREAKAWAY_FROM_JOB;
		started = ::CreateProcessW(path.c_str(), &commandLine[0], NULL, NULL, FALSE, flags, NULL, dir.c_str(), &si, &pi);
	}
	if (started) {
		::CloseHandle(pi.hThread);
		::CloseHandle(pi.hProcess);
	}
}

// 目前行程是否跑在 AppContainer 沙箱裡（UWP：SearchHost、設定、Store 應用）。
// 這類行程即使與使用者同帳號，token 也被過濾，無法對一般行程做 OpenProcess，
// 因此下方的伺服器身分驗證註定失敗——必須跳過，否則所有 UWP 應用的輸入法
// 會整個失效。管道本身的 ACL（PIMELauncher acl.rs 的 SDDL）仍是真正的存取閘門。
static bool isRunningInAppContainer() {
	HANDLE token = NULL;
	if (!::OpenProcessToken(::GetCurrentProcess(), TOKEN_QUERY, &token))
		return false;
	DWORD isAppContainer = 0;
	DWORD retLen = 0;
	BOOL ok = ::GetTokenInformation(token, TokenIsAppContainer,
		&isAppContainer, sizeof(isAppContainer), &retLen);
	::CloseHandle(token);
	return ok && isAppContainer != 0;
}

bool Client::isPipeCreatedByPIMEServer(HANDLE pipe) {
	// security check: make sure that we're connecting to the real PIMELauncher
	// process. Pipe names are shared by the whole machine, so another account
	// (or another process of ours) could create the pipe first.

	// 1. Our own logon session and our own account. These hold in an AppContainer
	// too. The owner check replaces "OpenProcess was denied, so let it pass",
	// which was exactly what a server of another account looks like.
	ULONG serverSession = 0;
	DWORD ourSession = 0;
	if (!::GetNamedPipeServerSessionId(pipe, &serverSession) ||
		!::ProcessIdToSessionId(::GetCurrentProcessId(), &ourSession) ||
		serverSession != ourSession) {
		return false;
	}
	if (!isPipeOwnedByCurrentUser(pipe))
		return false;

	// 2. The server is our PIMELauncher.exe. A UWP/AppContainer process cannot
	// open another process to check that (OpenProcess always fails in the
	// sandbox); the pipe's ACL and owner are what is left to rely on there.
	if (isRunningInAppContainer())
		return true;

	ULONG serverPid = 0;
	if (!GetNamedPipeServerProcessId(pipe, &serverPid)) {
		return false;
	}

	HANDLE serverProcess = ::OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, serverPid);
	if (serverProcess == NULL) {
		// a restricted (e.g. low integrity) process cannot open the launcher
		// either; the owner and session checked above are what it can rely on
		return ::GetLastError() == ERROR_ACCESS_DENIED;
	}
	wchar_t serverPath[MAX_PATH] = { 0 };
	DWORD serverPathLen = MAX_PATH;
	BOOL gotServerPath = ::QueryFullProcessImageNameW(serverProcess, 0, serverPath, &serverPathLen);
	::CloseHandle(serverProcess);
	if (!gotServerPath) {
		return false;
	}

	std::wstring expectedLauncherPath = launcherPath();
	return !expectedLauncherPath.empty() && _wcsicmp(serverPath, expectedLauncherPath.c_str()) == 0;
}

// establish a connection to the specified pipe and returns its handle
// static
HANDLE Client::connectPipe(const wchar_t* pipeName, int timeoutMs) {
	HANDLE pipe = INVALID_HANDLE_VALUE;
	lastConnectError_ = ERROR_SUCCESS;
	const ULONGLONG deadline = ::GetTickCount64() + timeoutMs;
	// Waiting does not reserve the free instance: when many windows connect at the
	// same moment (the input method was switched for the whole session, the backend
	// restarted) another one can open it first. Wait again until the time is up;
	// giving up at once left this window without an input method until the next key.
	for (;;) {
		ULONGLONG now = ::GetTickCount64();
		// 0 would mean the server's default timeout, not "do not wait"
		DWORD remaining = now < deadline ? static_cast<DWORD>(deadline - now) : 1;
		if (!WaitNamedPipe(pipeName, remaining)) {
			lastConnectError_ = ::GetLastError();
			break;
		}
		// SECURITY_IDENTIFICATION: the server may learn who we are but never act as
		// us. Without it a pipe server can impersonate the client at the default
		// SecurityImpersonation level -- with the token of an elevated app the
		// user is typing in, if a rogue process got to create the pipe first.
		// PIMELauncher does not impersonate its clients.
		pipe = CreateFile(pipeName, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING,
			FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, NULL);
		if (pipe != INVALID_HANDLE_VALUE)
			break;
		lastConnectError_ = ::GetLastError();
		if (lastConnectError_ != ERROR_PIPE_BUSY || ::GetTickCount64() >= deadline)
			break;
	}

	if (pipe != INVALID_HANDLE_VALUE) {
		// The pipe is connected; check if it's created by our server.
		if (!isPipeCreatedByPIMEServer(pipe)) {
			CloseHandle(pipe);
			pipe = INVALID_HANDLE_VALUE;
			lastConnectError_ = ERROR_INVALID_OWNER; // for the log: not our launcher's pipe
		}
	}
	return pipe;
}


// Ensure that we're connected to the PIME input method server
// If we are already connected, the method simply returns true;
// otherwise, it tries to establish the connection.
bool Client::waitForRpcConnection(int connectTimeoutMs, int connectAttempts) {
	if (pipe_ != INVALID_HANDLE_VALUE) {
		return true;
	}
	if (::GetTickCount64() < handshakeRetryTick_) {
		return false;
	}

	wstring serverPipeName = getPipeName(L"Launcher");
	int attempts = connectAttempts > 0 ? connectAttempts : 1;
	int timeoutMs = connectTimeoutMs > 0 ? connectTimeoutMs : 0;
	for (int attempt = 0; pipe_ == INVALID_HANDLE_VALUE && attempt < attempts; ++attempt) {
		// try to connect to the server
		pipe_ = connectPipe(serverPipeName.c_str(), timeoutMs);
	}
	if (pipe_ == INVALID_HANDLE_VALUE && lastConnectError_ == ERROR_FILE_NOT_FOUND) {
		// no launcher in this session: start one for the next key
		startLauncherIfMissing();
	}

	if (pipe_ != INVALID_HANDLE_VALUE) {
		// send initialization info to the server for hand-shake.
		shouldWaitConnection_ = false;  // prevent recursive call of waitForRpcConnection
		ULONGLONG handshakeStarted = ::GetTickCount64();
		bool initialized = init();
		if (!initialized) {
			closeRpcConnection();
		}
		else if (isActivated_) {
			// we lost connection while being activated previously
			// re-initialize the whole text service.
			// activate the text service again.
			onActivate();
		}
		shouldWaitConnection_ = true;

		// The launcher accepts the pipe but its backend does not answer. Without a
		// pause every key-down and key-up froze the app for another full timeout.
		// A failure that came back at once costs nothing and is retried at once.
		ULONGLONG now = ::GetTickCount64();
		if (pipe_ != INVALID_HANDLE_VALUE)
			handshakeRetryTick_ = 0;
		else if (now - handshakeStarted >= kSlowHandshakeMs)
			handshakeRetryTick_ = now + kHandshakeRetryDelayMs;
	}
	// if init() or onActivate() RPC fails, the pipe_ might have been closed.
	return pipe_ != INVALID_HANDLE_VALUE;
}

void Client::resetTextServiceState() {
	// we lost connection while being activated previously
	// re-initialize the whole text service.

	// cleanup for the previous instance.
	// remove all buttons

	// some language bar buttons are not unregistered properly
	if (!buttons_.empty()) {
		for (auto& item : buttons_) {
			textService_->removeButton(item.second);
		}
		buttons_.clear();
	}
}

// The connection to the backend was lost and the next request goes to a brand-new
// backend client, which knows nothing about the composition or candidate window
// the old one left on screen. Space, Esc, Enter and Backspace would then pass to
// the app while that stale UI still looks alive, so drop it before reconnecting.
void Client::discardOrphanedUi() {
	connectionLost_ = false;
	if (textService_->isComposing()) {
		// requests its own synchronous edit sessions; whatever preedit text is
		// in the document stays there as typed, but not 新酷音's U+200B
		// placeholder for a lone bopomofo: the old backend client's next reply
		// would have replaced it, the new client's never does
		discardingOrphanedUi_ = true;
		textService_->endCompositionDroppingPlaceholder();
		discardingOrphanedUi_ = false;
	}
	textService_->hideCandidates();
	textService_->candidates_.clear();
	textService_->candidateCursor_ = 0;
	textService_->resetCandidateMessageDisplayStyle();
	textService_->setCandidateMessage(L"");
	textService_->setCandidateHeader(L"");
	textService_->setCandidatePageInfo(L"");
}

void Client::closeRpcConnection() {
	if (pipe_ != INVALID_HANDLE_VALUE) {
		CloseHandle(pipe_);
		pipe_ = INVALID_HANDLE_VALUE;
	}
	if (ioEvent_ && ioEvent_ != INVALID_HANDLE_VALUE) {
		CloseHandle(ioEvent_);
		ioEvent_ = NULL;
	}
	readBuffer_.clear();
}

// \\.\pipe\PIME\<user SID>\<session id>\<base_name>, the name PIMELauncher listens
// on (acl.rs launcher_pipe_name). Pipe names are shared by the whole machine:
// the user name used before let another account take the name first, and the
// same account signed in twice (RDP) shared one launcher.
wstring Client::getPipeName(const wchar_t* base_name) {
	std::vector<BYTE> sid = currentUserSid();
	LPWSTR sidString = NULL;
	if (sid.empty() || !::ConvertSidToStringSidW(sid.data(), &sidString))
		return wstring();
	DWORD session = 0;
	if (!::ProcessIdToSessionId(::GetCurrentProcessId(), &session)) {
		::LocalFree(sidString);
		return wstring();
	}
	wstring pipeName = L"\\\\.\\pipe\\PIME\\";
	pipeName += sidString;
	pipeName += L"\\" + std::to_wstring(session) + L"\\";
	pipeName += base_name;
	::LocalFree(sidString);
	return pipeName;
}


} // namespace PIME
