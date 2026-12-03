import os
import math
import datetime
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from shared.config import ICON_PNG_PATH, RECEIPTS_DIR
from shared.database import get_db_connection, get_setting


def compute_parking_fee(rate_per_hour: float, actual_entry_str: str,
                        booked_date: str, booked_end_time: str,
                        actual_exit_dt: datetime.datetime = None) -> dict:
    """Calculates duration, base fee, overstay minutes, overstay surcharge, and final amount."""
    if actual_exit_dt is None:
        actual_exit_dt = datetime.datetime.now()

    try:
        entry_dt = datetime.datetime.strptime(actual_entry_str[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        entry_dt = actual_exit_dt - datetime.timedelta(hours=1)

    duration_mins = max(1.0, (actual_exit_dt - entry_dt).total_seconds() / 60.0)
    billable_hours = max(1, math.ceil(duration_mins / 60.0))

    try:
        grace_mins = int(get_setting("overstay_grace_period_mins", "15") or 15)
    except ValueError:
        grace_mins = 15
    try:
        multiplier = float(get_setting("overstay_rate_multiplier", "1.5") or 1.5)
    except ValueError:
        multiplier = 1.5

    overstay_mins = 0
    overstay_charge = 0.0
    try:
        booked_end_dt = datetime.datetime.strptime(f"{booked_date} {booked_end_time}", "%Y-%m-%d %H:%M")
        diff_mins = (actual_exit_dt - booked_end_dt).total_seconds() / 60.0
        if diff_mins > grace_mins:
            overstay_mins = int(math.ceil(diff_mins))
            extra_hours = math.ceil(overstay_mins / 60.0)
            overstay_charge = round(extra_hours * rate_per_hour * multiplier, 2)
    except Exception:
        pass

    # Base hours exclude extra overstay hours if overstayed, or full billable hours otherwise
    base_fee = round(billable_hours * rate_per_hour, 2)
    total_amount = round(base_fee + overstay_charge, 2)

    return {
        "entry_dt": entry_dt,
        "exit_dt": actual_exit_dt,
        "duration_hours": round(duration_mins / 60.0, 2),
        "billable_hours": billable_hours,
        "rate_per_hour": float(rate_per_hour),
        "base_fee": base_fee,
        "overstay_minutes": overstay_mins,
        "overstay_charge": overstay_charge,
        "total_amount": total_amount,
    }


def generate_pdf_receipt(booking_id: int, output_path: str = None) -> str:
    """Generates a professional PDF parking receipt for a booking and returns the file path."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT b.booking_id, b.booking_date, b.start_time, b.end_time, b.booking_status,
                      u.full_name, u.email, u.phone_number,
                      v.registration_number, v.vehicle_type, v.model,
                      pf.name AS facility_name, pf.location AS facility_location,
                      ps.slot_number, ps.floor_zone,
                      COALESCE(pr.rate_per_hour, 30.0) AS rate_per_hour,
                      sess.session_id, sess.actual_entry, sess.actual_exit,
                      fp.duration_hours, fp.rate_applied, fp.overstay_charge, fp.amount, fp.payment_status, fp.method, fp.paid_at
               FROM bookings b
               JOIN users u ON b.user_id = u.user_id
               JOIN vehicles v ON b.vehicle_id = v.vehicle_id
               JOIN parking_slots ps ON b.slot_id = ps.slot_id
               JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
               LEFT JOIN parking_rates pr ON (ps.facility_id = pr.facility_id AND ps.vehicle_type = pr.vehicle_type)
               LEFT JOIN parking_sessions sess ON b.booking_id = sess.booking_id
               LEFT JOIN fees_payments fp ON sess.session_id = fp.session_id
               WHERE b.booking_id = ?
               ORDER BY sess.session_id DESC LIMIT 1;""",
            (booking_id,)
        )
        d = cur.fetchone()
        if not d:
            raise ValueError(f"Booking #{booking_id} not found.")
    finally:
        conn.close()

    os.makedirs(RECEIPTS_DIR, exist_ok=True)
    if not output_path:
        output_path = os.path.join(RECEIPTS_DIR, f"ParkSlot_Receipt_B{booking_id}.pdf")

    rate = float(d["rate_applied"] if d["rate_applied"] is not None else d["rate_per_hour"])
    if d["duration_hours"] is not None:
        dur_str = f"{float(d['duration_hours']):.1f} Hours"
        hrs_val = float(d["duration_hours"])
    else:
        try:
            t1 = datetime.datetime.strptime(d["start_time"], "%H:%M")
            t2 = datetime.datetime.strptime(d["end_time"], "%H:%M")
            hrs_val = max(1.0, round((t2 - t1).total_seconds() / 3600.0, 1))
        except Exception:
            hrs_val = 1.0
        dur_str = f"{hrs_val:.1f} Hours (Scheduled)"

    overstay_chg = float(d["overstay_charge"] or 0.0)
    final_amt = float(d["amount"] if d["amount"] is not None else round(hrs_val * rate + overstay_chg, 2))
    base_amt = max(0.0, round(final_amt - overstay_chg, 2))
    pay_status = d["payment_status"] or "Unpaid / Pending"

    entry_str = d["actual_entry"] or f"{d['booking_date']} {d['start_time']}"
    exit_str = d["actual_exit"] or f"{d['booking_date']} {d['end_time']} (Scheduled)"

    doc = SimpleDocTemplate(output_path, pagesize=A4, rightMargin=20 * mm, leftMargin=20 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("ParkTitle", parent=styles["Heading1"], fontSize=20,
                                 textColor=colors.HexColor("#1E293B"), spaceAfter=4)
    sub_style = ParagraphStyle("ParkSub", parent=styles["Normal"], fontSize=10,
                               textColor=colors.HexColor("#64748B"), spaceAfter=14)
    section_style = ParagraphStyle("Sec", parent=styles["Heading3"], fontSize=12,
                                   textColor=colors.HexColor("#2563EB"), spaceBefore=10, spaceAfter=6)

    elements = []
    if os.path.exists(ICON_PNG_PATH):
        try:
            logo = Image(ICON_PNG_PATH, width=18 * mm, height=18 * mm)
            hdr_tbl = Table([[logo, Paragraph("<b>ParkSlot</b><br/><font size='10' color='#64748B'>Smart Parking Space Management — Official Digital Receipt</font>", title_style)]],
                            colWidths=[22 * mm, 145 * mm])
            hdr_tbl.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
            elements.append(hdr_tbl)
            elements.append(Spacer(1, 8))
        except Exception:
            elements.append(Paragraph("ParkSlot — Digital Parking Receipt", title_style))
    else:
        elements.append(Paragraph("ParkSlot — Digital Parking Receipt", title_style))

    elements.append(Paragraph(f"Generated on: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", sub_style))

    elements.append(Paragraph("Booking & Vehicle Details", section_style))
    info_rows = [
        ["Booking ID", f"#{d['booking_id']}", "Booking Status", d["booking_status"]],
        ["Customer Name", d["full_name"], "Phone", d["phone_number"]],
        ["Vehicle Reg. No.", d["registration_number"], "Vehicle Type", d["vehicle_type"]],
        ["Parking Facility", d["facility_name"], "Location", d["facility_location"]],
        ["Slot Number", f"{d['slot_number']} ({d['floor_zone']})", "Payment Status", pay_status],
        ["Entry Date & Time", str(entry_str), "Exit Date & Time", str(exit_str)],
    ]
    info_tbl = Table(info_rows, colWidths=[35 * mm, 50 * mm, 35 * mm, 50 * mm])
    info_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F1F5F9")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#F1F5F9")),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elements.append(info_tbl)
    elements.append(Spacer(1, 12))

    elements.append(Paragraph("Fee Breakdown", section_style))
    fee_rows = [
        ["Description", "Details", "Amount (INR)"],
        ["Total Parking Duration", dur_str, "-"],
        ["Hourly Parking Rate", f"Rs. {rate:.2f} / hr", f"Rs. {base_amt:.2f}"],
        ["Overstay / Additional Charges", "Extra time beyond grace period", f"Rs. {overstay_chg:.2f}"],
        ["Final Amount", f"Method: {d['method'] or 'Pending'}", f"Rs. {final_amt:.2f}"],
    ]
    fee_tbl = Table(fee_rows, colWidths=[60 * mm, 70 * mm, 40 * mm])
    fee_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EFF6FF")),
        ("ALIGN", (2, 0), (2, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("PADDING", (0, 0), (-1, -1), 7),
    ]))
    elements.append(fee_tbl)
    elements.append(Spacer(1, 18))
    elements.append(Paragraph("Thank you for parking with ParkSlot! Drive safely.", sub_style))

    doc.build(elements)
    return output_path
