"""Boot temporary demo POS v1.0.0 server and capture live UI screenshot for README."""

import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from run_pos import DEMO_ITEMS
from src.pos.api import create_pos_http_server
from src.pos.ledger import PosLedger
from src.pos.money import baht_to_satang


def capture() -> None:
    out_png = Path("assets/cashier-terminal.png").resolve()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        ledger = PosLedger(Path(tmp) / "shot.sqlite3")
        for code, name, price, qty, cat, cost, rop in DEMO_ITEMS:
            ledger.upsert_product(
                code, name, baht_to_satang(price), qty,
                category=cat, cost_satang=baht_to_satang(cost), reorder_point=rop,
            )
        ledger.open_shift("แคชเชียร์กะเช้า", 50000)
        ledger.checkout_sale([("8850999320007", 2), ("8851123212014", 1)], "CASH", 5000)
        ledger.hold_bill([{"barcode": "8850100011118", "qty": 3}], note="ลูกค้าหยิบของเพิ่ม")
        ledger.set_manager_pin("2569")

        srv = create_pos_http_server("127.0.0.1", 0, ledger, shop_name="ร้านชำชุมชน (Thai Retail POS v1.0.0)")
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        url = f"http://127.0.0.1:{port}/"
        time.sleep(0.4)

        captured = False
        prof_dir = Path(tmp) / "browser_prof"
        prof_dir.mkdir(parents=True, exist_ok=True)
        shot_tmp = Path(tmp) / "new_ui.png"

        candidates = [
            (["chromium", "chromium-browser", "google-chrome", "brave-browser"],
             lambda b: [b, "--headless", "--disable-gpu", f"--user-data-dir={prof_dir}", "--window-size=1440,940", f"--screenshot={shot_tmp}", url]),
            (["firefox", "librewolf"],
             lambda b: [b, "--headless", "--no-remote", "-profile", str(prof_dir), f"--screenshot={shot_tmp}", "--window-size=1440,940", url]),
        ]
        try:
            for names, cmd_fn in candidates:
                if captured:
                    break
                for name in names:
                    exe = shutil.which(name)
                    if not exe:
                        continue
                    subprocess.run(cmd_fn(exe), timeout=20, capture_output=True)
                    if shot_tmp.is_file() and shot_tmp.stat().st_size > 20_000:
                        shutil.copy2(shot_tmp, out_png)
                        print(f"Captured fresh v1.0.0 UI screenshot via {name} ({out_png.stat().st_size:,} bytes)")
                        captured = True
                        break
        finally:
            srv.shutdown()
            srv.server_close()
            ledger.close()

        if not captured:
            print("Kept existing assets/cashier-terminal.png (no local headless browser binary found).")


if __name__ == "__main__":
    capture()
