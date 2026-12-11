from dataclasses import dataclass
from datetime import date
import math
import re
from uuid import uuid4


LOCATION_TYPES = {
    "refrigerator": "Холодильник",
    "freezer": "Морозилка",
    "pantry": "Кладовая",
    "other": "Другое",
}

WRITE_OFF_REASONS = {
    "used": "Использовано",
    "spoiled": "Испорчено",
    "expired": "Истёк срок годности",
    "other": "Другое",
}


def new_id() -> str:
    return str(uuid4())


def positive_quantity(value: float | str, label: str) -> float:
    try:
        quantity = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label} должно быть числом больше нуля.") from error
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError(f"{label} должно быть числом больше нуля.")
    if round(quantity, 6) != quantity:
        raise ValueError(f"{label} может содержать не более 6 знаков после запятой.")
    return round(quantity, 6)


def parse_date(value: str, label: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"Укажите корректную дату: {label.lower()}.")
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Укажите корректную дату: {label.lower()}.") from error


def expiry_status(expiry_date: str, today: date | None = None) -> tuple[str, int, str]:
    expires = parse_date(expiry_date, "Срок годности")
    days_left = (expires - (today or date.today())).days
    if days_left < 0:
        return "expired", days_left, "Просрочено"
    if days_left == 0:
        return "today", days_left, "Сегодня"
    if days_left <= 3:
        return "urgent", days_left, f"Через {days_left} дн."
    return "fresh", days_left, expires.strftime("%d.%m.%Y")


@dataclass(frozen=True)
class StorageLocation:
    name: str
    location_type: str
    id: str

    @classmethod
    def create(cls, name: str, location_type: str, identifier: str | None = None):
        normalized = name.strip() if isinstance(name, str) else ""
        if not normalized:
            raise ValueError("Введите название места хранения.")
        if len(normalized) > 50:
            raise ValueError("Название места хранения не должно превышать 50 символов.")
        if location_type not in LOCATION_TYPES:
            raise ValueError("Выберите корректный тип хранения.")
        return cls(normalized, location_type, identifier or new_id())


@dataclass(frozen=True)
class ProductBatch:
    product_name: str
    category: str
    quantity: float
    unit: str
    location_id: str
    received_at: str
    expires_at: str
    id: str

    @classmethod
    def create(
        cls,
        product_name: str,
        category: str,
        quantity: float | str,
        unit: str,
        location_id: str,
        received_at: str,
        expires_at: str,
        identifier: str | None = None,
    ):
        normalized_name = product_name.strip() if isinstance(product_name, str) else ""
        if not normalized_name:
            raise ValueError("Введите название продукта.")
        if len(normalized_name) > 80:
            raise ValueError("Название продукта не должно превышать 80 символов.")
        parsed_quantity = positive_quantity(quantity, "Количество")
        received = parse_date(received_at, "Дата поступления")
        expires = parse_date(expires_at, "Срок годности")
        if expires < received:
            raise ValueError("Срок годности не может быть раньше даты поступления.")
        if not location_id:
            raise ValueError("Выберите место хранения.")
        if not unit:
            raise ValueError("Выберите единицу измерения.")
        return cls(
            normalized_name,
            category.strip() or "Другое",
            parsed_quantity,
            unit,
            location_id,
            received.isoformat(),
            expires.isoformat(),
            identifier or new_id(),
        )
