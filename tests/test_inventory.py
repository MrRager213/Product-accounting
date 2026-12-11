import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from freshstock.domain import ProductBatch, StorageLocation, expiry_status
from freshstock.repository import SQLiteInventoryRepository
from freshstock.service import InventoryService
from freshstock.web import create_server


class InventoryDomainTests(unittest.TestCase):
    def test_domain_objects_reject_invalid_values(self):
        with self.assertRaisesRegex(ValueError, "название места"):
            StorageLocation.create("  ", "pantry")
        with self.assertRaisesRegex(ValueError, "больше нуля"):
            ProductBatch.create("Молоко", "Другое", 0, "л", "fridge", "2026-12-01", "2026-12-10")
        with self.assertRaisesRegex(ValueError, "не более 6 знаков"):
            ProductBatch.create("Молоко", "Другое", "0.1234567", "л", "fridge", "2026-12-01", "2026-12-10")
        with self.assertRaisesRegex(ValueError, "раньше даты поступления"):
            ProductBatch.create("Молоко", "Другое", 1, "л", "fridge", "2026-12-10", "2026-12-09")
        with self.assertRaisesRegex(ValueError, "корректную дату"):
            ProductBatch.create("Молоко", "Другое", 1, "л", "fridge", "2026-02-30", "2026-12-10")

    def test_expiry_status_uses_calendar_days(self):
        today = date(2026, 12, 10)
        self.assertEqual(expiry_status("2026-12-10", today)[0], "today")
        self.assertEqual(expiry_status("2026-12-13", today)[0], "urgent")
        self.assertEqual(expiry_status("2026-12-09", today)[0], "expired")
        self.assertEqual(expiry_status("2026-12-20", today)[0], "fresh")


class InventoryServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "inventory.sqlite3"
        self.repository = SQLiteInventoryRepository(self.database)
        self.service = InventoryService(self.repository)
        self.location = self.service.add_location("Холодильник", "refrigerator")
        self.batch = self.service.add_batch({
            "product_name": "Молоко",
            "category": "Молочные продукты",
            "quantity": "2",
            "unit": "л",
            "location_id": self.location.id,
            "received_at": "2026-12-01",
            "expires_at": "2026-12-10",
        })

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_write_off_updates_stock_and_records_audit_entry(self):
        self.service.write_off(self.batch.id, "0.5", "used")
        self.service.write_off(self.batch.id, "1.5", "expired")
        state = self.service.snapshot()
        self.assertEqual(state["batches"], [])
        self.assertEqual(len(state["activity"]), 2)
        self.assertEqual(state["activity"][0]["reason"], "expired")
        self.assertEqual(state["activity"][1]["quantity"], 0.5)

    def test_invalid_write_off_does_not_change_stock(self):
        with self.assertRaisesRegex(ValueError, "больше остатка"):
            self.service.write_off(self.batch.id, "2.1", "used")
        with self.assertRaisesRegex(ValueError, "причину"):
            self.service.write_off(self.batch.id, "1", "unknown")
        self.assertEqual(self.repository.list_batches()[0]["quantity"], 2)
        self.assertEqual(self.repository.list_activity(), [])

    def test_location_uniqueness_and_deletion_constraints(self):
        with self.assertRaisesRegex(ValueError, "уже существует"):
            self.service.add_location("холодильник", "refrigerator")
        with self.assertRaisesRegex(ValueError, "сохранены партии"):
            self.service.remove_location(self.location.id)

    def test_batch_and_write_off_survive_repository_reopen(self):
        self.service.write_off(self.batch.id, "0.25", "used")
        reopened = InventoryService(SQLiteInventoryRepository(self.database))
        self.assertEqual(reopened.snapshot()["batches"][0]["quantity"], 1.75)
        self.assertEqual(len(reopened.snapshot()["activity"]), 1)


class InventoryWebTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(__file__).resolve().parents[1]
        self.service = InventoryService(SQLiteInventoryRepository(Path(self.temp_dir.name) / "web.sqlite3"))
        self.service.seed_demo_data()
        self.server = create_server(("127.0.0.1", 0), self.service, root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        self.opener = build_opener(HTTPRedirectHandler())

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp_dir.cleanup()

    def test_dashboard_and_inventory_render_and_filter(self):
        dashboard = self.opener.open(self.base_url + "/").read().decode()
        self.assertIn("Добро пожаловать", dashboard)
        self.assertIn("Молоко 3.2%", dashboard)
        response = self.opener.open(self.base_url + "/inventory?expiry=urgent").read().decode()
        self.assertIn("Авокадо", response)
        self.assertNotIn("Овсяные хлопья", response)
        for path, expected in (
            ("/selection", "Подбор продуктов"),
            ("/locations", "Морозилка"),
            ("/batches/new", "Сохранить партию"),
            ("/locations/new", "Добавить место"),
            ("/styles.css", "--green"),
        ):
            page = self.opener.open(self.base_url + path).read().decode()
            self.assertIn(expected, page)

    def test_batch_form_rejects_expiry_before_received_date(self):
        payload = urlencode({
            "product_name": "Творог",
            "category": "Молочные продукты",
            "quantity": "1",
            "unit": "шт.",
            "location_id": self.service.snapshot()["locations"][0]["id"],
            "received_at": "2026-12-10",
            "expires_at": "2026-12-09",
        }).encode()
        request = Request(self.base_url + "/batches/create", data=payload, method="POST")
        with self.assertRaises(HTTPError) as response:
            self.opener.open(request)
        self.assertEqual(response.exception.code, 400)
        self.assertIn("не может быть раньше", response.exception.read().decode())
        self.assertNotIn("Творог", [batch["product_name"] for batch in self.service.snapshot()["batches"]])

    def test_write_off_form_commits_remaining_quantity_and_history(self):
        batch = next(item for item in self.service.snapshot()["batches"] if item["product_name"] == "Авокадо")
        payload = urlencode({
            "batch_id": batch["id"],
            "quantity": "1",
            "reason": "used",
        }).encode()
        request = Request(self.base_url + "/write-off", data=payload, method="POST")
        page = self.opener.open(request).read().decode()
        self.assertIn("Списание сохранено", page)
        remaining = next(
            item for item in self.service.repository.list_batches()
            if item["product_name"] == "Авокадо"
        )
        self.assertEqual(remaining["quantity"], 2)
        self.assertEqual(self.service.snapshot()["activity"][0]["product_name"], "Авокадо")

    def test_selection_route_returns_fefo_plan_without_writing_off(self):
        avocado = next(
            option for option in self.server.selection_service.options()
            if option["product_name"] == "Авокадо"
        )
        payload = urlencode({
            "batch_id": avocado["id"],
            "quantity": "4",
        }).encode()
        request = Request(self.base_url + "/selection", data=payload, method="POST")

        page = self.opener.open(request).read().decode()

        self.assertIn("ПЛАН ПОДБОРА", page)
        self.assertIn("Не хватает", page)
        remaining = next(
            item for item in self.service.repository.list_batches()
            if item["product_name"] == "Авокадо"
        )
        self.assertEqual(remaining["quantity"], 3)
        self.assertEqual(self.service.snapshot()["activity"], [])


if __name__ == "__main__":
    unittest.main()
