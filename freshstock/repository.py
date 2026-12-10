import sqlite3
from contextlib import contextmanager
from pathlib import Path


class SQLiteInventoryRepository:
    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self):
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS locations (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL UNIQUE,
                    type TEXT NOT NULL CHECK (type IN ('refrigerator', 'freezer', 'pantry', 'other'))
                );
                CREATE TABLE IF NOT EXISTS batches (
                    id TEXT PRIMARY KEY,
                    product_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    quantity REAL NOT NULL CHECK (quantity >= 0),
                    unit TEXT NOT NULL,
                    location_id TEXT NOT NULL REFERENCES locations(id) ON DELETE RESTRICT,
                    received_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    CHECK (expires_at >= received_at)
                );
                CREATE TABLE IF NOT EXISTS activity (
                    id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE RESTRICT,
                    product_name TEXT NOT NULL,
                    quantity REAL NOT NULL CHECK (quantity > 0),
                    unit TEXT NOT NULL,
                    reason TEXT NOT NULL CHECK (reason IN ('used', 'spoiled', 'expired', 'other')),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

    def list_locations(self):
        with self._connect() as connection:
            return [dict(row) for row in connection.execute("SELECT id, name, type FROM locations ORDER BY name")]

    def list_batches(self, include_depleted=False):
        query = """
            SELECT b.id, b.product_name, b.category, b.quantity, b.unit, b.location_id,
                   b.received_at, b.expires_at, b.created_at, l.name AS location_name
            FROM batches b JOIN locations l ON l.id = b.location_id
        """
        if not include_depleted:
            query += " WHERE b.quantity > 0"
        query += " ORDER BY b.expires_at, b.product_name"
        with self._connect() as connection:
            return [dict(row) for row in connection.execute(query)]

    def list_activity(self, limit=5):
        with self._connect() as connection:
            return [dict(row) for row in connection.execute(
                "SELECT id, batch_id, product_name, quantity, unit, reason, created_at "
                "FROM activity ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            )]

    def add_location(self, location):
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO locations (id, name, name_key, type) VALUES (?, ?, ?, ?)",
                (location.id, location.name, location.name.casefold(), location.location_type),
            )

    def remove_location(self, location_id):
        with self._connect() as connection:
            cursor = connection.execute("DELETE FROM locations WHERE id = ?", (location_id,))
            return cursor.rowcount == 1

    def location_exists(self, location_id):
        with self._connect() as connection:
            return connection.execute("SELECT 1 FROM locations WHERE id = ?", (location_id,)).fetchone() is not None

    def location_has_batches(self, location_id):
        with self._connect() as connection:
            return connection.execute("SELECT 1 FROM batches WHERE location_id = ? LIMIT 1", (location_id,)).fetchone() is not None

    def add_batch(self, batch):
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO batches
                   (id, product_name, category, quantity, unit, location_id, received_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    batch.id, batch.product_name, batch.category, batch.quantity, batch.unit,
                    batch.location_id, batch.received_at, batch.expires_at,
                ),
            )

    def write_off(self, batch_id, amount, reason, activity_id):
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            batch = connection.execute(
                "SELECT product_name, quantity, unit FROM batches WHERE id = ?", (batch_id,)
            ).fetchone()
            if batch is None:
                raise ValueError("Партия не найдена.")
            if amount > batch["quantity"]:
                raise ValueError(f"Нельзя списать больше остатка: {batch['quantity']:g} {batch['unit']}.")
            updated = connection.execute(
                "UPDATE batches SET quantity = ROUND(MAX(0, quantity - ?), 6) WHERE id = ? AND quantity >= ?",
                (amount, batch_id, amount),
            )
            if updated.rowcount != 1:
                raise ValueError("Остаток партии изменился. Обновите страницу и повторите списание.")
            connection.execute(
                """INSERT INTO activity (id, batch_id, product_name, quantity, unit, reason)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (activity_id, batch_id, batch["product_name"], amount, batch["unit"], reason),
            )

    def is_empty(self):
        with self._connect() as connection:
            return connection.execute("SELECT NOT EXISTS(SELECT 1 FROM locations)").fetchone()[0] == 1
