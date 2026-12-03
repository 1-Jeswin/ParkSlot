import smtplib
from email.message import EmailMessage
from shared.database import get_db_connection, get_setting


def send_email_if_configured(to_email: str, subject: str, body: str) -> bool:
    """Sends an email via SMTP if configured in admin_settings. Returns True if sent."""
    if not to_email:
        return False
    host = get_setting("smtp_host", "").strip()
    user = get_setting("smtp_user", "").strip()
    pwd = get_setting("smtp_password", "").strip()
    sender = get_setting("smtp_from", "").strip() or user
    try:
        port = int(get_setting("smtp_port", "587") or 587)
    except ValueError:
        port = 587

    if not host or not sender:
        return False

    try:
        msg = EmailMessage()
        msg["Subject"] = f"[ParkSlot] {subject}"
        msg["From"] = sender
        msg["To"] = to_email
        msg.set_content(body)

        with smtplib.SMTP(host, port, timeout=5) as server:
            server.starttls()
            if user and pwd:
                server.login(user, pwd)
            server.send_message(msg)
        return True
    except Exception:
        return False


def create_notification(recipient_role: str, recipient_id: int, title: str,
                        message: str, event_type: str = "info",
                        email_address: str = None, send_email: bool = True) -> int:
    """Stores an in-app notification and optionally sends an email."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO notifications (recipient_role, recipient_id, title, message, event_type, is_read)
               VALUES (?, ?, ?, ?, ?, 0);""",
            (recipient_role, recipient_id, title, message, event_type)
        )
        nid = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    if send_email:
        if not email_address and recipient_role in ("User", "Owner"):
            conn2 = get_db_connection()
            try:
                cur2 = conn2.cursor()
                tbl = "users" if recipient_role == "User" else "owners"
                col = "user_id" if recipient_role == "User" else "owner_id"
                cur2.execute(f"SELECT email FROM {tbl} WHERE {col} = ?;", (recipient_id,))
                r = cur2.fetchone()
                if r:
                    email_address = r["email"]
            finally:
                conn2.close()
        if email_address:
            send_email_if_configured(email_address, title, message)

    return nid


def get_notifications(recipient_role: str, recipient_id: int, unread_only: bool = False) -> list:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        sql = """SELECT notification_id, title, message, event_type, is_read, created_at
                 FROM notifications
                 WHERE recipient_role = ? AND recipient_id = ?"""
        if unread_only:
            sql += " AND is_read = 0"
        sql += " ORDER BY notification_id DESC LIMIT 100;"
        cur.execute(sql, (recipient_role, recipient_id))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def get_unread_count(recipient_role: str, recipient_id: int) -> int:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT COUNT(*) FROM notifications WHERE recipient_role = ? AND recipient_id = ? AND is_read = 0;",
            (recipient_role, recipient_id)
        )
        return cur.fetchone()[0]
    finally:
        conn.close()


def mark_all_read(recipient_role: str, recipient_id: int) -> None:
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE notifications SET is_read = 1 WHERE recipient_role = ? AND recipient_id = ?;",
            (recipient_role, recipient_id)
        )
        conn.commit()
    finally:
        conn.close()
