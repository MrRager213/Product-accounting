from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, func, select, text, update
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool, StaticPool

from freshstock.adapters import ActivityRecordAdapter, BatchRecordAdapter
from freshstock.models import ActivityRecord, Base, BatchRecord, LocationRecord


class SQLiteInventoryRepository:
    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
            engine_url = URL.create("sqlite", database=self.database_path)
            # A short-lived connection per session avoids keeping a file lock
            # after a request and makes the repository safe to close on Windows.
            engine_options = {
                "connect_args": {"check_same_thread": False, "timeout": 10},
                "poolclass": NullPool,
            }
        else:
            engine_url = URL.create("sqlite", database=":memory:")
            engine_options = {
                "connect_args": {"check_same_thread": False},
                "poolclass": StaticPool,
            }

        self.engine = create_engine(engine_url, **engine_options)
        event.listen(self.engine, "connect", self._enable_foreign_keys)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)
        Base.metadata.create_all(self.engine)

    @staticmethod
    def _enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.close()

    @contextmanager
    def _session(self):
        with self._sessions() as session:
            with session.begin():
                yield session

    def list_locations(self):
        with self._sessions() as session:
            records = session.scalars(
                select(LocationRecord).order_by(LocationRecord.name)
            ).all()
            return [
                {"id": item.id, "name": item.name, "type": item.type}
                for item in records
            ]

    def list_batches(self, include_depleted=False):
        statement = (
            select(BatchRecord, LocationRecord.name)
            .join(BatchRecord.location)
            .order_by(BatchRecord.expires_at, BatchRecord.product_name)
        )
        if not include_depleted:
            statement = statement.where(BatchRecord.quantity > 0)
        with self._sessions() as session:
            return [
                BatchRecordAdapter(batch, location_name).to_dict()
                for batch, location_name in session.execute(statement)
            ]

    def get_batch(self, batch_id):
        statement = (
            select(BatchRecord, LocationRecord.name)
            .join(BatchRecord.location)
            .where(BatchRecord.id == batch_id, BatchRecord.quantity > 0)
        )
        with self._sessions() as session:
            result = session.execute(statement).one_or_none()
            if result is None:
                return None
            batch, location_name = result
            return BatchRecordAdapter(batch, location_name).to_dict()

    def list_activity(self, limit=5, offset=0):
        statement = select(ActivityRecord).order_by(
            ActivityRecord.created_at.desc(),
            text("rowid DESC"),
        )
        if limit is not None:
            statement = statement.limit(limit).offset(offset)
        with self._sessions() as session:
            records = session.scalars(statement).all()
            return [ActivityRecordAdapter(item).to_dict() for item in records]

    def count_activity(self):
        with self._sessions() as session:
            return session.scalar(select(func.count()).select_from(ActivityRecord))

    def add_location(self, location):
        with self._session() as session:
            session.add(LocationRecord(
                id=location.id,
                name=location.name,
                name_key=location.name.casefold(),
                type=location.location_type,
            ))

    def remove_location(self, location_id):
        with self._session() as session:
            location = session.get(LocationRecord, location_id)
            if location is None:
                return False
            session.delete(location)
        return True

    def location_exists(self, location_id):
        with self._sessions() as session:
            return session.scalar(
                select(LocationRecord.id).where(LocationRecord.id == location_id)
            ) is not None

    def location_has_batches(self, location_id):
        with self._sessions() as session:
            return session.scalar(
                select(BatchRecord.id)
                .where(BatchRecord.location_id == location_id)
                .limit(1)
            ) is not None

    def add_batch(self, batch):
        with self._session() as session:
            session.add(BatchRecord(
                id=batch.id,
                product_name=batch.product_name,
                category=batch.category,
                quantity=batch.quantity,
                unit=batch.unit,
                location_id=batch.location_id,
                received_at=batch.received_at,
                expires_at=batch.expires_at,
            ))

    def update_batch(self, batch):
        with self._session() as session:
            record = session.get(BatchRecord, batch.id)
            if record is None or record.quantity <= 0:
                return False
            record.product_name = batch.product_name
            record.category = batch.category
            record.quantity = batch.quantity
            record.unit = batch.unit
            record.location_id = batch.location_id
            record.received_at = batch.received_at
            record.expires_at = batch.expires_at
        return True

    def write_off(self, batch_id, amount, reason, activity_id):
        with self._session() as session:
            batch = session.get(BatchRecord, batch_id)
            if batch is None:
                raise ValueError("Партия не найдена.")
            if amount > batch.quantity:
                raise ValueError(
                    f"Нельзя списать больше остатка: {batch.quantity:g} {batch.unit}."
                )

            result = session.execute(
                update(BatchRecord)
                .where(BatchRecord.id == batch_id, BatchRecord.quantity >= amount)
                .values(quantity=func.round(BatchRecord.quantity - amount, 6))
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                raise ValueError(
                    "Остаток партии изменился. Обновите страницу и повторите списание."
                )
            session.add(ActivityRecord(
                id=activity_id,
                batch_id=batch.id,
                product_name=batch.product_name,
                quantity=amount,
                unit=batch.unit,
                reason=reason,
            ))

    def is_empty(self):
        with self._sessions() as session:
            return session.scalar(select(func.count()).select_from(LocationRecord)) == 0

    def close(self):
        """Освободить соединения SQLite при остановке приложения или теста."""
        self.engine.dispose()
