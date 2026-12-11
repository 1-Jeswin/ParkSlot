import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import datetime
import math
import customtkinter as ctk
from shared.config import COLORS, FONTS
from shared.storage import init_storage, read_collection, storage_transaction, next_id, now_str, get_setting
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
from shared.parking_service import (
    get_rate_for_slot, release_expired_reservations, detect_and_log_overstays, process_waitlist_for_slot,
    schedule_parking_automation, set_dynamic_pricing_rule,
)
from shared.map_widget import ParkingMapFrame
from shared.analytics_service import AnalyticsDashboardFrame
from shared.activity_logger import append_activity, log_activity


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

        init_storage()
        schedule_parking_automation(self)
        self.show_welcome()

    def clear_container(self):
        for widget in self.container.winfo_children():
            widget.destroy()

    def _on_inactivity_logout(self):
        if self.current_owner:
            log_activity("Owner", self.current_owner["owner_id"], "Session expired")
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

            try:
                with storage_transaction() as tx:
                    owners = tx.get("owners")
                    if any(o.get("username", "").lower() == un.lower() or o.get("email", "").lower() == em.lower() for o in owners):
                        messagebox.showerror("Error", "Username or Email already registered.")
                        return
                    owners.append({
                        "owner_id": next_id(owners, "owner_id"),
                        "full_name": fn,
                        "email": em,
                        "phone_number": ph,
                        "username": un,
                        "password_hash": hash_password(pw),
                        "account_status": "Pending",
                        "created_at": now_str(),
                    })
                    append_activity(tx, "Owner", owners[-1]["owner_id"], "Owner registration submitted")
                    tx.mark_dirty("owners")
                    tx.commit()
                messagebox.showinfo("Registration Submitted", "Your account is pending administrator approval.")
                self.show_login()
            except Exception as e:
                messagebox.showerror("Error", str(e))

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

            locked, lock_msg = check_login_lockout("Owner", u)
            if locked:
                messagebox.showerror("Account Locked", lock_msg)
                return

            owners = read_collection("owners")
            row = next((o for o in owners if o.get("username") == u or o.get("email") == u), None)
            if not row or not verify_password(p, row.get("password_hash", "")):
                try:
                    max_att = int(get_setting("max_login_attempts", "5") or 5)
                    lock_m = int(get_setting("lockout_minutes", "5") or 5)
                except ValueError:
                    max_att, lock_m = 5, 5
                messagebox.showerror("Error", record_failed_login("Owner", u, max_att, lock_m))
                return
            if row.get("account_status") != "Active":
                messagebox.showerror("Account Unavailable", f"Your account status is {row.get('account_status')}. Contact an administrator.")
                return

            clear_login_attempts("Owner", u)
            upgrade_legacy_password_if_needed("owners", "owner_id", row["owner_id"], p, row["password_hash"])
            self.current_owner = dict(row)
            log_activity("Owner", row["owner_id"], "Login")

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

        facs = [f for f in read_collection("facilities") if f.get("owner_id") == oid]
        fac_ids = {f["facility_id"] for f in facs}
        slots = [s for s in read_collection("parking_slots") if s.get("facility_id") in fac_ids]
        slot_ids = {s["slot_id"] for s in slots}
        bookings = [b for b in read_collection("bookings") if b.get("slot_id") in slot_ids]

        total_fac = len(facs)
        total_slots = len(slots)
        avail_slots = sum(1 for s in slots if s.get("current_status") == "Available")
        booked_slots = sum(1 for s in slots if s.get("current_status") in ("Reserved", "Occupied"))
        total_bookings = len(bookings)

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
            log_activity("Owner", self.current_owner["owner_id"], "Logout")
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

        tk.Label(card, text="📷 QR Code Scanner", font=FONTS["header"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w", pady=(0, 6))
        tk.Label(card, text="Use the same booking QR for a one-time entry scan and a one-time exit scan.",
                 font=FONTS["body"], bg=COLORS["bg_card"], fg=COLORS["text_muted"]).pack(anchor="w", pady=(0, 14))

        notebook = ttk.Notebook(card)
        notebook.pack(fill="both", expand=True)
        scanner_tab = tk.Frame(notebook, bg=COLORS["bg_card"], padx=16, pady=14)
        active_tab = tk.Frame(notebook, bg=COLORS["bg_card"], padx=12, pady=10)
        checkins_tab = tk.Frame(notebook, bg=COLORS["bg_card"], padx=12, pady=10)
        checkouts_tab = tk.Frame(notebook, bg=COLORS["bg_card"], padx=12, pady=10)
        history_tab = tk.Frame(notebook, bg=COLORS["bg_card"], padx=12, pady=10)
        notebook.add(scanner_tab, text="Entry / Exit Scanner")
        notebook.add(active_tab, text="Active Vehicles")
        notebook.add(checkins_tab, text="Today's Check-ins")
        notebook.add(checkouts_tab, text="Today's Check-outs")
        notebook.add(history_tab, text="Verification History")

        scan_action = tk.StringVar(value="entry")
        tk.Label(scanner_tab, text="Choose scan type", font=FONTS["body_bold"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w")
        action_row = tk.Frame(scanner_tab, bg=COLORS["bg_card"])
        action_row.pack(fill="x", pady=(5, 12))
        ttk.Radiobutton(action_row, text="Entry Scan", value="entry", variable=scan_action).pack(side="left", padx=(0, 14))
        ttk.Radiobutton(action_row, text="Exit Scan", value="exit", variable=scan_action).pack(side="left")

        ctrl = tk.Frame(scanner_tab, bg=COLORS["bg_card"])
        ctrl.pack(fill="x", pady=(0, 12))
        tk.Label(ctrl, text="QR Token or manual Booking ID:", font=FONTS["body_bold"],
                 bg=COLORS["bg_card"]).pack(side="left", padx=(0, 6))
        ent_token = ttk.Entry(ctrl, width=34)
        ent_token.pack(side="left", padx=(0, 10))
        tk.Label(ctrl, text="Payment Method:", font=FONTS["body_bold"],
                 bg=COLORS["bg_card"]).pack(side="left", padx=(6, 4))
        combo_pay = ttk.Combobox(ctrl, values=["Cash", "UPI", "Card"], state="readonly", width=10)
        combo_pay.current(0)
        combo_pay.pack(side="left", padx=(0, 10))

        result_box = tk.Label(scanner_tab, text="Select Entry Scan or Exit Scan, then scan or enter a booking reference.",
                              font=("Segoe UI", 11), bg="#F8FAFC", fg=COLORS["text_dark"],
                              bd=1, relief="groove", padx=18, pady=18, justify="left", anchor="w")
        result_box.pack(fill="x", pady=(0, 12))

        def process_payload(payload_str: str, mode: str, manual_id: bool = False):
            payload = (payload_str or "").strip()
            if not payload:
                messagebox.showwarning("Missing QR / Booking ID", "Scan a QR code or enter a booking ID.")
                return
            try:
                res = verify_and_process_qr(
                    payload,
                    action=mode,
                    owner_id=self.current_owner["owner_id"],
                    payment_method=combo_pay.get(),
                    allow_booking_id=manual_id,
                )
            except Exception as exc:
                result_box.config(text=f"✗ Scan could not be completed: {exc}", bg="#FEE2E2", fg="#991B1B")
                messagebox.showerror("Scan Error", str(exc))
                refresh_tables()
                return
            if res["ok"]:
                result_box.config(text=f"✓ {res['message']}", bg="#DCFCE7", fg="#166534")
                messagebox.showinfo("QR Verified", res["message"])
            else:
                result_box.config(text=f"✗ {res['message']}", bg="#FEE2E2", fg="#991B1B")
                messagebox.showerror("Verification Failed", res["message"])
            refresh_tables()

        def do_webcam():
            try:
                data = scan_qr_from_webcam()
                if data:
                    ent_token.delete(0, tk.END)
                    ent_token.insert(0, data)
                    process_payload(data, scan_action.get())
                else:
                    messagebox.showinfo("Cancelled", "No QR code detected or scan cancelled.")
            except Exception as e:
                messagebox.showwarning(
                    "Webcam Unavailable",
                    f"{e}\n\nCheck camera connection and permission, or use image upload/manual booking ID.",
                )

        def do_upload():
            path = filedialog.askopenfilename(filetypes=[("Images", "*.png;*.jpg;*.jpeg;*.bmp")])
            if not path:
                return
            try:
                data = decode_qr_from_image(path)
                if data:
                    ent_token.delete(0, tk.END)
                    ent_token.insert(0, data)
                    process_payload(data, scan_action.get())
                else:
                    messagebox.showerror("No QR Found", "Could not detect a valid QR code in that image.")
            except Exception as e:
                messagebox.showerror("Error", str(e))

        btn_row = tk.Frame(scanner_tab, bg=COLORS["bg_card"])
        btn_row.pack(fill="x", pady=6)
        ctk.CTkButton(btn_row, text="🎥 Scan with Webcam", width=165, command=do_webcam).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="🖼️ Upload QR Image", width=155, fg_color="#7C3AED", hover_color="#6D28D9",
                      command=do_upload).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="✓ Verify Entry", width=130, fg_color="#16A34A", hover_color="#15803D",
                      command=lambda: process_payload(ent_token.get(), "entry", manual_id=True)).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="🏁 Verify Exit", width=130, fg_color="#D97706", hover_color="#B45309",
                      command=lambda: process_payload(ent_token.get(), "exit", manual_id=True)).pack(side="left")

        def create_table(parent, columns):
            tree = ttk.Treeview(parent, columns=[column[0] for column in columns],
                                show="headings", height=12)
            for column in columns:
                tree.heading(column[0], text=column[1])
                tree.column(column[0], width=column[2], anchor="center")
            tree.pack(fill="both", expand=True)
            return tree

        active_tree = create_table(active_tab, [
            ("booking", "Booking ID", 90), ("user", "User", 150),
            ("vehicle", "Vehicle", 130), ("slot", "Slot", 80),
            ("entry", "Entry Time", 155), ("expected", "Expected Exit", 155),
            ("status", "Status", 100),
        ])
        checkin_tree = create_table(checkins_tab, [
            ("booking", "Booking ID", 100), ("user", "User", 170),
            ("vehicle", "Vehicle", 140), ("slot", "Slot", 90),
            ("entry", "Entry Time", 180), ("result", "Status", 120),
        ])
        checkout_tree = create_table(checkouts_tab, [
            ("booking", "Booking ID", 100), ("user", "User", 170),
            ("vehicle", "Vehicle", 140), ("slot", "Slot", 90),
            ("exit", "Exit Time", 180), ("result", "Status", 120),
        ])
        history_tree = create_table(history_tab, [
            ("booking", "Booking ID", 100), ("type", "Scan Type", 100),
            ("time", "Scan Date & Time", 170), ("owner", "Owner ID", 100),
            ("result", "Verification Result", 120), ("details", "Details", 260),
        ])

        def refresh_tables():
            if not card.winfo_exists():
                return
            for table in (active_tree, checkin_tree, checkout_tree, history_tree):
                for item in table.get_children():
                    table.delete(item)

            owner_id = self.current_owner["owner_id"]
            facilities = [
                f for f in read_collection("facilities")
                if f.get("owner_id") == owner_id
            ]
            facility_ids = {f.get("facility_id") for f in facilities}
            slots = {s.get("slot_id"): s for s in read_collection("parking_slots")}
            users = {u.get("user_id"): u for u in read_collection("users")}
            vehicles = {v.get("vehicle_id"): v for v in read_collection("vehicles")}
            bookings = read_collection("bookings")
            bookings_by_id = {b.get("booking_id"): b for b in bookings}
            sessions = read_collection("sessions")
            today = datetime.date.today().strftime("%Y-%m-%d")

            for session in sessions:
                booking = bookings_by_id.get(session.get("booking_id"), {})
                slot = slots.get(booking.get("slot_id"), {})
                if slot.get("facility_id") not in facility_ids:
                    continue
                user = users.get(booking.get("user_id"), {})
                vehicle = vehicles.get(booking.get("vehicle_id"), {})
                slot_number = slot.get("slot_number", "-")
                vehicle_number = vehicle.get("registration_number", "-")
                entry_time = session.get("actual_entry", "")
                exit_time = session.get("actual_exit", "")
                user_name = user.get("full_name", "-")

                if session.get("session_status") in ("Active", "Overdue"):
                    active_tree.insert("", "end", values=(
                        f"#{booking.get('booking_id', '-')}", user_name, vehicle_number,
                        slot_number, entry_time, f"{booking.get('booking_date', '')} {booking.get('end_time', '')}",
                        booking.get("booking_status", session.get("session_status", "-")),
                    ))
                if entry_time.startswith(today):
                    checkin_tree.insert("", "end", values=(
                        f"#{booking.get('booking_id', '-')}", user_name, vehicle_number,
                        slot_number, entry_time, "CHECKED IN",
                    ))
                if exit_time.startswith(today):
                    checkout_tree.insert("", "end", values=(
                        f"#{booking.get('booking_id', '-')}", user_name, vehicle_number,
                        slot_number, exit_time, "CHECKED OUT",
                    ))

            history = [
                item for item in read_collection("qr_verifications")
                if item.get("owner_id") == owner_id
            ]
            history.sort(key=lambda item: item.get("verification_id", 0), reverse=True)
            for item in history[:200]:
                booking = bookings_by_id.get(item.get("booking_id"), {})
                history_tree.insert("", "end", values=(
                    f"#{item['booking_id']}" if item.get("booking_id") is not None else "-",
                    item.get("scan_type", "-"), item.get("scanned_at", "-"),
                    item.get("owner_id", "-"), item.get("result", "-"),
                    item.get("message", "-"),
                ))

        def poll_tables():
            if not card.winfo_exists():
                return
            refresh_tables()
            self.after(5000, poll_tables)

        refresh_tables()
        self.after(5000, poll_tables)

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
        detect_and_log_overstays()
        oid = self.current_owner["owner_id"]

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

        sessions = {s["session_id"]: s for s in read_collection("sessions")}
        bookings = {b["booking_id"]: b for b in read_collection("bookings")}
        users = {u["user_id"]: u for u in read_collection("users")}
        vehicles = {v["vehicle_id"]: v for v in read_collection("vehicles")}
        slots = {s["slot_id"]: s for s in read_collection("parking_slots")}
        facs = {f["facility_id"]: f for f in read_collection("facilities")}

        overstays = sorted(read_collection("overstays"), key=lambda x: x.get("event_id", 0), reverse=True)
        for oe in overstays:
            sess = sessions.get(oe.get("session_id"), {})
            b = bookings.get(sess.get("booking_id"), {})
            sl = slots.get(b.get("slot_id"), {})
            fac = facs.get(sl.get("facility_id"), {})
            if fac.get("owner_id") != oid:
                continue
            u = users.get(b.get("user_id"), {})
            v = vehicles.get(b.get("vehicle_id"), {})
            tree.insert("", "end", values=(
                oe["event_id"], b.get("booking_id", "-"), v.get("registration_number", "-"),
                u.get("full_name", "-"), fac.get("name", "-"), sl.get("slot_number", "-"),
                oe.get("overdue_duration_minutes", 0), float(oe.get("overstay_charge", 0.0)),
                oe.get("resolution_status", "Pending")
            ))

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
            with storage_transaction() as tx:
                for o in tx.get("owners"):
                    if o.get("owner_id") == self.current_owner["owner_id"]:
                        o["full_name"] = fn
                        o["email"] = em
                        o["phone_number"] = ph
                        tx.mark_dirty("owners")
                        break
                tx.commit()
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
            facs = [f for f in read_collection("facilities") if f.get("owner_id") == self.current_owner["owner_id"]]
            facs.sort(key=lambda f: f.get("facility_id", 0), reverse=True)
            for row in facs:
                tree.insert("", "end", values=(
                    row["facility_id"], row["name"], row["location"], row["contact_number"],
                    row.get("total_slots", 0), f"{row.get('opening_time', '00:00')} - {row.get('closing_time', '23:59')}"
                ))

        def register_fac():
            fn, loc, ph = entry_name.get().strip(), entry_loc.get().strip(), entry_phone.get().strip()
            cap, op, cl = entry_cap.get().strip() or "0", entry_open.get().strip(), entry_close.get().strip()
            if not fn or not loc or not validate_phone(ph):
                messagebox.showerror("Error", "Facility name, location, and valid contact are required.")
                return
            try:
                cap_int = int(cap)
                datetime.datetime.strptime(op, "%H:%M")
                datetime.datetime.strptime(cl, "%H:%M")
                if cap_int < 0 or op >= cl:
                    raise ValueError("Capacity must be non-negative and opening time must precede closing time.")
                with storage_transaction() as tx:
                    facs = tx.get("facilities")
                    facs.append({
                        "facility_id": next_id(facs, "facility_id"),
                        "owner_id": self.current_owner["owner_id"],
                        "name": fn,
                        "location": loc,
                        "contact_number": ph,
                        "total_slots": cap_int,
                        "opening_time": op,
                        "closing_time": cl,
                        "approval_status": "Pending",
                        "created_at": now_str(),
                    })
                    append_activity(tx, "Owner", self.current_owner["owner_id"], "Facility registered", fn)
                    tx.mark_dirty("facilities")
                    tx.commit()
                messagebox.showinfo("Submitted", f"Facility '{fn}' is awaiting administrator approval.")
                entry_name.delete(0, tk.END)
                entry_loc.delete(0, tk.END)
                entry_phone.delete(0, tk.END)
                load_facs()
            except Exception as e:
                messagebox.showerror("Error", str(e))

        def selected_facility_id():
            selected = tree.selection()
            return tree.item(selected[0])["values"][0] if selected else None

        def edit_facility():
            facility_id = selected_facility_id()
            if facility_id is None:
                messagebox.showwarning("Select facility", "Select a facility to edit.")
                return
            facility = next(
                (f for f in read_collection("facilities")
                 if f.get("facility_id") == facility_id
                 and f.get("owner_id") == self.current_owner["owner_id"]),
                None,
            )
            if not facility:
                messagebox.showerror("Not found", "The selected facility is no longer available.")
                return
            updated = {}
            for key, label in [
                ("name", "Facility name"), ("location", "Location"),
                ("contact_number", "Contact number"), ("opening_time", "Opening time (HH:MM)"),
                ("closing_time", "Closing time (HH:MM)"), ("total_slots", "Slot capacity"),
            ]:
                value = simpledialog.askstring(
                    "Edit facility", label, initialvalue=str(facility.get(key, "")), parent=self
                )
                if value is None:
                    return
                updated[key] = value.strip()
            if not all(updated[key] for key in ("name", "location")) or not validate_phone(updated["contact_number"]):
                messagebox.showerror("Invalid details", "Facility name, location and valid contact are required.")
                return
            try:
                datetime.datetime.strptime(updated["opening_time"], "%H:%M")
                datetime.datetime.strptime(updated["closing_time"], "%H:%M")
            except ValueError:
                messagebox.showerror("Invalid hours", "Enter operating hours as HH:MM.")
                return
            if updated["opening_time"] >= updated["closing_time"]:
                messagebox.showerror("Invalid hours", "Opening time must be earlier than closing time.")
                return
            try:
                updated_capacity = int(updated["total_slots"])
                current_count = sum(
                    1 for slot in read_collection("parking_slots")
                    if slot.get("facility_id") == facility_id
                )
                if updated_capacity < current_count or updated_capacity < 0:
                    raise ValueError
                updated["total_slots"] = updated_capacity
            except ValueError:
                messagebox.showerror("Invalid capacity", "Capacity must be non-negative and no less than current slots.")
                return
            with storage_transaction() as tx:
                row = next(
                    (f for f in tx.get("facilities")
                     if f.get("facility_id") == facility_id
                     and f.get("owner_id") == self.current_owner["owner_id"]),
                    None,
                )
                if not row:
                    messagebox.showerror("Not found", "The selected facility is no longer available.")
                    return
                row.update(updated)
                tx.mark_dirty("facilities")
                tx.commit()
            load_facs()

        def delete_facility():
            facility_id = selected_facility_id()
            if facility_id is None:
                messagebox.showwarning("Select facility", "Select a facility to delete.")
                return
            facility = next(
                (f for f in read_collection("facilities")
                 if f.get("facility_id") == facility_id
                 and f.get("owner_id") == self.current_owner["owner_id"]),
                None,
            )
            if not facility:
                messagebox.showerror("Not found", "The selected facility is no longer available.")
                return
            slot_ids = {
                s.get("slot_id") for s in read_collection("parking_slots")
                if s.get("facility_id") == facility_id
            }
            if any(b.get("slot_id") in slot_ids for b in read_collection("bookings")):
                messagebox.showerror("Facility in use", "A facility with booking history cannot be deleted.")
                return
            if not messagebox.askyesno(
                "Delete facility", f"Delete '{facility['name']}' and its unused slots and rates?"
            ):
                return
            with storage_transaction() as tx:
                facility = next(
                    (f for f in tx.get("facilities")
                     if f.get("facility_id") == facility_id
                     and f.get("owner_id") == self.current_owner["owner_id"]),
                    None,
                )
                if not facility:
                    messagebox.showerror("Not found", "The selected facility is no longer available.")
                    return
                slots = tx.get("parking_slots")
                slot_ids = {s.get("slot_id") for s in slots if s.get("facility_id") == facility_id}
                if any(b.get("slot_id") in slot_ids for b in tx.get("bookings")):
                    messagebox.showerror("Facility in use", "A facility with booking history cannot be deleted.")
                    return
                tx.set("parking_slots", [s for s in slots if s.get("facility_id") != facility_id])
                tx.set("rates", [r for r in tx.get("rates") if r.get("facility_id") != facility_id])
                tx.set("favorites", [f for f in tx.get("favorites") if f.get("facility_id") != facility_id])
                tx.set("facilities", [f for f in tx.get("facilities") if f.get("facility_id") != facility_id])
                append_activity(
                    tx, "Owner", self.current_owner["owner_id"], "Facility deleted",
                    f"Facility #{facility_id}",
                )
                tx.commit()
            load_facs()

        btn_box = tk.Frame(card, bg=COLORS["bg_card"])
        btn_box.grid(row=4, column=0, columnspan=4, sticky="e", pady=(12, 0))
        ctk.CTkButton(btn_box, text="+ Register Facility", width=150, command=register_fac).pack(side="left", padx=5)
        fac_actions = tk.Frame(list_card, bg=COLORS["bg_card"])
        fac_actions.pack(fill="x", pady=(8, 0))
        ctk.CTkButton(fac_actions, text="Edit Selected", width=120, command=edit_facility).pack(side="left", padx=(0, 6))
        ctk.CTkButton(fac_actions, text="Delete Selected", width=130, fg_color="#DC2626",
                      command=delete_facility).pack(side="left")
        load_facs()

    # =========================================================================
    # 7. PARKING SLOT MANAGEMENT PAGE
    # =========================================================================
    def show_slot_management(self):
        content = self._nav_shell("slots")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        facilities = [f for f in read_collection("facilities") if f.get("owner_id") == self.current_owner["owner_id"]]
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
            fid = fac_map[sel_fac]
            slots = [s for s in read_collection("parking_slots") if s.get("facility_id") == fid]
            slots.sort(key=lambda s: s.get("slot_number", ""))
            for row in slots:
                tree.insert("", "end", values=(
                    row["slot_id"], row["slot_number"], row["vehicle_type"],
                    row.get("floor_zone", "Ground"), row["current_status"]
                ))

        combo_fac.bind("<<ComboboxSelected>>", load_slots)

        def add_slot():
            s_num = entry_slot.get().strip().upper()
            if not s_num:
                messagebox.showwarning("Error", "Slot number is required (e.g. A01).")
                return
            fid = fac_map[combo_fac.get()]
            try:
                with storage_transaction() as tx:
                    slots = tx.get("parking_slots")
                    if any(s.get("facility_id") == fid and s.get("slot_number") == s_num for s in slots):
                        messagebox.showerror("Duplicate Slot", f"Slot {s_num} already exists in this facility.")
                        return
                    facility = next((f for f in tx.get("facilities") if f.get("facility_id") == fid), None)
                    capacity = int((facility or {}).get("total_slots", 0))
                    facility_slot_count = sum(1 for s in slots if s.get("facility_id") == fid)
                    if facility and facility_slot_count >= capacity:
                        messagebox.showerror("Capacity reached", f"This facility is configured for {capacity} slot(s).")
                        return
                    slots.append({
                        "slot_id": next_id(slots, "slot_id"),
                        "facility_id": fid,
                        "slot_number": s_num,
                        "vehicle_type": combo_vtype.get(),
                        "floor_zone": entry_zone.get().strip() or "Ground",
                        "current_status": "Available",
                    })
                    append_activity(
                        tx, "Owner", self.current_owner["owner_id"], "Slot added",
                        f"Facility #{fid}, slot {s_num}",
                    )
                    tx.mark_dirty("parking_slots")
                    tx.commit()
                messagebox.showinfo("Success", f"Slot {s_num} created!")
                entry_slot.delete(0, tk.END)
                load_slots()
            except Exception as e:
                messagebox.showerror("Error", f"Failed to add slot: {e}")

        def edit_slot():
            selected = tree.selection()
            if not selected:
                messagebox.showwarning("Select slot", "Select a slot to edit.")
                return
            slot_id = tree.item(selected[0])["values"][0]
            slot = next((s for s in read_collection("parking_slots") if s.get("slot_id") == slot_id), None)
            if not slot or slot.get("facility_id") != fac_map.get(combo_fac.get()):
                messagebox.showerror("Not found", "The selected slot is no longer available.")
                return
            number = simpledialog.askstring("Edit slot", "Slot number:", initialvalue=slot["slot_number"], parent=self)
            if number is None:
                return
            vehicle_type = simpledialog.askstring(
                "Edit slot", "Vehicle type (Car, Bike, Other):",
                initialvalue=slot["vehicle_type"], parent=self,
            )
            if vehicle_type is None:
                return
            zone = simpledialog.askstring(
                "Edit slot", "Floor / zone:", initialvalue=slot.get("floor_zone", "Ground"), parent=self,
            )
            if zone is None:
                return
            number, vehicle_type, zone = number.strip().upper(), vehicle_type.strip().title(), zone.strip()
            if not number or vehicle_type not in ("Car", "Bike", "Other") or not zone:
                messagebox.showerror("Invalid slot", "Provide a slot number, valid vehicle type and zone.")
                return
            with storage_transaction() as tx:
                slots = tx.get("parking_slots")
                if any(
                    s.get("facility_id") == slot["facility_id"]
                    and s.get("slot_number") == number and s.get("slot_id") != slot_id
                    for s in slots
                ):
                    messagebox.showerror("Duplicate slot", f"Slot {number} already exists in this facility.")
                    return
                row = next((s for s in slots if s.get("slot_id") == slot_id), None)
                if not row:
                    messagebox.showerror("Not found", "The selected slot no longer exists.")
                    return
                if any(
                    b.get("slot_id") == slot_id and b.get("booking_status") in ("Confirmed", "Checked-in")
                    for b in tx.get("bookings")
                ) and vehicle_type != row.get("vehicle_type"):
                    messagebox.showerror("Slot in use", "Vehicle type cannot change while the slot has active bookings.")
                    return
                row.update({"slot_number": number, "vehicle_type": vehicle_type, "floor_zone": zone})
                append_activity(
                    tx, "Owner", self.current_owner["owner_id"], "Slot updated",
                    f"Slot #{slot_id} to {number}",
                )
                tx.mark_dirty("parking_slots")
                tx.commit()
            load_slots()

        def delete_slot():
            selected = tree.selection()
            if not selected:
                messagebox.showwarning("Select slot", "Select a slot to remove.")
                return
            slot_id = tree.item(selected[0])["values"][0]
            slot = next((s for s in read_collection("parking_slots") if s.get("slot_id") == slot_id), None)
            if not slot:
                messagebox.showerror("Not found", "The selected slot is no longer available.")
                return
            if any(b.get("slot_id") == slot_id for b in read_collection("bookings")):
                messagebox.showerror("Slot in use", "A slot with booking history cannot be deleted. Mark it inactive instead.")
                return
            if not messagebox.askyesno("Remove slot", f"Remove slot {slot['slot_number']}?"):
                return
            with storage_transaction() as tx:
                slots = tx.get("parking_slots")
                slot = next((s for s in slots if s.get("slot_id") == slot_id), None)
                if not slot or slot.get("facility_id") != fac_map.get(combo_fac.get()):
                    messagebox.showerror("Not found", "The selected slot is no longer available.")
                    return
                if any(b.get("slot_id") == slot_id for b in tx.get("bookings")):
                    messagebox.showerror("Slot in use", "A slot with booking history cannot be deleted. Mark it inactive instead.")
                    return
                tx.set("parking_slots", [s for s in slots if s.get("slot_id") != slot_id])
                append_activity(
                    tx, "Owner", self.current_owner["owner_id"], "Slot removed",
                    f"Slot #{slot_id}",
                )
                tx.commit()
            load_slots()

        def set_slot_status(new_stat):
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select", "Select a slot to update.")
                return
            s_id = tree.item(sel[0])["values"][0]
            with storage_transaction() as tx:
                target = next((s for s in tx.get("parking_slots") if s.get("slot_id") == s_id), None)
                if not target:
                    messagebox.showerror("Not found", "The selected slot no longer exists.")
                    return
                if new_stat in ("Maintenance", "Inactive") and any(
                    b.get("slot_id") == s_id and b.get("booking_status") in ("Confirmed", "Checked-in")
                    for b in tx.get("bookings")
                ):
                    messagebox.showerror("Slot in use", "Cancel or complete active bookings before disabling this slot.")
                    return
                if new_stat == "Available":
                    from shared.parking_service import _refresh_slot_status
                    target["current_status"] = "Available"
                    _refresh_slot_status(tx, s_id)
                else:
                    target["current_status"] = new_stat
                    tx.mark_dirty("parking_slots")
                append_activity(
                    tx, "Owner", self.current_owner["owner_id"], "Slot status changed",
                    f"Slot #{s_id}: {new_stat}",
                )
                tx.commit()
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
        ctk.CTkButton(action_row, text="✏️ Edit Slot", width=110, fg_color="#7C3AED",
                      command=edit_slot).pack(side="left", padx=6)
        ctk.CTkButton(action_row, text="🗑 Remove Slot", width=120, fg_color="#DC2626",
                      command=delete_slot).pack(side="left")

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

        search_row = tk.Frame(card, bg=COLORS["bg_card"])
        search_row.pack(fill="x", pady=(0, 8))
        tk.Label(search_row, text="Booking ID / vehicle:", font=FONTS["body_bold"],
                 bg=COLORS["bg_card"]).pack(side="left")
        search_entry = ttk.Entry(search_row, width=28)
        search_entry.pack(side="left", padx=8)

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
            oid = self.current_owner["owner_id"]
            facs = {f["facility_id"]: f for f in read_collection("facilities") if f.get("owner_id") == oid}
            slots = {s["slot_id"]: s for s in read_collection("parking_slots") if s.get("facility_id") in facs}
            users = {u["user_id"]: u for u in read_collection("users")}
            vehs = {v["vehicle_id"]: v for v in read_collection("vehicles")}
            bookings = [b for b in read_collection("bookings") if b.get("slot_id") in slots]
            bookings.sort(key=lambda b: b.get("booking_id", 0), reverse=True)
            query = search_entry.get().strip().casefold()
            for b in bookings:
                sl = slots.get(b["slot_id"], {})
                fac = facs.get(sl.get("facility_id"), {})
                u = users.get(b["user_id"], {})
                v = vehs.get(b["vehicle_id"], {})
                if query and query not in str(b.get("booking_id", "")).casefold() and query not in v.get("registration_number", "").casefold():
                    continue
                tree.insert("", "end", values=(
                    b["booking_id"], u.get("full_name", "-"), fac.get("name", "-"),
                    sl.get("slot_number", "-"), v.get("registration_number", "-"),
                    b["booking_date"], f"{b['start_time']} - {b['end_time']}", b["booking_status"]
                ))

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.pack(fill="x", pady=(12, 0))
        ctk.CTkButton(search_row, text="Search", width=90, command=load_bookings).pack(side="left")
        ctk.CTkButton(btn_row, text="🔄 Refresh Bookings", width=150, command=load_bookings).pack(side="left")
        load_bookings()

    # =========================================================================
    # 9. PARKING RATE MANAGEMENT PAGE
    # =========================================================================
    def show_rate_management(self):
        content = self._nav_shell("rates")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        facs = [f for f in read_collection("facilities") if f.get("owner_id") == self.current_owner["owner_id"]]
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
            owner_facs = {f["facility_id"]: f["name"] for f in read_collection("facilities") if f.get("owner_id") == self.current_owner["owner_id"]}
            rates = [r for r in read_collection("rates") if r.get("facility_id") in owner_facs]
            rates.sort(key=lambda r: owner_facs.get(r["facility_id"], ""))
            for r in rates:
                tree.insert("", "end", values=(
                    owner_facs[r["facility_id"]], r["vehicle_type"], r["rate_per_hour"], r.get("updated_at", "")
                ))

        def set_rate():
            fac_name, vtype = combo_fac.get(), combo_vt.get()
            try:
                rate_val = float(entry_rate.get().strip())
                if not math.isfinite(rate_val) or rate_val <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Error", "Please enter a valid positive rate.")
                return
            fid = fac_map[fac_name]
            with storage_transaction() as tx:
                rates = tx.get("rates")
                existing = next((r for r in rates if r.get("facility_id") == fid and r.get("vehicle_type") == vtype), None)
                if existing:
                    existing["rate_per_hour"] = rate_val
                    existing["updated_at"] = now_str()
                else:
                    rates.append({
                        "rate_id": next_id(rates, "rate_id"),
                        "facility_id": fid,
                        "vehicle_type": vtype,
                        "rate_per_hour": rate_val,
                        "updated_at": now_str(),
                    })
                tx.mark_dirty("rates")
                tx.commit()
            messagebox.showinfo("Success", f"Rate for {vtype} updated to ₹{rate_val:.2f}/hr at {fac_name}!")
            load_rates()

        ctk.CTkButton(card, text="💾 Save / Update Rate", width=160, command=set_rate).grid(
            row=1, column=4, columnspan=2, sticky="e", pady=(10, 0))

        rule_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=20, pady=12)
        rule_card.pack(fill="x", pady=(0, 12))
        tk.Label(rule_card, text="Dynamic Pricing Rules", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"]).grid(row=0, column=0, columnspan=10, sticky="w", pady=(0, 8))
        rule_fields = [
            ("Peak from", "peak_start", "17:00", 8),
            ("Peak to", "peak_end", "20:00", 8),
            ("Peak multiplier", "peak_multiplier", "1.25", 10),
            ("Special dates (YYYY-MM-DD, comma separated)", "special_dates", "", 36),
            ("Special-day multiplier", "special_day_multiplier", "1.5", 10),
        ]
        rule_entries = {}
        for index, (label, key, default, width) in enumerate(rule_fields):
            tk.Label(rule_card, text=label, font=FONTS["small"],
                     bg=COLORS["bg_card"]).grid(row=1, column=index * 2, sticky="w", padx=4)
            entry = ttk.Entry(rule_card, width=width)
            entry.insert(0, default)
            entry.grid(row=1, column=index * 2 + 1, sticky="w", padx=4)
            rule_entries[key] = entry

        def load_rule(*_args):
            fid, vehicle_type = fac_map.get(combo_fac.get()), combo_vt.get()
            rule = next(
                (r for r in read_collection("pricing_rules")
                 if r.get("facility_id") == fid and r.get("vehicle_type") == vehicle_type),
                {},
            )
            values = {
                "peak_start": rule.get("peak_start", "17:00"),
                "peak_end": rule.get("peak_end", "20:00"),
                "peak_multiplier": rule.get("peak_multiplier", 1.25),
                "special_dates": ", ".join(rule.get("special_dates", [])),
                "special_day_multiplier": rule.get("special_day_multiplier", 1.5),
            }
            for key, value in values.items():
                entry = rule_entries[key]
                entry.delete(0, tk.END)
                entry.insert(0, str(value))

        def save_rule():
            fid = fac_map.get(combo_fac.get())
            try:
                dates = [
                    day.strip() for day in rule_entries["special_dates"].get().split(",")
                    if day.strip()
                ]
                set_dynamic_pricing_rule(
                    self.current_owner["owner_id"], fid, combo_vt.get(),
                    rule_entries["peak_start"].get().strip(),
                    rule_entries["peak_end"].get().strip(),
                    float(rule_entries["peak_multiplier"].get().strip()),
                    dates,
                    float(rule_entries["special_day_multiplier"].get().strip()),
                )
            except (TypeError, ValueError) as exc:
                messagebox.showerror("Invalid pricing rule", str(exc))
                return
            messagebox.showinfo("Pricing updated", "Dynamic pricing rules were saved.")

        ctk.CTkButton(rule_card, text="Save Pricing Rule", width=145,
                      command=save_rule).grid(row=2, column=9, sticky="e", pady=(9, 0))
        combo_fac.bind("<<ComboboxSelected>>", load_rule)
        combo_vt.bind("<<ComboboxSelected>>", load_rule)
        load_rule()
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
            oid = self.current_owner["owner_id"]
            fac_ids = {f["facility_id"] for f in read_collection("facilities") if f.get("owner_id") == oid}
            slots = {s["slot_id"]: s for s in read_collection("parking_slots") if s.get("facility_id") in fac_ids}
            users = {u["user_id"]: u for u in read_collection("users")}
            vehs = {v["vehicle_id"]: v for v in read_collection("vehicles")}
            rates = read_collection("rates")
            sessions = read_collection("sessions")
            payments = read_collection("payments")

            bookings = [b for b in read_collection("bookings") if b.get("slot_id") in slots]
            bookings.sort(key=lambda b: b.get("booking_id", 0), reverse=True)
            tot = 0.0
            for b in bookings:
                sl = slots.get(b["slot_id"], {})
                u = users.get(b["user_id"], {})
                v = vehs.get(b["vehicle_id"], {})
                b_sessions = [s for s in sessions if s.get("booking_id") == b["booking_id"]]
                sess = max(b_sessions, key=lambda x: x.get("session_id", 0)) if b_sessions else None
                fp = next((p for p in reversed(payments) if sess and p.get("session_id") == sess.get("session_id")), None)
                rate = float(b.get("rate_per_hour") or get_rate_for_slot(
                    rates, sl.get("facility_id"), sl.get("vehicle_type")
                ))

                dur_str = f"{fp['duration_hours']} hrs" if fp and fp.get("duration_hours") is not None else "Scheduled"
                rate_str = f"₹{fp['rate_applied']}" if fp and fp.get("rate_applied") is not None else f"₹{rate}"
                ov_chg = float((fp or {}).get("overstay_charge") or 0.0)
                amt = float((fp or {}).get("amount") or 0.0)
                p_stat = (fp or {}).get("payment_status") or "Unpaid"
                tree.insert("", "end", values=(
                    b["booking_id"], u.get("full_name", "-"), v.get("registration_number", "-"),
                    sl.get("slot_number", "-"), dur_str, rate_str, ov_chg, amt, p_stat, b["booking_status"]
                ))
                if p_stat == "Paid":
                    tot += amt
            lbl_total.config(text=f"Total Paid Revenue Collected: ₹{tot:.2f}")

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
