import sqlite3
import os
from shared.config import DB_PATH, SCHEMA_PATH, QR_DIR, RECEIPTS_DIR
from shared.security import hash_password


def get_db_connection():
    """Returns a SQLite connection with foreign key enforcement and row factory."""
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _table_columns(cursor, table_name: str) -> set:
    cursor.execute(f"PRAGMA table_info({table_name});")
    return {row[1] for row in cursor.fetchall()}


def migrate_db(cursor):
    """Non-destructive schema migration for existing parkslot.db databases."""
    # 1. Add qr_token to bookings if missing
    b_cols = _table_columns(cursor, "bookings")
    if "qr_token" not in b_cols:
        cursor.execute("ALTER TABLE bookings ADD COLUMN qr_token TEXT;")

    # Check if bookings CHECK constraint allows 'Expired'
    cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='bookings';")
    b_sql_row = cursor.fetchone()
    if b_sql_row and "'Expired'" not in (b_sql_row[0] or ""):
        cursor.execute("PRAGMA foreign_keys = OFF;")
        cursor.execute("""
            CREATE TABLE bookings_new (
                booking_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                vehicle_id INTEGER NOT NULL,
                slot_id INTEGER NOT NULL,
                booking_date TEXT NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                booking_status TEXT CHECK(booking_status IN ('Pending', 'Confirmed', 'Cancelled', 'Checked-in', 'Completed', 'Waitlisted', 'Expired')) DEFAULT 'Confirmed',
                cancellation_reason TEXT,
                qr_token TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(user_id),
                FOREIGN KEY (vehicle_id) REFERENCES vehicles(vehicle_id),
                FOREIGN KEY (slot_id) REFERENCES parking_slots(slot_id)
            );
        """)
        cursor.execute("""
            INSERT INTO bookings_new (booking_id, user_id, vehicle_id, slot_id, booking_date, start_time, end_time, booking_status, cancellation_reason, qr_token, created_at)
            SELECT booking_id, user_id, vehicle_id, slot_id, booking_date, start_time, end_time, booking_status, cancellation_reason, qr_token, created_at
            FROM bookings;
        """)
        cursor.execute("DROP TABLE bookings;")
        cursor.execute("ALTER TABLE bookings_new RENAME TO bookings;")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_bookings_slot_time ON bookings(slot_id, booking_date, start_time, end_time);")
        cursor.execute("PRAGMA foreign_keys = ON;")

    # 2. Ensure parking_slots allows 'Maintenance'
    cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='parking_slots';")
    ps_sql_row = cursor.fetchone()
    if ps_sql_row and "'Maintenance'" not in (ps_sql_row[0] or ""):
        cursor.execute("PRAGMA foreign_keys = OFF;")
        cursor.execute("""
            CREATE TABLE parking_slots_new (
                slot_id INTEGER PRIMARY KEY AUTOINCREMENT,
                facility_id INTEGER NOT NULL,
                slot_number TEXT NOT NULL,
                vehicle_type TEXT CHECK(vehicle_type IN ('Car', 'Bike', 'Other')) NOT NULL,
                floor_zone TEXT DEFAULT 'Ground',
                current_status TEXT CHECK(current_status IN ('Available', 'Reserved', 'Occupied', 'Maintenance', 'Inactive')) DEFAULT 'Available',
                UNIQUE(facility_id, slot_number),
                FOREIGN KEY (facility_id) REFERENCES parking_facilities(facility_id) ON DELETE CASCADE
            );
        """)
        cursor.execute("""
            INSERT INTO parking_slots_new (slot_id, facility_id, slot_number, vehicle_type, floor_zone, current_status)
            SELECT slot_id, facility_id, slot_number, vehicle_type, floor_zone, current_status
            FROM parking_slots;
        """)
        cursor.execute("DROP TABLE parking_slots;")
        cursor.execute("ALTER TABLE parking_slots_new RENAME TO parking_slots;")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_slots_facility_status ON parking_slots(facility_id, current_status);")
        cursor.execute("PRAGMA foreign_keys = ON;")

    # 3. fees_payments upgrades
    fp_cols = _table_columns(cursor, "fees_payments")
    if "overstay_charge" not in fp_cols:
        cursor.execute("ALTER TABLE fees_payments ADD COLUMN overstay_charge REAL DEFAULT 0.0;")
    if "notes" not in fp_cols:
        cursor.execute("ALTER TABLE fees_payments ADD COLUMN notes TEXT;")

    # 4. overstay_events upgrades
    oe_cols = _table_columns(cursor, "overstay_events")
    if "overstay_charge" not in oe_cols:
        cursor.execute("ALTER TABLE overstay_events ADD COLUMN overstay_charge REAL DEFAULT 0.0;")

    # 5. waitlist upgrades (allow standalone user waiting-list requests)
    wl_cols = _table_columns(cursor, "waitlist")
    if "user_id" not in wl_cols:
        cursor.execute("PRAGMA foreign_keys = OFF;")
        cursor.execute("""
            CREATE TABLE waitlist_new (
                waitlist_id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_id INTEGER,
                user_id INTEGER,
                facility_id INTEGER,
                vehicle_id INTEGER,
                vehicle_type TEXT DEFAULT 'Car',
                booking_date TEXT,
                requested_start TEXT NOT NULL,
                requested_end TEXT NOT NULL,
                priority_order INTEGER DEFAULT 1,
                queue_status TEXT CHECK(queue_status IN ('Waiting', 'Notified', 'Promoted', 'Expired', 'Cancelled')) DEFAULT 'Waiting',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (booking_id) REFERENCES bookings(booking_id),
                FOREIGN KEY (user_id) REFERENCES users(user_id),
                FOREIGN KEY (facility_id) REFERENCES parking_facilities(facility_id),
                FOREIGN KEY (vehicle_id) REFERENCES vehicles(vehicle_id)
            );
        """)
        cursor.execute("""
            INSERT INTO waitlist_new (waitlist_id, booking_id, requested_start, requested_end, queue_status, created_at)
            SELECT waitlist_id, booking_id, requested_start, requested_end, queue_status, created_at
            FROM waitlist;
        """)
        cursor.execute("DROP TABLE waitlist;")
        cursor.execute("ALTER TABLE waitlist_new RENAME TO waitlist;")
        cursor.execute("PRAGMA foreign_keys = ON;")

    # 6. Ensure new tables & default settings exist
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipient_role TEXT CHECK(recipient_role IN ('User', 'Owner', 'Admin')) NOT NULL,
            recipient_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            event_type TEXT DEFAULT 'info',
            is_read INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS login_attempts (
            attempt_key TEXT PRIMARY KEY,
            failed_count INTEGER DEFAULT 0,
            locked_until TEXT
        );
    """)


def get_setting(key: str, default: str = "") -> str:
    """Fetches a configuration value from admin_settings."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT setting_value FROM admin_settings WHERE setting_key = ?;", (key,))
        row = cur.fetchone()
        return row["setting_value"] if row else default
    except Exception:
        return default
    finally:
        conn.close()


def init_db():
    """Initializes the database using schema.sql, migrates safely, and seeds demo accounts if empty."""
    os.makedirs(QR_DIR, exist_ok=True)
    os.makedirs(RECEIPTS_DIR, exist_ok=True)

    conn = get_db_connection()
    cursor = conn.cursor()

    if os.path.exists(SCHEMA_PATH):
        with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            cursor.executescript(f.read())
    else:
        raise FileNotFoundError(f"Schema file not found at {SCHEMA_PATH}")

    migrate_db(cursor)

    # Seed Default Admin if not present
    cursor.execute("SELECT admin_id FROM admins WHERE username = 'admin';")
    if not cursor.fetchone():
        cursor.execute(
            "INSERT INTO admins (username, email, password_hash, status) VALUES (?, ?, ?, ?);",
            ("admin", "admin@parkslot.com", hash_password("Admin@123"), "Active")
        )

    # Seed Default Owner if not present
    cursor.execute("SELECT owner_id FROM owners WHERE username = 'owner1';")
    if not cursor.fetchone():
        cursor.execute(
            """INSERT INTO owners (full_name, email, phone_number, username, password_hash, account_status)
               VALUES (?, ?, ?, ?, ?, ?);""",
            ("John Doe", "john@parkinghub.com", "9876543210", "owner1", hash_password("Owner@123"), "Active")
        )
        owner_id = cursor.lastrowid

        cursor.execute(
            """INSERT INTO parking_facilities (owner_id, name, location, contact_number, total_slots, opening_time, closing_time)
               VALUES (?, ?, ?, ?, ?, ?, ?);""",
            (owner_id, "Central Mall Parking Hub", "MG Road, City Center", "9876543210", 10, "06:00", "23:00")
        )
        facility_id = cursor.lastrowid

        cursor.execute(
            "INSERT OR REPLACE INTO parking_rates (facility_id, vehicle_type, rate_per_hour) VALUES (?, ?, ?);",
            (facility_id, "Car", 30.0)
        )
        cursor.execute(
            "INSERT OR REPLACE INTO parking_rates (facility_id, vehicle_type, rate_per_hour) VALUES (?, ?, ?);",
            (facility_id, "Bike", 15.0)
        )

        for i in range(1, 6):
            cursor.execute(
                """INSERT INTO parking_slots (facility_id, slot_number, vehicle_type, floor_zone, current_status)
                   VALUES (?, ?, ?, ?, ?);""",
                (facility_id, f"A0{i}", "Car", "Ground Floor", "Available")
            )
        for i in range(1, 6):
            cursor.execute(
                """INSERT INTO parking_slots (facility_id, slot_number, vehicle_type, floor_zone, current_status)
                   VALUES (?, ?, ?, ?, ?);""",
                (facility_id, f"B0{i}", "Bike", "Basement 1", "Available")
            )

    # Seed Default User (Indrajith) if not present
    cursor.execute("SELECT user_id FROM users WHERE username = 'indrajith';")
    if not cursor.fetchone():
        cursor.execute(
            """INSERT INTO users (full_name, email, phone_number, username, password_hash, account_status)
               VALUES (?, ?, ?, ?, ?, ?);""",
            ("Indrajith Nair", "indrajith@example.com", "9123456789", "indrajith", hash_password("User@123"), "Active")
        )
        user_id = cursor.lastrowid

        cursor.execute(
            """INSERT INTO vehicles (user_id, registration_number, vehicle_type, model, colour)
               VALUES (?, ?, ?, ?, ?);""",
            (user_id, "KL-01-AB-1234", "Car", "Maruti Swift", "White")
        )
        cursor.execute(
            """INSERT INTO vehicles (user_id, registration_number, vehicle_type, model, colour)
               VALUES (?, ?, ?, ?, ?);""",
            (user_id, "KL-05-CD-5678", "Bike", "Honda Activa", "Black")
        )

    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_db()
    print("Database initialized successfully at:", DB_PATH)
