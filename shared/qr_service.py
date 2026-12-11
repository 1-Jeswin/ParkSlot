import os
import json
import secrets
import datetime
import qrcode
from shared.config import QR_DIR
from shared.storage import storage_transaction, next_id, now_str
from shared.billing_service import compute_parking_fee
from shared.notification_service import append_notification, create_notification
from shared.activity_logger import append_activity

try:
    import cv2
except ImportError:
    cv2 = None


def build_qr_token() -> str:
    """Builds an opaque, unpredictable, per-ticket verification token."""
    return f"PARKSLOT|v1|{secrets.token_urlsafe(32)}"


def generate_booking_qr(booking_id: int, user_id: int, slot_id: int) -> tuple[str, str]:
    """Creates or recreates the same active booking QR without embedding personal data."""
    with storage_transaction() as tx:
        bookings = tx.get("bookings")
        booking = next((b for b in bookings if b.get("booking_id") == booking_id), None)
        if not booking or booking.get("user_id") != user_id or booking.get("slot_id") != slot_id:
            raise ValueError("Booking does not match the requested user and slot.")
        if booking.get("booking_status") not in ("Confirmed", "Checked-in") or booking.get("qr_status") == "Inactive":
            raise ValueError("This booking's QR code is inactive.")
        token = booking.get("qr_token")
        if not token or not token.startswith("PARKSLOT|v1|"):
            token = build_qr_token()
        if booking.get("qr_token") != token or booking.get("qr_status") != "Active":
            booking["qr_token"] = token
            booking["qr_status"] = "Active"
            tx.mark_dirty("bookings")
        tx.commit()

    os.makedirs(QR_DIR, exist_ok=True)
    img_path = os.path.join(QR_DIR, f"booking_{booking_id}.png")
    qr = qrcode.QRCode(version=1, box_size=8, border=2)
    qr.add_data(token)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0F172A", back_color="#FFFFFF")
    img.save(img_path)

    return token, img_path


def parse_qr_payload(raw_text: str) -> tuple[int | None, str | None]:
    """Parses JSON QR payload, raw PARKSLOT|... token, or numeric booking ID."""
    txt = (raw_text or "").strip()
    if not txt:
        return None, None
    if txt.startswith("{"):
        try:
            data = json.loads(txt)
            value = data.get("token")
            return int(data["booking_id"]), value if isinstance(value, str) else None
        except Exception:
            return None, None
    if txt.startswith("PARKSLOT|v1|"):
        return None, txt
    if txt.startswith("PARKSLOT|"):
        parts = txt.split("|")
        if len(parts) >= 4:
            try:
                return int(parts[1]), txt
            except ValueError:
                return None, None
    if txt.isdigit():
        return int(txt), None
    return None, None


def decode_qr_from_image(image_path: str) -> str | None:
    """Decodes a QR code from an image file using OpenCV."""
    if cv2 is None:
        raise RuntimeError("OpenCV (cv2) is not installed.")
    img = cv2.imread(image_path)
    if img is None:
        raise ValueError("Could not read image file.")
    detector = cv2.QRCodeDetector()
    data, _, _ = detector.detectAndDecode(img)
    return data.strip() if data else None


def scan_qr_from_webcam(timeout_seconds: int = 20) -> str | None:
    """Opens webcam preview window via OpenCV and returns decoded QR string or None."""
    if cv2 is None:
        raise RuntimeError("OpenCV (cv2) is not installed.")
    cap = cv2.VideoCapture(0)
    try:
        if not cap.isOpened():
            raise RuntimeError("No webcam detected or camera permission was denied. Use image upload or manual booking ID instead.")
        detector = cv2.QRCodeDetector()
        start = datetime.datetime.now()
        decoded_text = None
        while (datetime.datetime.now() - start).total_seconds() < timeout_seconds:
            ret, frame = cap.read()
            if not ret:
                break
            data, _, _ = detector.detectAndDecode(frame)
            if data:
                decoded_text = data.strip()
                break
            cv2.putText(frame, "ParkSlot QR Scanner - Press Q to cancel", (15, 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (56, 189, 248), 2)
            cv2.imshow("ParkSlot QR Scanner", frame)
            if cv2.waitKey(1) & 0xFF in (ord("q"), ord("Q"), 27):
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()
    return decoded_text


def _append_verification(tx, booking_id, action, owner_id, success, message, manual_id):
    history = tx.get("qr_verifications")
    history.append({
        "verification_id": next_id(history, "verification_id"),
        "booking_id": booking_id,
        "scan_type": {"entry": "ENTRY", "exit": "EXIT"}.get(action, "AUTO"),
        "scanned_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "owner_id": owner_id,
        "result": "SUCCESS" if success else "REJECTED",
        "message": message[:240],
        "method": "Manual booking ID" if manual_id else "QR",
    })
    tx.mark_dirty("qr_verifications")


def _current_datetime():
    return datetime.datetime.now()


def verify_and_process_qr(raw_payload: str, action: str = "auto",
                          owner_id: int = None, payment_method: str = "Cash",
                          allow_booking_id: bool = False) -> dict:
    """
    Verifies an opaque QR token or explicitly permitted manual booking ID, then performs
    Entry or Exit within the same process-safe JSON transaction.
    """
    parsed_booking_id, token = parse_qr_payload(raw_payload)
    manual_id_used = allow_booking_id and not token and parsed_booking_id is not None
    requested_action = (action or "auto").strip().lower()
    if requested_action not in ("auto", "entry", "exit"):
        requested_action = "unknown"

    exit_info = None
    entry_deadline_minutes = 30
    try:
        with storage_transaction() as tx:
            settings = tx.get("settings")
            try:
                entry_deadline_minutes = max(
                    1, int(settings.get("booking_expiry_mins", "30") or 30)
                )
            except ValueError:
                entry_deadline_minutes = 30
            bookings = tx.get("bookings")

            def finish(ok, message, booking_id=None, scan_action=requested_action, **details):
                _append_verification(
                    tx, booking_id, scan_action, owner_id, ok, message, manual_id_used
                )
                tx.commit()
                return {"ok": ok, "message": message, "booking_id": booking_id, **details}

            if requested_action == "unknown":
                return finish(False, "Invalid scan action.")
            if not token and parsed_booking_id is None:
                return finish(False, "Invalid QR code or booking reference.")
            if not token and (not manual_id_used or owner_id is None):
                return finish(False, "A secure QR token is required. Use the manual booking ID option if the camera is unavailable.")

            if token and parsed_booking_id is None:
                b = next((x for x in bookings if x.get("qr_token") == token), None)
            else:
                b = next((x for x in bookings if x.get("booking_id") == parsed_booking_id), None)
            if not b:
                return finish(False, "QR token is invalid or the booking was not found.", parsed_booking_id)
            booking_id = b.get("booking_id")

            users = tx.get("users")
            vehicles = tx.get("vehicles")
            slots = tx.get("parking_slots")
            facilities = tx.get("facilities")
            rates = tx.get("rates")

            u = next((x for x in users if x.get("user_id") == b.get("user_id")), {})
            v = next((x for x in vehicles if x.get("vehicle_id") == b.get("vehicle_id")), {})
            sl = next((x for x in slots if x.get("slot_id") == b.get("slot_id")), None)
            fac = next((x for x in facilities if sl and x.get("facility_id") == sl["facility_id"]), {})
            rate_row = next(
                (r for r in rates if sl and r.get("facility_id") == sl["facility_id"] and r.get("vehicle_type") == sl["vehicle_type"]),
                None
            )
            rate_per_hour = float(
                b.get("rate_per_hour")
                or (rate_row["rate_per_hour"] if rate_row else 30.0)
            )

            if owner_id is not None and fac.get("owner_id") != owner_id:
                return finish(False, "This booking belongs to a different facility owner.", booking_id)

            expected_token = b.get("qr_token")
            if token and (not expected_token or not secrets.compare_digest(token, expected_token)):
                return finish(False, "QR verification token mismatch. Access denied.", booking_id)

            status = b.get("booking_status")
            if token and not token.startswith("PARKSLOT|v1|") and status in ("Confirmed", "Checked-in"):
                b["qr_token"] = build_qr_token()
                b["qr_status"] = "Active"
                tx.mark_dirty("bookings")
                return finish(
                    False,
                    "This legacy QR ticket has been disabled. Ask the user to reopen My QR Codes for a secure ticket.",
                    booking_id,
                )
            if status in ("Cancelled", "Expired"):
                return finish(False, f"Booking #{booking_id} is {status} and cannot be scanned.", booking_id)
            if status == "Completed":
                return finish(False, f"Duplicate scan blocked: Booking #{booking_id} is already Completed (already exited).", booking_id)

            scan_action = requested_action
            if scan_action == "auto":
                scan_action = "entry" if status == "Confirmed" else "exit"

            if scan_action == "entry":
                if status == "Checked-in":
                    return finish(False, f"Duplicate entry blocked: Booking #{booking_id} is already Checked-in.", booking_id, scan_action)
                if status != "Confirmed":
                    return finish(False, f"Cannot check in booking with status '{status}'.", booking_id, scan_action)
                if not sl or not fac:
                    return finish(False, "The booked parking slot or facility no longer exists.", booking_id, scan_action)
                if sl.get("current_status") in ("Maintenance", "Inactive"):
                    return finish(False, f"Entry denied: this slot is {sl['current_status'].lower()}.", booking_id, scan_action)

                sessions = tx.get("sessions")
                if any(
                    s.get("booking_id") == booking_id
                    and s.get("session_status") in ("Active", "Overdue")
                    for s in sessions
                ):
                    return finish(False, f"Duplicate entry blocked: Booking #{booking_id} already has an active session.", booking_id, scan_action)

                try:
                    scheduled_start = datetime.datetime.strptime(
                        f"{b['booking_date']} {b['start_time']}", "%Y-%m-%d %H:%M"
                    )
                    scheduled_end = datetime.datetime.strptime(
                        f"{b['booking_date']} {b['end_time']}", "%Y-%m-%d %H:%M"
                    )
                except (KeyError, TypeError, ValueError):
                    return finish(False, "Booking has an invalid scheduled date or time.", booking_id, scan_action)

                now = _current_datetime()
                entry_deadline = min(
                    scheduled_end,
                    scheduled_start + datetime.timedelta(minutes=entry_deadline_minutes),
                )
                if now < scheduled_start:
                    return finish(False, "Entry is not permitted before the booking start time.", booking_id, scan_action)
                if now > entry_deadline:
                    b["booking_status"] = "Expired"
                    b["qr_status"] = "Inactive"
                    b["cancellation_reason"] = "Entry window expired"
                    tx.mark_dirty("bookings")
                    from shared.parking_service import _refresh_slot_status
                    _refresh_slot_status(tx, sl["slot_id"])
                    append_notification(
                        tx, "User", b.get("user_id"), "Booking Expired",
                        f"Booking #{booking_id} expired before vehicle entry.",
                        "warning",
                    )
                    append_activity(tx, "System", 0, "Booking expired before entry", f"Booking #{booking_id}")
                    return finish(False, "This booking's entry window has expired.", booking_id, scan_action)

                sessions.append({
                    "session_id": next_id(sessions, "session_id"),
                    "booking_id": booking_id,
                    "actual_entry": now_str(),
                    "actual_exit": None,
                    "session_status": "Active",
                    "created_at": now_str(),
                })
                b["booking_status"] = "Checked-in"
                b["qr_status"] = "Active"
                sl["current_status"] = "Occupied"
                tx.mark_dirty("sessions")
                tx.mark_dirty("bookings")
                tx.mark_dirty("parking_slots")
                append_activity(
                    tx, "Owner" if owner_id is not None else "Admin",
                    owner_id or 0, "Vehicle checked in", f"Booking #{booking_id}",
                )
                append_notification(
                    tx, "User", b.get("user_id"), "Parking Checked In",
                    f"Your vehicle was checked in for Booking #{booking_id} at {fac.get('name', '-')}, Slot {(sl or {}).get('slot_number', '-')}.",
                    "success",
                )
                message = (
                    f"ENTRY VERIFIED — Booking #{booking_id}\n"
                    f"Driver: {u.get('full_name', '-')} | Vehicle: {v.get('registration_number', '-')}\n"
                    f"Facility: {fac.get('name', '-')} | Slot: {sl.get('slot_number', '-')} -> OCCUPIED"
                )
                return finish(True, message, booking_id, scan_action, action="entry")

            # Exit flow
            if status != "Checked-in":
                return finish(False, f"Duplicate/Invalid exit blocked: Booking #{booking_id} has not checked in yet (status: {status}).", booking_id, "exit")

            sessions = tx.get("sessions")
            active_matches = [
                s for s in sessions
                if s.get("booking_id") == booking_id and s.get("session_status") in ("Active", "Overdue")
            ]
            if not active_matches:
                return finish(False, "No active parking session found for this booking.", booking_id, "exit")
            sess = max(active_matches, key=lambda s: s.get("session_id", 0))

            exit_time = _current_datetime()
            fee_info = compute_parking_fee(
                rate_per_hour,
                sess["actual_entry"],
                b["booking_date"],
                b["end_time"],
                exit_time,
            )

            sess["actual_exit"] = now_str()
            sess["session_status"] = "Closed"
            tx.mark_dirty("sessions")

            payments = tx.get("payments")
            payments.append({
                "payment_id": next_id(payments, "payment_id"),
                "session_id": sess["session_id"],
                "duration_hours": fee_info["duration_hours"],
                "rate_applied": fee_info["rate_per_hour"],
                "overstay_charge": fee_info["overstay_charge"],
                "amount": fee_info["total_amount"],
                "payment_status": "Paid",
                "method": payment_method,
                "notes": f"Overstay: {fee_info['overstay_minutes']} mins" if fee_info["overstay_minutes"] else "On-time exit",
                "paid_at": now_str(),
            })
            tx.mark_dirty("payments")

            b["booking_status"] = "Completed"
            b["qr_status"] = "Inactive"
            tx.mark_dirty("bookings")

            freed_slot_id = None
            if sl:
                freed_slot_id = sl["slot_id"]
                from shared.parking_service import _refresh_slot_status
                _refresh_slot_status(tx, sl["slot_id"])
            append_activity(
                tx, "Owner" if owner_id is not None else "Admin",
                owner_id or 0, "Vehicle checked out", f"Booking #{booking_id}",
            )

            overstays = tx.get("overstays")
            for oe in overstays:
                if oe.get("session_id") == sess["session_id"] and oe.get("resolution_status") != "Resolved":
                    oe["resolution_status"] = "Resolved"
                    tx.mark_dirty("overstays")

            exit_info = (
                booking_id, b.get("user_id"), u.get("email"), fac.get("name", "-"),
                (sl or {}).get("slot_number", "-"), u.get("full_name", "-"),
                v.get("registration_number", "-"), fee_info, freed_slot_id,
            )
            message = (
                f"EXIT VERIFIED — Booking #{booking_id}\n"
                f"Driver: {u.get('full_name', '-')} | Vehicle: {v.get('registration_number', '-')}\n"
                f"Duration: {fee_info['duration_hours']:.2f} hours | "
                f"Total Collected: ₹{fee_info['total_amount']:.2f}"
            )
            finish(True, message, booking_id, "exit", action="exit", fee_info=fee_info)
    except Exception as e:
        message = f"QR verification failed safely: {e}"
        try:
            with storage_transaction() as tx:
                _append_verification(
                    tx, parsed_booking_id, requested_action, owner_id, False,
                    message, manual_id_used,
                )
                tx.commit()
        except Exception as history_error:
            return {
                "ok": False,
                "message": f"{message} Scan history could not be saved: {history_error}",
            }
        return {"ok": False, "message": message}

    booking_id, user_id, user_email, fac_name, slot_num, full_name, reg_num, fee_info, freed_slot_id = exit_info
    receipt_path = None
    receipt_error = None
    try:
        from shared.billing_service import generate_pdf_receipt
        receipt_path = generate_pdf_receipt(booking_id)
    except Exception as e:
        receipt_error = str(e)

    post_commit_warnings = []
    try:
        create_notification(
            "User", user_id,
            "Parking Completed",
            f"Your parking session for Booking #{booking_id} ({fac_name} - {slot_num}) is complete. Total paid: ₹{fee_info['total_amount']:.2f}.",
            event_type="success", email_address=user_email
        )
    except Exception as e:
        post_commit_warnings.append(f"User notification failed: {e}")
    if freed_slot_id is not None:
        try:
            from shared.parking_service import process_waitlist_for_slot
            process_waitlist_for_slot(freed_slot_id)
        except Exception as e:
            post_commit_warnings.append(f"Waitlist update failed: {e}")

    result = {
        "ok": True,
        "action": "exit",
        "booking_id": booking_id,
        "fee_info": fee_info,
        "receipt_path": receipt_path,
        "message": (
            f"EXIT VERIFIED — Booking #{booking_id}\n"
            f"Driver: {full_name} | Vehicle: {reg_num}\n"
            f"Duration: {fee_info['duration_hours']:.2f} hours | "
            f"Overstay: {fee_info['overstay_minutes']} mins\n"
            f"Total Collected: ₹{fee_info['total_amount']:.2f} | Slot {slot_num} updated"
        ),
    }
    if receipt_path:
        result["message"] += f"\nReceipt generated: {receipt_path}"
    elif receipt_error:
        result["receipt_error"] = receipt_error
        result["message"] += f"\nReceipt generation failed: {receipt_error}"
    if post_commit_warnings:
        result["message"] += "\n" + "\n".join(post_commit_warnings)
    return result
