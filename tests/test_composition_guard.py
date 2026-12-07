"""Text the IME did not write is never cleared or replaced with the composition.

大易 and 酷倉 show their roots in the candidate header and open the TSF
composition empty, only to place the candidate window at the caret. In
Chromium (browsers, LINE, Teams, Claude Desktop) text put at an empty
composition ends up inside its range. Committing or clearing the composition
then replaced the range: with a root typed, Ctrl+V (or Space, Esc) deleted the
text before the caret. Reproduced on beta22 in Edge by having the page insert
text while a root was pending: the next key deleted it.

Client writes the composition only through startOwnComposition() and
setOwnCompositionString(), which remember what it wrote; before a reply is
applied, dropForeignComposition() ends a composition holding text it did not
write, without telling the backend (which still composes the roots).

The C++ cannot run here, so these tests read the source the way
test_candidate_cursor.py does."""

import os
import re
import unittest


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.path.pardir))
CLIENT_CPP = os.path.join(ROOT, "PIMETextService", "PIMEClient.cpp")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _function(source, signature):
    """The body of a function defined at column 0, without its // comments."""
    match = re.search(r"\n" + re.escape(signature) + r"\s*\{(.*?)\n\}", source, re.S)
    if match is None:
        raise AssertionError("function not found: " + signature)
    return re.sub(r"//[^\n]*", "", match.group(1))


class CompositionGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = _read(CLIENT_CPP)

    def test_client_writes_the_composition_only_through_the_tracking_helpers(self):
        code = re.sub(r"//[^\n]*", "", self.source)
        starts = re.findall(r"textService_->startComposition\(", code)
        sets = re.findall(r"textService_->setCompositionString\(", code)
        # once each, inside startOwnComposition() / setOwnCompositionString()
        self.assertEqual(len(starts), 1)
        self.assertEqual(len(sets), 1)
        self.assertIn("textService_->startComposition(",
                      _function(self.source, "void Client::startOwnComposition(ITfContext* context)"))
        self.assertIn("textService_->setCompositionString(",
                      _function(self.source, "void Client::setOwnCompositionString(Ime::EditSession* session, const wchar_t* str, int len)"))

    def test_foreign_text_ends_the_composition_without_changing_it(self):
        body = _function(self.source, "void Client::dropForeignComposition(Ime::EditSession* session)")
        self.assertIn("ownComposition_.empty()", body)
        self.assertIn("compositionString(session)", body)
        self.assertIn("endComposition(", body)
        self.assertNotIn("setCompositionString", body)
        self.assertNotIn("SetText", body)
        # the backend still composes the roots: not told
        self.assertIn("droppingForeignComposition_ = true", body)
        terminated = _function(self.source, "void Client::onCompositionTerminated(bool forced)")
        self.assertIn("droppingForeignComposition_", terminated)

    def test_checked_before_a_reply_changes_the_composition(self):
        body = _function(self.source, "void Client::updateStatus(json& msg, Ime::EditSession* session)")
        guard = body.index("dropForeignComposition(session)")
        self.assertLess(guard, body.index("updateCandidateList(msg, session)"))
        self.assertLess(guard, body.index("updateCommitString(msg, session)"))
        self.assertLess(guard, body.index("updateComposition(msg, session, endComposition)"))


if __name__ == "__main__":
    unittest.main()
