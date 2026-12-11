"""Fast unit tests: domain factories, adapters and the FEFO strategy contract."""

import unittest
from datetime import date
from types import SimpleNamespace

from freshstock.adapters import ActivityRecordAdapter, BatchRecordAdapter
from freshstock.domain import ProductBatch, StorageLocation, expiry_status, positive_quantity
from freshstock.factory import InventoryServiceFactory
from freshstock.selection import FEFOSelectionStrategy, ProductSelectionService


class InMemoryBatchRepository:
    """Small test double: a unit test must not start SQLite."""

    def __init__(self, batches):
        self._batches = batches

    def list_batches(self):
        return list(self._batches)


class DomainFactoryTests(unittest.TestCase):
    def test_factories_normalize_and_keep_explicit_identifiers(self):
        location = StorageLocation.create("  Полка у окна ", "pantry", "location-1")
        batch = ProductBatch.create(
            "  Гречка  ", "Бакалея", "2", "кг", location.id,
            "2026-12-01", "2027-03-01", "batch-1",
        )

        self.assertEqual(location.name, "Полка у окна")
        self.assertEqual(batch.product_name, "Гречка")
        self.assertEqual(batch.id, "batch-1")

    def test_application_factory_builds_an_empty_in_memory_service(self):
        service = InventoryServiceFactory.create(":memory:")
        self.addCleanup(service.repository.close)

        self.assertEqual(service.snapshot()["batches"], [])


class DomainRulesTests(unittest.TestCase):
    def test_positive_quantity_keeps_six_decimal_places(self):
        self.assertEqual(positive_quantity("0.123456", "Количество"), 0.123456)

    def test_expiry_status_marks_tomorrow_as_urgent(self):
        status, days_left, label = expiry_status("2026-12-11", date(2026, 12, 10))

        self.assertEqual((status, days_left, label), ("urgent", 1, "Через 1 дн."))

    def test_factory_rejects_unknown_storage_type(self):
        with self.assertRaisesRegex(ValueError, "тип хранения"):
            StorageLocation.create("Шкаф", "balcony")


class AdapterTests(unittest.TestCase):
    def test_batch_adapter_hides_orm_attribute_names(self):
        record = SimpleNamespace(
            id="batch-1", product_name="Молоко", category="Молочные продукты",
            quantity=1.0, unit="л", location_id="location-1",
            received_at="2026-12-01", expires_at="2026-12-05",
            created_at="2026-12-01 10:00:00",
        )

        view = BatchRecordAdapter(record, "Холодильник").to_dict()

        self.assertEqual(view["location_name"], "Холодильник")
        self.assertEqual(view["product_name"], "Молоко")

    def test_activity_adapter_builds_audit_read_model(self):
        record = SimpleNamespace(
            id="activity-1", batch_id="batch-1", product_name="Молоко",
            quantity=0.5, unit="л", reason="used", created_at="2026-12-02 12:00:00",
        )

        self.assertEqual(ActivityRecordAdapter(record).to_dict()["reason"], "used")


class SelectionStrategyTests(unittest.TestCase):
    def test_fefo_strategy_uses_earliest_expiring_batch_first(self):
        batches = [
            {"id": "late", "quantity": 2, "expires_at": "2026-12-15", "received_at": "2026-12-01"},
            {"id": "soon", "quantity": 1, "expires_at": "2026-12-11", "received_at": "2026-12-01"},
        ]

        allocations, shortage = FEFOSelectionStrategy().allocate(batches, 2, date(2026, 12, 10))

        self.assertEqual([(item.batch["id"], item.quantity) for item in allocations], [("soon", 1), ("late", 1)])
        self.assertEqual(shortage, 0)

    def test_fefo_strategy_skips_expired_batches(self):
        batches = [
            {"id": "expired", "quantity": 10, "expires_at": "2026-12-09", "received_at": "2026-12-01"},
            {"id": "fresh", "quantity": 1, "expires_at": "2026-12-15", "received_at": "2026-12-01"},
        ]

        allocations, shortage = FEFOSelectionStrategy().allocate(batches, 2, date(2026, 12, 10))

        self.assertEqual([(item.batch["id"], item.quantity) for item in allocations], [("fresh", 1)])
        self.assertEqual(shortage, 1)

    def test_selection_service_accepts_repository_test_double(self):
        batches = [{
            "id": "milk-1", "product_name": "Молоко", "unit": "л", "quantity": 1,
            "expires_at": "2026-12-12", "received_at": "2026-12-01", "location_name": "Холодильник",
        }]

        plan = ProductSelectionService(InMemoryBatchRepository(batches)).recommend(
            "milk-1", 1, today=date(2026, 12, 10)
        )

        self.assertEqual(plan.shortage, 0)
        self.assertEqual(plan.allocations[0].batch["id"], "milk-1")
