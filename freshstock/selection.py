from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date

from freshstock.domain import expiry_status, positive_quantity


@dataclass(frozen=True)
class BatchAllocation:
    batch: dict
    quantity: float


@dataclass(frozen=True)
class SelectionPlan:
    product_name: str
    unit: str
    requested_quantity: float
    available_quantity: float
    allocations: tuple[BatchAllocation, ...]
    shortage: float


class SelectionStrategy(ABC):
    @abstractmethod
    def allocate(self, batches, requested_quantity, today):
        raise NotImplementedError


class FEFOSelectionStrategy(SelectionStrategy):
    def allocate(self, batches, requested_quantity, today):
        eligible = [
            batch for batch in batches
            if batch["quantity"] > 0 and expiry_status(batch["expires_at"], today)[0] != "expired"
        ]
        ordered = sorted(
            eligible,
            key=lambda batch: (batch["expires_at"], batch["received_at"], batch["id"]),
        )
        remaining = requested_quantity
        allocations = []
        for batch in ordered:
            amount = round(min(batch["quantity"], remaining), 6)
            if amount <= 0:
                break
            allocations.append(BatchAllocation(batch=batch, quantity=amount))
            remaining = round(remaining - amount, 6)
            if remaining <= 0:
                break
        return tuple(allocations), max(remaining, 0)


class ProductSelectionService:
    def __init__(self, repository, strategy: SelectionStrategy | None = None):
        self.repository = repository
        self.strategy = strategy or FEFOSelectionStrategy()

    def options(self, today=None):
        reference_date = today or date.today()
        batches = self.repository.list_batches()
        groups = {}
        for batch in batches:
            if expiry_status(batch["expires_at"], reference_date)[0] == "expired":
                continue
            key = (batch["product_name"].casefold(), batch["unit"])
            group = groups.get(key)
            if group is None:
                groups[key] = {
                    "id": batch["id"],
                    "product_name": batch["product_name"],
                    "unit": batch["unit"],
                    "expires_at": batch["expires_at"],
                    "location_name": batch["location_name"],
                    "available_quantity": batch["quantity"],
                }
            else:
                group["available_quantity"] = round(
                    group["available_quantity"] + batch["quantity"], 6
                )
                if batch["expires_at"] < group["expires_at"]:
                    group.update({
                        "id": batch["id"],
                        "expires_at": batch["expires_at"],
                        "location_name": batch["location_name"],
                    })
        return sorted(
            groups.values(),
            key=lambda option: (option["product_name"].casefold(), option["unit"]),
        )

    def recommend(self, batch_id, quantity, today=None):
        requested = positive_quantity(quantity, "Количество для подбора")
        batches = self.repository.list_batches()
        chosen_batch = next((batch for batch in batches if batch["id"] == batch_id), None)
        if chosen_batch is None:
            raise ValueError("Выбранная партия недоступна. Обновите список продуктов.")

        reference_date = today or date.today()
        if expiry_status(chosen_batch["expires_at"], reference_date)[0] == "expired":
            raise ValueError("Срок выбранной партии уже истёк. Выберите другой продукт.")

        product_batches = [
            batch for batch in batches
            if batch["product_name"].casefold() == chosen_batch["product_name"].casefold()
            and batch["unit"] == chosen_batch["unit"]
            and expiry_status(batch["expires_at"], reference_date)[0] != "expired"
        ]
        allocations, shortage = self.strategy.allocate(product_batches, requested, reference_date)
        available = round(sum(batch["quantity"] for batch in product_batches), 6)
        return SelectionPlan(
            product_name=chosen_batch["product_name"],
            unit=chosen_batch["unit"],
            requested_quantity=requested,
            available_quantity=available,
            allocations=allocations,
            shortage=shortage,
        )
