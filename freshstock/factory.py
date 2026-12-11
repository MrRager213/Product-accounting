"""Composition root for the desktop application."""

from pathlib import Path

from freshstock.repository import SQLiteInventoryRepository
from freshstock.service import InventoryService


class InventoryServiceFactory:
    """Factory Method: creates a ready-to-use service with SQLite storage."""

    @staticmethod
    def create(database_path: str | Path) -> InventoryService:
        return InventoryService(SQLiteInventoryRepository(database_path))
