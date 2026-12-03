import os
import json
import hashlib
import datetime
import qrcode
from shared.config import QR_DIR
from shared.database import get_db_connection
from shared.billing_service import compute_parking_fee
from shared.notification_service import create_notification

try:
    import cv2
except ImportError:
    cv2 = None


def build_qr_token(booking_id: int, user_id: int, slot_id: int) -> str:
    """Builds a deterministic verification token for a booking."""
    raw = f"PARKSLOT|{booking_id}|{user_id}|{slot_id}"
    sig = hashlib.sha256(f"{raw}|ParkSlotSecret2026".encode("utf-8")).hexdigest()[:12]
    return f"{raw}|{sig}"


def generate_booking_qr(booking_id: int, user_id: int, slot_id: int) -> tuple[str, str]:
    """Generates and saves a QR code PNG for a booking, returning (token, file_path)."""
    token = build_qr_token(booking_id, user_id, slot_id)
    payload = json.dumps({"booking_id": booking_id, "token": token})

    os.makedirs(QR_DIR, exist_ok=True)
    img_path = os.path.join(QR_DIR, f"booking_{booking_id}.png")
    qr = qrcode.QRCode(version=1, box_size=8, border=2)
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0F172A", back_color="#FFFFFF")
    img.save(img_path)

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("UPDATE bookings SET qr_token = ? WHERE booking_id = ?;", (token, booking_id))
        conn.commit()
    finally:
        conn.close()

    return token, img_path


def parse_qr_payload(raw_text: str) -> tuple[int | None, str | None]:
    """Parses JSON QR payload, raw PARKSLOT|... token, or numeric booking ID."""
    txt = (raw_text or "").strip()
    if not txt:
        return None, None
    if txt.startswith("{"):
        try:
            data = json.loads(txt)
            return int(data["booking_id"]), data.get("token")
        except Exception:
            return None, None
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
    if not cap.isOpened():
        raise RuntimeError("No webcam detected. Use 'Upload QR Image' or 'Manual Token / Booking ID' instead.")
    detector = cv2.QRCodeDetector()
    start = datetime.datetime.now()
    decoded_text = None
    try:
        while (datetime.datetime.now() - start).total_seconds() < timeout_seconds:
            ret, frame = cap.read()
            if not ret:
                break
            data, bbox, _ = detector.detectAndDecode(frame)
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


def verify_and_process_qr(raw_payload: str, action: str = "auto",
                          owner_id: int = None, payment_method: str = "Cash") -> dict:
    """
    Verifies a QR payload / token / booking_id against the DB and performs Entry or Exit.
    Prevents duplicate entry and duplicate exit scans.
    """
    booking_id, token = parse_qr_payload(raw_payload)
    if booking_id is None:
        return {"ok": False, "message": "Invalid QR code or booking reference."}

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT b.booking_id, b.user_id, b.slot_id, b.booking_date, b.start_time, b.end_time,
                      b.booking_status, b.qr_token,
                      u.full_name, u.email,
                      v.registration_number, v.vehicle_type,
                      ps.slot_number, pf.facility_id, pf.name AS facility_name, pf.owner_id,
                      COALESCE(pr.rate_per_hour, 30.0) AS rate_per_hour
               FROM bookings b
               JOIN users u ON b.user_id = u.user_id
               JOIN vehicles v ON b.vehicle_id = v.vehicle_id
               JOIN parking_slots ps ON b.slot_id = ps.slot_id
               JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
               LEFT JOIN parking_rates pr ON (ps.facility_id = pr.facility_id AND ps.vehicle_type = pr.vehicle_type)
               WHERE b.booking_id = ?;""",
            (booking_id,)
        )
        b = cur.fetchone()
        if not b:
            return {"ok": False, "message": f"Booking #{booking_id} not found."}

        if owner_id is not None and b["owner_id"] != owner_id:
            return {"ok": False, "message": "This booking belongs to a different facility owner."}

        expected_token = b["qr_token"] or build_qr_token(b["booking_id"], b["user_id"], b["slot_id"])
        if token and token != expected_token:
            return {"ok": False, "message": "QR verification token mismatch. Access denied."}

        status = b["booking_status"]
        if status in ("Cancelled", "Expired"):
            return {"ok": False, "message": f"Booking #{booking_id} is {status} and cannot be scanned."}
        if status == "Completed":
            return {"ok": False, "message": f"Duplicate scan blocked: Booking #{booking_id} is already Completed (already exited)."}

        if action == "auto":
            action = "entry" if status == "Confirmed" else "exit"

        if action == "entry":
            if status == "Checked-in":
                return {"ok": False, "message": f"Duplicate entry blocked: Booking #{booking_id} is already Checked-in."}
            if status != "Confirmed":
                return {"ok": False, "message": f"Cannot check in booking with status '{status}'."}

            cur.execute(
                "INSERT INTO parking_sessions (booking_id, actual_entry, session_status) VALUES (?, CURRENT_TIMESTAMP, 'Active');",
                (booking_id,)
            )
            cur.execute("UPDATE bookings SET booking_status = 'Checked-in' WHERE booking_id = ?;", (booking_id,))
            cur.execute("UPDATE parking_slots SET current_status = 'Occupied' WHERE slot_id = ?;", (b["slot_id"],))
            conn.commit()
            return {
                "ok": True,
                "action": "entry",
                "booking_id": booking_id,
                "message": (
                    f"ENTRY VERIFIED — Booking #{booking_id}\n"
                    f"Driver: {b['full_name']} | Vehicle: {b['registration_number']}\n"
                    f"Facility: {b['facility_name']} | Slot: {b['slot_number']} -> OCCUPIED"
                ),
            }

        # Exit flow
        if status != "Checked-in":
            return {"ok": False, "message": f"Duplicate/Invalid exit blocked: Booking #{booking_id} has not checked in yet (status: {status})."}

        cur.execute(
            "SELECT session_id, actual_entry FROM parking_sessions WHERE booking_id = ? AND session_status IN ('Active', 'Overdue') ORDER BY session_id DESC LIMIT 1;",
            (booking_id,)
        )
        sess = cur.fetchone()
        if not sess:
            return {"ok": False, "message": "No active parking session found for this booking."}

        fee_info = compute_parking_fee(
            float(b["rate_per_hour"]),
            sess["actual_entry"],
            b["booking_date"],
            b["end_time"],
        )

        cur.execute(
            "UPDATE parking_sessions SET actual_exit = CURRENT_TIMESTAMP, session_status = 'Closed' WHERE session_id = ?;",
            (sess["session_id"],)
        )
        cur.execute(
            """INSERT INTO fees_payments (session_id, duration_hours, rate_applied, overstay_charge, amount, payment_status, method, notes)
               VALUES (?, ?, ?, ?, ?, 'Paid', ?, ?);""",
            (
                sess["session_id"],
                fee_info["billable_hours"],
                fee_info["rate_per_hour"],
                fee_info["overstay_charge"],
                fee_info["total_amount"],
                payment_method,
                f"Overstay: {fee_info['overstay_minutes']} mins" if fee_info["overstay_minutes"] else "On-time exit",
            )
        )
        cur.execute("UPDATE bookings SET booking_status = 'Completed' WHERE booking_id = ?;", (booking_id,))
        cur.execute("UPDATE parking_slots SET current_status = 'Available' WHERE slot_id = ?;", (b["slot_id"],))
        cur.execute(
            "UPDATE overstay_events SET resolution_status = 'Resolved' WHERE session_id = ? AND resolution_status != 'Resolved';",
            (sess["session_id"],)
        )
        conn.commit()
    finally:
        conn.close()

    # Notify user & promote waiting list outside the write transaction
    create_notification(
        "User", b["user_id"],
        "Parking Completed",
        f"Your parking session for Booking #{booking_id} ({b['facility_name']} - {b['slot_number']}) is complete. Total paid: ₹{fee_info['total_amount']:.2f}.",
        event_type="success", email_address=b["email"]
    )
    from shared.parking_service import process_waitlist_for_slot
    process_waitlist_for_slot(b["slot_id"])

    return {
        "ok": True,
        "action": "exit",
        "booking_id": booking_id,
        "fee_info": fee_info,
        "message": (
            f"EXIT VERIFIED — Booking #{booking_id}\n"
            f"Driver: {b['full_name']} | Vehicle: {b['registration_number']}\n"
            f"Billable Hours: {fee_info['billable_hours']} | Overstay: {fee_info['overstay_minutes']} mins\n"
            f"Total Collected: ₹{fee_info['total_amount']:.2f} | Slot {b['slot_number']} -> AVAILABLE"
        ),
    }
