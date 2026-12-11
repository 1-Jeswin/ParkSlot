import os
import json
import time
import shutil
import datetime
import threading
from contextlib import contextmanager
from shared.config import DATA_DIR, QR_DIR, RECEIPTS_DIR
from shared.security import hash_password

try:
    import msvcrt
except ImportError:
    msvcrt = None

try:
    import fcntl
except ImportError:
    fcntl = None


# Separate JSON files for every domain entity
COLLECTION_FILES = {
    "users": "users.json",
    "owners": "owners.json",
    "admins": "admins.json",
    "vehicles": "vehicles.json",
    "facilities": "facilities.json",
    "rates": "rates.json",
    "parking_slots": "parking_slots.json",
    "bookings": "bookings.json",
    "sessions": "sessions.json",
    "payments": "payments.json",
    "overstays": "overstays.json",
    "reallocations": "reallocations.json",
    "waitlist": "waitlist.json",
    "notifications": "notifications.json",
    "settings": "settings.json",
    "login_attempts": "login_attempts.json",
    "favorites": "favorites.json",
    "reviews": "reviews.json",
    "complaints": "complaints.json",
    "activity_logs": "activity_logs.json",
    "pricing_rules": "pricing_rules.json",
    "qr_verifications": "qr_verifications.json",
}

DEFAULT_SETTINGS = {
    "overstay_grace_period_mins": "15",
    "overstay_rate_multiplier": "1.5",
    "booking_expiry_mins": "30",
    "inactivity_timeout_mins": "15",
    "max_login_attempts": "5",
    "lockout_minutes": "5",
    "default_hourly_rate_car": "30.0",
    "default_hourly_rate_bike": "15.0",
    "system_contact_email": "admin@parkslot.com",
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_password": "",
    "smtp_from": "",
}

_THREAD_LOCK = threading.RLock()
_LOCKS_DIR = os.path.join(DATA_DIR, ".locks")


def now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _collection_path(name: str) -> str:
    if name not in COLLECTION_FILES:
        raise ValueError(f"Unknown JSON collection: {name}")
    return os.path.join(DATA_DIR, COLLECTION_FILES[name])


def _default_data(name: str):
    return {} if name in ("settings", "login_attempts") else []


@contextmanager
def _cross_process_lock(lock_name: str = "global", timeout_sec: float = 15.0):
    """Acquires both an in-process RLock and an OS-level advisory/file lock."""
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(_LOCKS_DIR, exist_ok=True)
    lock_path = os.path.join(_LOCKS_DIR, f"{lock_name}.lock")

    with _THREAD_LOCK:
        f = open(lock_path, "a+b")
        locked = False
        deadline = time.monotonic() + timeout_sec
        try:
            while True:
                try:
                    if msvcrt is not None:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    elif fcntl is not None:
                        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for file lock '{lock_name}'.")
                    time.sleep(0.02)
            yield
        finally:
            if locked:
                try:
                    if msvcrt is not None:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                    elif fcntl is not None:
                        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            f.close()


def _read_json_unlocked(name: str):
    """Reads a JSON file safely; restores from .bak if primary file is corrupted."""
    path = _collection_path(name)
    bak_path = f"{path}.bak"
    default_val = _default_data(name)

    if not os.path.exists(path):
        if os.path.exists(bak_path):
            try:
                with open(bak_path, "r", encoding="utf-8") as bf:
                    data = json.load(bf)
                _write_json_unlocked(name, data)
                return data
            except Exception:
                pass
        return default_val

    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
            if not content:
                raise json.JSONDecodeError("Empty JSON file", content, 0)
            data = json.loads(content)
            expected_type = dict if isinstance(default_val, dict) else list
            if not isinstance(data, expected_type):
                raise ValueError(f"Unexpected root type in {path}")
            return data
    except (json.JSONDecodeError, ValueError, OSError):
        # Attempt recovery from backup file
        if os.path.exists(bak_path):
            try:
                with open(bak_path, "r", encoding="utf-8") as bf:
                    data = json.load(bf)
                _write_json_unlocked(name, data)
                return data
            except Exception:
                pass
        # Preserve corrupted file for diagnostics and reset cleanly
        corrupt_path = f"{path}.corrupt.{int(time.time())}"
        try:
            shutil.copy2(path, corrupt_path)
        except Exception:
            pass
        _write_json_unlocked(name, default_val)
        return default_val


def _write_json_unlocked(name: str, data) -> None:
    """Atomically writes data to JSON using temp file + fsync + .bak + os.replace."""
    os.makedirs(DATA_DIR, exist_ok=True)
    path = _collection_path(name)
    bak_path = f"{path}.bak"
    tmp_path = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"

    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())

    if os.path.exists(path):
        try:
            shutil.copy2(path, bak_path)
        except Exception:
            pass

    os.replace(tmp_path, path)


def read_collection(name: str):
    """Thread- and process-safe read of a JSON collection."""
    with _cross_process_lock("global"):
        return _read_json_unlocked(name)


def write_collection(name: str, data) -> None:
    """Thread- and process-safe atomic write of a JSON collection."""
    with _cross_process_lock("global"):
        _write_json_unlocked(name, data)


def next_id(records: list[dict], id_field: str) -> int:
    """Generates the next sequential integer ID for a list of records."""
    return max((int(r.get(id_field, 0)) for r in records), default=0) + 1


class JsonTransaction:
    """
    Provides an isolated, file-locked transaction across multiple JSON collections.
    All reads inside the transaction see uncommitted in-tx changes, and writes are
    atomically persisted on commit or discarded cleanly on rollback/exception.
    """

    def __init__(self):
        self._cache = {}
        self._dirty = set()
        self._committed = False
        self._rolled_back = False

    def get(self, name: str):
        if name not in self._cache:
            self._cache[name] = _read_json_unlocked(name)
        return self._cache[name]

    def set(self, name: str, data) -> None:
        self._cache[name] = data
        self._dirty.add(name)

    def mark_dirty(self, name: str) -> None:
        self._dirty.add(name)

    def commit(self) -> None:
        if self._rolled_back or self._committed:
            return
        # Write all dirty collections atomically while holding the lock
        written_backups = {}
        try:
            for name in self._dirty:
                path = _collection_path(name)
                if os.path.exists(path):
                    with open(path, "r", encoding="utf-8") as f:
                        written_backups[name] = f.read()
                _write_json_unlocked(name, self._cache[name])
            self._committed = True
        except Exception:
            # Best-effort rollback of already-flushed files
            for name, raw in written_backups.items():
                try:
                    path = _collection_path(name)
                    tmp = f"{path}.rb.{os.getpid()}"
                    with open(tmp, "w", encoding="utf-8") as f:
                        f.write(raw)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(tmp, path)
                except Exception:
                    pass
            raise

    def rollback(self) -> None:
        self._cache.clear()
        self._dirty.clear()
        self._rolled_back = True


@contextmanager
def storage_transaction():
    """Context manager for atomic multi-file JSON transactions under OS file lock."""
    with _cross_process_lock("global"):
        tx = JsonTransaction()
        try:
            yield tx
        except Exception:
            tx.rollback()
            raise


def get_setting(key: str, default: str = "") -> str:
    """Fetches a configuration value from data/settings.json."""
    try:
        settings = read_collection("settings")
        return str(settings.get(key, DEFAULT_SETTINGS.get(key, default)))
    except Exception:
        return default


def set_settings(updates: dict) -> None:
    """Updates multiple configuration keys atomically in data/settings.json."""
    with storage_transaction() as tx:
        settings = tx.get("settings")
        for k, v in updates.items():
            settings[k] = str(v)
        tx.mark_dirty("settings")
        tx.commit()


def init_storage() -> None:
    """Initializes JSON data files and seeds default accounts/facilities/slots if empty."""
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(QR_DIR, exist_ok=True)
    os.makedirs(RECEIPTS_DIR, exist_ok=True)

    with storage_transaction() as tx:
        # Ensure all collection files exist
        for name in COLLECTION_FILES:
            path = _collection_path(name)
            if not os.path.exists(path):
                tx.set(name, _default_data(name))

        # Seed settings defaults
        settings = tx.get("settings")
        changed_settings = False
        for k, v in DEFAULT_SETTINGS.items():
            if k not in settings:
                settings[k] = v
                changed_settings = True
        if changed_settings:
            tx.mark_dirty("settings")

        # Seed default Admin
        admins = tx.get("admins")
        if not any(a.get("username") == "admin" for a in admins):
            admins.append({
                "admin_id": next_id(admins, "admin_id"),
                "username": "admin",
                "email": "admin@parkslot.com",
                "password_hash": hash_password("Admin@123"),
                "status": "Active",
                "created_at": now_str(),
            })
            tx.mark_dirty("admins")

        # Seed default Owner + Facility + Rates + Slots
        owners = tx.get("owners")
        if not any(o.get("username") == "owner1" for o in owners):
            oid = next_id(owners, "owner_id")
            owners.append({
                "owner_id": oid,
                "full_name": "John Doe",
                "email": "john@parkinghub.com",
                "phone_number": "9876543210",
                "username": "owner1",
                "password_hash": hash_password("Owner@123"),
                "account_status": "Active",
                "created_at": now_str(),
            })
            tx.mark_dirty("owners")

            facs = tx.get("facilities")
            fid = next_id(facs, "facility_id")
            facs.append({
                "facility_id": fid,
                "owner_id": oid,
                "name": "Central Mall Parking Hub",
                "location": "MG Road, City Center",
                "contact_number": "9876543210",
                "total_slots": 10,
                "opening_time": "06:00",
                "closing_time": "23:00",
                "approval_status": "Approved",
                "created_at": now_str(),
            })
            tx.mark_dirty("facilities")

            rates = tx.get("rates")
            rates.append({
                "rate_id": next_id(rates, "rate_id"),
                "facility_id": fid,
                "vehicle_type": "Car",
                "rate_per_hour": 30.0,
                "updated_at": now_str(),
            })
            rates.append({
                "rate_id": next_id(rates, "rate_id"),
                "facility_id": fid,
                "vehicle_type": "Bike",
                "rate_per_hour": 15.0,
                "updated_at": now_str(),
            })
            tx.mark_dirty("rates")

            slots = tx.get("parking_slots")
            for i in range(1, 6):
                slots.append({
                    "slot_id": next_id(slots, "slot_id"),
                    "facility_id": fid,
                    "slot_number": f"A0{i}",
                    "vehicle_type": "Car",
                    "floor_zone": "Ground Floor",
                    "current_status": "Available",
                })
            for i in range(1, 6):
                slots.append({
                    "slot_id": next_id(slots, "slot_id"),
                    "facility_id": fid,
                    "slot_number": f"B0{i}",
                    "vehicle_type": "Bike",
                    "floor_zone": "Basement 1",
                    "current_status": "Available",
                })
            tx.mark_dirty("parking_slots")

        # Seed default User (Indrajith) + Vehicles
        users = tx.get("users")
        if not any(u.get("username") == "indrajith" for u in users):
            uid = next_id(users, "user_id")
            users.append({
                "user_id": uid,
                "full_name": "Indrajith Nair",
                "email": "indrajith@example.com",
                "phone_number": "9123456789",
                "username": "indrajith",
                "password_hash": hash_password("User@123"),
                "account_status": "Active",
                "created_at": now_str(),
            })
            tx.mark_dirty("users")

            vehs = tx.get("vehicles")
            vehs.append({
                "vehicle_id": next_id(vehs, "vehicle_id"),
                "user_id": uid,
                "registration_number": "KL-01-AB-1234",
                "vehicle_type": "Car",
                "model": "Maruti Swift",
                "colour": "White",
                "created_at": now_str(),
            })
            vehs.append({
                "vehicle_id": next_id(vehs, "vehicle_id"),
                "user_id": uid,
                "registration_number": "KL-05-CD-5678",
                "vehicle_type": "Bike",
                "model": "Honda Activa",
                "colour": "Black",
                "created_at": now_str(),
            })
            tx.mark_dirty("vehicles")

        tx.commit()


if __name__ == "__main__":
    init_storage()
    print("JSON storage initialized successfully at:", DATA_DIR)
