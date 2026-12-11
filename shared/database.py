"""
Compatibility shim — ParkSlot is database-free and uses JSON storage (shared/storage.py).
No SQLite or external database driver is used.
"""
from shared.storage import init_storage as init_db, get_setting, DATA_DIR


if __name__ == "__main__":
    init_db()
    print("JSON storage initialized successfully at:", DATA_DIR)
