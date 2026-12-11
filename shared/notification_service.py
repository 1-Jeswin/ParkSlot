import smtplib
from email.message import EmailMessage
from shared.storage import read_collection, storage_transaction, next_id, now_str, get_setting


def append_notification(tx, recipient_role: str, recipient_id: int, title: str,
                        message: str, event_type: str = "info") -> int:
    notifs = tx.get("notifications")
    notification_id = next_id(notifs, "notification_id")
    notifs.append({
        "notification_id": notification_id,
        "recipient_role": recipient_role,
        "recipient_id": recipient_id,
        "title": title,
        "message": message,
        "event_type": event_type,
        "is_read": 0,
        "created_at": now_str(),
    })
    tx.mark_dirty("notifications")
    return notification_id


def send_email_if_configured(to_email: str, subject: str, body: str) -> bool:
    """Sends an email via SMTP if configured in settings.json. Returns True if sent."""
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
    """Stores an in-app notification in data/notifications.json and optionally sends an email."""
    with storage_transaction() as tx:
        nid = append_notification(tx, recipient_role, recipient_id, title, message, event_type)

        if send_email and not email_address and recipient_role in ("User", "Owner"):
            col_name = "users" if recipient_role == "User" else "owners"
            id_field = "user_id" if recipient_role == "User" else "owner_id"
            for rec in tx.get(col_name):
                if rec.get(id_field) == recipient_id:
                    email_address = rec.get("email")
                    break
        tx.commit()

    if send_email and email_address:
        send_email_if_configured(email_address, title, message)

    return nid


def get_notifications(recipient_role: str, recipient_id: int, unread_only: bool = False) -> list:
    notifs = read_collection("notifications")
    filtered = [
        n for n in notifs
        if n.get("recipient_role") == recipient_role and n.get("recipient_id") == recipient_id
        and (not unread_only or not n.get("is_read"))
    ]
    filtered.sort(key=lambda n: n.get("notification_id", 0), reverse=True)
    return filtered[:100]


def get_unread_count(recipient_role: str, recipient_id: int) -> int:
    notifs = read_collection("notifications")
    return sum(
        1 for n in notifs
        if n.get("recipient_role") == recipient_role and n.get("recipient_id") == recipient_id and not n.get("is_read")
    )


def mark_all_read(recipient_role: str, recipient_id: int) -> None:
    with storage_transaction() as tx:
        notifs = tx.get("notifications")
        changed = False
        for n in notifs:
            if n.get("recipient_role") == recipient_role and n.get("recipient_id") == recipient_id and not n.get("is_read"):
                n["is_read"] = 1
                changed = True
        if changed:
            tx.mark_dirty("notifications")
            tx.commit()
