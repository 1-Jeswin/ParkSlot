import hashlib
import hmac
import re
import datetime
import secrets

try:
    import bcrypt
except ImportError:
    bcrypt = None


def hash_password(password: str) -> str:
    """Hashes a password using bcrypt, or salted scrypt if bcrypt is unavailable."""
    if bcrypt is not None:
        return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=64)
    return f"scrypt${salt.hex()}${digest.hex()}"


def is_bcrypt_hash(hashed_password: str) -> bool:
    return bool(hashed_password and hashed_password.startswith(("$2a$", "$2b$", "$2y$")))


def is_scrypt_hash(hashed_password: str) -> bool:
    return bool(hashed_password and hashed_password.startswith("scrypt$"))


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verifies bcrypt, scrypt, or legacy SHA-256 password hashes."""
    if not hashed_password:
        return False
    if is_bcrypt_hash(hashed_password):
        if bcrypt is None:
            return False
        try:
            return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
        except Exception:
            return False
    if is_scrypt_hash(hashed_password):
        try:
            _, salt_hex, digest_hex = hashed_password.split("$", 2)
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(digest_hex)
            actual = hashlib.scrypt(
                plain_password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=len(expected)
            )
            return hmac.compare_digest(actual, expected)
        except (ValueError, TypeError):
            return False
    sha = hashlib.sha256(plain_password.encode("utf-8")).hexdigest()
    return hmac.compare_digest(sha, hashed_password)


def upgrade_legacy_password_if_needed(collection: str, id_field: str, record_id: int,
                                      plain_password: str, current_hash: str) -> None:
    """Upgrades a legacy SHA-256 password hash to bcrypt on successful login."""
    if (bcrypt is not None and not is_bcrypt_hash(current_hash)) or (
        bcrypt is None and not is_scrypt_hash(current_hash)
    ):
        from shared.storage import storage_transaction
        new_hash = hash_password(plain_password)
        with storage_transaction() as tx:
            rows = tx.get(collection)
            for row in rows:
                if row.get(id_field) == record_id:
                    row["password_hash"] = new_hash
                    tx.mark_dirty(collection)
                    break
            tx.commit()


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
# Login Attempt Rate Limiting & Lockout (JSON-backed)
# -----------------------------------------------------------------------------
def check_login_lockout(role: str, identifier: str) -> tuple[bool, str]:
    """Returns (is_locked, message). Clears expired lockouts automatically."""
    from shared.storage import storage_transaction
    key = f"{role}:{identifier.lower()}"
    with storage_transaction() as tx:
        attempts = tx.get("login_attempts")
        rec = attempts.get(key)
        if not rec or not rec.get("locked_until"):
            return False, ""
        try:
            locked_dt = datetime.datetime.fromisoformat(rec["locked_until"])
            now = datetime.datetime.now()
            if now < locked_dt:
                mins_left = max(1, int((locked_dt - now).total_seconds() // 60) + 1)
                return True, f"Too many failed login attempts. Try again in ~{mins_left} minute(s)."
            del attempts[key]
            tx.mark_dirty("login_attempts")
            tx.commit()
        except Exception:
            pass
    return False, ""


def record_failed_login(role: str, identifier: str,
                        max_attempts: int = 5, lockout_minutes: int = 5) -> str:
    """Increments failed login count and locks account temporarily after threshold."""
    from shared.storage import storage_transaction
    key = f"{role}:{identifier.lower()}"
    with storage_transaction() as tx:
        attempts = tx.get("login_attempts")
        count = int(attempts.get(key, {}).get("failed_count", 0)) + 1
        locked_until = None
        msg = f"Invalid credentials. ({count}/{max_attempts} attempts)"
        if count >= max_attempts:
            locked_until = (datetime.datetime.now() + datetime.timedelta(minutes=lockout_minutes)).isoformat()
            msg = f"Account temporarily locked for {lockout_minutes} minutes due to {max_attempts} failed attempts."
        attempts[key] = {"failed_count": count, "locked_until": locked_until}
        tx.mark_dirty("login_attempts")
        tx.commit()
        return msg


def clear_login_attempts(role: str, identifier: str) -> None:
    from shared.storage import storage_transaction
    key = f"{role}:{identifier.lower()}"
    with storage_transaction() as tx:
        attempts = tx.get("login_attempts")
        if key in attempts:
            del attempts[key]
            tx.mark_dirty("login_attempts")
            tx.commit()
