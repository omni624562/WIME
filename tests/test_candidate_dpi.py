"""The candidate window is laid out with the DPI of the monitor it is about to
be shown on, not the monitor it happens to be on.

A new candidate window is created at (0,0), on the primary monitor, and only
moved next to the caret after the layout. updateCandidates() used to take the
DPI from the window's current position, so in per-monitor DPI aware programs
(Chrome, Teams, Windows Terminal) on a laptop with a 2K screen at 150% and an
external screen at 100%, the list on the external screen was drawn at 150%
(and with the window kept between lists, the first list after moving to the
other screen had the old size).

The C++ cannot run here, so these tests read the source the way
test_candidate_cursor.py does."""

import os
import re
import unittest


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.path.pardir))
TEXT_SERVICE_CPP = os.path.join(ROOT, "PIMETextService", "PIMETextService.cpp")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _function(source, signature):
    """The body of a function defined at column 0, without its // comments."""
    match = re.search(r"\n" + re.escape(signature) + r"\s*\{(.*?)\n\}", source, re.S)
    if match is None:
        raise AssertionError("function not found: " + signature)
    return re.sub(r"//[^\n]*", "", match.group(1))


class CandidateDpiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = _read(TEXT_SERVICE_CPP)

    def test_dpi_comes_from_where_the_window_will_be(self):
        body = _function(self.source, "void TextService::updateCandidateWindowDpi(Ime::EditSession* session)")
        self.assertIn("cachedSelectionRect(session", body)
        self.assertIn("dpiForCandidateTarget(", body)

    def test_per_monitor_aware_programs_use_the_caret_monitor(self):
        body = _function(self.source, "static UINT dpiForCandidateTarget(const RECT* target, HWND hwnd)")
        self.assertIn("GetDpiForMonitor", body)
        self.assertIn("MonitorFromRect(target", body)
        self.assertIn("perMonitorAware", body)
        # programs that are not per-monitor aware keep the window's (system) DPI
        self.assertRegex(body, r"return dpiForWindow\(hwnd\);\s*$")

    def test_dpi_is_updated_before_the_layout(self):
        body = _function(self.source, "void TextService::updateCandidates(Ime::EditSession* session)")
        dpi = body.index("updateCandidateWindowDpi(session)")
        self.assertLess(dpi, body.index("recalculateSize()"))
        self.assertLess(dpi, body.index("updateFont_"))
        self.assertLess(dpi, body.index("moveCandidateWindow(session)"))


if __name__ == "__main__":
    unittest.main()
