from datetime import date, timedelta
import sqlite3

from freshstock.domain import (
    LOCATION_TYPES,
    WRITE_OFF_REASONS,
    ProductBatch,
    StorageLocation,
    new_id,
)


class InventoryService:
    def __init__(self, repository):
        self.repository = repository

    def snapshot(self):
        return {
            "locations": self.repository.list_locations(),
            "batches": self.repository.list_batches(),
            "activity": self.repository.list_activity(),
        }

    def add_location(self, name, location_type):
        location = StorageLocation.create(name, location_type)
        try:
            self.repository.add_location(location)
        except sqlite3.IntegrityError as error:
            raise ValueError("Место с таким названием уже существует.") from error
        return location

    def remove_location(self, location_id):
        if not self.repository.location_exists(location_id):
            raise ValueError("Место хранения не найдено.")
        if self.repository.location_has_batches(location_id):
            raise ValueError("Нельзя удалить место, пока в нём сохранены партии.")
        if not self.repository.remove_location(location_id):
            raise ValueError("Место хранения не найдено.")

    def add_batch(self, values):
        batch = ProductBatch.create(
            product_name=values.get("product_name", ""),
            category=values.get("category", ""),
            quantity=values.get("quantity", ""),
            unit=values.get("unit", ""),
            location_id=values.get("location_id", ""),
            received_at=values.get("received_at", ""),
            expires_at=values.get("expires_at", ""),
        )
        if not self.repository.location_exists(batch.location_id):
            raise ValueError("Выбранное место хранения не найдено.")
        self.repository.add_batch(batch)
        return batch

    def write_off(self, batch_id, quantity, reason):
        try:
            amount = float(quantity)
        except (TypeError, ValueError) as error:
            raise ValueError("Количество для списания должно быть числом больше нуля.") from error
        if not 0 < amount < float("inf"):
            raise ValueError("Количество для списания должно быть числом больше нуля.")
        if round(amount, 6) != amount:
            raise ValueError("Количество для списания может содержать не более 6 знаков после запятой.")
        amount = round(amount, 6)
        if reason not in WRITE_OFF_REASONS:
            raise ValueError("Выберите причину списания.")
        self.repository.write_off(batch_id, amount, reason, new_id())

    def seed_demo_data(self):
        if not self.repository.is_empty():
            return
        today = date.today()
        locations = [
            self.add_location("Холодильник", "refrigerator"),
            self.add_location("Морозилка", "freezer"),
            self.add_location("Кладовая", "pantry"),
        ]
        examples = [
            ("Молоко 3.2%", "Молочные продукты", 1, "л", 0, 2),
            ("Авокадо", "Овощи и фрукты", 3, "шт.", 0, 1),
            ("Куриное филе", "Мясо и рыба", 0.65, "кг", 0, 4),
            ("Йогурт натуральный", "Молочные продукты", 4, "шт.", 0, 0),
            ("Замороженная малина", "Овощи и фрукты", 0.4, "кг", 1, 120),
            ("Овсяные хлопья", "Бакалея", 0.8, "кг", 2, 210),
        ]
        for name, category, quantity, unit, location_index, days_left in examples:
            self.add_batch({
                "product_name": name,
                "category": category,
                "quantity": quantity,
                "unit": unit,
                "location_id": locations[location_index].id,
                "received_at": (today - timedelta(days=5)).isoformat(),
                "expires_at": (today + timedelta(days=days_left)).isoformat(),
            })


__all__ = ["InventoryService", "LOCATION_TYPES", "WRITE_OFF_REASONS"]
