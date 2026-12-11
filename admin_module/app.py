import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import datetime
import csv
import customtkinter as ctk
from shared.storage import init_storage, read_collection, storage_transaction, get_setting, set_settings
from shared.security import (
    verify_password, upgrade_legacy_password_if_needed,
    check_login_lockout, record_failed_login, clear_login_attempts,
)
from shared.ui_helpers import apply_global_styles, create_sidebar_shell, InactivityManager
from shared.qr_service import scan_qr_from_webcam, decode_qr_from_image, verify_and_process_qr
from shared.billing_service import compute_parking_fee, generate_pdf_receipt
from shared.parking_service import (
    cancel_booking_atomic, reallocate_slot_atomic, get_rate_for_slot,
    release_expired_reservations, detect_and_log_overstays, process_waitlist_for_slot,
    schedule_parking_automation,
)
from shared.map_widget import ParkingMapFrame
from shared.analytics_service import AnalyticsDashboardFrame
from shared.community_service import update_complaint
from shared.activity_logger import log_activity


class AdminApp(tk.Tk):
    DT = {
        "bg":           "#0B132B",
        "surface":      "#111B38",
        "surface_hi":   "#1A2748",
        "border":       "#1E2E56",
        "border_glow":  "#38BDF8",
        "text":         "#F8FAFC",
        "text_muted":   "#94A3B8",
        "btn_primary":  "#0EA5E9",
        "btn_success":  "#16A34A",
        "btn_danger":   "#DC2626",
        "btn_warning":  "#D97706",
        "btn_neutral":  "#334155",
        "alert_bg":     "#1E0A0A",
        "alert_text":   "#F87171",
    }

    def __init__(self):
        super().__init__()
        self.title("ParkSlot — Master Administrator Console")
        self.geometry("1180x760")
        self.minsize(1020, 680)
        self.configure(bg=self.DT["bg"])
        apply_global_styles(self)

        style = ttk.Style()
        style.configure("Treeview",
                        background=self.DT["surface"],
                        fieldbackground=self.DT["surface"],
                        foreground=self.DT["text"],
                        rowheight=28)
        style.configure("Treeview.Heading",
                        background=self.DT["surface_hi"],
                        foreground=self.DT["border_glow"],
                        font=("Segoe UI", 9, "bold"))
        style.map("Treeview",
                  background=[("selected", self.DT["border_glow"])],
                  foreground=[("selected", "#0B132B")])

        self.current_admin = None
        self.container = tk.Frame(self, bg=self.DT["bg"])
        self.container.pack(fill="both", expand=True)

        try:
            timeout_mins = int(get_setting("inactivity_timeout_mins", "15") or 15)
        except ValueError:
            timeout_mins = 15
        self.inactivity = InactivityManager(self, timeout_mins, self._on_inactivity_logout)

        init_storage()
        schedule_parking_automation(self)
        self.show_login()

    def clear_container(self):
        for widget in self.container.winfo_children():
            widget.destroy()

    def _on_inactivity_logout(self):
        if self.current_admin:
            log_activity("Admin", self.current_admin["admin_id"], "Session expired")
            self.current_admin = None
            messagebox.showwarning("Session Expired", "Administrator session timed out due to inactivity.")
            self.show_login()

    def _nav_shell(self, active_key: str):
        self.clear_container()
        nav_items = [
            ("dashboard", "🏠 Dashboard", self.show_dashboard),
            ("analytics", "📈 Analytics", self.show_analytics),
            ("map",       "🗺️ Parking Map", self.show_parking_map),
            ("checkin",   "🚗 Check-in / QR", self.show_checkin),
            ("checkout",  "🏁 Check-out", self.show_checkout),
            ("overstay",  "⚠️ Overstay Monitor", self.show_overstay_monitoring),
            ("conflicts", "🔀 Conflict Resolver", self.show_conflict_resolution),
            ("waitlist",  "⏳ Waiting List", self.show_waitlist_management),
            ("slots",     "🅿️ Slot Control", self.show_slot_management),
            ("users",     "👥 User Management", self.show_user_management),
            ("owners",    "✅ Owner Verification", self.show_owner_verification),
            ("facilities", "🏢 Parking Approval", self.show_facility_approvals),
            ("complaints", "📝 Complaints", self.show_complaint_management),
            ("activity",  "📜 Activity Logs", self.show_activity_logs),
            ("vehicles",  "🚘 Vehicle Registry", self.show_vehicle_management),
            ("bookings",  "📅 All Bookings", self.show_booking_management),
            ("payments",  "💳 Fees & Payments", self.show_payment_details),
            ("reports",   "📊 Reports & Export", self.show_reports),
            ("settings",  "⚙️ Admin Settings", self.show_settings),
        ]
        content, _ = create_sidebar_shell(
            self.container,
            "Admin Console",
            f"Operator: {self.current_admin['username']}",
            nav_items,
            active_key,
            self.logout,
            dark_mode=True,
        )
        return content

    def _dark_btn(self, parent, text, command, color=None, side="left", padx=4):
        DT = self.DT
        c = color or DT["btn_primary"]
        btn = tk.Button(parent, text=text, command=command, font=("Segoe UI", 9, "bold"),
                        bg=c, fg="#FFFFFF", activebackground=c, activeforeground="#fff",
                        bd=0, padx=14, pady=6, cursor="hand2")
        btn.pack(side=side, padx=padx, pady=4)
        return btn

    def logout(self):
        if messagebox.askyesno("Admin Logout", "Exit Admin Console?"):
            self.inactivity.stop()
            log_activity("Admin", self.current_admin["admin_id"], "Logout")
            self.current_admin = None
            self.show_login()

    # =========================================================================
    # 1. ADMIN LOGIN PAGE
    # =========================================================================
    def show_login(self):
        self.inactivity.stop()
        self.clear_container()
        DT = self.DT

        bg = tk.Frame(self.container, bg=DT["bg"])
        bg.place(relx=0, rely=0, relwidth=1, relheight=1)

        tk.Label(bg, text="ParkSlot", font=("Segoe UI", 28, "bold"),
                 fg=DT["border_glow"], bg=DT["bg"]).place(relx=0.5, rely=0.20, anchor="center")
        tk.Label(bg, text="M A S T E R   A D M I N I S T R A T O R   C O N S O L E",
                 font=("Segoe UI", 9), fg=DT["text_muted"], bg=DT["bg"]).place(relx=0.5, rely=0.28, anchor="center")

        card = tk.Frame(bg, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border_glow"])
        card.place(relx=0.5, rely=0.55, anchor="center", width=370)
        tk.Frame(card, bg=DT["border_glow"], height=3).pack(fill="x")

        inner = tk.Frame(card, bg=DT["surface"], padx=36, pady=28)
        inner.pack(fill="both")

        tk.Label(inner, text="Administrator Login", font=("Segoe UI", 13, "bold"),
                 fg=DT["text"], bg=DT["surface"]).pack(anchor="w", pady=(0, 18))

        tk.Label(inner, text="Username / Email", font=("Segoe UI", 9),
                 fg=DT["text_muted"], bg=DT["surface"]).pack(anchor="w")
        entry_user = ttk.Entry(inner, width=30)
        entry_user.pack(fill="x", pady=(3, 12))
        entry_user.insert(0, "admin")

        tk.Label(inner, text="Master Password", font=("Segoe UI", 9),
                 fg=DT["text_muted"], bg=DT["surface"]).pack(anchor="w")
        entry_pass = ttk.Entry(inner, width=30, show="*")
        entry_pass.pack(fill="x", pady=(3, 20))
        entry_pass.insert(0, "Admin@123")

        def _do_admin_login():
            u, p = entry_user.get().strip(), entry_pass.get()
            if not u or not p:
                messagebox.showwarning("Validation Error", "Please provide credentials.")
                return

            locked, lock_msg = check_login_lockout("Admin", u)
            if locked:
                messagebox.showerror("Account Locked", lock_msg)
                return

            admins = read_collection("admins")
            row = next((a for a in admins if a.get("username") == u or a.get("email") == u), None)
            if not row or not verify_password(p, row.get("password_hash", "")):
                try:
                    max_att = int(get_setting("max_login_attempts", "5") or 5)
                    lock_m = int(get_setting("lockout_minutes", "5") or 5)
                except ValueError:
                    max_att, lock_m = 5, 5
                messagebox.showerror("Access Denied", record_failed_login("Admin", u, max_att, lock_m))
                return
            if row.get("status") != "Active":
                messagebox.showerror("Suspended", "Admin account inactive.")
                return

            clear_login_attempts("Admin", u)
            upgrade_legacy_password_if_needed("admins", "admin_id", row["admin_id"], p, row["password_hash"])
            self.current_admin = dict(row)
            log_activity("Admin", row["admin_id"], "Login")

            self.inactivity.start()
            self.show_dashboard()

        ctk.CTkButton(inner, text="Authenticate & Enter", height=36, font=("Segoe UI", 12, "bold"),
                      command=_do_admin_login).pack(fill="x")
        entry_pass.bind("<Return>", lambda _e: _do_admin_login())
        tk.Label(inner, text="Authorized personnel only. Session auto-locks on inactivity.",
                 font=("Segoe UI", 8), fg=DT["text_muted"], bg=DT["surface"]).pack(pady=(14, 0))

    # =========================================================================
    # 2. ADMIN DASHBOARD
    # =========================================================================
    def show_dashboard(self):
        release_expired_reservations()
        overstays = detect_and_log_overstays()

        content = self._nav_shell("dashboard")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=14)
        main_area.pack(fill="both", expand=True)

        slots = read_collection("parking_slots")
        avail_slots = sum(1 for s in slots if s.get("current_status") == "Available")
        occ_slots = sum(1 for s in slots if s.get("current_status") == "Occupied")
        res_slots = sum(1 for s in slots if s.get("current_status") == "Reserved")
        active_sessions = sum(1 for s in read_collection("sessions") if s.get("session_status") in ("Active", "Overdue"))
        today_str = datetime.date.today().strftime("%Y-%m-%d")
        today_bookings = sum(1 for b in read_collection("bookings") if b.get("booking_date") == today_str)
        today_rev = sum(
            float(p.get("amount") or 0.0)
            for p in read_collection("payments")
            if p.get("payment_status") == "Paid" and str(p.get("paid_at") or "").startswith(today_str)
        )

        kpi_row = tk.Frame(main_area, bg=DT["bg"])
        kpi_row.pack(fill="x", pady=(0, 12))
        for label, val, color in [
            ("Available", str(avail_slots), "#22C55E"),
            ("Occupied", str(occ_slots), "#EF4444"),
            ("Reserved", str(res_slots), "#F59E0B"),
            ("Active Sessions", str(active_sessions), "#38BDF8"),
            ("Today Bookings", str(today_bookings), "#818CF8"),
            ("Overstays", str(len(overstays)), "#EF4444" if overstays else "#22C55E"),
            ("Revenue Today", f"₹{today_rev:.0f}", "#34D399"),
        ]:
            kpi = tk.Frame(kpi_row, bg=DT["surface"], padx=12, pady=10,
                           highlightthickness=1, highlightbackground=DT["border"])
            kpi.pack(side="left", fill="both", expand=True, padx=4)
            tk.Label(kpi, text=val, font=("Segoe UI", 17, "bold"), fg=color, bg=DT["surface"]).pack()
            tk.Label(kpi, text=label, font=("Segoe UI", 8), fg=DT["text_muted"], bg=DT["surface"]).pack()

        users = read_collection("users")
        owners = read_collection("owners")
        facilities = read_collection("facilities")
        bookings = read_collection("bookings")
        all_revenue = sum(
            float(payment.get("amount") or 0)
            for payment in read_collection("payments")
            if payment.get("payment_status") == "Paid"
        )
        totals_row = tk.Frame(main_area, bg=DT["bg"])
        totals_row.pack(fill="x", pady=(0, 12))
        for label, value, color in [
            ("Users", len(users), "#38BDF8"),
            ("Owners", len(owners), "#A78BFA"),
            ("Parking Locations", len(facilities), "#F59E0B"),
            ("Total Slots", len(slots), "#64748B"),
            ("All Bookings", len(bookings), "#818CF8"),
            ("Total Revenue", f"₹{all_revenue:.0f}", "#34D399"),
        ]:
            kpi = tk.Frame(totals_row, bg=DT["surface"], padx=12, pady=8,
                           highlightthickness=1, highlightbackground=DT["border"])
            kpi.pack(side="left", fill="both", expand=True, padx=4)
            tk.Label(kpi, text=str(value), font=("Segoe UI", 14, "bold"), fg=color, bg=DT["surface"]).pack()
            tk.Label(kpi, text=label, font=("Segoe UI", 8), fg=DT["text_muted"], bg=DT["surface"]).pack()

        if overstays:
            alert = tk.Frame(main_area, bg=DT["alert_bg"], padx=16, pady=8)
            alert.pack(fill="x", pady=(0, 12))
            tk.Label(alert, text=f"⚠️  {len(overstays)} active session(s) exceeded booked time.",
                     font=("Segoe UI", 9, "bold"), fg=DT["alert_text"], bg=DT["alert_bg"]).pack(side="left")
            tk.Button(alert, text="Resolve →", font=("Segoe UI", 9, "bold"), bg="#7F1D1D", fg="#FEE2E2",
                      bd=0, padx=10, pady=2, cursor="hand2", command=self.show_overstay_monitoring).pack(side="right")

        AnalyticsDashboardFrame(main_area, owner_id=None, dark_mode=True).pack(fill="both", expand=True)

    def show_analytics(self):
        content = self._nav_shell("analytics")
        AnalyticsDashboardFrame(content, owner_id=None, dark_mode=True).pack(fill="both", expand=True)

    def show_parking_map(self):
        content = self._nav_shell("map")

        def on_slot_click(slot, refresh_fn):
            cur_st = slot["current_status"]
            if cur_st in ("Occupied", "Reserved"):
                messagebox.showinfo("Slot In Use", f"Slot {slot['slot_number']} is currently {cur_st}.")
                return
            next_st = "Maintenance" if cur_st == "Available" else "Available"
            if messagebox.askyesno("Admin Override", f"Set Slot {slot['slot_number']} to '{next_st}'?"):
                with storage_transaction() as tx:
                    for s in tx.get("parking_slots"):
                        if s.get("slot_id") == slot["slot_id"]:
                            s["current_status"] = next_st
                            tx.mark_dirty("parking_slots")
                            break
                    tx.commit()
                if next_st == "Available":
                    process_waitlist_for_slot(slot["slot_id"])
                refresh_fn()

        ParkingMapFrame(content, owner_id=None, on_slot_click=on_slot_click, dark_mode=True).pack(fill="both", expand=True)

    # =========================================================================
    # 7. VEHICLE CHECK-IN & QR VERIFICATION
    # =========================================================================
    def show_checkin(self):
        content = self._nav_shell("checkin")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=22, pady=16)
        card.pack(fill="x", pady=(0, 14))

        tk.Label(card, text="Search Booking or Scan QR for Entry", font=("Segoe UI", 12, "bold"),
                 fg=DT["text"], bg=DT["surface"]).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 10))

        tk.Label(card, text="Booking ID / Plate / QR Token:", font=("Segoe UI", 9),
                 fg=DT["text_muted"], bg=DT["surface"]).grid(row=1, column=0, sticky="w", padx=5)
        entry_search = ttk.Entry(card, width=32)
        entry_search.grid(row=1, column=1, padx=5)

        info_card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=20, pady=15)
        info_card.pack(fill="both", expand=True)
        lbl_details = tk.Label(info_card, text="Enter a booking ID, vehicle plate, or scan a QR code to verify entry.",
                               font=("Segoe UI", 10), fg=DT["text_muted"], bg=DT["surface"], justify="left")
        lbl_details.pack(anchor="w", pady=(0, 15))

        self.selected_checkin_booking = None

        def search_booking():
            val = entry_search.get().strip()
            if not val:
                messagebox.showwarning("Error", "Provide Booking ID, Plate, or QR Token.")
                return
            if val.startswith("PARKSLOT|") or val.startswith("{"):
                res = verify_and_process_qr(val, action="entry")
                if res["ok"]:
                    lbl_details.config(text=res["message"], fg="#34D399")
                    messagebox.showinfo("QR Entry Verified", res["message"])
                else:
                    lbl_details.config(text=res["message"], fg="#F87171")
                    messagebox.showerror("QR Error", res["message"])
                return

            users = {u["user_id"]: u for u in read_collection("users")}
            vehs = {v["vehicle_id"]: v for v in read_collection("vehicles")}
            slots = {s["slot_id"]: s for s in read_collection("parking_slots")}
            facs = {f["facility_id"]: f for f in read_collection("facilities")}
            bookings = sorted(read_collection("bookings"), key=lambda b: b.get("booking_id", 0), reverse=True)

            match = None
            for b in bookings:
                if b.get("booking_status") not in ("Confirmed", "Checked-in"):
                    continue
                v = vehs.get(b["vehicle_id"], {})
                if str(b["booking_id"]) == val or v.get("registration_number", "").upper() == val.upper():
                    match = b
                    break

            if not match:
                messagebox.showerror("Not Found", "No active or confirmed booking found.")
                self.selected_checkin_booking = None
                return

            u = users.get(match["user_id"], {})
            v = vehs.get(match["vehicle_id"], {})
            sl = slots.get(match["slot_id"], {})
            fac = facs.get(sl.get("facility_id"), {})
            self.selected_checkin_booking = dict(match)
            lbl_details.config(
                text=(f"Booking ID: #{match['booking_id']} (Status: {match['booking_status']})\n"
                      f"Driver: {u.get('full_name', '-')} | Vehicle: {v.get('registration_number', '-')} ({v.get('vehicle_type', '-')})\n"
                      f"Facility: {fac.get('name', '-')} | Slot: {sl.get('slot_number', '-')}\n"
                      f"Scheduled: {match['booking_date']} ({match['start_time']} - {match['end_time']})"),
                fg=DT["text"]
            )

        def confirm_checkin():
            if not self.selected_checkin_booking:
                messagebox.showwarning("Error", "Search and select a valid booking first.")
                return
            res = verify_and_process_qr(str(self.selected_checkin_booking["booking_id"]), action="entry")
            if res["ok"]:
                messagebox.showinfo("Success", res["message"])
                self.show_dashboard()
            else:
                messagebox.showerror("Blocked", res["message"])

        def qr_webcam():
            try:
                data = scan_qr_from_webcam()
                if data:
                    res = verify_and_process_qr(data, action="entry")
                    messagebox.showinfo("QR Scan", res["message"]) if res["ok"] else messagebox.showerror("QR Error", res["message"])
            except Exception as e:
                messagebox.showwarning("Webcam Unavailable", str(e))

        def qr_image():
            path = filedialog.askopenfilename(filetypes=[("Images", "*.png;*.jpg;*.jpeg;*.bmp")])
            if path:
                data = decode_qr_from_image(path)
                if data:
                    res = verify_and_process_qr(data, action="entry")
                    messagebox.showinfo("QR Image", res["message"]) if res["ok"] else messagebox.showerror("QR Error", res["message"])
                else:
                    messagebox.showerror("No QR", "No QR code detected in image.")

        tk.Button(card, text="🔍 Search / Verify", command=search_booking,
                  font=("Segoe UI", 9, "bold"), bg=DT["btn_primary"], fg="#FFFFFF",
                  activebackground=DT["btn_primary"], activeforeground="#fff",
                  bd=0, padx=14, pady=6, cursor="hand2").grid(row=1, column=2, padx=8)
        btn_row = tk.Frame(info_card, bg=DT["surface"])
        btn_row.pack(fill="x")
        self._dark_btn(btn_row, "✓ Confirm Vehicle Entry", confirm_checkin, color=DT["btn_success"])
        self._dark_btn(btn_row, "🎥 Scan QR (Webcam)", qr_webcam, color="#7C3AED")
        self._dark_btn(btn_row, "🖼️ Upload QR Image", qr_image, color=DT["btn_primary"])

    # =========================================================================
    # 8. VEHICLE CHECK-OUT (EXIT & OVERSTAY FEE COLLECTION)
    # =========================================================================
    def show_checkout(self):
        content = self._nav_shell("checkout")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)

        tk.Label(card, text="Active & Overdue Parking Sessions (Select to Check-out)",
                 font=("Segoe UI", 11, "bold"), fg=DT["text"], bg=DT["surface"]).pack(anchor="w", pady=(0, 8))

        cols = ("session_id", "booking_id", "vehicle", "driver", "facility", "slot", "entry_time", "booked_end", "rate")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=9)
        for c, h, w in [
            ("session_id", "Sess ID", 60), ("booking_id", "Book ID", 65),
            ("vehicle", "Vehicle", 105), ("driver", "Driver", 125),
            ("facility", "Facility", 150), ("slot", "Slot", 65),
            ("entry_time", "Actual Entry", 135), ("booked_end", "Booked End", 115),
            ("rate", "Rate/Hr", 70),
        ]:
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="center")
        tree.pack(fill="both", expand=True)

        pay_bar = tk.Frame(card, bg=DT["surface"])
        pay_bar.pack(fill="x", pady=(8, 0))
        tk.Label(pay_bar, text="Payment Method:", font=("Segoe UI", 9, "bold"),
                 fg=DT["text_muted"], bg=DT["surface"]).pack(side="left", padx=(0, 6))
        combo_method = ttk.Combobox(pay_bar, values=["Cash", "UPI", "Card"], state="readonly", width=12)
        combo_method.current(0)
        combo_method.pack(side="left")

        def load_active():
            for r in tree.get_children():
                tree.delete(r)
            bookings = {b["booking_id"]: b for b in read_collection("bookings")}
            users = {u["user_id"]: u for u in read_collection("users")}
            vehs = {v["vehicle_id"]: v for v in read_collection("vehicles")}
            slots = {s["slot_id"]: s for s in read_collection("parking_slots")}
            facs = {f["facility_id"]: f for f in read_collection("facilities")}
            rates = read_collection("rates")

            for sess in read_collection("sessions"):
                if sess.get("session_status") not in ("Active", "Overdue"):
                    continue
                b = bookings.get(sess["booking_id"], {})
                u = users.get(b.get("user_id"), {})
                v = vehs.get(b.get("vehicle_id"), {})
                sl = slots.get(b.get("slot_id"), {})
                fac = facs.get(sl.get("facility_id"), {})
                rate = float(b.get("rate_per_hour") or get_rate_for_slot(
                    rates, sl.get("facility_id"), sl.get("vehicle_type")
                ))
                tree.insert("", "end", values=(
                    sess["session_id"], b.get("booking_id", "-"), v.get("registration_number", "-"),
                    u.get("full_name", "-"), fac.get("name", "-"), sl.get("slot_number", "-"),
                    sess.get("actual_entry", ""), f"{b.get('booking_date', '')} {b.get('end_time', '')}", rate
                ))

        def do_checkout():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Session", "Select an active session to check-out.")
                return
            vals = tree.item(sel[0])["values"]
            sess_id, book_id, v_plate, driver, fac_name, slot_num, entry_str, booked_end, rate = vals
            b_date, b_end_t = booked_end.split(" ")
            fee_info = compute_parking_fee(float(rate), entry_str, b_date, b_end_t)

            if not messagebox.askyesno(
                "Confirm Check-out & Fee",
                f"Session #{sess_id} (Booking #{book_id}):\n"
                f"Vehicle: {v_plate} | Driver: {driver}\n"
                f"Billable Hours: {fee_info['billable_hours']} hrs (@ ₹{fee_info['rate_per_hour']:.2f}/hr)\n"
                f"Overstay: {fee_info['overstay_minutes']} mins (Surcharge: ₹{fee_info['overstay_charge']:.2f})\n"
                f"Total Amount Due: ₹{fee_info['total_amount']:.2f}\n\n"
                f"Confirm payment ({combo_method.get()}) & release slot?"
            ):
                return

            res = verify_and_process_qr(str(book_id), action="exit", payment_method=combo_method.get())
            if res["ok"]:
                messagebox.showinfo("Check-out Complete", res["message"])
                load_active()
            else:
                messagebox.showerror("Error", res["message"])

        btn_row = tk.Frame(card, bg=DT["surface"])
        btn_row.pack(fill="x", pady=(10, 0))
        self._dark_btn(btn_row, "🏁 Process Check-out & Collect Fee", do_checkout, color=DT["btn_success"])
        self._dark_btn(btn_row, "🔄 Refresh", load_active, color=DT["btn_primary"])
        load_active()

    # =========================================================================
    # 9. OVERSTAY MONITORING
    # =========================================================================
    def show_overstay_monitoring(self):
        detect_and_log_overstays()
        content = self._nav_shell("overstay")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)

        cols = ("ev_id", "sess_id", "booking_id", "vehicle", "driver", "phone", "facility", "slot", "overdue", "charge", "status")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=11)
        for c, h in [("ev_id", "Event"), ("sess_id", "Sess"), ("booking_id", "Booking"),
                     ("vehicle", "Vehicle"), ("driver", "Driver"), ("phone", "Phone"),
                     ("facility", "Facility"), ("slot", "Slot"), ("overdue", "Overdue (m)"),
                     ("charge", "Charge (₹)"), ("status", "Status")]:
            tree.heading(c, text=h)
            tree.column(c, width=85, anchor="center")
        tree.pack(fill="both", expand=True)

        def load_overstays():
            for r in tree.get_children():
                tree.delete(r)
            sessions = {s["session_id"]: s for s in read_collection("sessions")}
            bookings = {b["booking_id"]: b for b in read_collection("bookings")}
            users = {u["user_id"]: u for u in read_collection("users")}
            vehs = {v["vehicle_id"]: v for v in read_collection("vehicles")}
            slots = {s["slot_id"]: s for s in read_collection("parking_slots")}
            facs = {f["facility_id"]: f for f in read_collection("facilities")}

            for oe in sorted(read_collection("overstays"), key=lambda x: x.get("event_id", 0), reverse=True):
                sess = sessions.get(oe.get("session_id"), {})
                b = bookings.get(sess.get("booking_id"), {})
                u = users.get(b.get("user_id"), {})
                v = vehs.get(b.get("vehicle_id"), {})
                sl = slots.get(b.get("slot_id"), {})
                fac = facs.get(sl.get("facility_id"), {})
                tree.insert("", "end", values=(
                    oe["event_id"], oe["session_id"], b.get("booking_id", "-"),
                    v.get("registration_number", "-"), u.get("full_name", "-"), u.get("phone_number", "-"),
                    fac.get("name", "-"), sl.get("slot_number", "-"),
                    oe.get("overdue_duration_minutes", 0), float(oe.get("overstay_charge", 0.0)),
                    oe.get("resolution_status", "Pending")
                ))

        btn_row = tk.Frame(card, bg=DT["surface"])
        btn_row.pack(fill="x", pady=(12, 0))
        self._dark_btn(btn_row, "🔄 Refresh Alerts", load_overstays, color=DT["btn_primary"])
        self._dark_btn(btn_row, "🔀 Open Conflict Resolution", self.show_conflict_resolution, color=DT["btn_warning"])
        load_overstays()

    # =========================================================================
    # 10. RESERVATION CONFLICT / SLOT REALLOCATION
    # =========================================================================
    def show_conflict_resolution(self):
        content = self._nav_shell("conflicts")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)

        tk.Label(card, text="Confirmed Reservations on Currently Occupied Slots:",
                 font=("Segoe UI", 11, "bold"), fg=DT["text"], bg=DT["surface"]).pack(anchor="w", pady=(0, 8))

        cols = ("b_id", "driver", "vehicle", "facility", "current_slot", "time_window")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=9)
        for c, h in [("b_id", "Booking ID"), ("driver", "Driver"), ("vehicle", "Vehicle"),
                     ("facility", "Facility"), ("current_slot", "Current Slot"), ("time_window", "Scheduled Window")]:
            tree.heading(c, text=h)
            tree.column(c, anchor="center")
        tree.pack(fill="both", expand=True)

        def load_conflicts():
            for r in tree.get_children():
                tree.delete(r)
            users = {u["user_id"]: u for u in read_collection("users")}
            vehs = {v["vehicle_id"]: v for v in read_collection("vehicles")}
            slots = {s["slot_id"]: s for s in read_collection("parking_slots")}
            facs = {f["facility_id"]: f for f in read_collection("facilities")}

            for b in read_collection("bookings"):
                sl = slots.get(b.get("slot_id"), {})
                if b.get("booking_status") == "Confirmed" and sl.get("current_status") == "Occupied":
                    u = users.get(b.get("user_id"), {})
                    v = vehs.get(b.get("vehicle_id"), {})
                    fac = facs.get(sl.get("facility_id"), {})
                    tree.insert("", "end", values=(
                        b["booking_id"], u.get("full_name", "-"), v.get("registration_number", "-"),
                        fac.get("name", "-"), sl.get("slot_number", "-"),
                        f"{b['booking_date']} {b['start_time']}-{b['end_time']}"
                    ))

        def reassign_slot():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select", "Select a conflicting reservation.")
                return
            b_id = tree.item(sel[0])["values"][0]
            reallocated, msg, _ = reallocate_slot_atomic(b_id)
            if reallocated:
                messagebox.showinfo("Reallocated", msg)
            else:
                messagebox.showwarning("Waitlisted", msg)
            load_conflicts()

        btn_row = tk.Frame(card, bg=DT["surface"])
        btn_row.pack(fill="x", pady=(12, 0))
        self._dark_btn(btn_row, "🔀 Reassign to Alternative Slot", reassign_slot, color=DT["btn_primary"])
        self._dark_btn(btn_row, "🔄 Refresh", load_conflicts, color=DT["btn_neutral"])
        load_conflicts()

    # =========================================================================
    # 10B. WAITING LIST MANAGEMENT (ADMIN)
    # =========================================================================
    def show_waitlist_management(self):
        content = self._nav_shell("waitlist")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)

        cols = ("wid", "user", "facility", "vtype", "date", "window", "prio", "status")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=11)
        for c, h in [("wid", "ID"), ("user", "User"), ("facility", "Facility"), ("vtype", "Type"),
                     ("date", "Date"), ("window", "Window"), ("prio", "Priority"), ("status", "Status")]:
            tree.heading(c, text=h)
            tree.column(c, anchor="center")
        tree.pack(fill="both", expand=True)

        def load_wl():
            for r in tree.get_children():
                tree.delete(r)
            users = {u["user_id"]: u.get("full_name", "-") for u in read_collection("users")}
            facs = {f["facility_id"]: f.get("name", "-") for f in read_collection("facilities")}
            wl = sorted(read_collection("waitlist"), key=lambda w: (int(w.get("priority_order", 1)), int(w.get("waitlist_id", 0))))
            for w in wl:
                tree.insert("", "end", values=(
                    w["waitlist_id"], users.get(w.get("user_id"), "-"), facs.get(w.get("facility_id"), "-"),
                    w.get("vehicle_type", "Car"), w.get("booking_date") or "-",
                    f"{w.get('requested_start', '')}-{w.get('requested_end', '')}",
                    w.get("priority_order", 1), w.get("queue_status", "Waiting")
                ))

        btn_row = tk.Frame(card, bg=DT["surface"])
        btn_row.pack(fill="x", pady=(12, 0))
        self._dark_btn(btn_row, "🔄 Refresh Queue", load_wl, color=DT["btn_primary"])
        load_wl()

    # =========================================================================
    # 3. SLOT MANAGEMENT (ADMIN MASTER)
    # =========================================================================
    def show_slot_management(self):
        content = self._nav_shell("slots")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)

        cols = ("slot_id", "facility", "slot_num", "v_type", "zone", "status")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=11)
        for c, h in [("slot_id", "Slot ID"), ("facility", "Facility"), ("slot_num", "Slot Number"),
                     ("v_type", "Type"), ("zone", "Zone"), ("status", "Status")]:
            tree.heading(c, text=h)
            tree.column(c, anchor="center" if c != "facility" else "w")
        tree.pack(fill="both", expand=True)

        def load_all_slots():
            for r in tree.get_children():
                tree.delete(r)
            facs = {f["facility_id"]: f.get("name", "-") for f in read_collection("facilities")}
            slots = read_collection("parking_slots")
            slots.sort(key=lambda s: (facs.get(s.get("facility_id"), ""), s.get("slot_number", "")))
            for s in slots:
                tree.insert("", "end", values=(
                    s["slot_id"], facs.get(s.get("facility_id"), "-"),
                    s["slot_number"], s["vehicle_type"], s.get("floor_zone", "Ground"), s["current_status"]
                ))

        def set_status(new_status):
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Slot", "Select a slot to modify.")
                return
            s_id = tree.item(sel[0])["values"][0]
            with storage_transaction() as tx:
                for s in tx.get("parking_slots"):
                    if s.get("slot_id") == s_id:
                        s["current_status"] = new_status
                        tx.mark_dirty("parking_slots")
                        break
                tx.commit()
            if new_status == "Available":
                process_waitlist_for_slot(s_id)
            load_all_slots()

        btn_row = tk.Frame(card, bg=DT["surface"])
        btn_row.pack(fill="x", pady=(12, 0))
        self._dark_btn(btn_row, "✅ Mark Available", lambda: set_status("Available"), color=DT["btn_success"])
        self._dark_btn(btn_row, "🔧 Mark Maintenance", lambda: set_status("Maintenance"), color=DT["btn_warning"])
        self._dark_btn(btn_row, "⛔ Mark Inactive", lambda: set_status("Inactive"), color=DT["btn_danger"])
        load_all_slots()

    # =========================================================================
    # 4. USER MANAGEMENT (ADMIN)
    # =========================================================================
    def show_user_management(self):
        content = self._nav_shell("users")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)

        search_row = tk.Frame(card, bg=DT["surface"])
        search_row.pack(fill="x", pady=(0, 8))
        tk.Label(search_row, text="Search users:", font=("Segoe UI", 9, "bold"),
                 fg=DT["text"], bg=DT["surface"]).pack(side="left")
        search_entry = ttk.Entry(search_row, width=35)
        search_entry.pack(side="left", padx=8)

        cols = ("user_id", "name", "email", "phone", "username", "status", "joined")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=11)
        for c, h in [("user_id", "User ID"), ("name", "Full Name"), ("email", "Email"),
                     ("phone", "Phone"), ("username", "Username"), ("status", "Status"), ("joined", "Registered")]:
            tree.heading(c, text=h)
            tree.column(c, anchor="center" if c not in ("name", "email") else "w")
        tree.pack(fill="both", expand=True)

        def load_users():
            for r in tree.get_children():
                tree.delete(r)
            users = sorted(read_collection("users"), key=lambda u: u.get("user_id", 0), reverse=True)
            query = search_entry.get().strip().casefold()
            for u in users:
                if query and not any(
                    query in str(u.get(key, "")).casefold()
                    for key in ("full_name", "email", "phone_number", "username", "user_id")
                ):
                    continue
                tree.insert("", "end", values=(
                    u["user_id"], u["full_name"], u["email"], u["phone_number"],
                    u["username"], u.get("account_status", "Active"), u.get("created_at", "")
                ))

        def toggle_user():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select", "Select a user.")
                return
            uid, stat = tree.item(sel[0])["values"][0], tree.item(sel[0])["values"][5]
            new_stat = "Suspended" if stat == "Active" else "Active"
            with storage_transaction() as tx:
                for u in tx.get("users"):
                    if u.get("user_id") == uid:
                        u["account_status"] = new_stat
                        tx.mark_dirty("users")
                        break
                tx.commit()
            log_activity("Admin", self.current_admin["admin_id"],
                         "User status changed", f"User #{uid}: {new_stat}")
            load_users()

        def view_user_history():
            selected = tree.selection()
            if not selected:
                messagebox.showwarning("Select user", "Select a user to view their booking history.")
                return
            user_id = tree.item(selected[0])["values"][0]
            history = [
                booking for booking in read_collection("bookings")
                if booking.get("user_id") == user_id
            ]
            history.sort(key=lambda booking: booking.get("booking_id", 0), reverse=True)
            if not history:
                messagebox.showinfo("Booking history", f"User #{user_id} has no bookings.")
                return
            details = "\n".join(
                f"#{booking['booking_id']} | {booking.get('booking_date', '')} "
                f"{booking.get('start_time', '')}-{booking.get('end_time', '')} "
                f"| {booking.get('booking_status', '')}"
                for booking in history[:30]
            )
            messagebox.showinfo("User Booking History", details)

        btn_row = tk.Frame(card, bg=DT["surface"])
        btn_row.pack(fill="x", pady=(12, 0))
        self._dark_btn(btn_row, "⇄ Toggle Active / Suspended", toggle_user, color=DT["btn_warning"])
        self._dark_btn(btn_row, "Booking History", view_user_history, color=DT["btn_primary"])
        self._dark_btn(search_row, "Search", load_users, color=DT["btn_primary"])
        load_users()

    # =========================================================================
    # 5. VEHICLE REGISTRY (ADMIN)
    # =========================================================================
    def show_vehicle_management(self):
        content = self._nav_shell("vehicles")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)

        cols = ("veh_id", "reg", "type", "model", "colour", "owner_name", "owner_phone")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=11)
        for c, h in [("veh_id", "ID"), ("reg", "Registration"), ("type", "Type"), ("model", "Model"),
                     ("colour", "Colour"), ("owner_name", "Driver"), ("owner_phone", "Phone")]:
            tree.heading(c, text=h)
            tree.column(c, anchor="center")
        tree.pack(fill="both", expand=True)

        def load_vehicles():
            for r in tree.get_children():
                tree.delete(r)
            users = {u["user_id"]: u for u in read_collection("users")}
            vehs = sorted(read_collection("vehicles"), key=lambda v: v.get("vehicle_id", 0), reverse=True)
            for v in vehs:
                u = users.get(v.get("user_id"), {})
                tree.insert("", "end", values=(
                    v["vehicle_id"], v["registration_number"], v["vehicle_type"],
                    v.get("model", ""), v.get("colour", ""), u.get("full_name", "-"), u.get("phone_number", "-")
                ))

        btn_row = tk.Frame(card, bg=DT["surface"])
        btn_row.pack(fill="x", pady=(12, 0))
        self._dark_btn(btn_row, "🔄 Refresh List", load_vehicles, color=DT["btn_primary"])
        load_vehicles()

    # =========================================================================
    # 6. BOOKING MANAGEMENT (ADMIN MASTER)
    # =========================================================================
    def show_booking_management(self):
        content = self._nav_shell("bookings")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)

        cols = ("b_id", "driver", "vehicle", "facility", "slot", "date", "window", "status")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=11)
        for c, h in [("b_id", "ID"), ("driver", "Driver"), ("vehicle", "Vehicle"), ("facility", "Facility"),
                     ("slot", "Slot"), ("date", "Date"), ("window", "Window"), ("status", "Status")]:
            tree.heading(c, text=h)
            tree.column(c, anchor="center")
        tree.pack(fill="both", expand=True)

        def load_all_bookings():
            for r in tree.get_children():
                tree.delete(r)
            users = {u["user_id"]: u for u in read_collection("users")}
            vehs = {v["vehicle_id"]: v for v in read_collection("vehicles")}
            slots = {s["slot_id"]: s for s in read_collection("parking_slots")}
            facs = {f["facility_id"]: f for f in read_collection("facilities")}
            bookings = sorted(read_collection("bookings"), key=lambda b: b.get("booking_id", 0), reverse=True)
            for b in bookings:
                u = users.get(b.get("user_id"), {})
                v = vehs.get(b.get("vehicle_id"), {})
                sl = slots.get(b.get("slot_id"), {})
                fac = facs.get(sl.get("facility_id"), {})
                tree.insert("", "end", values=(
                    b["booking_id"], u.get("full_name", "-"), v.get("registration_number", "-"),
                    fac.get("name", "-"), sl.get("slot_number", "-"), b["booking_date"],
                    f"{b['start_time']}-{b['end_time']}", b["booking_status"]
                ))

        def admin_cancel():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select", "Select a booking to cancel.")
                return
            b_id = tree.item(sel[0])["values"][0]
            ok, msg, _ = cancel_booking_atomic(b_id, reason="Cancelled by Administrator")
            if ok:
                messagebox.showinfo("Cancelled", msg)
            else:
                messagebox.showerror("Error", msg)
            load_all_bookings()

        btn_row = tk.Frame(card, bg=DT["surface"])
        btn_row.pack(fill="x", pady=(12, 0))
        self._dark_btn(btn_row, "❌ Admin Cancel Booking", admin_cancel, color=DT["btn_danger"])
        self._dark_btn(btn_row, "🔄 Refresh", load_all_bookings, color=DT["btn_primary"])
        load_all_bookings()

    # =========================================================================
    # 11. FEE & PAYMENT AUDIT
    # =========================================================================
    def show_payment_details(self):
        content = self._nav_shell("payments")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)

        cols = ("pay_id", "session_id", "driver", "vehicle", "hours", "rate", "overstay", "amount", "method", "status", "time")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=11)
        for c, h in [
            ("pay_id", "Pay"), ("session_id", "Sess"), ("driver", "Driver"), ("vehicle", "Vehicle"),
            ("hours", "Hrs"), ("rate", "Rate"), ("overstay", "Overstay"), ("amount", "Total (₹)"),
            ("method", "Method"), ("status", "Status"), ("time", "Timestamp"),
        ]:
            tree.heading(c, text=h)
            tree.column(c, width=85, anchor="center")
        tree.pack(fill="both", expand=True)

        def load_payments():
            for r in tree.get_children():
                tree.delete(r)
            sessions = {s["session_id"]: s for s in read_collection("sessions")}
            bookings = {b["booking_id"]: b for b in read_collection("bookings")}
            users = {u["user_id"]: u for u in read_collection("users")}
            vehs = {v["vehicle_id"]: v for v in read_collection("vehicles")}
            payments = sorted(read_collection("payments"), key=lambda p: p.get("payment_id", 0), reverse=True)
            for p in payments:
                sess = sessions.get(p.get("session_id"), {})
                b = bookings.get(sess.get("booking_id"), {})
                u = users.get(b.get("user_id"), {})
                v = vehs.get(b.get("vehicle_id"), {})
                tree.insert("", "end", values=(
                    p["payment_id"], p["session_id"], u.get("full_name", "-"), v.get("registration_number", "-"),
                    p["duration_hours"], p["rate_applied"], float(p.get("overstay_charge") or 0.0),
                    p["amount"], p.get("method", "Cash"), p.get("payment_status", "Paid"), p.get("paid_at", "")
                ))

        btn_row = tk.Frame(card, bg=DT["surface"])
        btn_row.pack(fill="x", pady=(12, 0))
        self._dark_btn(btn_row, "🔄 Refresh Log", load_payments, color=DT["btn_primary"])
        load_payments()

    # =========================================================================
    # 12. REPORTS & HISTORY (CSV + PDF RECEIPT)
    # =========================================================================
    def show_reports(self):
        content = self._nav_shell("reports")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)

        filter_box = tk.Frame(card, bg=DT["surface"])
        filter_box.pack(fill="x", pady=(0, 10))

        tk.Label(filter_box, text="Filter by Status:", font=("Segoe UI", 9, "bold"),
                 fg=DT["text_muted"], bg=DT["surface"]).pack(side="left", padx=4)
        combo_stat = ttk.Combobox(filter_box,
                                   values=["All", "Completed", "Confirmed", "Checked-in", "Cancelled", "Expired"],
                                   state="readonly", width=14)
        combo_stat.current(0)
        combo_stat.pack(side="left", padx=4)

        cols = ("b_id", "date", "driver", "vehicle", "facility", "slot", "status", "fee")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=10)
        for c, h in [("b_id", "Booking ID"), ("date", "Date"), ("driver", "Driver"), ("vehicle", "Vehicle"),
                     ("facility", "Facility"), ("slot", "Slot"), ("status", "Status"), ("fee", "Fee Collected (₹)")]:
            tree.heading(c, text=h)
            tree.column(c, anchor="center")
        tree.pack(fill="both", expand=True)

        def load_report_data():
            for r in tree.get_children():
                tree.delete(r)
            stat = combo_stat.get()
            users = {u["user_id"]: u for u in read_collection("users")}
            vehs = {v["vehicle_id"]: v for v in read_collection("vehicles")}
            slots = {s["slot_id"]: s for s in read_collection("parking_slots")}
            facs = {f["facility_id"]: f for f in read_collection("facilities")}
            sessions = read_collection("sessions")
            payments = read_collection("payments")

            bookings = sorted(read_collection("bookings"), key=lambda b: b.get("booking_id", 0), reverse=True)
            for b in bookings:
                if stat != "All" and b.get("booking_status") != stat:
                    continue
                u = users.get(b.get("user_id"), {})
                v = vehs.get(b.get("vehicle_id"), {})
                sl = slots.get(b.get("slot_id"), {})
                fac = facs.get(sl.get("facility_id"), {})
                b_sess = [s for s in sessions if s.get("booking_id") == b["booking_id"]]
                sess = max(b_sess, key=lambda x: x.get("session_id", 0)) if b_sess else None
                fp = next((p for p in reversed(payments) if sess and p.get("session_id") == sess.get("session_id")), None)
                tree.insert("", "end", values=(
                    b["booking_id"], b["booking_date"], u.get("full_name", "-"), v.get("registration_number", "-"),
                    fac.get("name", "-"), sl.get("slot_number", "-"), b["booking_status"], float((fp or {}).get("amount") or 0.0)
                ))

        def export_csv():
            file_path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV Files", "*.csv")],
                                                   initialfile="parkslot_report.csv")
            if not file_path:
                return
            with open(file_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["Booking ID", "Date", "Driver", "Vehicle Plate", "Facility", "Slot", "Status", "Fee Collected (INR)"])
                for item in tree.get_children():
                    writer.writerow(tree.item(item)["values"])
            messagebox.showinfo("Export Successful", f"Report saved to:\n{file_path}")

        def export_pdf():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select", "Select a booking row to export its PDF receipt.")
                return
            b_id = tree.item(sel[0])["values"][0]
            file_path = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF Files", "*.pdf")],
                                                   initialfile=f"ParkSlot_Receipt_B{b_id}.pdf")
            if not file_path:
                return
            out = generate_pdf_receipt(b_id, file_path)
            messagebox.showinfo("Receipt Saved", f"PDF Receipt saved to:\n{out}")

        self._dark_btn(filter_box, "Apply Filter", load_report_data, color=DT["btn_primary"])
        btn_row = tk.Frame(card, bg=DT["surface"])
        btn_row.pack(fill="x", pady=(12, 0))
        self._dark_btn(btn_row, "📥 Export Report to CSV", export_csv, color=DT["btn_success"])
        self._dark_btn(btn_row, "📄 Export Selected PDF Receipt", export_pdf, color=DT["btn_primary"])
        load_report_data()

    # =========================================================================
    # 13. ADMIN SETTINGS (INCLUDING SECURITY & SMTP EMAIL)
    # =========================================================================
    def show_settings(self):
        content = self._nav_shell("settings")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1, highlightbackground=DT["border_glow"], padx=30, pady=22)
        card.pack()

        tk.Label(card, text="⚙️  System, Security & Email Configurations", font=("Segoe UI", 13, "bold"),
                 fg=DT["text"], bg=DT["surface"]).grid(row=0, column=0, columnspan=4, pady=(0, 16))

        settings = read_collection("settings")

        fields = [
            ("Overstay Grace Period (Mins):", "overstay_grace_period_mins", "15", False),
            ("Overstay Rate Multiplier:", "overstay_rate_multiplier", "1.5", False),
            ("Booking Expiry Window (Mins):", "booking_expiry_mins", "30", False),
            ("Inactivity Auto-Logout (Mins):", "inactivity_timeout_mins", "15", False),
            ("Max Login Attempts:", "max_login_attempts", "5", False),
            ("Lockout Duration (Mins):", "lockout_minutes", "5", False),
            ("Default Car Rate (₹/hr):", "default_hourly_rate_car", "30.0", False),
            ("Default Bike Rate (₹/hr):", "default_hourly_rate_bike", "15.0", False),
            ("SMTP Host (Optional):", "smtp_host", "", False),
            ("SMTP Port:", "smtp_port", "587", False),
            ("SMTP Username:", "smtp_user", "", False),
            ("SMTP Password:", "smtp_password", "", True),
        ]
        entries = {}
        for idx, (lbl, key, default, is_secret) in enumerate(fields):
            r = (idx // 2) + 1
            c_off = (idx % 2) * 2
            tk.Label(card, text=lbl, font=("Segoe UI", 9), fg=DT["text_muted"], bg=DT["surface"],
                     anchor="w").grid(row=r, column=c_off, sticky="w", pady=6, padx=(8, 10))
            ent = ttk.Entry(card, width=22, show="*" if is_secret else "")
            ent.insert(0, settings.get(key, default))
            ent.grid(row=r, column=c_off + 1, pady=6, padx=(0, 14))
            entries[key] = ent

        def save_settings():
            set_settings({key: ent.get().strip() for key, ent in entries.items()})
            messagebox.showinfo("Saved", "System settings updated successfully!")

        btn_row = tk.Frame(card, bg=DT["surface"])
        btn_row.grid(row=8, column=0, columnspan=4, pady=(20, 0))
        self._dark_btn(btn_row, "💾 Save All Configurations", save_settings, color=DT["btn_primary"])

    def show_owner_verification(self):
        content = self._nav_shell("owners")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)
        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1,
                        highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)
        columns = ("id", "name", "email", "phone", "username", "status", "created")
        tree = ttk.Treeview(card, columns=columns, show="headings", height=12)
        for col, title, width in [
            ("id", "Owner ID", 65), ("name", "Name", 160), ("email", "Email", 190),
            ("phone", "Phone", 110), ("username", "Username", 100),
            ("status", "Approval", 110), ("created", "Registered", 150),
        ]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor="w" if col in ("name", "email") else "center")
        tree.pack(fill="both", expand=True)

        def load():
            tree.delete(*tree.get_children())
            for owner in sorted(read_collection("owners"), key=lambda row: row.get("owner_id", 0), reverse=True):
                tree.insert("", "end", values=(
                    owner["owner_id"], owner.get("full_name", ""), owner.get("email", ""),
                    owner.get("phone_number", ""), owner.get("username", ""),
                    owner.get("approval_status", "Approved" if owner.get("account_status") == "Active" else "Pending"),
                    owner.get("created_at", ""),
                ))

        def decide(approved):
            selected = tree.selection()
            if not selected:
                messagebox.showwarning("Select owner", "Select an owner registration first.")
                return
            owner_id = tree.item(selected[0])["values"][0]
            with storage_transaction() as tx:
                owner = next((row for row in tx.get("owners") if row.get("owner_id") == owner_id), None)
                if not owner:
                    messagebox.showerror("Owner missing", "The selected owner no longer exists.")
                    return
                owner["account_status"] = "Active" if approved else "Suspended"
                owner["approval_status"] = "Approved" if approved else "Rejected"
                tx.mark_dirty("owners")
                tx.commit()
            log_activity("Admin", self.current_admin["admin_id"],
                         "Owner approved" if approved else "Owner rejected", f"Owner #{owner_id}")
            load()

        buttons = tk.Frame(card, bg=DT["surface"])
        buttons.pack(fill="x", pady=(10, 0))
        self._dark_btn(buttons, "Approve Owner", lambda: decide(True), color=DT["btn_success"])
        self._dark_btn(buttons, "Reject Owner", lambda: decide(False), color=DT["btn_danger"])
        self._dark_btn(buttons, "Refresh", load, color=DT["btn_neutral"])
        load()

    def show_facility_approvals(self):
        content = self._nav_shell("facilities")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)
        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1,
                        highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)
        columns = ("id", "name", "location", "owner", "contact", "slots", "status")
        tree = ttk.Treeview(card, columns=columns, show="headings", height=12)
        for col, title, width in [
            ("id", "ID", 55), ("name", "Facility", 180), ("location", "Location", 190),
            ("owner", "Owner", 135), ("contact", "Contact", 110), ("slots", "Slots", 65),
            ("status", "Approval", 100),
        ]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor="w" if col in ("name", "location", "owner") else "center")
        tree.pack(fill="both", expand=True)

        def load():
            tree.delete(*tree.get_children())
            owners = {o["owner_id"]: o.get("full_name", "-") for o in read_collection("owners")}
            for facility in sorted(read_collection("facilities"), key=lambda row: row.get("facility_id", 0), reverse=True):
                tree.insert("", "end", values=(
                    facility["facility_id"], facility.get("name", ""), facility.get("location", ""),
                    owners.get(facility.get("owner_id"), "-"), facility.get("contact_number", ""),
                    facility.get("total_slots", 0), facility.get("approval_status", "Approved"),
                ))

        def decide(approved):
            selected = tree.selection()
            if not selected:
                messagebox.showwarning("Select facility", "Select a parking location first.")
                return
            facility_id = tree.item(selected[0])["values"][0]
            with storage_transaction() as tx:
                facility = next(
                    (row for row in tx.get("facilities") if row.get("facility_id") == facility_id),
                    None,
                )
                if not facility:
                    messagebox.showerror("Facility missing", "The selected facility no longer exists.")
                    return
                facility["approval_status"] = "Approved" if approved else "Rejected"
                tx.mark_dirty("facilities")
                tx.commit()
            log_activity("Admin", self.current_admin["admin_id"],
                         "Facility approved" if approved else "Facility rejected",
                         f"Facility #{facility_id}")
            load()

        buttons = tk.Frame(card, bg=DT["surface"])
        buttons.pack(fill="x", pady=(10, 0))
        self._dark_btn(buttons, "Approve Parking", lambda: decide(True), color=DT["btn_success"])
        self._dark_btn(buttons, "Reject Parking", lambda: decide(False), color=DT["btn_danger"])
        self._dark_btn(buttons, "Refresh", load, color=DT["btn_neutral"])
        load()

    def show_complaint_management(self):
        content = self._nav_shell("complaints")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)
        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1,
                        highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)
        columns = ("id", "user", "booking", "subject", "message", "status")
        tree = ttk.Treeview(card, columns=columns, show="headings", height=9)
        for col, title, width in [
            ("id", "ID", 50), ("user", "User", 120), ("booking", "Booking", 70),
            ("subject", "Subject", 160), ("message", "Details", 350), ("status", "Status", 100),
        ]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor="center" if col in ("id", "booking", "status") else "w")
        tree.pack(fill="both", expand=True)

        controls = tk.Frame(card, bg=DT["surface"])
        controls.pack(fill="x", pady=(10, 0))
        status = ttk.Combobox(controls, values=["Open", "In Progress", "Resolved", "Rejected"],
                              state="readonly", width=16)
        status.current(1)
        status.pack(side="left", padx=(0, 8))
        response = ttk.Entry(controls, width=65)
        response.pack(side="left", padx=(0, 8))

        def load():
            tree.delete(*tree.get_children())
            users = {u["user_id"]: u.get("full_name", "-") for u in read_collection("users")}
            complaints = sorted(
                read_collection("complaints"),
                key=lambda row: row.get("complaint_id", 0),
                reverse=True,
            )
            for complaint in complaints:
                tree.insert("", "end", values=(
                    complaint["complaint_id"], users.get(complaint.get("user_id"), "-"),
                    complaint.get("booking_id") or "-", complaint.get("subject", ""),
                    complaint.get("message", ""), complaint.get("status", "Open"),
                ))

        def update():
            selected = tree.selection()
            if not selected:
                messagebox.showwarning("Select complaint", "Select a complaint to update.")
                return
            complaint_id = tree.item(selected[0])["values"][0]
            try:
                update_complaint(complaint_id, status.get(), response.get())
            except ValueError as exc:
                messagebox.showerror("Update failed", str(exc))
                return
            log_activity("Admin", self.current_admin["admin_id"], "Complaint updated",
                         f"Complaint #{complaint_id}: {status.get()}")
            response.delete(0, tk.END)
            load()

        self._dark_btn(controls, "Update Complaint", update, color=DT["btn_success"])
        self._dark_btn(controls, "Refresh", load, color=DT["btn_neutral"])
        load()

    def show_activity_logs(self):
        content = self._nav_shell("activity")
        DT = self.DT
        main_area = tk.Frame(content, bg=DT["bg"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)
        card = tk.Frame(main_area, bg=DT["surface"], highlightthickness=1,
                        highlightbackground=DT["border"], padx=15, pady=12)
        card.pack(fill="both", expand=True)
        columns = ("id", "time", "role", "actor", "action", "details")
        tree = ttk.Treeview(card, columns=columns, show="headings", height=14)
        for col, title, width in [
            ("id", "ID", 55), ("time", "Time", 150), ("role", "Role", 85),
            ("actor", "Actor ID", 75), ("action", "Action", 170), ("details", "Details", 360),
        ]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor="center" if col in ("id", "role", "actor") else "w")
        tree.pack(fill="both", expand=True)

        def load():
            tree.delete(*tree.get_children())
            logs = sorted(
                read_collection("activity_logs"),
                key=lambda row: row.get("activity_id", 0),
                reverse=True,
            )
            for event in logs[:500]:
                tree.insert("", "end", values=(
                    event.get("activity_id"), event.get("created_at"), event.get("role"),
                    event.get("actor_id"), event.get("action"), event.get("details", ""),
                ))

        self._dark_btn(card, "Refresh Activity", load, color=DT["btn_primary"])
        load()


if __name__ == "__main__":
    app = AdminApp()
    app.mainloop()
