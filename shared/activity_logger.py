from shared.storage import now_str, next_id, storage_transaction


def append_activity(tx, role: str, actor_id: int, action: str, details: str = "") -> int:
    events = tx.get("activity_logs")
    event_id = next_id(events, "activity_id")
    events.append({
        "activity_id": event_id,
        "role": role,
        "actor_id": actor_id,
        "action": action,
        "details": details[:240],
        "created_at": now_str(),
    })
    tx.mark_dirty("activity_logs")
    return event_id


def log_activity(role: str, actor_id: int, action: str, details: str = "") -> int:
    """Records a user-facing operational event without credentials or secret data."""
    with storage_transaction() as tx:
        event_id = append_activity(tx, role, actor_id, action, details)
        tx.commit()
    return event_id