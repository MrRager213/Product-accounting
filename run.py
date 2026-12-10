from pathlib import Path
import threading
import webbrowser

from freshstock.repository import SQLiteInventoryRepository
from freshstock.service import InventoryService
from freshstock.web import create_server


ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / "data" / "inventory.sqlite3"


def main() -> None:
    service = InventoryService(SQLiteInventoryRepository(DATABASE))
    service.seed_demo_data()
    server = create_server(("127.0.0.1", 8000), service, ROOT)
    address = "http://127.0.0.1:8000"
    print(f"Fresh Stock is running at {address}")
    browser = threading.Timer(0.8, webbrowser.open, args=(address,))
    browser.daemon = True
    browser.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
