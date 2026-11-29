import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import urlopen

from src.pos.api import create_pos_http_server
from src.pos.ledger import PosLedger


class TestPosTouchscreenSupport(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.ledger = PosLedger(Path(self.tmp.name) / "touch_test.sqlite3")
        self.server = create_pos_http_server("127.0.0.1", 0, self.ledger)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.ledger.close()
        self.tmp.cleanup()

    def _fetch_text(self, path: str) -> str:
        with urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=4) as resp:
            return resp.read().decode("utf-8")

    def test_touchscreen_numpad_and_fullscreen_controls_present_in_html(self) -> None:
        html = self._fetch_text("/")
        self.assertIn('id="touch-numpad"', html)
        self.assertIn('id="btn-fullscreen"', html)
        self.assertIn('id="btn-toggle-numpad"', html)
        self.assertIn('user-scalable=no', html)
        for key in ("7", "8", "9", "00", "BACKSPACE", "CLEAR", "ENTER"):
            self.assertIn(f'data-numkey="{key}"', html)

    def test_touchscreen_css_enforces_manipulation_and_pos_touch_targets(self) -> None:
        css = self._fetch_text("/styles.css")
        self.assertIn("touch-action: manipulation;", css)
        self.assertIn(".numpad-grid", css)
        self.assertIn(".numpad-key", css)
        self.assertIn(".touch-qty-btn", css)

    def test_touchscreen_js_wires_numpad_controller_and_kiosk_fullscreen(self) -> None:
        js = self._fetch_text("/app.js")
        self.assertIn("function handleNumpadKey", js)
        self.assertIn("requestFullscreen", js)
        self.assertIn("touch-qty-btn", js)


if __name__ == "__main__":
    unittest.main()
