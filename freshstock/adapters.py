"""Adapters between SQLAlchemy records and the application's read models.

The web and service layers work with ordinary dictionaries.  Keeping the
conversion here means that neither layer needs to know about ORM classes.
"""


class BatchRecordAdapter:
    """Adapts a batch ORM record and its storage name to a read-model dict."""

    def __init__(self, batch, location_name: str):
        self.batch = batch
        self.location_name = location_name

    def to_dict(self) -> dict:
        return {
            "id": self.batch.id,
            "product_name": self.batch.product_name,
            "category": self.batch.category,
            "quantity": self.batch.quantity,
            "unit": self.batch.unit,
            "location_id": self.batch.location_id,
            "received_at": self.batch.received_at,
            "expires_at": self.batch.expires_at,
            "created_at": self.batch.created_at,
            "location_name": self.location_name,
        }


class ActivityRecordAdapter:
    """Adapts an activity ORM record to the compact audit-log read model."""

    def __init__(self, activity):
        self.activity = activity

    def to_dict(self) -> dict:
        return {
            "id": self.activity.id,
            "batch_id": self.activity.batch_id,
            "product_name": self.activity.product_name,
            "quantity": self.activity.quantity,
            "unit": self.activity.unit,
            "reason": self.activity.reason,
            "created_at": self.activity.created_at,
        }
