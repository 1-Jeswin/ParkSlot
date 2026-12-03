import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import customtkinter as ctk
from shared.config import COLORS, FONTS
from shared.database import get_db_connection, init_db, get_setting
from shared.security import (
    hash_password, verify_password, upgrade_legacy_password_if_needed,
    validate_email, validate_phone, validate_password_strength,
    check_login_lockout, record_failed_login, clear_login_attempts,
)
from shared.ui_helpers import (
    apply_global_styles, create_header, create_sidebar_shell,
    InactivityManager, render_notifications_panel,
)
from shared.qr_service import scan_qr_from_webcam, decode_qr_from_image, verify_and_process_qr
from shared.billing_service import generate_pdf_receipt
from shared.notification_service import get_unread_count
from shared.parking_service import release_expired_reservations, detect_and_log_overstays, process_waitlist_for_slot
from shared.map_widget import ParkingMapFrame
from shared.analytics_service import AnalyticsDashboardFrame


class OwnerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("ParkSlot — Parking Facility Owner Portal")
        self.geometry("1140x740")
        self.minsize(980, 640)
        apply_global_styles(self)

        self.current_owner = None
        self.container = tk.Frame(self, bg=COLORS["bg_main"])
        self.container.pack(fill="both", expand=True)

        try:
            timeout_mins = int(get_setting("inactivity_timeout_mins", "15") or 15)
        except ValueError:
            timeout_mins = 15
        self.inactivity = InactivityManager(self, timeout_mins, self._on_inactivity_logout)

        init_db()
        self.show_welcome()

    def clear_container(self):
        for widget in self.container.winfo_children():
            widget.destroy()

    def _on_inactivity_logout(self):
        if self.current_owner:
            self.current_owner = None
            messagebox.showwarning("Session Expired", "You have been logged out due to inactivity.")
            self.show_login()

    def _nav_shell(self, active_key: str):
        self.clear_container()
        unread = get_unread_count("Owner", self.current_owner["owner_id"])
        notif_lbl = f"🔔 Notifications ({unread})" if unread > 0 else "🔔 Notifications"
        nav_items = [
            ("dashboard",  "🏠 Dashboard", self.show_dashboard),
            ("qr",         "📷 QR Gate Scanner", self.show_qr_scanner),
            ("map",        "🗺️ Parking Map", self.show_parking_map),
            ("analytics",  "📈 Analytics", self.show_analytics),
            ("overstay",   "⚠️ Overstay Monitor", self.show_overstay_monitor),
            ("facilities", "🏢 Facilities", self.show_facility_registration),
            ("slots",      "🅿️ Manage Slots", self.show_slot_management),
            ("rates",      "💰 Parking Rates", self.show_rate_management),
            ("bookings",   "📋 Bookings", self.show_booking_management),
            ("records",    "📊 Records & Fees", self.show_parking_records),
            ("notifs",     notif_lbl, self.show_notifications),
            ("profile",    "👤 My Profile", self.show_profile),
        ]
        content, _ = create_sidebar_shell(
            self.container,
            "Owner Portal",
            f"Owner: {self.current_owner['full_name']}",
            nav_items,
            active_key,
            self.logout,
            dark_mode=False,
        )
        return content

    # =========================================================================
    # 1. OWNER WELCOME PAGE
    # =========================================================================
    def show_welcome(self):
        self.inactivity.stop()
        self.clear_container()
        create_header(self.container, "ParkSlot", "Facility Owner & Operations Management")

        body = tk.Frame(self.container, bg=COLORS["bg_main"], pady=40)
        body.pack(expand=True)

        card = tk.Frame(body, bg=COLORS["bg_card"], bd=1, relief="solid", padx=45, pady=35)
        card.pack()

        tk.Label(card, text="Owner Management Portal", font=("Segoe UI", 20, "bold"),
                 bg=COLORS["bg_card"], fg=COLORS["primary"]).pack(pady=(0, 10))
        tk.Label(
            card,
            text="Manage parking facilities, visual bay maps, QR entry/exit gates,\noverstay alerts, tariffs, and Matplotlib revenue analytics.",
            font=FONTS["body"], bg=COLORS["bg_card"], fg=COLORS["text_muted"], justify="center"
        ).pack(pady=(0, 25))

        btn_box = tk.Frame(card, bg=COLORS["bg_card"])
        btn_box.pack(pady=10)
        ctk.CTkButton(btn_box, text="Owner Login", width=160, height=38, font=("Segoe UI", 13, "bold"),
                      command=self.show_login).pack(side="left", padx=10)
        ctk.CTkButton(btn_box, text="Register as Owner", width=160, height=38, fg_color="#475569",
                      hover_color="#334155", font=("Segoe UI", 13, "bold"),
                      command=self.show_register).pack(side="left", padx=10)

        tk.Button(card, text="Exit Application", font=FONTS["small"], bg=COLORS["bg_card"], fg=COLORS["danger"],
                  bd=0, cursor="hand2", command=self.destroy).pack(pady=(22, 0))

    # =========================================================================
    # 2. OWNER REGISTRATION PAGE
    # =========================================================================
    def show_register(self):
        self.clear_container()
        create_header(self.container, "ParkSlot", "Owner Portal — New Facility Owner Registration")

        main_frame = tk.Frame(self.container, bg=COLORS["bg_main"], pady=20)
        main_frame.pack(expand=True)

        card = tk.Frame(main_frame, bg=COLORS["bg_card"], bd=1, relief="solid", padx=30, pady=25)
        card.pack()

        tk.Label(card, text="Register New Parking Owner", font=FONTS["header"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).grid(row=0, column=0, columnspan=2, pady=(0, 15))

        fields = [
            ("Full Name:", "entry_name"),
            ("Email Address:", "entry_email"),
            ("Phone Number:", "entry_phone"),
            ("Username:", "entry_username"),
            ("Password:", "entry_pass"),
            ("Confirm Password:", "entry_confirm"),
        ]
        self.reg_entries = {}
        for r, (label_text, field_name) in enumerate(fields, start=1):
            tk.Label(card, text=label_text, font=FONTS["body_bold"], bg=COLORS["bg_card"],
                     fg=COLORS["text_dark"]).grid(row=r, column=0, sticky="w", pady=6, padx=(0, 15))
            show_char = "*" if "pass" in field_name or "confirm" in field_name else ""
            entry = ttk.Entry(card, width=28, show=show_char)
            entry.grid(row=r, column=1, pady=6)
            self.reg_entries[field_name] = entry

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.grid(row=7, column=0, columnspan=2, pady=(20, 10))

        def _do_owner_reg():
            fn = self.reg_entries["entry_name"].get().strip()
            em = self.reg_entries["entry_email"].get().strip()
            ph = self.reg_entries["entry_phone"].get().strip()
            un = self.reg_entries["entry_username"].get().strip()
            pw = self.reg_entries["entry_pass"].get()
            cp = self.reg_entries["entry_confirm"].get()

            if not all([fn, em, ph, un, pw, cp]):
                messagebox.showwarning("Error", "All fields are required.")
                return
            if not validate_email(em):
                messagebox.showerror("Validation Error", "Enter a valid email address.")
                return
            if not validate_phone(ph):
                messagebox.showerror("Validation Error", "Enter a valid phone number.")
                return
            ok_p, p_msg = validate_password_strength(pw)
            if not ok_p:
                messagebox.showerror("Validation Error", p_msg)
                return
            if pw != cp:
                messagebox.showerror("Error", "Passwords do not match.")
                return

            conn = get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT owner_id FROM owners WHERE username = ? OR email = ?;", (un, em))
                if cur.fetchone():
                    messagebox.showerror("Error", "Username or Email already registered.")
                    return
                cur.execute(
                    """INSERT INTO owners (full_name, email, phone_number, username, password_hash, account_status)
                       VALUES (?, ?, ?, ?, ?, 'Active');""",
                    (fn, em, ph, un, hash_password(pw))
                )
                conn.commit()
                messagebox.showinfo("Success", "Owner registered successfully! Please login.")
                self.show_login()
            except Exception as e:
                messagebox.showerror("Error", str(e))
            finally:
                conn.close()

        tk.Button(btn_row, text="Register", font=FONTS["body_bold"], bg=COLORS["primary"], fg="#FFFFFF",
                  width=12, pady=5, bd=0, cursor="hand2", command=_do_owner_reg).pack(side="left", padx=5)
        tk.Button(btn_row, text="Clear", font=FONTS["body"], bg=COLORS["secondary"], fg="#FFFFFF",
                  width=10, pady=5, bd=0, cursor="hand2",
                  command=lambda: [e.delete(0, tk.END) for e in self.reg_entries.values()]).pack(side="left", padx=5)
        tk.Button(btn_row, text="Back to Login", font=FONTS["body"], bg=COLORS["bg_card"], fg=COLORS["primary"],
                  bd=0, cursor="hand2", command=self.show_login).pack(side="left", padx=5)

    # =========================================================================
    # 3. OWNER LOGIN PAGE
    # =========================================================================
    def show_login(self):
        self.inactivity.stop()
        self.clear_container()
        create_header(self.container, "ParkSlot", "Owner Portal — Authentication")

        main_frame = tk.Frame(self.container, bg=COLORS["bg_main"], pady=40)
        main_frame.pack(expand=True)

        card = tk.Frame(main_frame, bg=COLORS["bg_card"], bd=1, relief="solid", padx=35, pady=30)
        card.pack()

        tk.Label(card, text="Facility Owner Sign In", font=FONTS["header"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(pady=(0, 20))

        tk.Label(card, text="Username or Email", font=FONTS["body_bold"], bg=COLORS["bg_card"]).pack(anchor="w")
        entry_user = ttk.Entry(card, width=32)
        entry_user.pack(pady=(4, 12))
        entry_user.insert(0, "owner1")

        tk.Label(card, text="Password", font=FONTS["body_bold"], bg=COLORS["bg_card"]).pack(anchor="w")
        entry_pass = ttk.Entry(card, width=32, show="*")
        entry_pass.pack(pady=(4, 20))
        entry_pass.insert(0, "Owner@123")

        def _login():
            u = entry_user.get().strip()
            p = entry_pass.get()
            if not u or not p:
                messagebox.showwarning("Error", "Please enter both credentials.")
                return

            conn = get_db_connection()
            try:
                locked, lock_msg = check_login_lockout(conn, "Owner", u)
                if locked:
                    messagebox.showerror("Account Locked", lock_msg)
                    return

                cur = conn.cursor()
                cur.execute(
                    """SELECT owner_id, full_name, email, phone_number, username, password_hash, account_status
                       FROM owners WHERE username = ? OR email = ?;""",
                    (u, u)
                )
                row = cur.fetchone()
                if not row or not verify_password(p, row["password_hash"]):
                    try:
                        max_att = int(get_setting("max_login_attempts", "5") or 5)
                        lock_m = int(get_setting("lockout_minutes", "5") or 5)
                    except ValueError:
                        max_att, lock_m = 5, 5
                    messagebox.showerror("Error", record_failed_login(conn, "Owner", u, max_att, lock_m))
                    return
                if row["account_status"] != "Active":
                    messagebox.showerror("Suspended", "Your account is not active.")
                    return

                clear_login_attempts(conn, "Owner", u)
                upgrade_legacy_password_if_needed(conn, "owners", "owner_id", row["owner_id"], p, row["password_hash"])
                self.current_owner = dict(row)
            finally:
                conn.close()

            self.inactivity.start()
            self.show_dashboard()

        entry_pass.bind("<Return>", lambda _e: _login())
        ctk.CTkButton(card, text="Login", width=230, height=36, font=("Segoe UI", 13, "bold"),
                      command=_login).pack()

        links_frame = tk.Frame(card, bg=COLORS["bg_card"])
        links_frame.pack(fill="x", pady=(15, 0))
        tk.Button(links_frame, text="Create Owner Account", font=FONTS["small"],
                  bg=COLORS["bg_card"], fg=COLORS["primary"], bd=0, cursor="hand2",
                  command=self.show_register).pack(side="left")
        tk.Button(card, text="← Back to Welcome", font=FONTS["small"],
                  bg=COLORS["bg_card"], fg=COLORS["secondary"], bd=0, cursor="hand2",
                  command=self.show_welcome).pack(pady=(15, 0))

    # =========================================================================
    # 4. OWNER DASHBOARD
    # =========================================================================
    def show_dashboard(self):
        release_expired_reservations()
        overstays = detect_and_log_overstays()
        oid = self.current_owner["owner_id"]
        owner_overstays = [o for o in overstays if o.get("owner_id") == oid]

        content = self._nav_shell("dashboard")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=22, pady=18)
        main_area.pack(fill="both", expand=True)

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM parking_facilities WHERE owner_id = ?;", (oid,))
        total_fac = cur.fetchone()[0]
        cur.execute("SELECT COUNT(ps.slot_id) FROM parking_slots ps JOIN parking_facilities pf ON ps.facility_id = pf.facility_id WHERE pf.owner_id = ?;", (oid,))
        total_slots = cur.fetchone()[0]
        cur.execute("SELECT COUNT(ps.slot_id) FROM parking_slots ps JOIN parking_facilities pf ON ps.facility_id = pf.facility_id WHERE pf.owner_id = ? AND ps.current_status = 'Available';", (oid,))
        avail_slots = cur.fetchone()[0]
        cur.execute("SELECT COUNT(ps.slot_id) FROM parking_slots ps JOIN parking_facilities pf ON ps.facility_id = pf.facility_id WHERE pf.owner_id = ? AND ps.current_status IN ('Reserved', 'Occupied');", (oid,))
        booked_slots = cur.fetchone()[0]
        cur.execute("SELECT COUNT(b.booking_id) FROM bookings b JOIN parking_slots ps ON b.slot_id = ps.slot_id JOIN parking_facilities pf ON ps.facility_id = pf.facility_id WHERE pf.owner_id = ?;", (oid,))
        total_bookings = cur.fetchone()[0]
        conn.close()

        stats_frame = tk.Frame(main_area, bg=COLORS["bg_main"])
        stats_frame.pack(fill="x", pady=(0, 14))
        for title, val, color in [
            ("Total Facilities", total_fac, COLORS["primary"]),
            ("Total Slots", total_slots, COLORS["secondary"]),
            ("Available Slots", avail_slots, COLORS["success"]),
            ("Reserved / Occupied", booked_slots, COLORS["danger"]),
            ("Total Bookings", total_bookings, COLORS["warning"]),
        ]:
            box = tk.Frame(stats_frame, bg=COLORS["bg_card"], bd=1, relief="solid", padx=12, pady=10)
            box.pack(side="left", fill="both", expand=True, padx=5)
            tk.Label(box, text=title, font=FONTS["small"], bg=COLORS["bg_card"], fg=COLORS["text_muted"]).pack()
            tk.Label(box, text=str(val), font=FONTS["stat_num"], bg=COLORS["bg_card"], fg=color).pack()

        if owner_overstays:
            alert = tk.Frame(main_area, bg="#FEE2E2", bd=1, relief="solid", padx=15, pady=8)
            alert.pack(fill="x", pady=(0, 14))
            tk.Label(alert, text=f"⚠️ OVERSTAY ALERT: {len(owner_overstays)} active vehicle(s) exceeded booked end time!",
                     font=FONTS["body_bold"], bg="#FEE2E2", fg="#991B1B").pack(side="left")
            ctk.CTkButton(alert, text="View Overstays", width=130, height=28, fg_color="#DC2626",
                          command=self.show_overstay_monitor).pack(side="right")

        menu_frame = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=22, pady=18)
        menu_frame.pack(fill="both", expand=True)
        tk.Label(menu_frame, text="Owner Operations & Smart Management", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w", pady=(0, 12))

        btn_grid = tk.Frame(menu_frame, bg=COLORS["bg_card"])
        btn_grid.pack(expand=True)
        actions = [
            ("📷 QR Entry / Exit Gate", "Scan or verify driver QR passes", self.show_qr_scanner),
            ("🗺️ Visual Parking Map", "Color-coded bay grid & toggles", self.show_parking_map),
            ("📈 Analytics Dashboard", "Matplotlib revenue & usage charts", self.show_analytics),
            ("🏢 Add Parking Facility", "Register new premises & timings", self.show_facility_registration),
            ("🅿️ Manage Parking Slots", "Add slots & Maintenance status", self.show_slot_management),
            ("💰 Set Parking Rates", "Configure Car / Bike hourly rates", self.show_rate_management),
        ]
        for i, (bt, desc, cmd) in enumerate(actions):
            item_box = tk.Frame(btn_grid, bg="#F8FAFC", bd=1, relief="solid", padx=14, pady=10, width=260, height=80)
            item_box.grid(row=i // 3, column=i % 3, padx=8, pady=8)
            item_box.pack_propagate(False)
            ctk.CTkButton(item_box, text=bt, height=30, command=cmd).pack(fill="x")
            tk.Label(item_box, text=desc, font=FONTS["small"], bg="#F8FAFC", fg=COLORS["text_muted"]).pack(pady=(4, 0))

    def logout(self):
        if messagebox.askyesno("Logout", "Exit Owner account?"):
            self.inactivity.stop()
            self.current_owner = None
            self.show_welcome()

    # =========================================================================
    # 4B. QR ENTRY & EXIT SCANNER
    # =========================================================================
    def show_qr_scanner(self):
        content = self._nav_shell("qr")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=20)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=28, pady=22)
        card.pack(fill="both", expand=True)

        tk.Label(card, text="📷 QR Code Entry & Exit Verification Gate", font=FONTS["header"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w", pady=(0, 6))
        tk.Label(card, text="Scan a driver's QR code via webcam, upload a QR image, or enter the QR token / Booking ID.",
                 font=FONTS["body"], bg=COLORS["bg_card"], fg=COLORS["text_muted"]).pack(anchor="w", pady=(0, 14))

        ctrl = tk.Frame(card, bg=COLORS["bg_card"])
        ctrl.pack(fill="x", pady=(0, 12))

        tk.Label(ctrl, text="QR Token / Booking ID:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).pack(side="left", padx=(0, 6))
        ent_token = ttk.Entry(ctrl, width=36)
        ent_token.pack(side="left", padx=(0, 10))

        tk.Label(ctrl, text="Payment Method (Exit):", font=FONTS["body_bold"], bg=COLORS["bg_card"]).pack(side="left", padx=(6, 4))
        combo_pay = ttk.Combobox(ctrl, values=["Cash", "UPI", "Card"], state="readonly", width=10)
        combo_pay.current(0)
        combo_pay.pack(side="left", padx=(0, 10))

        result_box = tk.Label(card, text="Awaiting QR scan or token verification...",
                              font=("Segoe UI", 11), bg="#F8FAFC", fg=COLORS["text_dark"],
                              bd=1, relief="groove", padx=18, pady=18, justify="left", anchor="w")
        result_box.pack(fill="x", pady=14)

        def process_payload(payload_str: str, mode: str = "auto"):
            res = verify_and_process_qr(
                payload_str,
                action=mode,
                owner_id=self.current_owner["owner_id"],
                payment_method=combo_pay.get(),
            )
            if res["ok"]:
                result_box.config(text=f"✓ {res['message']}", bg="#DCFCE7", fg="#166534")
                messagebox.showinfo("QR Verified", res["message"])
            else:
                result_box.config(text=f"✗ {res['message']}", bg="#FEE2E2", fg="#991B1B")
                messagebox.showerror("Verification Failed", res["message"])

        def do_webcam():
            try:
                data = scan_qr_from_webcam()
                if data:
                    ent_token.delete(0, tk.END)
                    ent_token.insert(0, data)
                    process_payload(data, "auto")
                else:
                    messagebox.showinfo("Cancelled", "No QR code detected or scan cancelled.")
            except Exception as e:
                messagebox.showwarning("Webcam Unavailable", str(e))

        def do_upload():
            path = filedialog.askopenfilename(filetypes=[("Images", "*.png;*.jpg;*.jpeg;*.bmp")])
            if not path:
                return
            try:
                data = decode_qr_from_image(path)
                if data:
                    ent_token.delete(0, tk.END)
                    ent_token.insert(0, data)
                    process_payload(data, "auto")
                else:
                    messagebox.showerror("No QR Found", "Could not detect a valid QR code in that image.")
            except Exception as e:
                messagebox.showerror("Error", str(e))

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.pack(fill="x", pady=6)
        ctk.CTkButton(btn_row, text="🎥 Scan with Webcam", width=165, command=do_webcam).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="🖼️ Upload QR Image", width=155, fg_color="#7C3AED", hover_color="#6D28D9",
                      command=do_upload).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="✓ Verify Entry", width=130, fg_color="#16A34A", hover_color="#15803D",
                      command=lambda: process_payload(ent_token.get(), "entry")).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="🏁 Verify Exit & Bill", width=150, fg_color="#D97706", hover_color="#B45309",
                      command=lambda: process_payload(ent_token.get(), "exit")).pack(side="left")

    # =========================================================================
    # 4C. VISUAL PARKING MAP
    # =========================================================================
    def show_parking_map(self):
        content = self._nav_shell("map")

        def on_slot_click(slot, refresh_fn):
            cur_st = slot["current_status"]
            if cur_st in ("Occupied", "Reserved"):
                messagebox.showinfo("Slot In Use", f"Slot {slot['slot_number']} is currently {cur_st} and cannot be toggled manually.")
                return
            next_st = "Maintenance" if cur_st == "Available" else "Available"
            if messagebox.askyesno("Update Slot Status",
                                   f"Change Slot {slot['slot_number']} from '{cur_st}' to '{next_st}'?"):
                conn = get_db_connection()
                cur = conn.cursor()
                cur.execute("UPDATE parking_slots SET current_status = ? WHERE slot_id = ?;", (next_st, slot["slot_id"]))
                conn.commit()
                conn.close()
                if next_st == "Available":
                    process_waitlist_for_slot(slot["slot_id"])
                refresh_fn()

        ParkingMapFrame(content, owner_id=self.current_owner["owner_id"],
                        on_slot_click=on_slot_click, dark_mode=False).pack(fill="both", expand=True)

    # =========================================================================
    # 4D. MATPLOTLIB ANALYTICS DASHBOARD
    # =========================================================================
    def show_analytics(self):
        content = self._nav_shell("analytics")
        AnalyticsDashboardFrame(content, owner_id=self.current_owner["owner_id"], dark_mode=False).pack(fill="both", expand=True)

    # =========================================================================
    # 4E. OVERSTAY MONITOR & HISTORY
    # =========================================================================
    def show_overstay_monitor(self):
        overstays = detect_and_log_overstays()
        oid = self.current_owner["owner_id"]
        owner_overstays = [o for o in overstays if o.get("owner_id") == oid]

        content = self._nav_shell("overstay")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        card.pack(fill="both", expand=True)
        tk.Label(card, text="⚠️ Active & Historical Overstay Events", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w", pady=(0, 8))

        cols = ("ev_id", "booking_id", "vehicle", "driver", "facility", "slot", "overdue_mins", "charge", "status")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=12)
        for c, h, w in [
            ("ev_id", "Event ID", 65), ("booking_id", "Booking ID", 75),
            ("vehicle", "Vehicle", 110), ("driver", "Driver", 130),
            ("facility", "Facility", 160), ("slot", "Slot", 65),
            ("overdue_mins", "Overdue (Mins)", 95), ("charge", "Surcharge (₹)", 95),
            ("status", "Resolution", 95),
        ]:
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="center" if c not in ("driver", "facility") else "w")
        tree.pack(fill="both", expand=True)

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            """SELECT oe.event_id, b.booking_id, v.registration_number, u.full_name,
                      pf.name, psl.slot_number, oe.overdue_duration_minutes,
                      COALESCE(oe.overstay_charge, 0.0), oe.resolution_status
               FROM overstay_events oe
               JOIN parking_sessions ps ON oe.session_id = ps.session_id
               JOIN bookings b ON ps.booking_id = b.booking_id
               JOIN users u ON b.user_id = u.user_id
               JOIN vehicles v ON b.vehicle_id = v.vehicle_id
               JOIN parking_slots psl ON b.slot_id = psl.slot_id
               JOIN parking_facilities pf ON psl.facility_id = pf.facility_id
               WHERE pf.owner_id = ?
               ORDER BY oe.event_id DESC;""",
            (oid,)
        )
        for r in cur.fetchall():
            tree.insert("", "end", values=tuple(r))
        conn.close()

        ctk.CTkButton(card, text="🔄 Refresh Overstays", width=150,
                      command=self.show_overstay_monitor).pack(anchor="w", pady=(10, 0))

    # =========================================================================
    # 5. MY PROFILE PAGE (OWNER)
    # =========================================================================
    def show_profile(self):
        content = self._nav_shell("profile")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=20)
        main_area.pack(expand=True)

        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=30, pady=25)
        card.pack()

        tk.Label(card, text="Facility Owner Profile Details", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"]).grid(row=0, column=0, columnspan=2, pady=(0, 15))

        tk.Label(card, text="Full Name:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=1, column=0, sticky="w", pady=6)
        entry_name = ttk.Entry(card, width=28)
        entry_name.grid(row=1, column=1, pady=6)
        entry_name.insert(0, self.current_owner["full_name"])

        tk.Label(card, text="Email Address:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=2, column=0, sticky="w", pady=6)
        entry_email = ttk.Entry(card, width=28)
        entry_email.grid(row=2, column=1, pady=6)
        entry_email.insert(0, self.current_owner["email"])

        tk.Label(card, text="Phone Number:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=3, column=0, sticky="w", pady=6)
        entry_phone = ttk.Entry(card, width=28)
        entry_phone.grid(row=3, column=1, pady=6)
        entry_phone.insert(0, self.current_owner["phone_number"])

        tk.Label(card, text="Username:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=4, column=0, sticky="w", pady=6)
        entry_user = ttk.Entry(card, width=28)
        entry_user.grid(row=4, column=1, pady=6)
        entry_user.insert(0, self.current_owner["username"])
        entry_user.config(state="disabled")

        def _update():
            fn, em, ph = entry_name.get().strip(), entry_email.get().strip(), entry_phone.get().strip()
            if not fn or not validate_email(em) or not validate_phone(ph):
                messagebox.showwarning("Error", "Valid Name, Email, and Phone are required.")
                return
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("UPDATE owners SET full_name = ?, email = ?, phone_number = ? WHERE owner_id = ?;",
                        (fn, em, ph, self.current_owner["owner_id"]))
            conn.commit()
            conn.close()
            self.current_owner["full_name"] = fn
            self.current_owner["email"] = em
            self.current_owner["phone_number"] = ph
            messagebox.showinfo("Success", "Owner Profile updated!")
            self.show_profile()

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.grid(row=5, column=0, columnspan=2, pady=(20, 0))
        ctk.CTkButton(btn_row, text="Update Profile", width=130, command=_update).pack(side="left", padx=5)
        ctk.CTkButton(btn_row, text="Back to Dashboard", width=140, fg_color="#475569",
                      command=self.show_dashboard).pack(side="left", padx=5)

    # =========================================================================
    # 6. PARKING FACILITY REGISTRATION PAGE
    # =========================================================================
    def show_facility_registration(self):
        content = self._nav_shell("facilities")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=25, pady=18)
        card.pack(fill="x", pady=(0, 15))
        tk.Label(card, text="Facility Registration Form", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"]).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 10))

        tk.Label(card, text="Facility Name:*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=1, column=0, sticky="w", pady=4, padx=5)
        entry_name = ttk.Entry(card, width=22)
        entry_name.grid(row=1, column=1, pady=4, padx=5)

        tk.Label(card, text="Location Address:*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=1, column=2, sticky="w", pady=4, padx=5)
        entry_loc = ttk.Entry(card, width=22)
        entry_loc.grid(row=1, column=3, pady=4, padx=5)

        tk.Label(card, text="Contact Number:*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=2, column=0, sticky="w", pady=4, padx=5)
        entry_phone = ttk.Entry(card, width=22)
        entry_phone.grid(row=2, column=1, pady=4, padx=5)

        tk.Label(card, text="Total Slots Capacity:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=2, column=2, sticky="w", pady=4, padx=5)
        entry_cap = ttk.Entry(card, width=22)
        entry_cap.insert(0, "10")
        entry_cap.grid(row=2, column=3, pady=4, padx=5)

        tk.Label(card, text="Opening Time (HH:MM):", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=3, column=0, sticky="w", pady=4, padx=5)
        entry_open = ttk.Entry(card, width=22)
        entry_open.insert(0, "06:00")
        entry_open.grid(row=3, column=1, pady=4, padx=5)

        tk.Label(card, text="Closing Time (HH:MM):", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=3, column=2, sticky="w", pady=4, padx=5)
        entry_close = ttk.Entry(card, width=22)
        entry_close.insert(0, "23:00")
        entry_close.grid(row=3, column=3, pady=4, padx=5)

        list_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=20, pady=12)
        list_card.pack(fill="both", expand=True)
        tk.Label(list_card, text="Your Registered Facilities", font=FONTS["subtitle"], bg=COLORS["bg_card"]).pack(anchor="w", pady=(0, 6))

        cols = ("id", "name", "loc", "phone", "slots", "hours")
        tree = ttk.Treeview(list_card, columns=cols, show="headings", height=6)
        for c, h, w in [("id", "ID", 50), ("name", "Facility Name", 200), ("loc", "Location", 200),
                        ("phone", "Contact", 120), ("slots", "Capacity", 80), ("hours", "Operating Hours", 130)]:
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="center" if c not in ("name", "loc") else "w")
        tree.pack(fill="both", expand=True)

        def load_facs():
            for r in tree.get_children():
                tree.delete(r)
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(
                """SELECT facility_id, name, location, contact_number, total_slots, (opening_time || ' - ' || closing_time)
                   FROM parking_facilities WHERE owner_id = ? ORDER BY facility_id DESC;""",
                (self.current_owner["owner_id"],)
            )
            for row in cur.fetchall():
                tree.insert("", "end", values=tuple(row))
            conn.close()

        def register_fac():
            fn, loc, ph = entry_name.get().strip(), entry_loc.get().strip(), entry_phone.get().strip()
            cap, op, cl = entry_cap.get().strip() or "0", entry_open.get().strip(), entry_close.get().strip()
            if not fn or not loc or not validate_phone(ph):
                messagebox.showerror("Error", "Facility name, location, and valid contact are required.")
                return
            conn = get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute(
                    """INSERT INTO parking_facilities (owner_id, name, location, contact_number, total_slots, opening_time, closing_time)
                       VALUES (?, ?, ?, ?, ?, ?, ?);""",
                    (self.current_owner["owner_id"], fn, loc, ph, int(cap), op, cl)
                )
                conn.commit()
                messagebox.showinfo("Success", f"Facility '{fn}' registered successfully!")
                entry_name.delete(0, tk.END)
                entry_loc.delete(0, tk.END)
                entry_phone.delete(0, tk.END)
                load_facs()
            except Exception as e:
                messagebox.showerror("Error", str(e))
            finally:
                conn.close()

        btn_box = tk.Frame(card, bg=COLORS["bg_card"])
        btn_box.grid(row=4, column=0, columnspan=4, sticky="e", pady=(12, 0))
        ctk.CTkButton(btn_box, text="+ Register Facility", width=150, command=register_fac).pack(side="left", padx=5)
        load_facs()

    # =========================================================================
    # 7. PARKING SLOT MANAGEMENT PAGE
    # =========================================================================
    def show_slot_management(self):
        content = self._nav_shell("slots")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT facility_id, name FROM parking_facilities WHERE owner_id = ?;", (self.current_owner["owner_id"],))
        facilities = cur.fetchall()
        conn.close()

        if not facilities:
            messagebox.showwarning("No Facility", "Please register a facility first before creating slots.")
            self.show_facility_registration()
            return

        fac_map = {f["name"]: f["facility_id"] for f in facilities}
        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=20, pady=12)
        card.pack(fill="x", pady=(0, 15))

        tk.Label(card, text="Select Facility:*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=0, column=0, sticky="w", padx=5, pady=4)
        combo_fac = ttk.Combobox(card, values=list(fac_map.keys()), state="readonly", width=22)
        combo_fac.current(0)
        combo_fac.grid(row=0, column=1, sticky="w", padx=5, pady=4)

        tk.Label(card, text="Slot Number:*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=0, column=2, sticky="w", padx=5, pady=4)
        entry_slot = ttk.Entry(card, width=14)
        entry_slot.grid(row=0, column=3, sticky="w", padx=5, pady=4)

        tk.Label(card, text="Vehicle Type:*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=1, column=0, sticky="w", padx=5, pady=4)
        combo_vtype = ttk.Combobox(card, values=["Car", "Bike", "Other"], state="readonly", width=14)
        combo_vtype.current(0)
        combo_vtype.grid(row=1, column=1, sticky="w", padx=5, pady=4)

        tk.Label(card, text="Floor / Zone:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=1, column=2, sticky="w", padx=5, pady=4)
        entry_zone = ttk.Entry(card, width=14)
        entry_zone.insert(0, "Ground")
        entry_zone.grid(row=1, column=3, sticky="w", padx=5, pady=4)

        table_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        table_card.pack(fill="both", expand=True)

        cols = ("slot_id", "slot_num", "v_type", "zone", "status")
        tree = ttk.Treeview(table_card, columns=cols, show="headings", height=9)
        for c, h, w in [("slot_id", "Slot ID", 70), ("slot_num", "Slot Number", 120),
                        ("v_type", "Supported Vehicle", 140), ("zone", "Floor / Zone", 140),
                        ("status", "Current Status", 140)]:
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="center")
        tree.pack(fill="both", expand=True)

        def load_slots(*_args):
            for r in tree.get_children():
                tree.delete(r)
            sel_fac = combo_fac.get()
            if not sel_fac:
                return
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(
                """SELECT slot_id, slot_number, vehicle_type, floor_zone, current_status
                   FROM parking_slots WHERE facility_id = ? ORDER BY slot_number ASC;""",
                (fac_map[sel_fac],)
            )
            for row in cur.fetchall():
                tree.insert("", "end", values=tuple(row))
            conn.close()

        combo_fac.bind("<<ComboboxSelected>>", load_slots)

        def add_slot():
            s_num = entry_slot.get().strip().upper()
            if not s_num:
                messagebox.showwarning("Error", "Slot number is required (e.g. A01).")
                return
            conn = get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute(
                    """INSERT INTO parking_slots (facility_id, slot_number, vehicle_type, floor_zone, current_status)
                       VALUES (?, ?, ?, ?, 'Available');""",
                    (fac_map[combo_fac.get()], s_num, combo_vtype.get(), entry_zone.get().strip() or "Ground")
                )
                conn.commit()
                messagebox.showinfo("Success", f"Slot {s_num} created!")
                entry_slot.delete(0, tk.END)
                load_slots()
            except Exception as e:
                messagebox.showerror("Error", f"Failed to add slot: {e}")
            finally:
                conn.close()

        def set_slot_status(new_stat):
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select", "Select a slot to update.")
                return
            s_id = tree.item(sel[0])["values"][0]
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("UPDATE parking_slots SET current_status = ? WHERE slot_id = ?;", (new_stat, s_id))
            conn.commit()
            conn.close()
            if new_stat == "Available":
                process_waitlist_for_slot(s_id)
            load_slots()

        btn_box = tk.Frame(card, bg=COLORS["bg_card"])
        btn_box.grid(row=2, column=0, columnspan=4, sticky="e", pady=(10, 0))
        ctk.CTkButton(btn_box, text="+ Add Slot", width=110, command=add_slot).pack(side="left", padx=5)

        action_row = tk.Frame(table_card, bg=COLORS["bg_card"])
        action_row.pack(fill="x", pady=(10, 0))
        ctk.CTkButton(action_row, text="✅ Mark Available", width=135, fg_color="#16A34A",
                      command=lambda: set_slot_status("Available")).pack(side="left", padx=(0, 6))
        ctk.CTkButton(action_row, text="🔧 Mark Maintenance", width=150, fg_color="#64748B",
                      command=lambda: set_slot_status("Maintenance")).pack(side="left", padx=(0, 6))
        ctk.CTkButton(action_row, text="⛔ Mark Inactive", width=130, fg_color="#D97706",
                      command=lambda: set_slot_status("Inactive")).pack(side="left")

        load_slots()

    # =========================================================================
    # 8. BOOKING MANAGEMENT PAGE (OWNER VIEW)
    # =========================================================================
    def show_booking_management(self):
        content = self._nav_shell("bookings")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        card.pack(fill="both", expand=True)

        cols = ("b_id", "user_name", "facility", "slot_num", "v_reg", "date", "window", "status")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=12)
        for c, h, w in [
            ("b_id", "Booking ID", 70), ("user_name", "Driver Name", 140),
            ("facility", "Facility", 160), ("slot_num", "Slot", 70),
            ("v_reg", "Vehicle Number", 110), ("date", "Date", 95),
            ("window", "Time Window", 105), ("status", "Status", 95),
        ]:
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="center" if c not in ("user_name", "facility") else "w")
        tree.pack(fill="both", expand=True)

        def load_bookings():
            for r in tree.get_children():
                tree.delete(r)
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(
                """SELECT b.booking_id, u.full_name, pf.name, ps.slot_number, v.registration_number,
                          b.booking_date, (b.start_time || ' - ' || b.end_time), b.booking_status
                   FROM bookings b
                   JOIN users u ON b.user_id = u.user_id
                   JOIN vehicles v ON b.vehicle_id = v.vehicle_id
                   JOIN parking_slots ps ON b.slot_id = ps.slot_id
                   JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
                   WHERE pf.owner_id = ?
                   ORDER BY b.booking_id DESC;""",
                (self.current_owner["owner_id"],)
            )
            for row in cur.fetchall():
                tree.insert("", "end", values=tuple(row))
            conn.close()

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.pack(fill="x", pady=(12, 0))
        ctk.CTkButton(btn_row, text="🔄 Refresh Bookings", width=150, command=load_bookings).pack(side="left")
        load_bookings()

    # =========================================================================
    # 9. PARKING RATE MANAGEMENT PAGE
    # =========================================================================
    def show_rate_management(self):
        content = self._nav_shell("rates")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT facility_id, name FROM parking_facilities WHERE owner_id = ?;", (self.current_owner["owner_id"],))
        facs = cur.fetchall()
        conn.close()

        if not facs:
            messagebox.showwarning("No Facility", "Please register a facility first.")
            self.show_facility_registration()
            return

        fac_map = {f["name"]: f["facility_id"] for f in facs}
        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=20, pady=15)
        card.pack(fill="x", pady=(0, 15))

        tk.Label(card, text="Facility:*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=0, column=0, sticky="w", padx=5, pady=6)
        combo_fac = ttk.Combobox(card, values=list(fac_map.keys()), state="readonly", width=22)
        combo_fac.current(0)
        combo_fac.grid(row=0, column=1, sticky="w", padx=5, pady=6)

        tk.Label(card, text="Vehicle Type:*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=0, column=2, sticky="w", padx=5, pady=6)
        combo_vt = ttk.Combobox(card, values=["Car", "Bike", "Other"], state="readonly", width=12)
        combo_vt.current(0)
        combo_vt.grid(row=0, column=3, sticky="w", padx=5, pady=6)

        tk.Label(card, text="Rate Per Hour (₹):*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=0, column=4, sticky="w", padx=5, pady=6)
        entry_rate = ttk.Entry(card, width=12)
        entry_rate.insert(0, "30.0")
        entry_rate.grid(row=0, column=5, sticky="w", padx=5, pady=6)

        table_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        table_card.pack(fill="both", expand=True)

        cols = ("facility", "vtype", "rate", "updated")
        tree = ttk.Treeview(table_card, columns=cols, show="headings", height=7)
        for c, h, w in [("facility", "Facility Name", 200), ("vtype", "Vehicle Type", 120),
                        ("rate", "Rate Per Hour (₹)", 120), ("updated", "Last Updated", 150)]:
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="center" if c != "facility" else "w")
        tree.pack(fill="both", expand=True)

        def load_rates():
            for r in tree.get_children():
                tree.delete(r)
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(
                """SELECT pf.name, pr.vehicle_type, pr.rate_per_hour, pr.updated_at
                   FROM parking_rates pr
                   JOIN parking_facilities pf ON pr.facility_id = pf.facility_id
                   WHERE pf.owner_id = ? ORDER BY pf.name;""",
                (self.current_owner["owner_id"],)
            )
            for row in cur.fetchall():
                tree.insert("", "end", values=tuple(row))
            conn.close()

        def set_rate():
            fac_name, vtype = combo_fac.get(), combo_vt.get()
            try:
                rate_val = float(entry_rate.get().strip())
                if rate_val <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Error", "Please enter a valid positive rate.")
                return
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(
                """INSERT INTO parking_rates (facility_id, vehicle_type, rate_per_hour, updated_at)
                   VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                   ON CONFLICT(facility_id, vehicle_type) DO UPDATE SET rate_per_hour = excluded.rate_per_hour, updated_at = CURRENT_TIMESTAMP;""",
                (fac_map[fac_name], vtype, rate_val)
            )
            conn.commit()
            conn.close()
            messagebox.showinfo("Success", f"Rate for {vtype} updated to ₹{rate_val:.2f}/hr at {fac_name}!")
            load_rates()

        ctk.CTkButton(card, text="💾 Save / Update Rate", width=160, command=set_rate).grid(
            row=1, column=4, columnspan=2, sticky="e", pady=(10, 0))
        load_rates()

    # =========================================================================
    # 10. PARKING RECORDS & REVENUE PAGE
    # =========================================================================
    def show_parking_records(self):
        content = self._nav_shell("records")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        card.pack(fill="both", expand=True)

        cols = ("b_id", "driver", "vehicle", "slot", "duration", "rate", "overstay", "fee", "pay_status", "b_status")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=10)
        for c, h, w in [
            ("b_id", "ID", 50), ("driver", "Driver", 120), ("vehicle", "Vehicle", 100),
            ("slot", "Slot", 60), ("duration", "Duration", 80), ("rate", "Rate/Hr", 70),
            ("overstay", "Overstay (₹)", 85), ("fee", "Total (₹)", 80),
            ("pay_status", "Payment", 85), ("b_status", "Booking", 90),
        ]:
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="center" if c != "driver" else "w")
        tree.pack(fill="both", expand=True)

        lbl_total = tk.Label(card, text="Total Revenue Collected: ₹0.00", font=FONTS["subtitle"],
                             bg=COLORS["bg_card"], fg=COLORS["success"])
        lbl_total.pack(anchor="w", pady=(10, 0))

        def load_records():
            for r in tree.get_children():
                tree.delete(r)
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(
                """SELECT b.booking_id, u.full_name, v.registration_number, ps.slot_number,
                          COALESCE(fp.duration_hours || ' hrs', 'Scheduled'),
                          '₹' || COALESCE(fp.rate_applied, pr.rate_per_hour, 30.0),
                          COALESCE(fp.overstay_charge, 0.0),
                          COALESCE(fp.amount, 0.0),
                          COALESCE(fp.payment_status, 'Unpaid'),
                          b.booking_status
                   FROM bookings b
                   JOIN users u ON b.user_id = u.user_id
                   JOIN vehicles v ON b.vehicle_id = v.vehicle_id
                   JOIN parking_slots ps ON b.slot_id = ps.slot_id
                   JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
                   LEFT JOIN parking_rates pr ON (ps.facility_id = pr.facility_id AND ps.vehicle_type = pr.vehicle_type)
                   LEFT JOIN parking_sessions s ON b.booking_id = s.booking_id
                   LEFT JOIN fees_payments fp ON s.session_id = fp.session_id
                   WHERE pf.owner_id = ?
                   ORDER BY b.booking_id DESC;""",
                (self.current_owner["owner_id"],)
            )
            tot = 0.0
            for row in cur.fetchall():
                tree.insert("", "end", values=tuple(row))
                if row[8] == "Paid":
                    tot += float(row[7] or 0.0)
            lbl_total.config(text=f"Total Paid Revenue Collected: ₹{tot:.2f}")
            conn.close()

        def export_pdf():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Row", "Select a booking record to generate a PDF receipt.")
                return
            b_id = tree.item(sel[0])["values"][0]
            save_path = filedialog.asksaveasfilename(
                defaultextension=".pdf", filetypes=[("PDF Files", "*.pdf")],
                initialfile=f"ParkSlot_Receipt_B{b_id}.pdf",
            )
            if not save_path:
                return
            out = generate_pdf_receipt(b_id, save_path)
            messagebox.showinfo("Receipt Saved", f"PDF Receipt saved to:\n{out}")

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.pack(fill="x", pady=(12, 0))
        ctk.CTkButton(btn_row, text="🔄 Refresh Records", width=140, command=load_records).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="📄 Export PDF Receipt", width=160, fg_color="#16A34A", hover_color="#15803D",
                      command=export_pdf).pack(side="left")
        load_records()

    # =========================================================================
    # 11. NOTIFICATIONS
    # =========================================================================
    def show_notifications(self):
        content = self._nav_shell("notifs")
        render_notifications_panel(content, "Owner", self.current_owner["owner_id"], dark_mode=False)


if __name__ == "__main__":
    app = OwnerApp()
    app.mainloop()
