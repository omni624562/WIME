//
//	Copyright (C) 2013 Hong Jen Yee (PCMan) <pcman.tw@gmail.com>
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

#include "PIMETextService.h"
#include <assert.h>
#include <string>
#include <libIME2/src/ComPtr.h>
#include <libIME2/src/Utils.h>
#include <libIME2/src/LangBarButton.h>
#include "PIMEImeModule.h"
#include "resource.h"
#include <Shellapi.h>
#include <algorithm>
#include <sys/stat.h>

using namespace std;

namespace PIME {

TextService::TextService(ImeModule* module):
	Ime::TextService(module),
	client_(nullptr),
	validCandidateListElementId_(false),
	candidateListElementId_(0),
	candidateWindow_(nullptr),
	candidateWindowParent_(NULL),
	candidateWindowInUse_(false),
	showingCandidates_(false),
	candidateCursor_(0),
	updateFont_(false),
	candPerRow_(10),
	selKeys_(L"1234567890"),
	candUseCursor_(false),
	candFontSize_(12),
	candidateEdgeAvoidance_(true),
	candidatePositionMode_(0),
	candidateOpacity_(100),
	candidatePanelBackground_(RGB(255, 255, 255)),
	candidatePanelBorder_(RGB(218, 221, 227)),
	candidateTextPrimary_(RGB(32, 36, 42)),
	candidateTextSecondary_(RGB(107, 114, 128)),
	candidateHighlightBackground_(RGB(220, 235, 255)),
	candidateHighlightBorder_(RGB(156, 199, 255)),
	candidateHighlightText_(RGB(11, 58, 117)),
	candidateContentMargin_(8),
	candidateTextMargin_(6),
	candidateBorderRadius_(8),
	candidateKeyStyle_(Ime::CandidateWindow::KeyStyleKeycap),
	candidateMessageStyle_(Ime::CandidateWindow::MessageStyleBadge),
	candidateMessageDisplayStyle_(Ime::CandidateWindow::MessageStyleBadge),
	candidateHeaderStyle_(Ime::CandidateWindow::HeaderLabelPlain),
	candidateStableWidth_(false),
	candidateMinWidth_(0),
	candidateStableWidthPx_(0),
	candidateWrapToMaxWidth_(false),
	candidateMinCellChars_(0),
	candidateMaxWidth_(0),
	candWindowDpi_(0),
	candTextScale_(100),
	cachedSelRect_{},
	cachedSelRectValid_(false) {

	updateCandidateTextScale();
	// font for candidate and mesasge windows
	font_ = (HFONT)GetStockObject(DEFAULT_GUI_FONT);
	LOGFONT lf;
	GetObject(font_, sizeof(lf), &lf);
	lf.lfHeight = candFontHeight(); // FIXME: make this configurable
	lf.lfWeight = FW_NORMAL;
	font_ = CreateFontIndirect(&lf);
}

TextService::~TextService(void) {
	if (client_) {
		closeClient();
	}

	destroyCandidateWindow();

	if(font_)
		::DeleteObject(font_);
}

// virtual
void TextService::onActivate() {
	// Since we support multiple language profiles in this text service,
	// we do nothing when the whole text service is activated.
	// Instead, we do the actual initilization for each language profile when it is activated.
	// In PIME, we create different client connections for different language profiles.
}

// virtual
void TextService::onDeactivate() {
	if(client_) {
		closeClient();
	}
}

// ITfTextInputProcessor
STDMETHODIMP TextService::Deactivate() {
	// Switching to another keyboard (Win+Space, Alt+Shift) right after typing a
	// lone bopomofo in 新酷音 would leave its U+200B placeholder in the text:
	// libIME2 ends the composition as is. Ended here, the base finds none.
	endCompositionDroppingPlaceholder();
	return Ime::TextService::Deactivate();
}

// virtual
void TextService::onFocus() {
}

// virtual
void TextService::onSetFocus() {
	if (client_) {
		client_->onSetFocus();
	}
}

// virtual
void TextService::onKillFocus() {
	if (client_)
		client_->onKillFocus();
	// the backends drop their cursor on focus loss too (textService.py onKillFocus)
	candidateCursor_ = 0;
	// The window goes with the focus: the next field may be in another window
	// (the candidate window is owned by the field's top-level window), and a
	// topmost window must not stay behind over other apps even if
	// showingCandidates_ somehow missed it
	destroyCandidateWindow();
	// drop the remembered width when leaving the field so a wide window from
	// one app doesn't carry over to the next
	candidateStableWidthPx_ = 0;
}

// virtual
bool TextService::filterKeyDown(Ime::KeyEvent& keyEvent) {
	// if (keyEvent.isKeyToggled(VK_CAPITAL))
	//	return true;
	if(!client_)
		return false;
	return client_->filterKeyDown(keyEvent);
}

// virtual
bool TextService::onKeyDown(Ime::KeyEvent& keyEvent, Ime::EditSession* session) {
	//if (keyEvent.isKeyToggled(VK_CAPITAL))
	//	return true;
	if (!client_)
		return false;
	return client_->onKeyDown(keyEvent, session);
}

// virtual
bool TextService::filterKeyUp(Ime::KeyEvent& keyEvent) {
	if(!client_)
		return false;
	return client_->filterKeyUp(keyEvent);
}

// virtual
bool TextService::onKeyUp(Ime::KeyEvent& keyEvent, Ime::EditSession* session) {
	if(!client_)
		return false;
	return client_->onKeyUp(keyEvent, session);
}

// virtual
void TextService::onCandidateClicked(int index) {
	if (!client_ || index < 0 || index >= (int)candidates_.size())
		return;
	Ime::ComPtr<ITfContext> context = isComposing() ? compositionContext_ : nullptr;
	if (!context)
		context = currentContext();
	if (!context)
		return;
	// The click comes as a window message, not inside a key event, so TSF may
	// run the sessions later: they keep this object alive until then.
	Ime::ComPtr<TextService> self(this);
	auto run = [&](std::function<void(Ime::EditSession*)> action) {
		auto session = Ime::ComPtr<Ime::EditSession>::make(
			context,
			[self, action](Ime::EditSession* session, TfEditCookie cookie) {
				if (self->client_)
					action(session);
			}
		);
		HRESULT sessionResult;
		context->RequestEditSession(clientId(), session, TF_ES_ASYNCDONTCARE | TF_ES_READWRITE, &sessionResult);
	};
	run([self, index](Ime::EditSession* session) {
		if (self->candidateWindowInUse_ && index < (int)self->candidates_.size())
			self->client_->selectCandidate(index, session);
	});
	// The backend shows the suggestions that follow a commit when the key that
	// committed it is let go; a click has no key, so say so here.
	run([self](Ime::EditSession* session) {
		Ime::KeyEvent keyUp(WM_KEYUP, VK_RETURN, 0);
		if (self->client_->filterKeyUp(keyUp))
			self->client_->onKeyUp(keyUp, session);
	});
}

// virtual
bool TextService::onPreservedKey(const GUID& guid) {
	if(!client_)
		return false;
	// some preserved keys registered in ctor are pressed
	return client_->onPreservedKey(guid);
}


// virtual
bool TextService::onCommand(UINT id, CommandType type) {
	if(!client_)
		return false;
	return client_->onCommand(id, type);
}


// called when a language bar button needs a menu
// virtual
bool TextService::onMenu(LangBarButton* btn, ITfMenu* pMenu) {
	if (client_ != nullptr) {
		return client_->onMenu(btn, pMenu);
	}
	return false;
}

// called when a language bar button needs a menu
// virtual
HMENU TextService::onMenu(LangBarButton* btn) {
	if (client_ != nullptr) {
		return client_->onMenu(btn);
	}
	return NULL;
}


// virtual
void TextService::onCompartmentChanged(const GUID& key) {
	Ime::TextService::onCompartmentChanged(key);
	if(client_)
		client_->onCompartmentChanged(key);
}

// called when the keyboard is opened or closed
// virtual
void TextService::onKeyboardStatusChanged(bool opened) {
	Ime::TextService::onKeyboardStatusChanged(opened);
	if(client_)
		client_->onKeyboardStatusChanged(opened);
	if(opened) { // keyboard is opened
	}
	else { // keyboard is closed
		// end current composition if needed; keys no longer reach the backend,
		// so nothing would ever replace a U+200B placeholder left in it
		endCompositionDroppingPlaceholder();
		// no list until the keyboard opens again: no window kept for it either
		destroyCandidateWindow();
	}
}

// called just before current composition is terminated for doing cleanup.
// if forced is true, the composition is terminated by others, such as
// the input focus is grabbed by another application.
// if forced is false, the composition is terminated gracefully by endComposition().
// virtual
void TextService::onCompositionTerminated(bool forced) {
	// we do special handling here for forced composition termination.
	if(forced) {
		// we're still editing our composition and have something in the preedit buffer.
		// however, some other applications grabs the focus and force us to terminate
		// our composition.
		if (showingCandidates() || candidateWindowInUse_) // disable candidate window if it's opened
			hideCandidates();
	}
	// called for every end of the composition (endComposition() and the app's)
	compositionContext_ = nullptr;
	if(client_)
		client_->onCompositionTerminated(forced);
}

void TextService::startComposition(ITfContext* context) {
	Ime::TextService::startComposition(context);
	compositionContext_ = isComposing() ? context : nullptr;
}

static const wchar_t kZeroWidthSpace = 0x200B;

// 新酷音 composes a lone bopomofo, shown in the candidate header, as a U+200B
// placeholder (chewing_ime.py) to keep the composition open. Only the backend's
// next reply replaces it, so ending the composition any other way leaves an
// invisible character in the user's text (search, URLs, file names, code).
static bool isPlaceholderComposition(const std::wstring& text) {
	return !text.empty() && text.find_first_not_of(kZeroWidthSpace) == std::wstring::npos;
}

void TextService::endCompositionDroppingPlaceholder() {
	if (!isComposing())
		return;
	// The composition's own document, not necessarily the focused one:
	// Client::onSetFocus() may discard a composition left in another document.
	Ime::ComPtr<ITfContext> context = compositionContext_;
	if (!context)
		context = currentContext();
	if (!context)
		return;
	// a separate synchronous session first: endComposition() requests its own
	HRESULT sessionResult;
	auto clearPlaceholder = Ime::ComPtr<Ime::EditSession>::make(
		context,
		[this](Ime::EditSession* session, TfEditCookie cookie) {
			if (isPlaceholderComposition(compositionString(session)))
				setCompositionString(session, L"", 0);
		}
	);
	context->RequestEditSession(clientId(), clearPlaceholder, TF_ES_SYNC | TF_ES_READWRITE, &sessionResult);
	endComposition(context);
}

void TextService::onLangProfileActivated(REFIID lang) {
	// Sometimes, Windows does not deactivate the old language profile before
	// activating the new one. So here we do it by ourselves.
	// If a new profile is activated, but there is an old one remaining active,
	// deactive it first.
	if (client_ != nullptr)
		closeClient();

	// create a new client connection to the input method server for the language profile
	client_ = std::make_unique<Client>(this, lang);
	client_->onActivate();
}

void TextService::onLangProfileDeactivated(REFIID lang) {
	closeClient();
}

// A list (candidates or a message) goes into the window: the one kept hidden
// since the last list, or a new one. Creating a window for every list cost
// 1-2 ms of the UI thread per character typed (大易/酷倉 each character,
// 新酷音 each syllable).
void TextService::createCandidateWindow(Ime::EditSession* session) {
	if (candidateWindowInUse_)
		return;
	// 每次組字開窗時讀一次「文字大小」（一個登錄值），不在每個按鍵讀
	updateCandidateTextScale();
	HWND parent = compositionWindow(session);
	if (candidateWindow_) {
		// Not for another document's window (it would be owned by the wrong
		// top-level window), nor once Windows has destroyed it with its owner
		if (parent != candidateWindowParent_ || candidateWindow_->hwnd() == NULL)
			candidateWindow_ = nullptr;
	}
	if (!candidateWindow_) {
		candidateWindow_ = new Ime::CandidateWindow(this, session); // assigning to smart ptr also inrease ref count
		candidateWindow_->Release();  // decrease ref count caused by new
		candidateWindowParent_ = parent;

		candidateWindow_->setFont(font_);
		applyCandidateWindowStyle();
	}
	else {
		// the width carried over from the last list, as a new window starts with
		candidateWindow_->resetStableWidth();
		candidateWindow_->seedStableWidth(candidateStableWidthPx_);
	}
	candidateWindowInUse_ = true;
	auto elementMgr = Ime::ComPtr<ITfUIElementMgr>::queryFrom(threadMgr());
	if (elementMgr) {
		BOOL pbShow = false;
		if (validCandidateListElementId_ =
			(elementMgr->BeginUIElement(candidateWindow_, &pbShow, &candidateListElementId_) == S_OK)) {
			candidateWindow_->Show(TRUE);
		}
	}
}

void TextService::updateCandidates(Ime::EditSession* session) {
	createCandidateWindow(session);
	updateCandidateWindowDpi(session);
	candidateWindow_->clear();
	candidateWindow_->setTextRows(candidateMessage_, candidateHeader_, candidatePageInfo_);

	// FIXME: is this the right place to do it?
	if (updateFont_) {
		// font for candidate and mesasge windows
		LOGFONT lf;
		GetObject(font_, sizeof(lf), &lf);
		HFONT oldFont = font_;
		lf.lfHeight = candFontHeight(); // apply the new size
		if (!candFontName_.empty()) { // apply new font name
			wcsncpy(lf.lfFaceName, candFontName_.c_str(), 31);
		}
		font_ = CreateFontIndirect(&lf); // create new font
		if (candidateWindow_) {
			// the window holds the same old handle and setFont() deletes it;
			// deleting it here as well would double-delete the HFONT
			candidateWindow_->setFont(font_);
		}
		else if (oldFont) {
			::DeleteObject(oldFont);
		}
		updateFont_ = false;
	}

	candidateWindow_->setUseCursor(candUseCursor_);
	candidateWindow_->setCandPerRow(candPerRow_);

	// the items in the candidate list should not exceed the
	// number of available keys used to select them.
	assert(candidates_.size() <= selKeys_.size());
	// assert is compiled out in release builds: clamp so a backend page
	// larger than the key set cannot index selKeys_ out of bounds
	size_t shownCandidates = candidates_.size() <= selKeys_.size() ? candidates_.size() : selKeys_.size();
	for (size_t i = 0; i < shownCandidates; ++i) {
		candidateWindow_->add(candidates_[i], selKeys_[i]);
	}
	// clear() put the highlight back on the first item. A list laid out again
	// (re-shown after the app ended the composition, or redrawn without the
	// message) keeps the item the backend's Enter would pick.
	candidateWindow_->setCurrentSel(candidateCursor_);
	candidateWindow_->recalculateSize();
	candidateWindow_->refresh();

	moveCandidateWindow(session);

	notifyCandidateListChanged();
}

void TextService::notifyCandidateListChanged() {
	// nothing to tell about the window kept hidden between lists
	if (!candidateWindowInUse_ || !candidateWindow_)
		return;
	if (validCandidateListElementId_) {
		auto elementMgr = Ime::ComPtr<ITfUIElementMgr>::queryFrom(threadMgr());
		if (elementMgr) {
			elementMgr->UpdateUIElement(candidateListElementId_);
		}
	}
	// GetUpdatedFlags() 回報的是「上次 UpdateUIElement 之後」改了什麼
	candidateWindow_->resetUpdatedFlags();
	// 只在有 UIA 用戶端（Narrator 等）在聽時才送事件，平常只比對幾個短字串
	candidateWindow_->syncAccessibility();
}

void TextService::updateCandidatesWindow(Ime::EditSession* session) {
    if (candidateWindowInUse_ && candidateWindow_) {
        // reuse the edge-avoidance logic so the candidate window does not get
        // clamped on top of the composition line when near the screen bottom
        moveCandidateWindow(session);
    }
}

void TextService::setCandidateTheme(COLORREF panelBackground,
	COLORREF panelBorder,
	COLORREF textPrimary,
	COLORREF textSecondary,
	COLORREF highlightBackground,
	COLORREF highlightBorder,
	COLORREF highlightText) {
	if (
		candidatePanelBackground_ == panelBackground &&
		candidatePanelBorder_ == panelBorder &&
		candidateTextPrimary_ == textPrimary &&
		candidateTextSecondary_ == textSecondary &&
		candidateHighlightBackground_ == highlightBackground &&
		candidateHighlightBorder_ == highlightBorder &&
		candidateHighlightText_ == highlightText
	)
		return;
	candidatePanelBackground_ = panelBackground;
	candidatePanelBorder_ = panelBorder;
	candidateTextPrimary_ = textPrimary;
	candidateTextSecondary_ = textSecondary;
	candidateHighlightBackground_ = highlightBackground;
	candidateHighlightBorder_ = highlightBorder;
	candidateHighlightText_ = highlightText;
	applyCandidateWindowStyle();
}

void TextService::setCandidateSpacing(int contentMargin, int textMargin, int borderRadius) {
	if (
		candidateContentMargin_ == contentMargin &&
		candidateTextMargin_ == textMargin &&
		candidateBorderRadius_ == borderRadius
	)
		return;
	candidateContentMargin_ = contentMargin;
	candidateTextMargin_ = textMargin;
	candidateBorderRadius_ = borderRadius;
	applyCandidateWindowStyle();
}

void TextService::applyCandidateWindowStyle() {
	if (!candidateWindow_)
		return;
	candidateWindow_->setTheme(candidatePanelBackground_,
		candidatePanelBorder_,
		candidateTextPrimary_,
		candidateTextSecondary_,
		candidateHighlightBackground_,
		candidateHighlightBorder_,
		candidateHighlightText_);
	// 間距與寬度以候選窗所在螢幕的 DPI 縮放（96 = 100%）
	candidateWindow_->setSpacing(
		scaleForCandDpi(candidateContentMargin_),
		scaleForCandDpi(candidateTextMargin_),
		scaleForCandDpi(candidateBorderRadius_));
	candidateWindow_->setKeyStyle(candidateKeyStyle_);
	candidateWindow_->setMessageStyle(candidateMessageDisplayStyle_);
	candidateWindow_->setHeaderLabelStyle(candidateHeaderStyle_);
	candidateWindow_->setStableWidth(candidateStableWidth_, scaleForCandDpi(candidateMinWidth_));
	candidateWindow_->setMaxWidth(candidateWrapToMaxWidth_, scaleForCandDpi(candidateMaxWidth_));
	candidateWindow_->setMinCellChars(candidateMinCellChars_);
	candidateWindow_->seedStableWidth(candidateStableWidthPx_);
	applyCandidateWindowOpacity();
}

void TextService::applyCandidateWindowOpacity() {
	if (!candidateWindow_)
		return;
	HWND hwnd = candidateWindow_->hwnd();
	if (!hwnd)
		return;
	LONG_PTR exStyle = ::GetWindowLongPtr(hwnd, GWL_EXSTYLE);
	// 高對比佈景主題下不做半透明：背後的內容透出來會降低對比
	if (candidateOpacity_ >= 100 || candidateWindow_->highContrast()) {
		// 拿掉 layered 屬性，避免不透明時仍多付一層合成成本
		if (exStyle & WS_EX_LAYERED)
			::SetWindowLongPtr(hwnd, GWL_EXSTYLE, exStyle & ~WS_EX_LAYERED);
		return;
	}
	if (!(exStyle & WS_EX_LAYERED))
		::SetWindowLongPtr(hwnd, GWL_EXSTYLE, exStyle | WS_EX_LAYERED);
	::SetLayeredWindowAttributes(hwnd, 0, static_cast<BYTE>(candidateOpacity_ * 255 / 100), LWA_ALPHA);
}

bool TextService::cachedSelectionRect(Ime::EditSession* session, RECT* out) {
	if (!cachedSelRectValid_) {
		if (!selectionRect(session, &cachedSelRect_))
			return false;
		cachedSelRectValid_ = true;
	}
	*out = cachedSelRect_;
	return true;
}

void TextService::clearSelRectCache() {
	cachedSelRectValid_ = false;
}

void TextService::moveCandidateWindow(Ime::EditSession* session) {
	if (!candidateWindow_)
		return;

	RECT textRect;
	if (!cachedSelectionRect(session, &textRect))
		return;

	int width = 0;
	int height = 0;
	candidateWindow_->size(&width, &height);

	// 固定位置模式：置於文字所在螢幕的工作區下緣置中，不跟隨游標、
	// 不遮蓋輸入處附近的內容
	if (candidatePositionMode_ == 1) {
		HMONITOR monitor = ::MonitorFromRect(&textRect, MONITOR_DEFAULTTONEAREST);
		MONITORINFO mi;
		mi.cbSize = sizeof(mi);
		if (::GetMonitorInfo(monitor, &mi)) {
			const RECT& work = mi.rcWork;
			int x = work.left + ((work.right - work.left) - width) / 2;
			int y = work.bottom - height - scaleForCandDpi(12);
			if (x < work.left)
				x = work.left;
			if (y < work.top)
				y = work.top;
			candidateWindow_->move(x, y);
			return;
		}
	}

	int x = textRect.left;
	int y = textRect.bottom + 4;
	if (candidateEdgeAvoidance_) {
		RECT desired = { textRect.left, y, textRect.left + width, y + height };
		HMONITOR monitor = ::MonitorFromRect(&desired, MONITOR_DEFAULTTONEAREST);
		MONITORINFO mi;
		mi.cbSize = sizeof(mi);
		if (::GetMonitorInfo(monitor, &mi)) {
			const RECT& work = mi.rcWork;
			if (x + width > work.right)
				x = work.right - width;
			if (x < work.left)
				x = work.left;

			if (y + height > work.bottom && textRect.top - height - 4 >= work.top)
				y = textRect.top - height - 4;
			else if (y + height > work.bottom)
				y = work.bottom - height;
			if (y < work.top)
				y = work.top;
		}
	}

	candidateWindow_->move(x, y);
}

void TextService::refreshCandidates() {
	notifyCandidateListChanged();
}

// show candidate list window
void TextService::showCandidates(Ime::EditSession* session) {
	// TODO: implement ITfCandidateListUIElement interface to support UI less mode
	// Great reference: http://msdn.microsoft.com/en-us/library/windows/desktop/aa966970(v=vs.85).aspx

	// NOTE: in Windows 8 store apps, candidate window should be owned by
	// composition window, which can be returned by TextService::compositionWindow().
	// Otherwise, the candidate window cannot be shown.
	// Ime::CandidateWindow handles this internally. If you create your own
	// candidate window, you need to call TextService::isImmersive() to check
	// if we're in a Windows store app. If isImmersive() returns true,
	// The candidate window created should be a child window of the composition window.
	// Please see Ime::CandidateWindow::CandidateWindow() for an example.
	createCandidateWindow(session);
	showingCandidates_ = true;
}

// hide candidate list window
void TextService::hideCandidates() {
	if (candidateWindowInUse_ && candidateWindow_) {
		// carry over the stable width, but cap it at the configured minimum so
		// width grown during one character's candidate list doesn't persist into
		// the next character (it would otherwise only ever grow, never shrink)
		int grown = candidateWindow_->stableWidthPx();
		candidateStableWidthPx_ = (candidateMinWidth_ > 0)
			? min(grown, candidateMinWidth_)
			: grown;
		candidateWindow_->Show(FALSE);
	}
	if (validCandidateListElementId_) {
		auto elementMgr = Ime::ComPtr<ITfUIElementMgr>::queryFrom(threadMgr());
		if (elementMgr) {
			elementMgr->EndUIElement(candidateListElementId_);
			candidateListElementId_ = 0;
			validCandidateListElementId_ = false;
		}
	}
	// the window stays, hidden, for the next list (createCandidateWindow())
	candidateWindowInUse_ = false;
	showingCandidates_ = false;
}

void TextService::destroyCandidateWindow() {
	hideCandidates();
	candidateWindow_ = nullptr;
	candidateWindowParent_ = NULL;
}

void TextService::updateLangButtons() {
}

// 目前候選窗所在螢幕的 DPI；視窗未建立時退回系統 DPI
static UINT dpiForWindow(HWND hwnd) {
	typedef UINT(WINAPI* GetDpiForWindowFunc)(HWND);
	static GetDpiForWindowFunc pGetDpiForWindow = []() {
		HMODULE user32 = ::GetModuleHandleW(L"user32.dll");
		return user32 ? (GetDpiForWindowFunc)::GetProcAddress(user32, "GetDpiForWindow") : nullptr;
	}();
	if (hwnd && pGetDpiForWindow) {
		UINT dpi = pGetDpiForWindow(hwnd);
		if (dpi)
			return dpi;
	}
	UINT dpi = 96;
	HDC hdc = ::GetDC(NULL);
	if (hdc) {
		dpi = ::GetDeviceCaps(hdc, LOGPIXELSY);
		::ReleaseDC(NULL, hdc);
	}
	return dpi;
}

int TextService::candFontHeight() {
	UINT dpi = candWindowDpi_ ? candWindowDpi_ : dpiForWindow(NULL);
	// 點數 × DPI / 72，再乘上「設定 > 協助工具 > 文字大小」的比例
	return -MulDiv(candFontSize_, MulDiv(dpi, candTextScale_, 100), 72);
}

// 「設定 > 協助工具 > 文字大小」（100%–225%）。Win32 沒有查詢 API（WinRT 的
// UISettings.TextScaleFactor 讀的是同一個值），直接讀登錄；讀不到（例如某些
// AppContainer）就當 100%。
static int readTextScalePercent() {
	DWORD value = 0;
	DWORD size = sizeof(value);
	if (::RegGetValueW(HKEY_CURRENT_USER, L"Software\\Microsoft\\Accessibility", L"TextScaleFactor",
			RRF_RT_REG_DWORD, NULL, &value, &size) == ERROR_SUCCESS &&
		value >= 100 && value <= 225) {
		return static_cast<int>(value);
	}
	return 100;
}

void TextService::updateCandidateTextScale() {
	int scale = readTextScalePercent();
	if (scale == candTextScale_)
		return;
	candTextScale_ = scale;
	updateFont_ = true; // 下次 updateCandidates() 以新比例重建字型
}

int TextService::scaleForCandDpi(int value) const {
	if (!candWindowDpi_ || candWindowDpi_ == 96)
		return value;
	return ::MulDiv(value, candWindowDpi_, 96);
}

// 候選窗「要移過去」的位置所在螢幕的 DPI。
// 每螢幕 DPI 感知（per-monitor）的程式（Chrome、Teams、Windows Terminal、多數新程式）
// 裡，視窗的 DPI 跟著所在螢幕走；候選窗新建時在 (0,0)（主螢幕），排版後才移到
// 游標旁，所以要先用游標所在螢幕的 DPI 排版，不能用視窗現在的位置。其他程式
// （系統 DPI 或不感知）座標一律是系統 DPI，換螢幕由 Windows 縮放，維持原本算法。
static UINT dpiForCandidateTarget(const RECT* target, HWND hwnd) {
	// Windows 10 1607+；型別自己定義，不受 WINVER 影響
	typedef HANDLE(WINAPI* GetThreadDpiAwarenessContextFunc)();
	typedef int(WINAPI* GetAwarenessFromDpiAwarenessContextFunc)(HANDLE);
	const int perMonitorAware = 2; // DPI_AWARENESS_PER_MONITOR_AWARE（v1、v2 都是）
	typedef HRESULT(WINAPI* GetDpiForMonitorFunc)(HMONITOR, int, UINT*, UINT*);
	static GetThreadDpiAwarenessContextFunc pGetThreadContext = nullptr;
	static GetAwarenessFromDpiAwarenessContextFunc pGetAwareness = nullptr;
	static GetDpiForMonitorFunc pGetDpiForMonitor = []() {
		HMODULE user32 = ::GetModuleHandleW(L"user32.dll");
		if (user32) {
			pGetThreadContext = (GetThreadDpiAwarenessContextFunc)::GetProcAddress(user32, "GetThreadDpiAwarenessContext");
			pGetAwareness = (GetAwarenessFromDpiAwarenessContextFunc)::GetProcAddress(user32, "GetAwarenessFromDpiAwarenessContext");
		}
		// shcore.dll（Windows 8.1+）；系統 DLL，只從 System32 載入
		HMODULE shcore = ::LoadLibraryExW(L"shcore.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
		return shcore ? (GetDpiForMonitorFunc)::GetProcAddress(shcore, "GetDpiForMonitor") : nullptr;
	}();
	if (target && pGetThreadContext && pGetAwareness && pGetDpiForMonitor &&
		pGetAwareness(pGetThreadContext()) == perMonitorAware) {
		HMONITOR monitor = ::MonitorFromRect(target, MONITOR_DEFAULTTONEAREST);
		UINT dpiX = 0, dpiY = 0;
		if (monitor && SUCCEEDED(pGetDpiForMonitor(monitor, 0 /* MDT_EFFECTIVE_DPI */, &dpiX, &dpiY)) && dpiY)
			return dpiY;
	}
	return dpiForWindow(hwnd);
}

// 候選窗要顯示在不同 DPI 的螢幕時，重建字型並重套間距
void TextService::updateCandidateWindowDpi(Ime::EditSession* session) {
	if (!candidateWindow_)
		return;
	RECT target;
	bool hasTarget = session && cachedSelectionRect(session, &target);
	int dpi = (int)dpiForCandidateTarget(hasTarget ? &target : nullptr, candidateWindow_->hwnd());
	if (dpi == candWindowDpi_)
		return;
	candWindowDpi_ = dpi;
	candidateStableWidthPx_ = 0; // 舊 DPI 量出來的寬度不再適用
	updateFont_ = true;
	applyCandidateWindowStyle();
}

void TextService::closeClient() {
	// deactive currently active language profile
	if (client_) {
		// disconnect from the server
		client_->onDeactivate();
		client_ = nullptr;
		// detroy UI resources
		destroyCandidateWindow();
	}
}

} // namespace PIME
