import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from freshstock.repository import SQLiteInventoryRepository
from freshstock.selection import ProductSelectionService
from freshstock.service import InventoryService


class ProductSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.repository = SQLiteInventoryRepository(Path(self.temp_dir.name) / "selection.sqlite3")
        self.inventory = InventoryService(self.repository)
        self.location = self.inventory.add_location("Холодильник", "refrigerator")
        self.today = date(2026, 12, 10)
        self.selection = ProductSelectionService(self.repository)

    def tearDown(self):
        self.repository.close()
        self.temp_dir.cleanup()

    def add_batch(self, name, quantity, unit, days_left):
        return self.inventory.add_batch({
            "product_name": name,
            "category": "Молочные продукты",
            "quantity": quantity,
            "unit": unit,
            "location_id": self.location.id,
            "received_at": (self.today - timedelta(days=3)).isoformat(),
            "expires_at": (self.today + timedelta(days=days_left)).isoformat(),
        })

    def test_fefo_allocates_from_earliest_expiring_lots_and_excludes_expired(self):
        first = self.add_batch("Молоко", 1, "л", 2)
        second = self.add_batch("Молоко", 2, "л", 5)
        self.add_batch("Молоко", 10, "л", -1)
        self.add_batch("Молоко", 500, "мл", 1)

        options = self.selection.options(today=self.today)
        liter_option = next(option for option in options if option["unit"] == "л")
        plan = self.selection.recommend(liter_option["id"], "2.5", today=self.today)

        self.assertEqual(liter_option["available_quantity"], 3)
        self.assertEqual(plan.available_quantity, 3)
        self.assertEqual(plan.shortage, 0)
        self.assertEqual(
            [(item.batch["id"], item.quantity) for item in plan.allocations],
            [(first.id, 1), (second.id, 1.5)],
        )
        self.assertEqual(len([option for option in options if option["product_name"] == "Молоко"]), 2)

    def test_shortage_is_reported_without_changing_stock(self):
        batch = self.add_batch("Йогурт", 3, "шт.", 1)
        before = self.repository.list_batches()

        plan = self.selection.recommend(batch.id, 5, today=self.today)

        self.assertEqual(plan.available_quantity, 3)
        self.assertEqual(plan.shortage, 2)
        self.assertEqual(self.repository.list_batches(), before)

    def test_expired_lot_cannot_be_selected(self):
        batch = self.add_batch("Творог", 1, "шт.", -1)
        self.assertEqual(self.selection.options(today=self.today), [])
        with self.assertRaisesRegex(ValueError, "Срок выбранной партии"):
            self.selection.recommend(batch.id, 1, today=self.today)


if __name__ == "__main__":
    unittest.main()
