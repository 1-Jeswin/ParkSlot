import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import datetime
import shutil
import customtkinter as ctk
from shared.config import COLORS, FONTS
from shared.database import get_db_connection, init_db, get_setting
from shared.security import (
    hash_password, verify_password, upgrade_legacy_password_if_needed,
    validate_email, validate_phone, validate_password_strength, validate_vehicle_plate,
    check_login_lockout, record_failed_login, clear_login_attempts,
)
from shared.ui_helpers import (
    apply_global_styles, create_header, create_sidebar_shell,
    InactivityManager, show_qr_popup, render_notifications_panel,
)
from shared.qr_service import generate_booking_qr
from shared.billing_service import generate_pdf_receipt
from shared.notification_service import create_notification, get_unread_count
from shared.parking_service import (
    release_expired_reservations, detect_and_log_overstays,
    recommend_smart_slots, join_waitlist, process_waitlist_for_slot,
)
from shared.map_widget import ParkingMapFrame


class UserApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("ParkSlot — Driver Portal")
        self.geometry("1120x720")
        self.minsize(980, 640)
        apply_global_styles(self)

        self.current_user = None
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
        if self.current_user:
            self.current_user = None
            messagebox.showwarning("Session Expired", "You have been logged out due to inactivity.")
            self.show_login()

    def _nav_shell(self, active_key: str):
        self.clear_container()
        unread = get_unread_count("User", self.current_user["user_id"])
        notif_lbl = f"🔔 Notifications ({unread})" if unread > 0 else "🔔 Notifications"
        nav_items = [
            ("dashboard", "🏠 Dashboard", self.show_dashboard),
            ("find",      "🅿️ Find Parking", self.show_available_slots),
            ("map",       "🗺️ Parking Map", self.show_parking_map),
            ("bookings",  "📅 My Bookings", self.show_my_bookings),
            ("waitlist",  "⏳ Waiting List", self.show_waitlist),
            ("fees",      "💳 Fee & Receipts", self.show_fee_details),
            ("vehicles",  "🚗 My Vehicles", self.show_vehicles),
            ("notifs",    notif_lbl, self.show_notifications),
            ("profile",   "👤 My Profile", self.show_profile),
        ]
        content, _ = create_sidebar_shell(
            self.container,
            "Driver Portal",
            f"Welcome, {self.current_user['full_name']}!",
            nav_items,
            active_key,
            self.logout,
            dark_mode=False,
        )
        return content

    # =========================================================================
    # 1. HOME PAGE
    # =========================================================================
    def show_welcome(self):
        self.inactivity.stop()
        self.clear_container()
        create_header(self.container, "ParkSlot", "Vehicular Parking Space Identification & Booking")

        body = tk.Frame(self.container, bg=COLORS["bg_main"], pady=40)
        body.pack(expand=True)

        card = tk.Frame(body, bg=COLORS["bg_card"], bd=1, relief="solid", padx=45, pady=35)
        card.pack()

        tk.Label(card, text="🅿️ ParkSlot", font=("Segoe UI", 24, "bold"),
                 bg=COLORS["bg_card"], fg=COLORS["primary"]).pack(pady=(0, 6))
        tk.Label(card, text="Welcome to ParkSlot", font=("Segoe UI", 16, "bold"),
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(pady=(0, 10))
        tk.Label(
            card,
            text="Smart parking discovery, QR gate passes, live availability maps,\nwaiting lists, and instant digital PDF receipts.",
            font=FONTS["body"], bg=COLORS["bg_card"], fg=COLORS["text_muted"], justify="center"
        ).pack(pady=(0, 25))

        btn_box = tk.Frame(card, bg=COLORS["bg_card"])
        btn_box.pack(pady=10)

        ctk.CTkButton(btn_box, text="Login", width=150, height=38, font=("Segoe UI", 13, "bold"),
                      command=self.show_login).pack(side="left", padx=10)
        ctk.CTkButton(btn_box, text="Register", width=150, height=38, fg_color="#475569",
                      hover_color="#334155", font=("Segoe UI", 13, "bold"),
                      command=self.show_register).pack(side="left", padx=10)

        tk.Button(card, text="Exit", font=FONTS["small"], bg=COLORS["bg_card"], fg=COLORS["danger"],
                  bd=0, cursor="hand2", command=self.destroy).pack(pady=(22, 0))

    # =========================================================================
    # 2. USER REGISTRATION PAGE
    # =========================================================================
    def show_register(self):
        self.clear_container()
        create_header(self.container, "ParkSlot", "User Registration")

        main_frame = tk.Frame(self.container, bg=COLORS["bg_main"], pady=20)
        main_frame.pack(expand=True)

        card = tk.Frame(main_frame, bg=COLORS["bg_card"], bd=1, relief="solid", padx=30, pady=25)
        card.pack()

        tk.Label(card, text="Create Account", font=FONTS["header"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).grid(row=0, column=0, columnspan=2, pady=(0, 15))

        fields = [
            ("Full Name:", "entry_name", None),
            ("Email:", "entry_email", None),
            ("Phone Number:", "entry_phone", None),
            ("Username:", "entry_username", None),
            ("Password:", "entry_pass", "*"),
            ("Confirm Password:", "entry_confirm", "*"),
        ]
        self.reg_entries = {}
        for r, (label_text, field_name, show_char) in enumerate(fields, start=1):
            tk.Label(card, text=label_text, font=FONTS["body_bold"],
                     bg=COLORS["bg_card"], fg=COLORS["text_dark"]).grid(row=r, column=0, sticky="w", pady=6, padx=(0, 15))
            entry = ttk.Entry(card, width=28, show=show_char if show_char else "")
            entry.grid(row=r, column=1, pady=6)
            self.reg_entries[field_name] = entry

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.grid(row=7, column=0, columnspan=2, pady=(20, 10))

        tk.Button(btn_row, text="Register", font=FONTS["body_bold"], bg=COLORS["primary"], fg="#FFFFFF",
                  width=12, pady=5, bd=0, cursor="hand2", command=self._do_register).pack(side="left", padx=5)
        tk.Button(btn_row, text="Clear", font=FONTS["body"], bg=COLORS["warning"], fg="#FFFFFF",
                  width=10, pady=5, bd=0, cursor="hand2", command=self._clear_reg_fields).pack(side="left", padx=5)
        tk.Button(btn_row, text="Back to Login", font=FONTS["body"], bg=COLORS["secondary"], fg="#FFFFFF",
                  width=12, pady=5, bd=0, cursor="hand2", command=self.show_login).pack(side="left", padx=5)

    def _clear_reg_fields(self):
        for entry in self.reg_entries.values():
            entry.delete(0, tk.END)

    def _do_register(self):
        name = self.reg_entries["entry_name"].get().strip()
        email = self.reg_entries["entry_email"].get().strip()
        phone = self.reg_entries["entry_phone"].get().strip()
        username = self.reg_entries["entry_username"].get().strip()
        pwd = self.reg_entries["entry_pass"].get()
        confirm = self.reg_entries["entry_confirm"].get()

        if not all([name, email, phone, username, pwd, confirm]):
            messagebox.showwarning("Validation Error", "All fields are mandatory.")
            return
        if not validate_email(email):
            messagebox.showerror("Validation Error", "Please enter a valid email address.")
            return
        if not validate_phone(phone):
            messagebox.showerror("Validation Error", "Please enter a valid 7-15 digit phone number.")
            return
        ok_pwd, pwd_msg = validate_password_strength(pwd)
        if not ok_pwd:
            messagebox.showerror("Validation Error", pwd_msg)
            return
        if pwd != confirm:
            messagebox.showerror("Error", "Passwords do not match.")
            return

        conn = get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute("SELECT user_id FROM users WHERE username = ? OR email = ?;", (username, email))
            if cur.fetchone():
                messagebox.showerror("Error", "Username or email is already registered.")
                return
            cur.execute(
                """INSERT INTO users (full_name, email, phone_number, username, password_hash, account_status)
                   VALUES (?, ?, ?, ?, ?, 'Active');""",
                (name, email, phone, username, hash_password(pwd))
            )
            uid = cur.lastrowid
            conn.commit()
        except Exception as e:
            messagebox.showerror("Database Error", str(e))
            return
        finally:
            conn.close()

        create_notification("User", uid, "Welcome to ParkSlot!",
                            "Your driver account is active. Add a vehicle and book your first slot!",
                            event_type="info", email_address=email)
        messagebox.showinfo("Success", "Registration successful! Please login.")
        self.show_login()

    # =========================================================================
    # 3. USER LOGIN PAGE
    # =========================================================================
    def show_login(self):
        self.inactivity.stop()
        self.clear_container()
        create_header(self.container, "ParkSlot", "User Login")

        main_frame = tk.Frame(self.container, bg=COLORS["bg_main"], pady=40)
        main_frame.pack(expand=True)

        card = tk.Frame(main_frame, bg=COLORS["bg_card"], bd=1, relief="solid", padx=35, pady=30)
        card.pack()

        tk.Label(card, text="User Login", font=FONTS["header"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(pady=(0, 20))

        tk.Label(card, text="Username / Email", font=FONTS["body_bold"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w")
        self.login_user_entry = ttk.Entry(card, width=32)
        self.login_user_entry.pack(pady=(4, 12))

        tk.Label(card, text="Password", font=FONTS["body_bold"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w")
        self.login_pass_entry = ttk.Entry(card, width=32, show="*")
        self.login_pass_entry.pack(pady=(4, 20))
        self.login_pass_entry.bind("<Return>", lambda _e: self._do_login())

        ctk.CTkButton(card, text="Login", width=230, height=36, font=("Segoe UI", 13, "bold"),
                      command=self._do_login).pack()

        links_frame = tk.Frame(card, bg=COLORS["bg_card"])
        links_frame.pack(fill="x", pady=(15, 0))

        tk.Button(links_frame, text="Forgot Password?", font=FONTS["small"],
                  bg=COLORS["bg_card"], fg=COLORS["text_muted"], bd=0, cursor="hand2",
                  command=self.show_forgot_password).pack(side="left")
        tk.Button(links_frame, text="Create Account", font=FONTS["small"],
                  bg=COLORS["bg_card"], fg=COLORS["primary"], bd=0, cursor="hand2",
                  command=self.show_register).pack(side="right")

        tk.Button(card, text="← Back", font=FONTS["small"],
                  bg=COLORS["bg_card"], fg=COLORS["secondary"], bd=0, cursor="hand2",
                  command=self.show_welcome).pack(pady=(15, 0))

    def _do_login(self):
        user_input = self.login_user_entry.get().strip()
        pwd = self.login_pass_entry.get()

        if not user_input or not pwd:
            messagebox.showwarning("Validation Error", "Please provide both username and password.")
            return

        conn = get_db_connection()
        try:
            locked, lock_msg = check_login_lockout(conn, "User", user_input)
            if locked:
                messagebox.showerror("Account Locked", lock_msg)
                return

            cur = conn.cursor()
            cur.execute(
                """SELECT user_id, full_name, email, phone_number, username, password_hash, account_status
                   FROM users WHERE username = ? OR email = ?;""",
                (user_input, user_input)
            )
            row = cur.fetchone()

            if not row or not verify_password(pwd, row["password_hash"]):
                try:
                    max_att = int(get_setting("max_login_attempts", "5") or 5)
                    lock_m = int(get_setting("lockout_minutes", "5") or 5)
                except ValueError:
                    max_att, lock_m = 5, 5
                msg = record_failed_login(conn, "User", user_input, max_att, lock_m)
                messagebox.showerror("Error", msg)
                return

            if row["account_status"] != "Active":
                messagebox.showerror("Account Suspended",
                                     f"Your account status is: {row['account_status']}. Contact Admin.")
                return

            clear_login_attempts(conn, "User", user_input)
            upgrade_legacy_password_if_needed(conn, "users", "user_id", row["user_id"], pwd, row["password_hash"])
            self.current_user = dict(row)
        finally:
            conn.close()

        self.inactivity.start()
        self.show_dashboard()

    # =========================================================================
    # 4. FORGOT PASSWORD / RESET PASSWORD PAGE
    # =========================================================================
    def show_forgot_password(self):
        self.clear_container()
        create_header(self.container, "ParkSlot", "Forgot Password / Reset Password")

        main_frame = tk.Frame(self.container, bg=COLORS["bg_main"], pady=30)
        main_frame.pack(expand=True)

        card = tk.Frame(main_frame, bg=COLORS["bg_card"], bd=1, relief="solid", padx=30, pady=25)
        card.pack()

        tk.Label(card, text="Reset Password", font=FONTS["header"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(pady=(0, 15))

        tk.Label(card, text="Registered Email Address:", font=FONTS["body_bold"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w")
        email_entry = ttk.Entry(card, width=30)
        email_entry.pack(pady=(4, 10))

        verify_status = tk.Label(card, text="", font=FONTS["small"],
                                 bg=COLORS["bg_card"], fg=COLORS["text_muted"])
        verify_status.pack(anchor="w", pady=(0, 5))

        pass_frame = tk.Frame(card, bg=COLORS["bg_card"])
        tk.Label(pass_frame, text="New Password:", font=FONTS["body_bold"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w")
        new_pass = ttk.Entry(pass_frame, width=30, show="*")
        new_pass.pack(pady=(4, 10))

        tk.Label(pass_frame, text="Confirm New Password:", font=FONTS["body_bold"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w")
        confirm_pass = ttk.Entry(pass_frame, width=30, show="*")
        confirm_pass.pack(pady=(4, 10))

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.pack(pady=(15, 0))
        self._fp_verified_email = None

        def _verify_account():
            em = email_entry.get().strip()
            if not em:
                messagebox.showwarning("Validation Error", "Please enter your registered email address.")
                return
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("SELECT user_id FROM users WHERE email = ?;", (em,))
            row = cur.fetchone()
            conn.close()
            if not row:
                verify_status.config(text="✗ Email not found in our records.", fg=COLORS["danger"])
                self._fp_verified_email = None
                pass_frame.pack_forget()
            else:
                verify_status.config(text="✓ Account verified. Enter your new password below.", fg=COLORS["success"])
                self._fp_verified_email = em
                pass_frame.pack(fill="x", pady=(5, 0))

        def _reset_password():
            if not self._fp_verified_email:
                messagebox.showwarning("Verify First", "Please verify your account email first.")
                return
            np = new_pass.get()
            cp = confirm_pass.get()
            ok_pwd, pwd_msg = validate_password_strength(np)
            if not ok_pwd:
                messagebox.showwarning("Validation Error", pwd_msg)
                return
            if np != cp:
                messagebox.showerror("Error", "Passwords do not match.")
                return
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("UPDATE users SET password_hash = ? WHERE email = ?;",
                        (hash_password(np), self._fp_verified_email))
            conn.commit()
            conn.close()
            messagebox.showinfo("Success", "Password updated successfully! Please login.")
            self.show_login()

        tk.Button(btn_row, text="Verify Account", font=FONTS["body_bold"], bg=COLORS["warning"], fg="#FFFFFF",
                  pady=5, padx=12, bd=0, cursor="hand2", command=_verify_account).pack(side="left", padx=5)
        tk.Button(btn_row, text="Reset Password", font=FONTS["body_bold"], bg=COLORS["primary"], fg="#FFFFFF",
                  pady=5, padx=15, bd=0, cursor="hand2", command=_reset_password).pack(side="left", padx=5)
        tk.Button(btn_row, text="Back to Login", font=FONTS["body"], bg=COLORS["secondary"], fg="#FFFFFF",
                  pady=5, padx=10, bd=0, cursor="hand2", command=self.show_login).pack(side="left", padx=5)

    # =========================================================================
    # 5. USER DASHBOARD
    # =========================================================================
    def show_dashboard(self):
        release_expired_reservations()
        detect_and_log_overstays()

        content = self._nav_shell("dashboard")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=22, pady=18)
        main_area.pack(fill="both", expand=True)

        conn = get_db_connection()
        cur = conn.cursor()
        uid = self.current_user["user_id"]
        cur.execute("SELECT COUNT(*) FROM vehicles WHERE user_id = ?;", (uid,))
        reg_vehicles = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM parking_slots WHERE current_status = 'Available';")
        avail_slots = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM bookings WHERE user_id = ?;", (uid,))
        total_bookings = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM bookings WHERE user_id = ? AND booking_status IN ('Confirmed', 'Checked-in');", (uid,))
        active_bookings = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM waitlist WHERE user_id = ? AND queue_status IN ('Waiting', 'Notified');", (uid,))
        wl_count = cur.fetchone()[0]
        conn.close()

        stats_frame = tk.Frame(main_area, bg=COLORS["bg_main"])
        stats_frame.pack(fill="x", pady=(0, 16))

        for title, val, color in [
            ("Registered Vehicles", reg_vehicles, COLORS["primary"]),
            ("Available Slots", avail_slots, COLORS["success"]),
            ("Total Bookings", total_bookings, COLORS["secondary"]),
            ("Active Bookings", active_bookings, COLORS["warning"]),
            ("Waiting List", wl_count, "#7C3AED"),
        ]:
            box = tk.Frame(stats_frame, bg=COLORS["bg_card"], bd=1, relief="solid", padx=14, pady=12)
            box.pack(side="left", fill="both", expand=True, padx=5)
            tk.Label(box, text=title, font=FONTS["small"], bg=COLORS["bg_card"], fg=COLORS["text_muted"]).pack()
            tk.Label(box, text=str(val), font=FONTS["stat_num"], bg=COLORS["bg_card"], fg=color).pack()

        # Smart Recommendations Strip
        rec_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=18, pady=14)
        rec_card.pack(fill="x", pady=(0, 16))
        tk.Label(rec_card, text="✨ Smart Parking Recommendations (Best Available Slots Right Now)",
                 font=FONTS["subtitle"], bg=COLORS["bg_card"], fg=COLORS["primary"]).pack(anchor="w", pady=(0, 8))

        recs = recommend_smart_slots(limit=3)
        if recs:
            rec_row = tk.Frame(rec_card, bg=COLORS["bg_card"])
            rec_row.pack(fill="x")
            for r in recs:
                rbox = tk.Frame(rec_row, bg="#EFF6FF", bd=1, relief="solid", padx=12, pady=10)
                rbox.pack(side="left", fill="both", expand=True, padx=5)
                tk.Label(rbox, text=f"{r['facility_name']} — Slot {r['slot_number']}",
                         font=FONTS["body_bold"], bg="#EFF6FF", fg=COLORS["text_dark"]).pack(anchor="w")
                tk.Label(rbox, text=f"{r['location']} • {r['vehicle_type']} • ₹{r['rate_per_hour']:.0f}/hr",
                         font=FONTS["small"], bg="#EFF6FF", fg=COLORS["text_muted"]).pack(anchor="w", pady=(2, 6))
                ctk.CTkButton(
                    rbox, text="Book Recommended", height=28, width=135,
                    command=lambda s=r: self.show_booking({
                        "slot_id": s["slot_id"], "facility_name": s["facility_name"],
                        "location": s["location"], "slot_number": s["slot_number"],
                        "vehicle_type": s["vehicle_type"], "rate": s["rate_per_hour"]
                    })
                ).pack(anchor="w")
        else:
            tk.Label(rec_card, text="All slots are currently full. You can join the Waiting List from Find Parking.",
                     font=FONTS["body"], bg=COLORS["bg_card"], fg=COLORS["warning"]).pack(anchor="w")

        # Quick Actions
        menu_frame = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=20, pady=16)
        menu_frame.pack(fill="both", expand=True)
        tk.Label(menu_frame, text="Quick Actions", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w", pady=(0, 10))

        btn_grid = tk.Frame(menu_frame, bg=COLORS["bg_card"])
        btn_grid.pack(expand=True)
        actions = [
            ("🅿️ Find Parking", "Search & filter live slots", self.show_available_slots),
            ("🗺️ Live Parking Map", "Visual bay availability grid", self.show_parking_map),
            ("📅 My Bookings & QR", "View QR passes & cancel", self.show_my_bookings),
            ("💳 Fee & PDF Receipts", "Download official PDF receipts", self.show_fee_details),
            ("🚗 My Vehicles", "Add or update vehicles", self.show_vehicles),
            ("⏳ Waiting List", "Join or manage slot queue", self.show_waitlist),
        ]
        for i, (bt, desc, cmd) in enumerate(actions):
            item_box = tk.Frame(btn_grid, bg="#F8FAFC", bd=1, relief="solid", padx=14, pady=10, width=250, height=78)
            item_box.grid(row=i // 3, column=i % 3, padx=8, pady=8)
            item_box.pack_propagate(False)
            ctk.CTkButton(item_box, text=bt, height=30, command=cmd).pack(fill="x")
            tk.Label(item_box, text=desc, font=FONTS["small"], bg="#F8FAFC", fg=COLORS["text_muted"]).pack(pady=(4, 0))

    def logout(self):
        if messagebox.askyesno("Logout", "Are you sure you want to log out?"):
            self.inactivity.stop()
            self.current_user = None
            self.show_welcome()

    # =========================================================================
    # 6. MY PROFILE PAGE
    # =========================================================================
    def show_profile(self):
        content = self._nav_shell("profile")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=20)
        main_area.pack(expand=True)

        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=30, pady=25)
        card.pack()

        tk.Label(card, text="Profile Information", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).grid(row=0, column=0, columnspan=2, pady=(0, 15))

        tk.Label(card, text="User ID:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=1, column=0, sticky="w", pady=6)
        tk.Label(card, text=f"#{self.current_user['user_id']}", font=FONTS["body"],
                 bg=COLORS["bg_card"], fg=COLORS["text_muted"]).grid(row=1, column=1, sticky="w", pady=6)

        tk.Label(card, text="Full Name:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=2, column=0, sticky="w", pady=6)
        entry_name = ttk.Entry(card, width=28)
        entry_name.grid(row=2, column=1, pady=6)
        entry_name.insert(0, self.current_user["full_name"])

        tk.Label(card, text="Email:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=3, column=0, sticky="w", pady=6)
        entry_email = ttk.Entry(card, width=28)
        entry_email.grid(row=3, column=1, pady=6)
        entry_email.insert(0, self.current_user["email"])

        tk.Label(card, text="Phone Number:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=4, column=0, sticky="w", pady=6)
        entry_phone = ttk.Entry(card, width=28)
        entry_phone.grid(row=4, column=1, pady=6)
        entry_phone.insert(0, self.current_user["phone_number"])

        tk.Label(card, text="Username:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=5, column=0, sticky="w", pady=6)
        entry_user = ttk.Entry(card, width=28)
        entry_user.grid(row=5, column=1, pady=6)
        entry_user.insert(0, self.current_user["username"])
        entry_user.config(state="disabled")

        def _update_profile():
            fn = entry_name.get().strip()
            em = entry_email.get().strip()
            ph = entry_phone.get().strip()
            if not fn or not validate_email(em) or not validate_phone(ph):
                messagebox.showwarning("Validation Error", "Valid Full Name, Email, and Phone are required.")
                return
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("UPDATE users SET full_name = ?, email = ?, phone_number = ? WHERE user_id = ?;",
                        (fn, em, ph, self.current_user["user_id"]))
            conn.commit()
            conn.close()
            self.current_user["full_name"] = fn
            self.current_user["email"] = em
            self.current_user["phone_number"] = ph
            messagebox.showinfo("Success", "Profile updated successfully!")
            self.show_profile()

        def _show_change_password():
            win = tk.Toplevel(self)
            win.title("Change Password")
            win.geometry("360x260")
            win.resizable(False, False)
            win.grab_set()
            win.configure(bg=COLORS["bg_main"])

            tk.Label(win, text="Change Password", font=FONTS["header"],
                     bg=COLORS["bg_main"], fg=COLORS["text_dark"]).pack(pady=(20, 10))
            frm = tk.Frame(win, bg=COLORS["bg_main"])
            frm.pack(padx=20, fill="x")

            tk.Label(frm, text="Current Password:", font=FONTS["body_bold"], bg=COLORS["bg_main"]).grid(row=0, column=0, sticky="w", pady=5)
            cur_pass = ttk.Entry(frm, width=20, show="*")
            cur_pass.grid(row=0, column=1, pady=5)

            tk.Label(frm, text="New Password:", font=FONTS["body_bold"], bg=COLORS["bg_main"]).grid(row=1, column=0, sticky="w", pady=5)
            new_pass = ttk.Entry(frm, width=20, show="*")
            new_pass.grid(row=1, column=1, pady=5)

            tk.Label(frm, text="Confirm Password:", font=FONTS["body_bold"], bg=COLORS["bg_main"]).grid(row=2, column=0, sticky="w", pady=5)
            conf_pass = ttk.Entry(frm, width=20, show="*")
            conf_pass.grid(row=2, column=1, pady=5)

            def _do_change():
                cp, np, cf = cur_pass.get(), new_pass.get(), conf_pass.get()
                if not cp or not np or not cf:
                    messagebox.showwarning("Error", "All fields required.", parent=win)
                    return
                ok_p, p_msg = validate_password_strength(np)
                if not ok_p:
                    messagebox.showerror("Error", p_msg, parent=win)
                    return
                conn = get_db_connection()
                cur_c = conn.cursor()
                cur_c.execute("SELECT password_hash FROM users WHERE user_id = ?;", (self.current_user["user_id"],))
                r = cur_c.fetchone()
                if not verify_password(cp, r["password_hash"]):
                    conn.close()
                    messagebox.showerror("Error", "Current password is incorrect.", parent=win)
                    return
                if np != cf:
                    conn.close()
                    messagebox.showerror("Error", "New passwords do not match.", parent=win)
                    return
                cur_c.execute("UPDATE users SET password_hash = ? WHERE user_id = ?;",
                              (hash_password(np), self.current_user["user_id"]))
                conn.commit()
                conn.close()
                messagebox.showinfo("Success", "Password changed successfully!", parent=win)
                win.destroy()

            ctk.CTkButton(win, text="Change Password", command=_do_change).pack(pady=(15, 0))

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.grid(row=6, column=0, columnspan=2, pady=(20, 0))
        ctk.CTkButton(btn_row, text="Update Profile", width=130, command=_update_profile).pack(side="left", padx=5)
        ctk.CTkButton(btn_row, text="Change Password", width=140, fg_color="#D97706", hover_color="#B45309",
                      command=_show_change_password).pack(side="left", padx=5)
        ctk.CTkButton(btn_row, text="Back", width=90, fg_color="#475569",
                      command=self.show_dashboard).pack(side="left", padx=5)

    # =========================================================================
    # 7. VEHICLE MANAGEMENT PAGE
    # =========================================================================
    def show_vehicles(self):
        content = self._nav_shell("vehicles")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        form_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        form_card.pack(fill="x", pady=(0, 15))

        tk.Label(form_card, text="Add Vehicle", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))

        tk.Label(form_card, text="Vehicle Number:*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=1, column=0, sticky="w", padx=5, pady=4)
        entry_reg = ttk.Entry(form_card, width=18)
        entry_reg.grid(row=1, column=1, sticky="w", padx=5, pady=4)

        tk.Label(form_card, text="Vehicle Type:*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=1, column=2, sticky="w", padx=5, pady=4)
        combo_type = ttk.Combobox(form_card, values=["Car", "Bike", "Other"], state="readonly", width=15)
        combo_type.current(0)
        combo_type.grid(row=1, column=3, sticky="w", padx=5, pady=4)

        tk.Label(form_card, text="Vehicle Model:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=2, column=0, sticky="w", padx=5, pady=4)
        entry_model = ttk.Entry(form_card, width=18)
        entry_model.grid(row=2, column=1, sticky="w", padx=5, pady=4)

        tk.Label(form_card, text="Vehicle Colour:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=2, column=2, sticky="w", padx=5, pady=4)
        entry_colour = ttk.Entry(form_card, width=18)
        entry_colour.grid(row=2, column=3, sticky="w", padx=5, pady=4)

        btn_box = tk.Frame(form_card, bg=COLORS["bg_card"])
        btn_box.grid(row=3, column=0, columnspan=4, sticky="e", pady=(10, 0))

        table_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        table_card.pack(fill="both", expand=True)
        tk.Label(table_card, text="Registered Vehicles", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).pack(anchor="w", pady=(0, 8))

        columns = ("id", "reg", "type", "model", "colour", "created")
        tree = ttk.Treeview(table_card, columns=columns, show="headings", height=8)
        for col, txt, w in [("id", "Vehicle ID", 80), ("reg", "Vehicle Number", 150),
                            ("type", "Type", 80), ("model", "Model", 140),
                            ("colour", "Colour", 100), ("created", "Added On", 150)]:
            tree.heading(col, text=txt)
            tree.column(col, width=w, anchor="center")
        tree.pack(fill="both", expand=True)

        def load_vehicles():
            for row in tree.get_children():
                tree.delete(row)
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(
                """SELECT vehicle_id, registration_number, vehicle_type, model, colour, created_at
                   FROM vehicles WHERE user_id = ? ORDER BY vehicle_id DESC;""",
                (self.current_user["user_id"],)
            )
            for r in cur.fetchall():
                tree.insert("", "end", values=tuple(r))
            conn.close()

        def clear_form():
            entry_reg.delete(0, tk.END)
            entry_model.delete(0, tk.END)
            entry_colour.delete(0, tk.END)
            combo_type.current(0)

        def add_vehicle():
            reg = entry_reg.get().strip().upper()
            vtype = combo_type.get()
            model = entry_model.get().strip()
            colour = entry_colour.get().strip()
            if not validate_vehicle_plate(reg):
                messagebox.showwarning("Validation Error", "Enter a valid Vehicle Registration Number (e.g. KL-01-AB-1234).")
                return
            conn = get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute(
                    "INSERT INTO vehicles (user_id, registration_number, vehicle_type, model, colour) VALUES (?, ?, ?, ?, ?);",
                    (self.current_user["user_id"], reg, vtype, model, colour)
                )
                conn.commit()
                messagebox.showinfo("Success", f"Vehicle {reg} registered successfully!")
                clear_form()
                load_vehicles()
            except Exception as e:
                messagebox.showerror("Error", f"Failed to add vehicle: {e}")
            finally:
                conn.close()

        def update_vehicle():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Vehicle", "Please select a vehicle to update.")
                return
            vals = tree.item(sel[0])["values"]
            v_id, v_reg = vals[0], vals[1]

            win = tk.Toplevel(self)
            win.title(f"Update Vehicle — {v_reg}")
            win.geometry("360x230")
            win.resizable(False, False)
            win.grab_set()
            win.configure(bg=COLORS["bg_main"])

            tk.Label(win, text=f"Update Vehicle: {v_reg}", font=FONTS["header"], bg=COLORS["bg_main"]).pack(pady=(15, 10))
            frm = tk.Frame(win, bg=COLORS["bg_main"])
            frm.pack(padx=20, fill="x")

            tk.Label(frm, text="Vehicle Model:", font=FONTS["body_bold"], bg=COLORS["bg_main"]).grid(row=0, column=0, sticky="w", pady=5)
            upd_model = ttk.Entry(frm, width=20)
            upd_model.insert(0, vals[3])
            upd_model.grid(row=0, column=1, pady=5)

            tk.Label(frm, text="Vehicle Colour:", font=FONTS["body_bold"], bg=COLORS["bg_main"]).grid(row=1, column=0, sticky="w", pady=5)
            upd_colour = ttk.Entry(frm, width=20)
            upd_colour.insert(0, vals[4])
            upd_colour.grid(row=1, column=1, pady=5)

            tk.Label(frm, text="Vehicle Type:", font=FONTS["body_bold"], bg=COLORS["bg_main"]).grid(row=2, column=0, sticky="w", pady=5)
            upd_type = ttk.Combobox(frm, values=["Car", "Bike", "Other"], state="readonly", width=18)
            upd_type.set(vals[2])
            upd_type.grid(row=2, column=1, pady=5)

            def _do_update():
                conn = get_db_connection()
                cur = conn.cursor()
                cur.execute("UPDATE vehicles SET model = ?, colour = ?, vehicle_type = ? WHERE vehicle_id = ?;",
                            (upd_model.get().strip(), upd_colour.get().strip(), upd_type.get(), v_id))
                conn.commit()
                conn.close()
                messagebox.showinfo("Success", f"Vehicle {v_reg} updated.", parent=win)
                win.destroy()
                load_vehicles()

            ctk.CTkButton(win, text="Save Changes", command=_do_update).pack(pady=(12, 0))

        def delete_vehicle():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Vehicle", "Please select a vehicle to delete.")
                return
            v_id, v_reg = tree.item(sel[0])["values"][0], tree.item(sel[0])["values"][1]
            if messagebox.askyesno("Confirm Delete", f"Delete vehicle {v_reg}?"):
                conn = get_db_connection()
                cur = conn.cursor()
                try:
                    cur.execute("DELETE FROM vehicles WHERE vehicle_id = ? AND user_id = ?;",
                                (v_id, self.current_user["user_id"]))
                    conn.commit()
                    load_vehicles()
                except Exception as e:
                    messagebox.showerror("Cannot Delete", f"Vehicle has existing bookings: {e}")
                finally:
                    conn.close()

        ctk.CTkButton(btn_box, text="+ Add Vehicle", width=130, command=add_vehicle).pack(side="left", padx=5)
        ctk.CTkButton(btn_box, text="Clear", width=90, fg_color="#D97706", command=clear_form).pack(side="left", padx=5)

        action_row = tk.Frame(table_card, bg=COLORS["bg_card"])
        action_row.pack(fill="x", pady=(10, 0))
        ctk.CTkButton(action_row, text="✏ Update Selected", width=140, command=update_vehicle).pack(side="left", padx=(0, 8))
        ctk.CTkButton(action_row, text="🗑 Delete Selected", width=140, fg_color="#DC2626", hover_color="#B91C1C",
                      command=delete_vehicle).pack(side="left")

        load_vehicles()

    # =========================================================================
    # 8. AVAILABLE PARKING SLOTS PAGE (+ SMART RECOMMEND + WAITLIST)
    # =========================================================================
    def show_available_slots(self):
        release_expired_reservations()
        content = self._nav_shell("find")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        filter_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=10)
        filter_card.pack(fill="x", pady=(0, 12))

        tk.Label(filter_card, text="Location:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).pack(side="left", padx=(0, 4))
        entry_loc = ttk.Entry(filter_card, width=14)
        entry_loc.pack(side="left", padx=4)

        tk.Label(filter_card, text="Facility:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).pack(side="left", padx=(8, 4))
        entry_facility = ttk.Entry(filter_card, width=14)
        entry_facility.pack(side="left", padx=4)

        tk.Label(filter_card, text="Vehicle Type:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).pack(side="left", padx=(8, 4))
        combo_vtype = ttk.Combobox(filter_card, values=["All", "Car", "Bike", "Other"], state="readonly", width=9)
        combo_vtype.current(0)
        combo_vtype.pack(side="left", padx=4)

        table_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        table_card.pack(fill="both", expand=True)

        cols = ("slot_id", "facility", "location", "slot_num", "v_type", "floor", "rate", "status")
        tree = ttk.Treeview(table_card, columns=cols, show="headings", height=10)
        for c, h, w in [
            ("slot_id", "Slot ID", 55), ("facility", "Facility Name", 180),
            ("location", "Location", 150), ("slot_num", "Slot", 80),
            ("v_type", "Type", 70), ("floor", "Floor / Zone", 100),
            ("rate", "Rate/Hr (₹)", 85), ("status", "Status", 95),
        ]:
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="center" if c not in ("facility", "location") else "w")
        tree.pack(fill="both", expand=True)

        def search_slots():
            for r in tree.get_children():
                tree.delete(r)
            loc_f = entry_loc.get().strip()
            fac_f = entry_facility.get().strip()
            vt_f = combo_vtype.get()

            query = """
                SELECT ps.slot_id, pf.name, pf.location, ps.slot_number, ps.vehicle_type, ps.floor_zone,
                       COALESCE(pr.rate_per_hour, 30.0) AS rate, ps.current_status
                FROM parking_slots ps
                JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
                LEFT JOIN parking_rates pr ON (ps.facility_id = pr.facility_id AND ps.vehicle_type = pr.vehicle_type)
                WHERE ps.current_status != 'Inactive'
            """
            params = []
            if loc_f:
                query += " AND pf.location LIKE ?"
                params.append(f"%{loc_f}%")
            if fac_f:
                query += " AND pf.name LIKE ?"
                params.append(f"%{fac_f}%")
            if vt_f != "All":
                query += " AND ps.vehicle_type = ?"
                params.append(vt_f)
            query += " ORDER BY CASE ps.current_status WHEN 'Available' THEN 0 ELSE 1 END, pf.name, ps.slot_number;"

            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(query, params)
            for row in cur.fetchall():
                tree.insert("", "end", values=tuple(row))
            conn.close()

        def smart_recommend():
            recs = recommend_smart_slots(combo_vtype.get(), entry_loc.get().strip(), limit=1)
            if not recs:
                messagebox.showinfo("No Slots Available",
                                    "No available slots match right now. Click 'Join Waiting List' to be notified when one opens!")
                return
            r = recs[0]
            if messagebox.askyesno(
                "Smart Recommendation",
                f"Best Available Match:\n\n"
                f"Facility: {r['facility_name']}\n"
                f"Location: {r['location']}\n"
                f"Slot: {r['slot_number']} ({r['vehicle_type']}, {r['floor_zone']})\n"
                f"Rate: ₹{r['rate_per_hour']:.2f}/hr\n\n"
                f"Proceed to book this slot?"
            ):
                self.show_booking({
                    "slot_id": r["slot_id"], "facility_name": r["facility_name"],
                    "location": r["location"], "slot_number": r["slot_number"],
                    "vehicle_type": r["vehicle_type"], "rate": r["rate_per_hour"]
                })

        def view_details():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Slot", "Please select a slot to view details.")
                return
            item = tree.item(sel[0])["values"]
            messagebox.showinfo("Slot Details",
                                f"Slot ID: {item[0]}\nFacility: {item[1]}\nLocation: {item[2]}\n"
                                f"Slot: {item[3]}\nType: {item[4]}\nZone: {item[5]}\nRate: ₹{item[6]}/hr\nStatus: {item[7]}")

        def book_now():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Slot", "Please select a parking slot to book.")
                return
            item = tree.item(sel[0])["values"]
            if item[7] != "Available":
                messagebox.showerror("Unavailable", f"Slot {item[3]} is {item[7]}. Select an Available slot or join the Waiting List.")
                return
            self.show_booking({
                "slot_id": item[0], "facility_name": item[1], "location": item[2],
                "slot_number": item[3], "vehicle_type": item[4], "rate": item[6]
            })

        ctk.CTkButton(filter_card, text="🔍 Search", width=95, height=30, command=search_slots).pack(side="left", padx=6)
        ctk.CTkButton(filter_card, text="✨ Smart Pick", width=110, height=30, fg_color="#7C3AED", hover_color="#6D28D9",
                      command=smart_recommend).pack(side="left", padx=4)
        ctk.CTkButton(filter_card, text="Reset", width=70, height=30, fg_color="#475569",
                      command=lambda: [entry_loc.delete(0, tk.END), entry_facility.delete(0, tk.END),
                                       combo_vtype.current(0), search_slots()]).pack(side="left", padx=4)

        btn_row = tk.Frame(table_card, bg=COLORS["bg_card"])
        btn_row.pack(fill="x", pady=(12, 0))
        ctk.CTkButton(btn_row, text="🔎 View Details", width=120, command=view_details).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="🅿️ Book Now", width=120, fg_color="#16A34A", hover_color="#15803D",
                      command=book_now).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="⏳ Join Waiting List", width=145, fg_color="#D97706", hover_color="#B45309",
                      command=self.show_waitlist).pack(side="left")

        search_slots()

    # =========================================================================
    # 8B. VISUAL PARKING MAP
    # =========================================================================
    def show_parking_map(self):
        content = self._nav_shell("map")

        def on_slot_click(slot, _refresh):
            if slot["current_status"] == "Available":
                if messagebox.askyesno("Book Slot", f"Book Slot {slot['slot_number']} ({slot['vehicle_type']}) at {slot['facility_name']} for ₹{slot['rate']:.0f}/hr?"):
                    self.show_booking({
                        "slot_id": slot["slot_id"], "facility_name": slot["facility_name"],
                        "location": slot["location"], "slot_number": slot["slot_number"],
                        "vehicle_type": slot["vehicle_type"], "rate": slot["rate"]
                    })
            else:
                messagebox.showinfo("Slot Status", f"Slot {slot['slot_number']} is currently {slot['current_status']}.")

        ParkingMapFrame(content, owner_id=None, on_slot_click=on_slot_click, dark_mode=False).pack(fill="both", expand=True)

    # =========================================================================
    # 9. SLOT BOOKING PAGE (+ QR GENERATION + NOTIFICATION)
    # =========================================================================
    def show_booking(self, slot_data):
        content = self._nav_shell("find")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=20)
        main_area.pack(expand=True)

        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=30, pady=20)
        card.pack()

        tk.Label(card, text="Confirm Reservation Details", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).grid(row=0, column=0, columnspan=2, pady=(0, 15))

        info_txt = (f"Facility: {slot_data['facility_name']}  |  Location: {slot_data['location']}\n"
                    f"Slot: {slot_data['slot_number']}  |  Type: {slot_data['vehicle_type']}  |  "
                    f"Rate: ₹{slot_data['rate']}/hr")
        tk.Label(card, text=info_txt, font=FONTS["body"], bg="#EFF6FF", fg=COLORS["primary"],
                 relief="groove", padx=10, pady=8).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 15))

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT vehicle_id, registration_number, vehicle_type FROM vehicles WHERE user_id = ?;",
                    (self.current_user["user_id"],))
        vehicles = cur.fetchall()
        conn.close()

        if not vehicles:
            messagebox.showwarning("No Vehicles Registered", "Please add a vehicle before booking a slot.")
            self.show_vehicles()
            return

        veh_options = [f"{v['registration_number']} ({v['vehicle_type']})" for v in vehicles]
        veh_map = {f"{v['registration_number']} ({v['vehicle_type']})": v["vehicle_id"] for v in vehicles}

        tk.Label(card, text="Vehicle Number:*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=2, column=0, sticky="w", pady=6)
        combo_v = ttk.Combobox(card, values=veh_options, state="readonly", width=25)
        combo_v.current(0)
        combo_v.grid(row=2, column=1, pady=6)

        today_str = datetime.date.today().strftime("%Y-%m-%d")
        tk.Label(card, text="Booking Date (YYYY-MM-DD):*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=3, column=0, sticky="w", pady=6)
        entry_date = ttk.Entry(card, width=27)
        entry_date.insert(0, today_str)
        entry_date.grid(row=3, column=1, pady=6)

        now_time = datetime.datetime.now().strftime("%H:%M")
        later_time = (datetime.datetime.now() + datetime.timedelta(hours=2)).strftime("%H:%M")

        tk.Label(card, text="Start Time (HH:MM):*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=4, column=0, sticky="w", pady=6)
        entry_start = ttk.Entry(card, width=27)
        entry_start.insert(0, now_time)
        entry_start.grid(row=4, column=1, pady=6)

        tk.Label(card, text="End Time (HH:MM):*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=5, column=0, sticky="w", pady=6)
        entry_end = ttk.Entry(card, width=27)
        entry_end.insert(0, later_time)
        entry_end.grid(row=5, column=1, pady=6)

        lbl_est = tk.Label(card, text=f"Estimated Parking Fee: ₹{2 * float(slot_data['rate']):.2f} (2.0 hrs)",
                           font=FONTS["body_bold"], bg=COLORS["bg_card"], fg=COLORS["success"])
        lbl_est.grid(row=6, column=0, columnspan=2, pady=10)

        def calc_est(*_args):
            try:
                t1 = datetime.datetime.strptime(entry_start.get().strip(), "%H:%M")
                t2 = datetime.datetime.strptime(entry_end.get().strip(), "%H:%M")
                diff = (t2 - t1).total_seconds() / 3600.0
                if diff > 0:
                    hrs = max(1.0, round(diff, 1))
                    lbl_est.config(text=f"Estimated Duration: {hrs:.1f} hrs  |  Estimated Fee: ₹{hrs * float(slot_data['rate']):.2f}",
                                   fg=COLORS["success"])
                else:
                    lbl_est.config(text="End time must be after start time", fg=COLORS["danger"])
            except Exception:
                pass

        entry_start.bind("<KeyRelease>", calc_est)
        entry_end.bind("<KeyRelease>", calc_est)

        def confirm_booking():
            sel_veh = combo_v.get()
            b_date = entry_date.get().strip()
            s_time = entry_start.get().strip()
            e_time = entry_end.get().strip()

            try:
                datetime.datetime.strptime(b_date, "%Y-%m-%d")
                t1 = datetime.datetime.strptime(s_time, "%H:%M")
                t2 = datetime.datetime.strptime(e_time, "%H:%M")
                if t2 <= t1:
                    messagebox.showerror("Error", "End time must be strictly after start time.")
                    return
            except ValueError:
                messagebox.showerror("Error", "Invalid date (YYYY-MM-DD) or time (HH:MM) format.")
                return

            veh_id = veh_map[sel_veh]
            veh_reg = sel_veh.split(" (")[0]

            conn = get_db_connection()
            cur = conn.cursor()
            try:
                cur.execute("SELECT current_status FROM parking_slots WHERE slot_id = ?;", (slot_data["slot_id"],))
                srow = cur.fetchone()
                if not srow or srow["current_status"] != "Available":
                    messagebox.showerror("Unavailable", "This slot is no longer Available.")
                    return

                cur.execute(
                    """SELECT COUNT(*) FROM bookings
                       WHERE slot_id = ? AND booking_date = ?
                         AND booking_status IN ('Confirmed', 'Checked-in')
                         AND NOT (end_time <= ? OR start_time >= ?);""",
                    (slot_data["slot_id"], b_date, s_time, e_time)
                )
                if cur.fetchone()[0] > 0:
                    messagebox.showerror("Conflict", "This slot already has an overlapping reservation.")
                    return

                cur.execute(
                    """INSERT INTO bookings (user_id, vehicle_id, slot_id, booking_date, start_time, end_time, booking_status)
                       VALUES (?, ?, ?, ?, ?, ?, 'Confirmed');""",
                    (self.current_user["user_id"], veh_id, slot_data["slot_id"], b_date, s_time, e_time)
                )
                booking_id = cur.lastrowid
                cur.execute("UPDATE parking_slots SET current_status = 'Reserved' WHERE slot_id = ?;", (slot_data["slot_id"],))
                conn.commit()
            except Exception as e:
                messagebox.showerror("Database Error", str(e))
                return
            finally:
                conn.close()

            token, qr_path = generate_booking_qr(booking_id, self.current_user["user_id"], slot_data["slot_id"])
            hrs = max(1.0, round((t2 - t1).total_seconds() / 3600.0, 1))
            est_fee = hrs * float(slot_data["rate"])

            create_notification(
                "User", self.current_user["user_id"],
                "Booking Confirmed",
                f"Booking #{booking_id} confirmed at {slot_data['facility_name']} (Slot {slot_data['slot_number']}) on {b_date} {s_time}-{e_time}. Est. Fee: ₹{est_fee:.2f}.",
                event_type="success", email_address=self.current_user["email"]
            )
            messagebox.showinfo(
                "Booking Confirmed!",
                f"Booking ID: #{booking_id}\nLocation: {slot_data['location']}\nSlot: {slot_data['slot_number']}\n"
                f"Vehicle: {veh_reg}\nDate & Time: {b_date} ({s_time}-{e_time})\nEstimated Fee: ₹{est_fee:.2f}"
            )
            show_qr_popup(self, booking_id, qr_path, token)
            self.show_my_bookings()

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.grid(row=7, column=0, columnspan=2, pady=(15, 0))
        ctk.CTkButton(btn_row, text="✓ Confirm Booking", width=150, fg_color="#16A34A", hover_color="#15803D",
                      command=confirm_booking).pack(side="left", padx=5)
        ctk.CTkButton(btn_row, text="Cancel", width=95, fg_color="#475569",
                      command=self.show_available_slots).pack(side="left", padx=5)

    # =========================================================================
    # 10. MY BOOKINGS PAGE (+ QR PASS + PDF RECEIPT)
    # =========================================================================
    def show_my_bookings(self):
        content = self._nav_shell("bookings")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        card.pack(fill="both", expand=True)

        cols = ("b_id", "date", "window", "facility", "slot", "vehicle", "status")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=11)
        for c, h, w in [
            ("b_id", "Booking ID", 80), ("date", "Date", 100), ("window", "Time Window", 120),
            ("facility", "Facility", 180), ("slot", "Slot", 80),
            ("vehicle", "Vehicle", 120), ("status", "Status", 100),
        ]:
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="center" if c != "facility" else "w")
        tree.pack(fill="both", expand=True)

        def load_bookings():
            for r in tree.get_children():
                tree.delete(r)
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(
                """SELECT b.booking_id, b.booking_date, (b.start_time || ' - ' || b.end_time),
                          pf.name, ps.slot_number, v.registration_number, b.booking_status
                   FROM bookings b
                   JOIN parking_slots ps ON b.slot_id = ps.slot_id
                   JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
                   JOIN vehicles v ON b.vehicle_id = v.vehicle_id
                   WHERE b.user_id = ? ORDER BY b.booking_id DESC;""",
                (self.current_user["user_id"],)
            )
            for row in cur.fetchall():
                tree.insert("", "end", values=tuple(row))
            conn.close()

        def view_qr():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Booking", "Select a booking to view its QR Pass.")
                return
            b_id = tree.item(sel[0])["values"][0]
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("SELECT slot_id, qr_token FROM bookings WHERE booking_id = ?;", (b_id,))
            row = cur.fetchone()
            conn.close()
            if row:
                token, path = generate_booking_qr(b_id, self.current_user["user_id"], row["slot_id"])
                show_qr_popup(self, b_id, path, token)

        def download_receipt():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Booking", "Select a booking to download its PDF receipt.")
                return
            b_id = tree.item(sel[0])["values"][0]
            save_path = filedialog.asksaveasfilename(
                defaultextension=".pdf",
                filetypes=[("PDF Files", "*.pdf")],
                initialfile=f"ParkSlot_Receipt_B{b_id}.pdf",
            )
            if not save_path:
                return
            pdf_path = generate_pdf_receipt(b_id, save_path)
            messagebox.showinfo("Receipt Downloaded", f"PDF Receipt saved to:\n{pdf_path}")

        def view_details():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Booking", "Please select a booking to view details.")
                return
            b_id = tree.item(sel[0])["values"][0]
            self.show_fee_details(selected_booking_id=b_id)

        def cancel_booking():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Booking", "Please select a booking to cancel.")
                return
            b_id = tree.item(sel[0])["values"][0]
            status = tree.item(sel[0])["values"][6]
            if status != "Confirmed":
                messagebox.showerror("Error", f"Cannot cancel booking with status '{status}'.")
                return
            if not messagebox.askyesno("Cancel Booking", f"Cancel booking #{b_id}?"):
                return
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("SELECT slot_id FROM bookings WHERE booking_id = ?;", (b_id,))
            slot_id = cur.fetchone()[0]
            cur.execute("UPDATE bookings SET booking_status = 'Cancelled', cancellation_reason = 'Cancelled by User' WHERE booking_id = ?;", (b_id,))
            cur.execute("UPDATE parking_slots SET current_status = 'Available' WHERE slot_id = ?;", (slot_id,))
            conn.commit()
            conn.close()

            create_notification("User", self.current_user["user_id"], "Booking Cancelled",
                                f"Booking #{b_id} has been cancelled and the slot was released.",
                                event_type="warning", email_address=self.current_user["email"])
            process_waitlist_for_slot(slot_id)
            messagebox.showinfo("Cancelled", f"Booking #{b_id} has been cancelled.")
            load_bookings()

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.pack(fill="x", pady=(12, 0))
        ctk.CTkButton(btn_row, text="📱 View QR Pass", width=130, command=view_qr).pack(side="left", padx=(0, 6))
        ctk.CTkButton(btn_row, text="📄 PDF Receipt", width=125, fg_color="#16A34A", hover_color="#15803D",
                      command=download_receipt).pack(side="left", padx=(0, 6))
        ctk.CTkButton(btn_row, text="💳 Fee Details", width=120, fg_color="#0EA5E9",
                      command=view_details).pack(side="left", padx=(0, 6))
        ctk.CTkButton(btn_row, text="❌ Cancel Booking", width=130, fg_color="#DC2626", hover_color="#B91C1C",
                      command=cancel_booking).pack(side="left")

        load_bookings()

    # =========================================================================
    # 10B. WAITING LIST MANAGEMENT PAGE
    # =========================================================================
    def show_waitlist(self):
        content = self._nav_shell("waitlist")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        form_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        form_card.pack(fill="x", pady=(0, 12))
        tk.Label(form_card, text="Join Waiting List (When Parking Is Full)", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT facility_id, name FROM parking_facilities ORDER BY name;")
        facs = cur.fetchall()
        cur.execute("SELECT vehicle_id, registration_number, vehicle_type FROM vehicles WHERE user_id = ?;",
                    (self.current_user["user_id"],))
        vehs = cur.fetchall()
        conn.close()

        fac_map = {f["name"]: f["facility_id"] for f in facs}
        veh_map = {f"{v['registration_number']} ({v['vehicle_type']})": (v["vehicle_id"], v["vehicle_type"]) for v in vehs}

        tk.Label(form_card, text="Facility:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=1, column=0, sticky="w", padx=5, pady=4)
        combo_fac = ttk.Combobox(form_card, values=list(fac_map.keys()), state="readonly", width=24)
        if fac_map:
            combo_fac.current(0)
        combo_fac.grid(row=1, column=1, padx=5, pady=4)

        tk.Label(form_card, text="Vehicle:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=1, column=2, sticky="w", padx=5, pady=4)
        combo_veh = ttk.Combobox(form_card, values=list(veh_map.keys()), state="readonly", width=22)
        if veh_map:
            combo_veh.current(0)
        combo_veh.grid(row=1, column=3, padx=5, pady=4)

        tk.Label(form_card, text="Date (YYYY-MM-DD):", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=2, column=0, sticky="w", padx=5, pady=4)
        ent_date = ttk.Entry(form_card, width=26)
        ent_date.insert(0, datetime.date.today().strftime("%Y-%m-%d"))
        ent_date.grid(row=2, column=1, padx=5, pady=4)

        tk.Label(form_card, text="Window (Start - End):", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=2, column=2, sticky="w", padx=5, pady=4)
        time_box = tk.Frame(form_card, bg=COLORS["bg_card"])
        time_box.grid(row=2, column=3, sticky="w", padx=5, pady=4)
        ent_s = ttk.Entry(time_box, width=8)
        ent_s.insert(0, datetime.datetime.now().strftime("%H:%M"))
        ent_s.pack(side="left")
        tk.Label(time_box, text=" to ", bg=COLORS["bg_card"]).pack(side="left")
        ent_e = ttk.Entry(time_box, width=8)
        ent_e.insert(0, (datetime.datetime.now() + datetime.timedelta(hours=2)).strftime("%H:%M"))
        ent_e.pack(side="left")

        table_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        table_card.pack(fill="both", expand=True)

        cols = ("wid", "facility", "vtype", "date", "window", "priority", "status")
        tree = ttk.Treeview(table_card, columns=cols, show="headings", height=8)
        for c, h, w in [("wid", "ID", 50), ("facility", "Facility", 180), ("vtype", "Type", 70),
                        ("date", "Date", 100), ("window", "Window", 120),
                        ("priority", "Priority #", 80), ("status", "Status", 95)]:
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="center" if c != "facility" else "w")
        tree.pack(fill="both", expand=True)

        def load_wl():
            for r in tree.get_children():
                tree.delete(r)
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(
                """SELECT w.waitlist_id, COALESCE(pf.name, 'Any'), w.vehicle_type,
                          COALESCE(w.booking_date, '-'), (w.requested_start || ' - ' || w.requested_end),
                          w.priority_order, w.queue_status
                   FROM waitlist w
                   LEFT JOIN parking_facilities pf ON w.facility_id = pf.facility_id
                   WHERE w.user_id = ?
                   ORDER BY w.waitlist_id DESC;""",
                (self.current_user["user_id"],)
            )
            for r in cur.fetchall():
                tree.insert("", "end", values=tuple(r))
            conn.close()

        def do_join():
            if not fac_map or not veh_map:
                messagebox.showwarning("Missing Info", "Ensure a facility and registered vehicle exist.")
                return
            fac_id = fac_map[combo_fac.get()]
            v_id, v_type = veh_map[combo_veh.get()]
            wid, prio = join_waitlist(self.current_user["user_id"], fac_id, v_id, v_type,
                                      ent_date.get().strip(), ent_s.get().strip(), ent_e.get().strip())
            messagebox.showinfo("Added to Waiting List", f"Waiting List #{wid} created with Priority #{prio}.")
            load_wl()

        def cancel_wl():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select", "Select a waiting list entry to cancel.")
                return
            wid = tree.item(sel[0])["values"][0]
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute("UPDATE waitlist SET queue_status = 'Cancelled' WHERE waitlist_id = ? AND user_id = ?;",
                        (wid, self.current_user["user_id"]))
            conn.commit()
            conn.close()
            load_wl()

        ctk.CTkButton(form_card, text="+ Join Waiting List", width=150, command=do_join).grid(
            row=3, column=3, sticky="e", pady=(8, 0))

        act = tk.Frame(table_card, bg=COLORS["bg_card"])
        act.pack(fill="x", pady=(10, 0))
        ctk.CTkButton(act, text="❌ Cancel Request", width=135, fg_color="#DC2626", hover_color="#B91C1C",
                      command=cancel_wl).pack(side="left")
        ctk.CTkButton(act, text="🔄 Refresh", width=100, fg_color="#475569", command=load_wl).pack(side="left", padx=8)

        load_wl()

    # =========================================================================
    # 11. FEE DETAILS & PDF RECEIPT PAGE
    # =========================================================================
    def show_fee_details(self, selected_booking_id=None):
        content = self._nav_shell("fees")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=20)
        main_area.pack(expand=True)

        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=30, pady=20)
        card.pack()

        tk.Label(card, text="Select Booking for Fee Breakdown & PDF Receipt:", font=FONTS["body_bold"],
                 bg=COLORS["bg_card"]).pack(anchor="w", pady=(0, 5))

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            """SELECT b.booking_id, b.booking_date, ps.slot_number, pf.name
               FROM bookings b
               JOIN parking_slots ps ON b.slot_id = ps.slot_id
               JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
               WHERE b.user_id = ? ORDER BY b.booking_id DESC;""",
            (self.current_user["user_id"],)
        )
        all_b = cur.fetchall()
        conn.close()

        b_map = {f"#{b['booking_id']} - {b['booking_date']} ({b['name']} / {b['slot_number']})": b["booking_id"] for b in all_b}
        combo_b = ttk.Combobox(card, values=list(b_map.keys()), width=54, state="readonly")
        combo_b.pack(pady=(0, 15))

        receipt = tk.Frame(card, bg="#F8FAFC", bd=1, relief="groove", padx=20, pady=15)
        receipt.pack(fill="x", pady=10)
        lbl_desc = tk.Label(receipt, text="Select a booking above to view fee computation.",
                            font=FONTS["body"], bg="#F8FAFC", justify="left")
        lbl_desc.pack(anchor="w")

        def on_select(*_args):
            sel_key = combo_b.get()
            if not sel_key:
                return
            b_id = b_map[sel_key]
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute(
                """SELECT b.booking_id, b.booking_date, b.start_time, b.end_time, b.booking_status,
                          ps.slot_number, pf.name, pf.location,
                          COALESCE(pr.rate_per_hour, 30.0) AS rate,
                          fp.amount, fp.overstay_charge, fp.payment_status, fp.duration_hours
                   FROM bookings b
                   JOIN parking_slots ps ON b.slot_id = ps.slot_id
                   JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
                   LEFT JOIN parking_rates pr ON (ps.facility_id = pr.facility_id AND ps.vehicle_type = pr.vehicle_type)
                   LEFT JOIN parking_sessions s ON b.booking_id = s.booking_id
                   LEFT JOIN fees_payments fp ON s.session_id = fp.session_id
                   WHERE b.booking_id = ?
                   ORDER BY s.session_id DESC LIMIT 1;""",
                (b_id,)
            )
            item = cur.fetchone()
            conn.close()
            if item:
                rate = float(item["rate"])
                try:
                    t1 = datetime.datetime.strptime(item["start_time"], "%H:%M")
                    t2 = datetime.datetime.strptime(item["end_time"], "%H:%M")
                    hrs = max(1.0, round((t2 - t1).total_seconds() / 3600.0, 1))
                except Exception:
                    hrs = float(item["duration_hours"] or 2.0)

                dur_hrs = float(item["duration_hours"]) if item["duration_hours"] is not None else hrs
                overstay_c = float(item["overstay_charge"] or 0.0)
                est_fee = dur_hrs * rate + overstay_c
                final_str = f"₹{item['amount']:.2f}" if item["amount"] is not None else f"₹{est_fee:.2f} (Estimated)"
                pay_status = item["payment_status"] or "Unpaid / Pending"

                lbl_desc.config(text=(
                    f"Booking Ref:       #{item['booking_id']} ({item['booking_status']})\n"
                    f"Facility:          {item['name']} ({item['location']})\n"
                    f"Slot Number:       {item['slot_number']}\n"
                    f"Scheduled Time:    {item['booking_date']} | {item['start_time']} - {item['end_time']}\n"
                    f"{'─' * 48}\n"
                    f"Parking Duration:  {dur_hrs:.1f} Hours\n"
                    f"Rate per Hour:     ₹{rate:.2f}\n"
                    f"Overstay Charge:   ₹{overstay_c:.2f}\n"
                    f"{'─' * 48}\n"
                    f"Total Parking Fee: {final_str}\n"
                    f"Payment Status:    {pay_status}"
                ))

        def download_pdf():
            sel_key = combo_b.get()
            if not sel_key:
                messagebox.showwarning("Select Booking", "Please select a booking first.")
                return
            b_id = b_map[sel_key]
            save_path = filedialog.asksaveasfilename(
                defaultextension=".pdf",
                filetypes=[("PDF Files", "*.pdf")],
                initialfile=f"ParkSlot_Receipt_B{b_id}.pdf",
            )
            if not save_path:
                return
            out = generate_pdf_receipt(b_id, save_path)
            messagebox.showinfo("PDF Saved", f"Official receipt saved to:\n{out}")

        combo_b.bind("<<ComboboxSelected>>", on_select)
        if b_map:
            combo_b.current(0)
            on_select()
        if selected_booking_id and b_map:
            for key, bid in b_map.items():
                if bid == selected_booking_id:
                    combo_b.set(key)
                    on_select()
                    break

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.pack(pady=(15, 0))
        ctk.CTkButton(btn_row, text="📄 Download PDF Receipt", width=180, fg_color="#16A34A", hover_color="#15803D",
                      command=download_pdf).pack(side="left", padx=6)
        ctk.CTkButton(btn_row, text="← Back to Dashboard", width=140, fg_color="#475569",
                      command=self.show_dashboard).pack(side="left", padx=6)

    # =========================================================================
    # 12. IN-APP NOTIFICATIONS PAGE
    # =========================================================================
    def show_notifications(self):
        content = self._nav_shell("notifs")
        render_notifications_panel(content, "User", self.current_user["user_id"], dark_mode=False)


if __name__ == "__main__":
    app = UserApp()
    app.mainloop()
