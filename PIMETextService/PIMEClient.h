//
//	Copyright (C) 2014 Hong Jen Yee (PCMan) <pcman.tw@gmail.com>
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

#ifndef _PIME_CLIENT_H_
#define _PIME_CLIENT_H_
#ifndef NDEBUG
#define NDEBUG
#endif
#include "PIMELangBarButton.h"
#include <libIME2/src/EditSession.h>
#include <libIME2/src/KeyEvent.h>
#include <libIME2/src/TextService.h>

#include <nlohmann/json.hpp>
#include <string>
#include <unordered_map>

namespace PIME {

class TextService;

class Client
{
public:
	// create a client connection to the input method server
	// guid is the GUID of the language profile
	Client(TextService* service, REFIID langProfileGuid);
	~Client(void);

	const std::string guid() const {
		return guid_;
	}

	// handlers for the text service
	void onActivate();
	void onDeactivate();
	void onSetFocus();
	void onKillFocus();

	bool filterKeyDown(Ime::KeyEvent& keyEvent);
	bool onKeyDown(Ime::KeyEvent& keyEvent, Ime::EditSession* session);

	bool filterKeyUp(Ime::KeyEvent& keyEvent);
	bool onKeyUp(Ime::KeyEvent& keyEvent, Ime::EditSession* session);
	// the user clicked the index-th candidate shown
	void selectCandidate(int index, Ime::EditSession* session);

	bool onPreservedKey(const GUID& guid);

	bool onCommand(UINT id, Ime::TextService::CommandType type);

	// called when a language bar button needs a menu
	bool onMenu(LangBarButton* btn, ITfMenu* pMenu);

	// called when a language bar button needs a menu
	HMENU onMenu(LangBarButton* btn);

	// called when a compartment value is changed
	void onCompartmentChanged(const GUID& key);

	// called when the keyboard is opened or closed
	void onKeyboardStatusChanged(bool opened);

	// called just before current composition is terminated for doing cleanup.
	void onCompositionTerminated(bool forced);

private:
	static std::wstring getPipeName(const wchar_t* base_name);
	HANDLE connectPipe(const wchar_t* pipeName, int timeoutMs);

	nlohmann::json createRpcRequest(const char* methodName);
	bool callRpcMethod(nlohmann::json& request, nlohmann::json& response, int timeoutMs = 2000, int connectTimeoutMs = 3000, int connectAttempts = 3);
	bool callKeyRpcMethod(nlohmann::json& request, nlohmann::json& response);
	bool recoverStaleBackendClient(nlohmann::json& request, nlohmann::json& response);

	bool isPipeCreatedByPIMEServer(HANDLE pipe);
	bool shouldHoldKeyWhenBackendUnavailable(Ime::KeyEvent& keyEvent) const;
	bool isPendingKey(Ime::KeyEvent& keyEvent) const;
	bool postKeyAfterCommit(HWND target, UINT message, WPARAM wParam, LPARAM lParam);
	static LRESULT CALLBACK keyReplayWindowProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp);
	void noteBackendAvailable(bool available);
	bool waitForRpcConnection(int connectTimeoutMs = 3000, int connectAttempts = 3);
	bool callRpcPipe(HANDLE pipe, const std::string& serializedRequest, std::string& serializedReply, int timeoutMs = 2000);
	bool callPipeIO(bool isRead, void *buffer, DWORD size, DWORD *rlen, int timeoutMs);
	void closeRpcConnection();

	bool init();
	void resetTextServiceState();
	void discardOrphanedUi();

	void addKeyEventToRpcRequest(nlohmann::json& request, Ime::KeyEvent& keyEvent);
	bool sendOnMenu(std::string button_id, nlohmann::json& result);

	bool handleRpcResponse(nlohmann::json& msg, Ime::EditSession* session = nullptr);
	bool isRecoverableBackendStateFailure(const nlohmann::json& response) const;
	int keyEventRpcTimeout() const;

	// Update text service and UI status based on RPC responses.
	void updateSelectionKeys(nlohmann::json& msg);
	void routeMessageToCandidateWindow(nlohmann::json& msg, Ime::EditSession* session);
	void updateCommitString(nlohmann::json& msg, Ime::EditSession* session);
	void updateComposition(nlohmann::json& msg, Ime::EditSession* session, bool& endComposition);
	void updateLanguageButtons(nlohmann::json& msg);
	void updatePreservedKeys(nlohmann::json& msg);
	void updateKeyboardStatus(nlohmann::json& msg);
	void updateCandidateList(nlohmann::json& msg, Ime::EditSession* session);
	void hideCandidateMessage(Ime::EditSession* session);
	void updateUI(nlohmann::json& data);
	void updateStatus(nlohmann::json& msg, Ime::EditSession* session = nullptr);
	// the composition range, written only through these, so ownComposition_
	// knows what in it is ours
	void startOwnComposition(ITfContext* context);
	void setOwnCompositionString(Ime::EditSession* session, const wchar_t* str, int len);
	void dropForeignComposition(Ime::EditSession* session);

private:
	TextService* textService_;
	// filterKeyDown() took this key to commit first; onKeyDown() applies the
	// reply and posts the key to the application again
	nlohmann::json pendingKeyReply_;
	bool hasPendingKeyReply_ = false;
	UINT pendingKeyCode_ = 0;
	LPARAM pendingKeyLParam_ = 0;
	// postKeyAfterCommit(): the key goes back through this window
	HWND keyReplayWindow_ = nullptr;
	bool replayKeyPending_ = false;
	HWND replayTarget_ = nullptr;
	UINT replayMessage_ = 0;
	WPARAM replayWParam_ = 0;
	LPARAM replayLParam_ = 0;
	std::string guid_;
	HANDLE pipe_;
	std::unordered_map<std::string, Ime::ComPtr<PIME::LangBarButton>> buttons_; // map buttons to string IDs
	unsigned int nextSeqNum_;
	bool isActivated_;
	bool shouldWaitConnection_;
	std::string readBuffer_;
	HANDLE ioEvent_;
	ULONGLONG lastSuccessfulRpcTick_;
	ULONGLONG lastFocusPingTick_;
	bool discardingOrphanedUi_; // set while discardOrphanedUi() ends the composition
	// what this client last wrote into the composition range ("" for a composition
	// opened only to place the candidate window: 大易／酷倉 roots)
	std::wstring ownComposition_;
	// set while dropForeignComposition() ends the composition: the backend still
	// composes, it is not told
	bool droppingForeignComposition_ = false;
	// a request lost the connection since discardOrphanedUi() last ran: the UI on
	// screen may belong to a backend client that no longer exists
	bool connectionLost_;
	// when the backend stopped answering (0 while it answers): printable keys are
	// held only for a short while after that, then they reach the app again
	ULONGLONG backendUnavailableSinceTick_;
	// no reconnecting before this tick (0: any time). See kHandshakeRetryDelayMs
	ULONGLONG handshakeRetryTick_ = 0;
	// GetLastError() of the last failed connectPipe(): ERROR_FILE_NOT_FOUND means
	// no launcher is running (startLauncherIfMissing)
	DWORD lastConnectError_;
};

}

#endif // _PIME_CLIENT_H_
