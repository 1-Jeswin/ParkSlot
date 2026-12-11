import datetime
import logging
import math
from shared.storage import read_collection, storage_transaction, next_id, now_str, get_setting
from shared.notification_service import append_notification, create_notification
from shared.activity_logger import append_activity


def _times_overlap(s1: str, e1: str, s2: str, e2: str) -> bool:
    return not (e1 <= s2 or s1 >= e2)


def _parse_booking_window(booking_date: str, start_time: str, end_time: str):
    start_dt = datetime.datetime.strptime(f"{booking_date} {start_time}", "%Y-%m-%d %H:%M")
    end_dt = datetime.datetime.strptime(f"{booking_date} {end_time}", "%Y-%m-%d %H:%M")
    if end_dt <= start_dt:
        raise ValueError("End time must be after start time.")
    if start_dt <= datetime.datetime.now():
        raise ValueError("Booking start time must be in the future.")
    return start_dt, end_dt


def _refresh_slot_status(tx, slot_id: int) -> None:
    slots = tx.get("parking_slots")
    slot = next((s for s in slots if s.get("slot_id") == slot_id), None)
    if not slot or slot.get("current_status") in ("Maintenance", "Inactive"):
        return

    bookings = [b for b in tx.get("bookings") if b.get("slot_id") == slot_id]
    booking_ids = {b.get("booking_id") for b in bookings}
    active_sessions = any(
        s.get("booking_id") in booking_ids
        and s.get("session_status") in ("Active", "Overdue")
        for s in tx.get("sessions")
    )
    if active_sessions or any(b.get("booking_status") == "Checked-in" for b in bookings):
        status = "Occupied"
    elif any(b.get("booking_status") == "Confirmed" for b in bookings):
        status = "Reserved"
    else:
        status = "Available"

    if slot.get("current_status") != status:
        slot["current_status"] = status
        tx.mark_dirty("parking_slots")


def get_rate_for_slot(rates: list[dict], facility_id: int, vehicle_type: str, default: float = 30.0) -> float:
    for r in rates:
        if r.get("facility_id") == facility_id and r.get("vehicle_type") == vehicle_type:
            return float(r.get("rate_per_hour", default))
    return float(default)


def get_booking_rate(rates: list[dict], rules: list[dict], facility_id: int,
                     vehicle_type: str, booking_date: str, start_time: str,
                     default: float = 30.0) -> float:
    rate = get_rate_for_slot(rates, facility_id, vehicle_type, default)
    rule = next(
        (r for r in rules
         if r.get("facility_id") == facility_id and r.get("vehicle_type") == vehicle_type),
        None,
    )
    if not rule:
        return rate

    multiplier = 1.0
    if booking_date in rule.get("special_dates", []):
        multiplier *= float(rule.get("special_day_multiplier", 1.0))
    peak_start = rule.get("peak_start", "")
    peak_end = rule.get("peak_end", "")
    if peak_start and peak_end and peak_start <= start_time < peak_end:
        multiplier *= float(rule.get("peak_multiplier", 1.0))
    return round(rate * multiplier, 2)


def set_dynamic_pricing_rule(owner_id: int, facility_id: int, vehicle_type: str,
                             peak_start: str, peak_end: str, peak_multiplier: float,
                             special_dates: list[str], special_day_multiplier: float) -> None:
    if vehicle_type not in ("Car", "Bike", "Other"):
        raise ValueError("Select a supported vehicle type.")
    try:
        datetime.datetime.strptime(peak_start, "%H:%M")
        datetime.datetime.strptime(peak_end, "%H:%M")
    except ValueError as exc:
        raise ValueError("Peak hours must use HH:MM format.") from exc
    if peak_start >= peak_end:
        raise ValueError("Peak start must be earlier than peak end.")
    try:
        peak_multiplier = float(peak_multiplier)
        special_day_multiplier = float(special_day_multiplier)
    except (TypeError, ValueError) as exc:
        raise ValueError("Dynamic pricing multipliers must be numeric.") from exc
    if not math.isfinite(peak_multiplier) or not math.isfinite(special_day_multiplier) or peak_multiplier < 1 or special_day_multiplier < 1:
        raise ValueError("Dynamic pricing multipliers must be at least 1.")
    if len(special_dates) > 50:
        raise ValueError("At most 50 special dates can be configured at once.")
    normalized_dates = []
    for special_date in special_dates:
        try:
            normalized_dates.append(
                datetime.datetime.strptime(special_date, "%Y-%m-%d").strftime("%Y-%m-%d")
            )
        except ValueError as exc:
            raise ValueError(f"Invalid special date: {special_date}") from exc

    with storage_transaction() as tx:
        facility = next(
            (f for f in tx.get("facilities")
             if f.get("facility_id") == facility_id and f.get("owner_id") == owner_id),
            None,
        )
        if not facility:
            raise ValueError("Facility does not belong to this owner.")
        rules = tx.get("pricing_rules")
        rule = next(
            (r for r in rules
             if r.get("facility_id") == facility_id and r.get("vehicle_type") == vehicle_type),
            None,
        )
        values = {
            "facility_id": facility_id,
            "vehicle_type": vehicle_type,
            "peak_start": peak_start,
            "peak_end": peak_end,
            "peak_multiplier": float(peak_multiplier),
            "special_dates": sorted(set(normalized_dates)),
            "special_day_multiplier": float(special_day_multiplier),
            "updated_at": now_str(),
        }
        if rule:
            rule.update(values)
        else:
            values["rule_id"] = next_id(rules, "rule_id")
            rules.append(values)
        tx.mark_dirty("pricing_rules")
        tx.commit()


def slot_available_for_window(slot_id: int, booking_date: str,
                              start_time: str, end_time: str) -> tuple[bool, str]:
    try:
        _parse_booking_window(booking_date, start_time, end_time)
    except ValueError as e:
        return False, str(e)

    with storage_transaction() as tx:
        slot = next((s for s in tx.get("parking_slots") if s.get("slot_id") == slot_id), None)
        if not slot:
            return False, "Selected parking slot no longer exists."
        if slot.get("current_status") in ("Maintenance", "Inactive", "Occupied"):
            return False, f"Slot is currently {slot.get('current_status')}."
        facility = next(
            (f for f in tx.get("facilities") if f.get("facility_id") == slot.get("facility_id")),
            None,
        )
        if not facility:
            return False, "Parking facility no longer exists."
        if start_time < facility.get("opening_time", "00:00") or end_time > facility.get("closing_time", "23:59"):
            return False, "Requested time is outside facility operating hours."
        if any(
            b.get("slot_id") == slot_id
            and b.get("booking_date") == booking_date
            and b.get("booking_status") in ("Confirmed", "Checked-in")
            and _times_overlap(b.get("start_time", ""), b.get("end_time", ""), start_time, end_time)
            for b in tx.get("bookings")
        ):
            return False, "Slot already has an overlapping reservation."
    return True, "Available"


def predict_facility_availability(facility_id: int, booking_date: str,
                                  start_time: str, end_time: str) -> dict:
    """Estimates available capacity from past same-weekday reservations; it is not a guarantee."""
    try:
        target_date = datetime.datetime.strptime(booking_date, "%Y-%m-%d").date()
        _parse_booking_window(booking_date, start_time, end_time)
    except ValueError as exc:
        raise ValueError(f"Invalid prediction window: {exc}") from exc

    with storage_transaction() as tx:
        facility_slots = [
            s for s in tx.get("parking_slots")
            if s.get("facility_id") == facility_id and s.get("current_status") not in ("Inactive", "Maintenance")
        ]
        slot_ids = {s.get("slot_id") for s in facility_slots}
        facility_bookings = [
            b for b in tx.get("bookings")
            if b.get("slot_id") in slot_ids
            and b.get("booking_status") in ("Confirmed", "Checked-in", "Completed")
        ]

    historical_dates = set()
    occupied_by_date = {}
    for booking in facility_bookings:
        try:
            day = datetime.datetime.strptime(booking["booking_date"], "%Y-%m-%d").date()
        except (KeyError, ValueError):
            continue
        if day >= target_date or day.weekday() != target_date.weekday():
            continue
        day_key = day.isoformat()
        historical_dates.add(day_key)
        if _times_overlap(
            booking.get("start_time", ""),
            booking.get("end_time", ""),
            start_time,
            end_time,
        ):
            occupied_by_date.setdefault(day_key, set()).add(booking.get("slot_id"))

    if not historical_dates:
        return {"estimated_available": None, "sample_days": 0}
    average_occupied = sum(
        len(occupied_by_date.get(day, set())) for day in historical_dates
    ) / len(historical_dates)
    estimated_available = max(0, len(facility_slots) - round(average_occupied))
    return {"estimated_available": estimated_available, "sample_days": len(historical_dates)}


def create_booking_atomic(user_id: int, vehicle_id: int, slot_id: int,
                          booking_date: str, start_time: str, end_time: str) -> tuple[bool, str, int | None]:
    """
    Atomically reserves a parking slot using file locking + thread synchronization
    on JSON storage, preventing simultaneous double bookings and overlapping time slots.
    Returns (success, message, booking_id).
    """
    try:
        start_dt, end_dt = _parse_booking_window(booking_date, start_time, end_time)
        with storage_transaction() as tx:
            slots = tx.get("parking_slots")
            srow = next((s for s in slots if s.get("slot_id") == slot_id), None)
            if not srow:
                return False, "Selected parking slot no longer exists.", None

            if srow.get("current_status") in ("Maintenance", "Inactive", "Occupied"):
                return False, f"Slot unavailable: Slot {srow['slot_number']} is currently {srow['current_status']}.", None

            users = tx.get("users")
            user = next((u for u in users if u.get("user_id") == user_id), None)
            if not user or user.get("account_status") != "Active":
                return False, "An active user account is required to book a slot.", None
            vehicles = tx.get("vehicles")
            vehicle = next(
                (v for v in vehicles if v.get("vehicle_id") == vehicle_id and v.get("user_id") == user_id),
                None
            )
            if not vehicle:
                return False, "Selected vehicle does not belong to this user.", None
            if vehicle.get("vehicle_type") != srow.get("vehicle_type"):
                return False, "Selected vehicle type does not match the parking slot.", None

            facilities = tx.get("facilities")
            facility = next((f for f in facilities if f.get("facility_id") == srow.get("facility_id")), None)
            if not facility:
                return False, "Parking facility no longer exists.", None
            opening = facility.get("opening_time", "00:00")
            closing = facility.get("closing_time", "23:59")
            if start_time < opening or end_time > closing:
                return False, f"Booking must be within facility operating hours ({opening}-{closing}).", None

            bookings = tx.get("bookings")
            has_overlap = any(
                b.get("slot_id") == slot_id
                and b.get("booking_date") == booking_date
                and b.get("booking_status") in ("Confirmed", "Checked-in")
                and _times_overlap(b.get("start_time", ""), b.get("end_time", ""), start_time, end_time)
                for b in bookings
            )
            if has_overlap:
                return False, f"Slot Already Booked: Slot {srow['slot_number']} already has an overlapping reservation.", None

            if end_dt <= start_dt:
                return False, "End time must be after start time.", None
            booking_rate = get_booking_rate(
                tx.get("rates"), tx.get("pricing_rules"),
                srow["facility_id"], srow["vehicle_type"], booking_date, start_time,
            )
            booking_id = next_id(bookings, "booking_id")
            bookings.append({
                "booking_id": booking_id,
                "user_id": user_id,
                "vehicle_id": vehicle_id,
                "slot_id": slot_id,
                "booking_date": booking_date,
                "start_time": start_time,
                "end_time": end_time,
                "rate_per_hour": booking_rate,
                "booking_status": "Confirmed",
                "cancellation_reason": None,
                "qr_token": None,
                "created_at": now_str(),
            })
            srow["current_status"] = "Reserved"
            tx.mark_dirty("bookings")
            tx.mark_dirty("parking_slots")
            append_activity(tx, "User", user_id, "Booking created", f"Booking #{booking_id}, slot {srow['slot_number']}")
            tx.commit()
            return True, "Booking confirmed.", booking_id
    except TimeoutError:
        return False, "System busy due to simultaneous requests. Please try again.", None
    except ValueError as e:
        return False, f"Invalid booking details: {e}", None
    except Exception as e:
        return False, f"Booking failed safely: {e}", None


def cancel_booking_atomic(booking_id: int, reason: str = "Cancelled by User",
                          expected_user_id: int = None) -> tuple[bool, str, int | None]:
    """Atomically cancels a booking and frees its parking slot."""
    slot_id = None
    try:
        with storage_transaction() as tx:
            bookings = tx.get("bookings")
            b = next((x for x in bookings if x.get("booking_id") == booking_id), None)
            if not b:
                return False, f"Booking #{booking_id} not found.", None
            if expected_user_id is not None and b.get("user_id") != expected_user_id:
                return False, "Unauthorized cancellation attempt.", None
            if b.get("booking_status") != "Confirmed":
                return False, f"Cannot cancel booking with status '{b.get('booking_status')}'.", None

            b["booking_status"] = "Cancelled"
            b["qr_status"] = "Inactive"
            b["cancellation_reason"] = reason
            tx.mark_dirty("bookings")

            slots = tx.get("parking_slots")
            sl = next((s for s in slots if s.get("slot_id") == b["slot_id"]), None)
            if sl:
                slot_id = sl["slot_id"]
                _refresh_slot_status(tx, slot_id)
            append_notification(
                tx, "User", b["user_id"], "Booking Cancelled",
                f"Booking #{booking_id} was cancelled and its reservation was released.",
                "warning",
            )
            append_activity(tx, "User", b["user_id"], "Booking cancelled", f"Booking #{booking_id}")
            tx.commit()
    except Exception as e:
        return False, f"Cancellation failed safely: {e}", None

    if slot_id is not None:
        process_waitlist_for_slot(slot_id)
    return True, f"Booking #{booking_id} has been cancelled.", slot_id


def extend_booking_atomic(booking_id: int, expected_user_id: int,
                          new_end_time: str) -> tuple[bool, str, float | None]:
    """Atomically extends a user's booking if the additional interval is still free."""
    try:
        new_end = datetime.datetime.strptime(new_end_time, "%H:%M").time()
    except ValueError:
        return False, "Invalid end time. Use HH:MM.", None

    notification = None
    try:
        with storage_transaction() as tx:
            bookings = tx.get("bookings")
            booking = next((b for b in bookings if b.get("booking_id") == booking_id), None)
            if not booking:
                return False, f"Booking #{booking_id} not found.", None
            if booking.get("user_id") != expected_user_id:
                return False, "Unauthorized booking extension attempt.", None
            if booking.get("booking_status") not in ("Confirmed", "Checked-in"):
                return False, f"Cannot extend booking with status '{booking.get('booking_status')}'.", None

            old_end = datetime.datetime.strptime(booking["end_time"], "%H:%M").time()
            if new_end <= old_end:
                return False, "New end time must be later than the current booking end.", None
            booking_date = booking["booking_date"]
            date_obj = datetime.datetime.strptime(booking_date, "%Y-%m-%d").date()
            old_end_dt = datetime.datetime.combine(date_obj, old_end)
            new_end_dt = datetime.datetime.combine(date_obj, new_end)

            slots = tx.get("parking_slots")
            slot = next((s for s in slots if s.get("slot_id") == booking.get("slot_id")), None)
            if not slot:
                return False, "The booked slot no longer exists.", None
            if slot.get("current_status") in ("Maintenance", "Inactive"):
                return False, f"Cannot extend while the slot is {slot['current_status'].lower()}.", None

            facility = next(
                (f for f in tx.get("facilities") if f.get("facility_id") == slot.get("facility_id")),
                None
            )
            if not facility:
                return False, "Parking facility no longer exists.", None
            if new_end_time > facility.get("closing_time", "23:59"):
                return False, "Extension exceeds facility operating hours.", None

            conflict = any(
                other.get("booking_id") != booking_id
                and other.get("slot_id") == slot["slot_id"]
                and other.get("booking_date") == booking_date
                and other.get("booking_status") in ("Confirmed", "Checked-in")
                and _times_overlap(
                    other.get("start_time", ""),
                    other.get("end_time", ""),
                    booking["end_time"],
                    new_end_time,
                )
                for other in bookings
            )
            if conflict:
                return False, "Extension unavailable: the slot is booked during the requested additional time.", None

            rates = tx.get("rates")
            rate = float(booking.get("rate_per_hour") or get_rate_for_slot(
                rates, slot["facility_id"], slot["vehicle_type"]
            ))
            extra_hours = (new_end_dt - old_end_dt).total_seconds() / 3600
            added_fee = round(extra_hours * rate, 2)
            booking["end_time"] = new_end_time
            booking["expiry_reminder_sent"] = False
            tx.mark_dirty("bookings")
            _refresh_slot_status(tx, slot["slot_id"])
            append_activity(tx, "User", expected_user_id, "Booking extended", f"Booking #{booking_id} to {new_end_time}")
            tx.commit()

            notification = booking["user_id"], booking_id, new_end_time, added_fee
    except (ValueError, KeyError) as e:
        return False, f"Invalid booking details: {e}", None
    except Exception as e:
        return False, f"Booking extension failed safely: {e}", None

    user_id, booking_id, end_time, added_fee = notification
    create_notification(
        "User", user_id, "Booking Extended",
        f"Booking #{booking_id} now ends at {end_time}. Additional estimated fee: ₹{added_fee:.2f}.",
        event_type="success",
    )
    return True, f"Booking #{booking_id} extended to {end_time}. Additional estimated fee: ₹{added_fee:.2f}.", added_fee


def reallocate_slot_atomic(booking_id: int) -> tuple[bool, str, str | None]:
    """
    Atomically reassigns a conflicting booking to an alternative Available slot (or moves it to Waitlist).
    """
    notify_user = None
    try:
        with storage_transaction() as tx:
            bookings = tx.get("bookings")
            b_info = next((b for b in bookings if b.get("booking_id") == booking_id), None)
            if not b_info:
                return False, f"Booking #{booking_id} not found.", None

            slots = tx.get("parking_slots")
            curr_slot = next((s for s in slots if s.get("slot_id") == b_info["slot_id"]), None)
            if not curr_slot:
                return False, "Current slot not found.", None

            alt = next(
                (s for s in slots
                 if s.get("facility_id") == curr_slot["facility_id"]
                 and s.get("vehicle_type") == curr_slot["vehicle_type"]
                 and s.get("current_status") == "Available"
                 and s.get("slot_id") != curr_slot["slot_id"]),
                None
            )
            if alt:
                alt["current_status"] = "Reserved"
                b_info["slot_id"] = alt["slot_id"]
                realls = tx.get("reallocations")
                realls.append({
                    "reallocation_id": next_id(realls, "reallocation_id"),
                    "booking_id": booking_id,
                    "old_slot_id": curr_slot["slot_id"],
                    "new_slot_id": alt["slot_id"],
                    "reason": "Automated Overstay Reallocation",
                    "changed_at": now_str(),
                })
                tx.mark_dirty("parking_slots")
                tx.mark_dirty("bookings")
                tx.mark_dirty("reallocations")
                tx.commit()
                notify_user = (b_info["user_id"], alt["slot_number"])
                msg = f"Booking #{booking_id} moved to Slot {alt['slot_number']}!"
                result = (True, msg, alt["slot_number"])
            else:
                wl = tx.get("waitlist")
                prio = max((w.get("priority_order", 0) for w in wl if w.get("facility_id") == curr_slot["facility_id"] and w.get("queue_status") == "Waiting"), default=0) + 1
                wl.append({
                    "waitlist_id": next_id(wl, "waitlist_id"),
                    "booking_id": booking_id,
                    "user_id": b_info["user_id"],
                    "facility_id": curr_slot["facility_id"],
                    "vehicle_id": b_info["vehicle_id"],
                    "vehicle_type": curr_slot["vehicle_type"],
                    "booking_date": b_info["booking_date"],
                    "requested_start": b_info["start_time"],
                    "requested_end": b_info["end_time"],
                    "priority_order": prio,
                    "queue_status": "Waiting",
                    "created_at": now_str(),
                })
                b_info["booking_status"] = "Waitlisted"
                tx.mark_dirty("waitlist")
                tx.mark_dirty("bookings")
                tx.commit()
                return False, f"No alternative slots available. Booking #{booking_id} moved to WAITLIST.", None
    except Exception as e:
        return False, f"Reallocation error: {e}", None

    if notify_user:
        create_notification(
            "User", notify_user[0], "Slot Reallocated",
            f"Booking #{booking_id} was moved to Slot {notify_user[1]} due to an overstay.",
            event_type="info"
        )
    return result


def release_expired_reservations() -> int:
    """Automatically expires Confirmed bookings past their end_time + expiry grace and frees slots."""
    try:
        expiry_mins = int(get_setting("booking_expiry_mins", "30") or 30)
    except ValueError:
        expiry_mins = 30

    now = datetime.datetime.now()
    released = []
    with storage_transaction() as tx:
        bookings = tx.get("bookings")
        slots = {s["slot_id"]: s for s in tx.get("parking_slots")}
        facs = {f["facility_id"]: f for f in tx.get("facilities")}
        changed = False
        for b in bookings:
            if b.get("booking_status") != "Confirmed":
                continue
            try:
                start_dt = datetime.datetime.strptime(f"{b['booking_date']} {b['start_time']}", "%Y-%m-%d %H:%M")
            except Exception:
                continue
            if now > (start_dt + datetime.timedelta(minutes=max(expiry_mins, 1))):
                b["booking_status"] = "Expired"
                b["qr_status"] = "Inactive"
                b["cancellation_reason"] = "Auto-released: Reservation expired"
                sl = slots.get(b["slot_id"])
                fac = facs.get(sl["facility_id"]) if sl else {}
                released.append({
                    "booking_id": b["booking_id"],
                    "user_id": b["user_id"],
                    "slot_id": b["slot_id"],
                    "slot_number": (sl or {}).get("slot_number", "-"),
                    "facility_name": (fac or {}).get("name", "-"),
                })
                changed = True
        if changed:
            for item in released:
                _refresh_slot_status(tx, item["slot_id"])
                append_activity(tx, "System", 0, "Booking expired", f"Booking #{item['booking_id']}")
            tx.mark_dirty("bookings")
            tx.commit()

    for r in released:
        create_notification(
            "User", r["user_id"],
            "Reservation Expired",
            f"Booking #{r['booking_id']} at {r['facility_name']} (Slot {r['slot_number']}) expired and was automatically released.",
            event_type="warning"
        )
        process_waitlist_for_slot(r["slot_id"])
    return len(released)


def notify_upcoming_expiries(reminder_minutes: int = 15) -> int:
    """Adds one in-app reminder when an active parking session nears its booked end."""
    now = datetime.datetime.now()
    notified = 0
    with storage_transaction() as tx:
        bookings = tx.get("bookings")
        for booking in bookings:
            if booking.get("booking_status") != "Checked-in" or booking.get("expiry_reminder_sent"):
                continue
            try:
                end_dt = datetime.datetime.strptime(
                    f"{booking['booking_date']} {booking['end_time']}", "%Y-%m-%d %H:%M"
                )
            except (KeyError, ValueError):
                continue
            minutes_left = (end_dt - now).total_seconds() / 60
            if 0 <= minutes_left <= reminder_minutes:
                append_notification(
                    tx, "User", booking["user_id"], "Parking Expiring Soon",
                    f"Booking #{booking['booking_id']} is scheduled to end in about {max(1, int(minutes_left))} minute(s).",
                    "warning",
                )
                booking["expiry_reminder_sent"] = True
                tx.mark_dirty("bookings")
                notified += 1
        if notified:
            tx.commit()
    return notified


def detect_and_log_overstays() -> list[dict]:
    """Detects active sessions past booked end_time + grace period, logs overstays & notifies."""
    try:
        grace_mins = int(get_setting("overstay_grace_period_mins", "15") or 15)
    except ValueError:
        grace_mins = 15
    try:
        multiplier = float(get_setting("overstay_rate_multiplier", "1.5") or 1.5)
    except ValueError:
        multiplier = 1.5

    now = datetime.datetime.now()
    overstays = []
    new_alerts = []

    with storage_transaction() as tx:
        sessions = tx.get("sessions")
        bookings = {b["booking_id"]: b for b in tx.get("bookings")}
        users = {u["user_id"]: u for u in tx.get("users")}
        vehicles = {v["vehicle_id"]: v for v in tx.get("vehicles")}
        slots = {s["slot_id"]: s for s in tx.get("parking_slots")}
        facs = {f["facility_id"]: f for f in tx.get("facilities")}
        rates = tx.get("rates")
        oe_list = tx.get("overstays")

        dirty_oe = False
        dirty_sess = False

        for sess in sessions:
            if sess.get("session_status") != "Active":
                continue
            b = bookings.get(sess.get("booking_id"))
            if not b:
                continue
            try:
                end_dt = datetime.datetime.strptime(f"{b['booking_date']} {b['end_time']}", "%Y-%m-%d %H:%M")
            except Exception:
                continue
            diff_mins = (now - end_dt).total_seconds() / 60.0
            if diff_mins > grace_mins:
                overdue_mins = int(diff_mins)
                u = users.get(b["user_id"], {})
                v = vehicles.get(b["vehicle_id"], {})
                sl = slots.get(b["slot_id"], {})
                fac = facs.get(sl.get("facility_id"), {})
                rate = get_rate_for_slot(rates, sl.get("facility_id"), sl.get("vehicle_type"))

                extra_hrs = max(1, (overdue_mins + 59) // 60)
                surcharge = round(extra_hrs * rate * multiplier, 2)

                item = {
                    "session_id": sess["session_id"],
                    "booking_id": b["booking_id"],
                    "user_id": b["user_id"],
                    "booking_date": b["booking_date"],
                    "end_time": b["end_time"],
                    "registration_number": v.get("registration_number", "-"),
                    "full_name": u.get("full_name", "-"),
                    "phone_number": u.get("phone_number", "-"),
                    "facility_id": fac.get("facility_id"),
                    "facility_name": fac.get("name", "-"),
                    "owner_id": fac.get("owner_id"),
                    "slot_number": sl.get("slot_number", "-"),
                    "rate_per_hour": rate,
                    "overdue_mins": overdue_mins,
                    "overstay_charge": surcharge,
                }
                overstays.append(item)

                existing_ev = next(
                    (oe for oe in oe_list if oe.get("session_id") == sess["session_id"] and oe.get("resolution_status") != "Resolved"),
                    None
                )
                if not existing_ev:
                    oe_list.append({
                        "event_id": next_id(oe_list, "event_id"),
                        "session_id": sess["session_id"],
                        "detected_at": now_str(),
                        "overdue_duration_minutes": overdue_mins,
                        "overstay_charge": surcharge,
                        "resolution_status": "Notified",
                        "notes": "Auto-detected overstay",
                    })
                    sess["session_status"] = "Overdue"
                    dirty_oe = True
                    dirty_sess = True
                    new_alerts.append(item)
                else:
                    existing_ev["overdue_duration_minutes"] = overdue_mins
                    existing_ev["overstay_charge"] = surcharge
                    dirty_oe = True

        if dirty_oe:
            tx.mark_dirty("overstays")
        if dirty_sess:
            tx.mark_dirty("sessions")
        if dirty_oe or dirty_sess:
            tx.commit()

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


def recommend_smart_slots(vehicle_type: str = "All", preferred_location: str = "", limit: int = 5,
                          booking_date: str = None, start_time: str = None,
                          end_time: str = None) -> list[dict]:
    """Recommends top available slots prioritizing location match, facility availability, and lowest rate."""
    slots = read_collection("parking_slots")
    facs = {f["facility_id"]: f for f in read_collection("facilities")}
    rates = read_collection("rates")
    pricing_rules = read_collection("pricing_rules")

    avail_counts = {}
    for s in slots:
        if s.get("current_status") == "Available":
            avail_counts[s["facility_id"]] = avail_counts.get(s["facility_id"], 0) + 1

    rows = []
    for s in slots:
        if booking_date and start_time and end_time:
            is_available, _ = slot_available_for_window(
                s["slot_id"], booking_date, start_time, end_time
            )
        else:
            is_available = s.get("current_status") == "Available"
        if not is_available:
            continue
        if vehicle_type and vehicle_type != "All" and s.get("vehicle_type") != vehicle_type:
            continue
        fac = facs.get(s["facility_id"])
        if not fac or fac.get("approval_status", "Approved") != "Approved":
            continue
        rows.append({
            "slot_id": s["slot_id"],
            "slot_number": s["slot_number"],
            "vehicle_type": s["vehicle_type"],
            "floor_zone": s.get("floor_zone", "Ground"),
            "facility_id": fac["facility_id"],
            "facility_name": fac["name"],
            "location": fac["location"],
            "rate_per_hour": get_booking_rate(
                rates, pricing_rules, fac["facility_id"], s["vehicle_type"],
                booking_date or datetime.date.today().strftime("%Y-%m-%d"),
                start_time or datetime.datetime.now().strftime("%H:%M"),
            ),
            "fac_avail_count": avail_counts.get(fac["facility_id"], 0),
        })

    loc_q = (preferred_location or "").strip().lower()

    def score(row: dict):
        loc_match = 0 if (loc_q and loc_q in row["location"].lower()) else 1
        return (loc_match, -row["fac_avail_count"], float(row["rate_per_hour"]), row["slot_number"])

    rows.sort(key=score)
    return rows[:limit]


def join_waitlist(user_id: int, facility_id: int, vehicle_id: int, vehicle_type: str,
                  booking_date: str, start_time: str, end_time: str) -> tuple[int, int]:
    """Adds a user request to data/waitlist.json with sequential priority_order."""
    with storage_transaction() as tx:
        wl = tx.get("waitlist")
        prio = max(
            (int(w.get("priority_order", 0)) for w in wl
             if w.get("facility_id") == facility_id and w.get("queue_status") == "Waiting"),
            default=0
        ) + 1
        wid = next_id(wl, "waitlist_id")
        wl.append({
            "waitlist_id": wid,
            "booking_id": None,
            "user_id": user_id,
            "facility_id": facility_id,
            "vehicle_id": vehicle_id,
            "vehicle_type": vehicle_type,
            "booking_date": booking_date,
            "requested_start": start_time,
            "requested_end": end_time,
            "priority_order": prio,
            "queue_status": "Waiting",
            "created_at": now_str(),
        })
        tx.mark_dirty("waitlist")
        tx.commit()
        return wid, prio


def process_waitlist_for_slot(slot_id: int) -> None:
    """Identifies the next eligible waiting-list user when a slot becomes Available and notifies them."""
    user_id = None
    slot_num = "-"
    vtype = "-"
    fac_name = "-"

    with storage_transaction() as tx:
        slots = tx.get("parking_slots")
        sl = next((s for s in slots if s.get("slot_id") == slot_id and s.get("current_status") == "Available"), None)
        if not sl:
            return
        facs = {f["facility_id"]: f for f in tx.get("facilities")}
        fac = facs.get(sl["facility_id"], {})
        wl = tx.get("waitlist")
        candidates = [
            w for w in wl
            if w.get("facility_id") == sl["facility_id"]
            and w.get("vehicle_type") == sl["vehicle_type"]
            and w.get("queue_status") == "Waiting"
        ]
        if not candidates:
            return
        candidates.sort(key=lambda w: (int(w.get("priority_order", 1)), int(w.get("waitlist_id", 0))))
        next_wl = candidates[0]
        next_wl["queue_status"] = "Notified"
        tx.mark_dirty("waitlist")
        tx.commit()

        user_id = next_wl.get("user_id")
        slot_num = sl.get("slot_number", "-")
        vtype = sl.get("vehicle_type", "-")
        fac_name = fac.get("name", "-")

    if user_id:
        create_notification(
            "User", user_id,
            "Waiting List Slot Available!",
            f"Good news! Slot {slot_num} ({vtype}) at {fac_name} is now Available. Book now before it's taken!",
            event_type="success"
        )


def schedule_parking_automation(root, interval_ms: int = 60_000) -> None:
    """Runs expiry and overstay checks periodically while a ParkSlot window is open."""
    def run_checks():
        try:
            release_expired_reservations()
            notify_upcoming_expiries()
            detect_and_log_overstays()
        except Exception:
            logging.exception("Scheduled ParkSlot maintenance failed.")
        root.after(interval_ms, run_checks)

    root.after(interval_ms, run_checks)
