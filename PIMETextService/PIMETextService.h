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

#ifndef NODE_TEXT_SERVICE_H
#define NODE_TEXT_SERVICE_H

#include <LibIME2/src/TextService.h>
#include <LibIME2/src/CandidateWindow.h>
#include <LibIME2/src/EditSession.h>
#include <LibIME2/src/LangBarButton.h>
#include "PIMEImeModule.h"
#include <sys/types.h>
#include "PIMEClient.h"
#include <memory>


namespace PIME {

class TextService: public Ime::TextService {
	friend class Client;
public:
	TextService(ImeModule* module);

	virtual void onActivate();
	virtual void onDeactivate();

	// ITfTextInputProcessor: switching to another keyboard deactivates the text
	// service, and libIME2's Deactivate() ends an open composition as is
	STDMETHODIMP Deactivate() override;

	virtual void onFocus();
	virtual void onSetFocus();
	virtual void onKillFocus();

	virtual bool filterKeyDown(Ime::KeyEvent& keyEvent);
	virtual bool onKeyDown(Ime::KeyEvent& keyEvent, Ime::EditSession* session);

	virtual bool filterKeyUp(Ime::KeyEvent& keyEvent);
	virtual bool onKeyUp(Ime::KeyEvent& keyEvent, Ime::EditSession* session);

	virtual void onCandidateClicked(int index);

	virtual bool onPreservedKey(const GUID& guid);

	virtual bool onCommand(UINT id, CommandType type);

	// called when a language bar button needs a menu
	virtual bool onMenu(LangBarButton* btn, ITfMenu* pMenu);

	// called when a language bar button needs a menu
	virtual HMENU onMenu(LangBarButton* btn);

	// called when a compartment value is changed
	virtual void onCompartmentChanged(const GUID& key);

	// called when the keyboard is opened or closed
	virtual void onKeyboardStatusChanged(bool opened);

	// called just before current composition is terminated for doing cleanup.
	// if forced is true, the composition is terminated by others, such as
	// the input focus is grabbed by another application.
	// if forced is false, the composition is terminated gracefully by endComposition().
	virtual void onCompositionTerminated(bool forced);

	virtual void onLangProfileActivated(REFIID lang);

	virtual void onLangProfileDeactivated(REFIID lang);

	// methods called by PIME::Client

	// Hides Ime::TextService::startComposition() to remember the context the
	// composition was started in (libIME2 keeps its ITfComposition private), so
	// endCompositionDroppingPlaceholder() can end it in its own document.
	void startComposition(ITfContext* context);

	// Ends the composition when no backend reply will replace its text (a lost
	// backend client, the keyboard closed, the text service deactivated). The
	// text stays in the document as typed, except 新酷音's U+200B placeholder,
	// which is cleared first. Not covered: libIME2's OnEndEdit() ending it when
	// the selection leaves it, and the app terminating it.
	void endCompositionDroppingPlaceholder();

	int candPerRow() const {
		return candPerRow_;
	}

	void setCandPerRow(int candPerRow) {
		candPerRow_ = candPerRow;
	}

	std::wstring selKeys() const {
		return selKeys_;
	}

	void setSelKeys(std::wstring selKeys) {
		selKeys_ = selKeys;
	}

	bool candUseCursor() const {
		return candUseCursor_;
	}

	void setCandUseCursor(bool candUseCursor) {
		candUseCursor_ = candUseCursor;
	}

	std::wstring candFontName() const {
		return candFontName_;
	}

	void setCandFontName(std::wstring candFontName) {
		candFontName_ = candFontName;
		updateFont_ = true;
	}

	int candFontSize() {
		return candFontSize_;
	}

	void setCandFontSize(int candFontSize) {
		candFontSize_ = candFontSize;
		updateFont_ = true;
	}

	bool showingCandidates() {
		return showingCandidates_;
	}

	// the candidate window is up but lists no candidates, only a backend message
	bool showingMessageOnly() const {
		return showingCandidates_ && candidates_.empty() && !candidateMessage_.empty();
	}

	const std::wstring& candidateHeader() const {
		return candidateHeader_;
	}

	void setCandidateHeader(const std::wstring& header) {
		candidateHeader_ = header;
	}

	void setCandidatePageInfo(const std::wstring& info) {
		candidatePageInfo_ = info;
	}

	void setCandidateMessage(const std::wstring& message) {
		candidateMessage_ = message;
	}

	void setCandidateTheme(COLORREF panelBackground,
		COLORREF panelBorder,
		COLORREF textPrimary,
		COLORREF textSecondary,
		COLORREF highlightBackground,
		COLORREF highlightBorder,
		COLORREF highlightText);

	void setCandidateSpacing(int contentMargin, int textMargin, int borderRadius);

	void setCandidateKeyStyle(int keyStyle) {
		if (candidateKeyStyle_ == keyStyle)
			return;
		candidateKeyStyle_ = keyStyle;
		applyCandidateWindowStyle();
	}

	void setCandidateMessageStyle(int messageStyle) {
		if (candidateMessageStyle_ == messageStyle && candidateMessageDisplayStyle_ == messageStyle)
			return;
		candidateMessageStyle_ = messageStyle;
		candidateMessageDisplayStyle_ = messageStyle;
		applyCandidateWindowStyle();
	}

	void setCandidateMessageDisplayStyle(int messageStyle) {
		if (candidateMessageDisplayStyle_ == messageStyle)
			return;
		candidateMessageDisplayStyle_ = messageStyle;
		if (candidateWindow_)
			candidateWindow_->setMessageStyle(candidateMessageDisplayStyle_);
	}

	void resetCandidateMessageDisplayStyle() {
		setCandidateMessageDisplayStyle(candidateMessageStyle_);
	}

	void setCandidateHeaderStyle(int headerStyle) {
		if (candidateHeaderStyle_ == headerStyle)
			return;
		candidateHeaderStyle_ = headerStyle;
		if (candidateWindow_)
			candidateWindow_->setHeaderLabelStyle(candidateHeaderStyle_);
	}

	void setCandidateStableWidth(bool enabled, int minWidth) {
		if (candidateStableWidth_ == enabled && candidateMinWidth_ == minWidth)
			return;
		candidateStableWidth_ = enabled;
		candidateMinWidth_ = minWidth;
		candidateStableWidthPx_ = 0;
		applyCandidateWindowStyle();
	}

	// see Ime::CandidateWindow::setMinCellChars()
	void setCandidateMinCellChars(int chars) {
		if (candidateMinCellChars_ == chars)
			return;
		candidateMinCellChars_ = chars;
		candidateStableWidthPx_ = 0;
		applyCandidateWindowStyle();
	}

	void setCandidateMaxWidth(bool wrapToMaxWidth, int maxWidth) {
		if (candidateWrapToMaxWidth_ == wrapToMaxWidth && candidateMaxWidth_ == maxWidth)
			return;
		candidateWrapToMaxWidth_ = wrapToMaxWidth;
		candidateMaxWidth_ = maxWidth;
		candidateStableWidthPx_ = 0;
		applyCandidateWindowStyle();
	}

	void setCandidateEdgeAvoidance(bool enabled) {
		candidateEdgeAvoidance_ = enabled;
	}

	// 0 = 跟隨游標（預設），1 = 固定在螢幕工作區下緣置中
	void setCandidatePositionMode(int mode) {
		candidatePositionMode_ = (mode == 1) ? 1 : 0;
	}

	// 30~100（百分比），100 = 不透明
	void setCandidateOpacity(int percent) {
		if (percent < 30)
			percent = 30;
		else if (percent > 100)
			percent = 100;
		if (candidateOpacity_ == percent)
			return;
		candidateOpacity_ = percent;
		applyCandidateWindowOpacity();
	}

	// candidate window
	void showCandidates(Ime::EditSession* session);
	void updateCandidates(Ime::EditSession* session);
    void updateCandidatesWindow(Ime::EditSession* session);
	void hideCandidates();

	// a candidate list is laid out in the window (from createCandidateWindow()
	// until hideCandidates()); the window itself outlives that, hidden, for the
	// next list
	bool candidateWindowInUse() const {
		return candidateWindowInUse_;
	}

	void refreshCandidates();


private:
	virtual ~TextService(void);  // COM object should only be deleted using Release()


	void updateLangButtons(); // update status of language bar buttons

	void createCandidateWindow(Ime::EditSession* session);
	void destroyCandidateWindow();
	void applyCandidateWindowStyle();
	void applyCandidateWindowOpacity();
	void moveCandidateWindow(Ime::EditSession* session);
	int candFontHeight();
	int scaleForCandDpi(int value) const;
	void updateCandidateWindowDpi(Ime::EditSession* session);
	void updateCandidateTextScale();
	// 候選窗改變後通知 TSF UIElement（UI-less 程式）與 UI Automation（螢幕報讀軟體）
	void notifyCandidateListChanged();

	void closeClient();

	bool cachedSelectionRect(Ime::EditSession* session, RECT* out);
	void clearSelRectCache();

private:
	bool validCandidateListElementId_;
	DWORD candidateListElementId_;
	Ime::ComPtr<Ime::CandidateWindow> candidateWindow_; // this is a ref-counted COM object and should not be managed with std::unique_ptr
	HWND candidateWindowParent_; // the composition window candidateWindow_ was created for
	bool candidateWindowInUse_;
	bool showingCandidates_;
	std::vector<std::wstring> candidates_; // current candidate list
	// the backend's cursor in candidates_, kept with the list while the window is
	// hidden: a bare showCandidates:true re-shows both, and Enter picks this item
	int candidateCursor_;
	HFONT font_;
	bool updateFont_;
	int candPerRow_;
	std::wstring selKeys_;
	bool candUseCursor_;
	std::wstring candFontName_;
	std::wstring candidateHeader_;
	std::wstring candidatePageInfo_;
	std::wstring candidateMessage_;
	int candFontSize_;
	bool candidateEdgeAvoidance_;
	int candidatePositionMode_; // 0 = 跟隨游標，1 = 螢幕下緣置中
	int candidateOpacity_; // 30~100（百分比）
	COLORREF candidatePanelBackground_;
	COLORREF candidatePanelBorder_;
	COLORREF candidateTextPrimary_;
	COLORREF candidateTextSecondary_;
	COLORREF candidateHighlightBackground_;
	COLORREF candidateHighlightBorder_;
	COLORREF candidateHighlightText_;
	int candidateContentMargin_;
	int candidateTextMargin_;
	int candidateBorderRadius_;
	int candidateKeyStyle_;
	int candidateMessageStyle_;
	int candidateMessageDisplayStyle_;
	int candidateHeaderStyle_;
	bool candidateStableWidth_;
	int candidateMinWidth_;
	int candidateStableWidthPx_; // grown width carried across candidate window recreation
	bool candidateWrapToMaxWidth_;
	int candidateMinCellChars_;
	int candidateMaxWidth_;
	int candWindowDpi_; // DPI of the monitor hosting the candidate window (96 = 100%)
	int candTextScale_; // Windows「文字大小」設定（100 = 100%），候選字型跟著放大

	// Per-updateStatus-pass cache: avoids repeated cross-process GetTextExt calls.
	RECT cachedSelRect_;
	bool cachedSelRectValid_;

	std::unique_ptr<Client> client_; // connection client
	GUID currentLangProfile_;
	// the document the open composition lives in; null when not composing
	Ime::ComPtr<ITfContext> compositionContext_;
};

}

#endif
