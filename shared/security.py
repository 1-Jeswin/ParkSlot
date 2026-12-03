import hashlib
import re
import datetime

try:
    import bcrypt
except ImportError:
    bcrypt = None


def hash_password(password: str) -> str:
    """Hashes a password using bcrypt (falls back to SHA-256 only if bcrypt unavailable)."""
    if bcrypt is not None:
        return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def is_bcrypt_hash(hashed_password: str) -> bool:
    return bool(hashed_password and hashed_password.startswith(("$2a$", "$2b$", "$2y$")))


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verifies plain_password against bcrypt or legacy SHA-256 hashes."""
    if not hashed_password:
        return False
    if is_bcrypt_hash(hashed_password):
        if bcrypt is None:
            return False
        try:
            return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
        except Exception:
            return False
    # Legacy SHA-256 compatibility for existing database accounts
    sha = hashlib.sha256(plain_password.encode("utf-8")).hexdigest()
    return sha == hashed_password


def upgrade_legacy_password_if_needed(conn, table: str, id_col: str, record_id: int,
                                      plain_password: str, current_hash: str) -> None:
    """Upgrades a legacy SHA-256 password hash to bcrypt on successful login."""
    if bcrypt is not None and not is_bcrypt_hash(current_hash):
        new_hash = hash_password(plain_password)
        cur = conn.cursor()
        cur.execute(f"UPDATE {table} SET password_hash = ? WHERE {id_col} = ?;", (new_hash, record_id))
        conn.commit()


# -----------------------------------------------------------------------------
# Input Validation Helpers
# -----------------------------------------------------------------------------
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^\+?[0-9\-\s]{7,15}$")
PLATE_RE = re.compile(r"^[A-Za-z0-9\- ]{4,15}$")


def validate_email(email: str) -> bool:
    return bool(EMAIL_RE.match(email.strip()))


def validate_phone(phone: str) -> bool:
    digits = re.sub(r"\D", "", phone)
    return bool(PHONE_RE.match(phone.strip())) and 7 <= len(digits) <= 15


def validate_password_strength(password: str) -> tuple[bool, str]:
    if len(password) < 6:
        return False, "Password must be at least 6 characters long."
    return True, ""


def validate_vehicle_plate(plate: str) -> bool:
    return bool(PLATE_RE.match(plate.strip()))


# -----------------------------------------------------------------------------
# Login Attempt Rate Limiting & Lockout
# -----------------------------------------------------------------------------
def check_login_lockout(conn, role: str, identifier: str) -> tuple[bool, str]:
    """Returns (is_locked, message). Clears expired lockouts automatically."""
    key = f"{role}:{identifier.lower()}"
    cur = conn.cursor()
    cur.execute("SELECT failed_count, locked_until FROM login_attempts WHERE attempt_key = ?;", (key,))
    row = cur.fetchone()
    if not row or not row["locked_until"]:
        return False, ""
    try:
        locked_dt = datetime.datetime.fromisoformat(row["locked_until"])
        now = datetime.datetime.now()
        if now < locked_dt:
            mins_left = max(1, int((locked_dt - now).total_seconds() // 60) + 1)
            return True, f"Too many failed login attempts. Try again in ~{mins_left} minute(s)."
        cur.execute("DELETE FROM login_attempts WHERE attempt_key = ?;", (key,))
        conn.commit()
    except Exception:
        pass
    return False, ""


def record_failed_login(conn, role: str, identifier: str,
                        max_attempts: int = 5, lockout_minutes: int = 5) -> str:
    """Increments failed login count and locks account temporarily after threshold."""
    key = f"{role}:{identifier.lower()}"
    cur = conn.cursor()
    cur.execute("SELECT failed_count FROM login_attempts WHERE attempt_key = ?;", (key,))
    row = cur.fetchone()
    count = (row["failed_count"] if row else 0) + 1
    locked_until = None
    msg = f"Invalid credentials. ({count}/{max_attempts} attempts)"
    if count >= max_attempts:
        locked_until = (datetime.datetime.now() + datetime.timedelta(minutes=lockout_minutes)).isoformat()
        msg = f"Account temporarily locked for {lockout_minutes} minutes due to {max_attempts} failed attempts."
    cur.execute(
        """INSERT INTO login_attempts (attempt_key, failed_count, locked_until)
           VALUES (?, ?, ?)
           ON CONFLICT(attempt_key) DO UPDATE SET failed_count = excluded.failed_count, locked_until = excluded.locked_until;""",
        (key, count, locked_until)
    )
    conn.commit()
    return msg


def clear_login_attempts(conn, role: str, identifier: str) -> None:
    key = f"{role}:{identifier.lower()}"
    cur = conn.cursor()
    cur.execute("DELETE FROM login_attempts WHERE attempt_key = ?;", (key,))
    conn.commit()
