import datetime
from shared.database import get_db_connection, get_setting
from shared.notification_service import create_notification


def release_expired_reservations() -> int:
    """Automatically expires Confirmed bookings past their end_time + expiry grace and frees slots."""
    try:
        expiry_mins = int(get_setting("booking_expiry_mins", "30") or 30)
    except ValueError:
        expiry_mins = 30

    now = datetime.datetime.now()
    conn = get_db_connection()
    released = []
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT b.booking_id, b.user_id, b.slot_id, b.booking_date, b.start_time, b.end_time,
                      pf.name AS facility_name, ps.slot_number
               FROM bookings b
               JOIN parking_slots ps ON b.slot_id = ps.slot_id
               JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
               WHERE b.booking_status = 'Confirmed';"""
        )
        rows = cur.fetchall()
        for r in rows:
            try:
                start_dt = datetime.datetime.strptime(f"{r['booking_date']} {r['start_time']}", "%Y-%m-%d %H:%M")
                end_dt = datetime.datetime.strptime(f"{r['booking_date']} {r['end_time']}", "%Y-%m-%d %H:%M")
            except Exception:
                continue
            # Expire if never checked in by start_time + expiry_mins OR past end_time
            if now > end_dt or now > (start_dt + datetime.timedelta(minutes=max(expiry_mins, 60))):
                cur.execute(
                    "UPDATE bookings SET booking_status = 'Expired', cancellation_reason = 'Auto-released: Reservation expired' WHERE booking_id = ?;",
                    (r["booking_id"],)
                )
                cur.execute(
                    "UPDATE parking_slots SET current_status = 'Available' WHERE slot_id = ? AND current_status = 'Reserved';",
                    (r["slot_id"],)
                )
                released.append(dict(r))
        conn.commit()
    finally:
        conn.close()

    for r in released:
        create_notification(
            "User", r["user_id"],
            "Reservation Expired",
            f"Booking #{r['booking_id']} at {r['facility_name']} (Slot {r['slot_number']}) expired and was automatically released.",
            event_type="warning"
        )
        process_waitlist_for_slot(r["slot_id"])
    return len(released)


def detect_and_log_overstays() -> list[dict]:
    """Detects active sessions past booked end_time + grace period, logs overstay_events & notifies."""
    try:
        grace_mins = int(get_setting("overstay_grace_period_mins", "15") or 15)
    except ValueError:
        grace_mins = 15
    try:
        multiplier = float(get_setting("overstay_rate_multiplier", "1.5") or 1.5)
    except ValueError:
        multiplier = 1.5

    now = datetime.datetime.now()
    conn = get_db_connection()
    overstays = []
    new_alerts = []
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT ps.session_id, b.booking_id, b.user_id, b.booking_date, b.end_time,
                      v.registration_number, u.full_name, u.phone_number,
                      pf.facility_id, pf.name AS facility_name, pf.owner_id,
                      psl.slot_number, COALESCE(pr.rate_per_hour, 30.0) AS rate_per_hour
               FROM parking_sessions ps
               JOIN bookings b ON ps.booking_id = b.booking_id
               JOIN users u ON b.user_id = u.user_id
               JOIN vehicles v ON b.vehicle_id = v.vehicle_id
               JOIN parking_slots psl ON b.slot_id = psl.slot_id
               JOIN parking_facilities pf ON psl.facility_id = pf.facility_id
               LEFT JOIN parking_rates pr ON (psl.facility_id = pr.facility_id AND psl.vehicle_type = pr.vehicle_type)
               WHERE ps.session_status = 'Active';"""
        )
        for r in cur.fetchall():
            try:
                end_dt = datetime.datetime.strptime(f"{r['booking_date']} {r['end_time']}", "%Y-%m-%d %H:%M")
            except Exception:
                continue
            diff_mins = (now - end_dt).total_seconds() / 60.0
            if diff_mins > grace_mins:
                overdue_mins = int(diff_mins)
                extra_hrs = max(1, (overdue_mins + 59) // 60)
                surcharge = round(extra_hrs * float(r["rate_per_hour"]) * multiplier, 2)

                item = dict(r)
                item["overdue_mins"] = overdue_mins
                item["overstay_charge"] = surcharge
                overstays.append(item)

                cur.execute(
                    "SELECT event_id FROM overstay_events WHERE session_id = ? AND resolution_status != 'Resolved';",
                    (r["session_id"],)
                )
                ev = cur.fetchone()
                if not ev:
                    cur.execute(
                        """INSERT INTO overstay_events (session_id, overdue_duration_minutes, overstay_charge, resolution_status, notes)
                           VALUES (?, ?, ?, 'Notified', 'Auto-detected overstay');""",
                        (r["session_id"], overdue_mins, surcharge)
                    )
                    cur.execute("UPDATE parking_sessions SET session_status = 'Overdue' WHERE session_id = ?;", (r["session_id"],))
                    new_alerts.append(item)
                else:
                    cur.execute(
                        "UPDATE overstay_events SET overdue_duration_minutes = ?, overstay_charge = ? WHERE event_id = ?;",
                        (overdue_mins, surcharge, ev["event_id"])
                    )
        conn.commit()
    finally:
        conn.close()

    for item in new_alerts:
        create_notification(
            "User", item["user_id"],
            "Overstay Alert",
            f"Your vehicle {item['registration_number']} at {item['facility_name']} (Slot {item['slot_number']}) has exceeded booking time by {item['overdue_mins']} mins. Extra charge: ₹{item['overstay_charge']:.2f}.",
            event_type="danger"
        )
        if item["owner_id"]:
            create_notification(
                "Owner", item["owner_id"],
                "Overstay Detected",
                f"Slot {item['slot_number']} ({item['facility_name']}) is overstayed by {item['registration_number']} ({item['overdue_mins']} mins overdue).",
                event_type="warning"
            )
    return overstays


def recommend_smart_slots(vehicle_type: str = "All", preferred_location: str = "", limit: int = 5) -> list[dict]:
    """Recommends top available slots prioritizing location match, facility availability, and lowest rate."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        sql = """
            SELECT ps.slot_id, ps.slot_number, ps.vehicle_type, ps.floor_zone,
                   pf.facility_id, pf.name AS facility_name, pf.location,
                   COALESCE(pr.rate_per_hour, 30.0) AS rate_per_hour,
                   (SELECT COUNT(*) FROM parking_slots s2
                    WHERE s2.facility_id = pf.facility_id AND s2.current_status = 'Available') AS fac_avail_count
            FROM parking_slots ps
            JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
            LEFT JOIN parking_rates pr ON (ps.facility_id = pr.facility_id AND ps.vehicle_type = pr.vehicle_type)
            WHERE ps.current_status = 'Available'
        """
        params = []
        if vehicle_type and vehicle_type != "All":
            sql += " AND ps.vehicle_type = ?"
            params.append(vehicle_type)
        cur.execute(sql, params)
        rows = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    loc_q = (preferred_location or "").strip().lower()

    def score(row: dict):
        loc_match = 0 if (loc_q and loc_q in row["location"].lower()) else 1
        return (loc_match, -row["fac_avail_count"], float(row["rate_per_hour"]), row["slot_number"])

    rows.sort(key=score)
    return rows[:limit]


def join_waitlist(user_id: int, facility_id: int, vehicle_id: int, vehicle_type: str,
                  booking_date: str, start_time: str, end_time: str) -> tuple[int, int]:
    """Adds a user request to the waiting list with sequential priority_order."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT COALESCE(MAX(priority_order), 0) + 1 FROM waitlist WHERE facility_id = ? AND queue_status = 'Waiting';",
            (facility_id,)
        )
        prio = cur.fetchone()[0]
        cur.execute(
            """INSERT INTO waitlist (user_id, facility_id, vehicle_id, vehicle_type, booking_date, requested_start, requested_end, priority_order, queue_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Waiting');""",
            (user_id, facility_id, vehicle_id, vehicle_type, booking_date, start_time, end_time, prio)
        )
        wid = cur.lastrowid
        conn.commit()
        return wid, prio
    finally:
        conn.close()


def process_waitlist_for_slot(slot_id: int) -> None:
    """Identifies the next eligible waiting-list user when a slot becomes Available and notifies them."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT ps.facility_id, ps.vehicle_type, ps.slot_number, pf.name AS facility_name
               FROM parking_slots ps
               JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
               WHERE ps.slot_id = ? AND ps.current_status = 'Available';""",
            (slot_id,)
        )
        slot = cur.fetchone()
        if not slot:
            return
        cur.execute(
            """SELECT waitlist_id, user_id, requested_start, requested_end
               FROM waitlist
               WHERE facility_id = ? AND vehicle_type = ? AND queue_status = 'Waiting'
               ORDER BY priority_order ASC, waitlist_id ASC LIMIT 1;""",
            (slot["facility_id"], slot["vehicle_type"])
        )
        next_wl = cur.fetchone()
        if not next_wl:
            return
        cur.execute("UPDATE waitlist SET queue_status = 'Notified' WHERE waitlist_id = ?;", (next_wl["waitlist_id"],))
        conn.commit()
        user_id = next_wl["user_id"]
    finally:
        conn.close()

    if user_id:
        create_notification(
            "User", user_id,
            "Waiting List Slot Available!",
            f"Good news! Slot {slot['slot_number']} ({slot['vehicle_type']}) at {slot['facility_name']} is now Available. Book now before it's taken!",
            event_type="success"
        )
