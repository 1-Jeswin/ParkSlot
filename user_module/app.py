import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
import os
import math
import shutil
import datetime
import customtkinter as ctk
from shared.config import COLORS, FONTS
from shared.storage import init_storage, read_collection, storage_transaction, next_id, now_str, get_setting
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
    create_booking_atomic, cancel_booking_atomic, get_rate_for_slot, get_booking_rate,
    extend_booking_atomic, release_expired_reservations, detect_and_log_overstays,
    recommend_smart_slots, slot_available_for_window, join_waitlist, process_waitlist_for_slot,
    schedule_parking_automation, predict_facility_availability,
)
from shared.map_widget import ParkingMapFrame
from shared.community_service import (
    get_favorites, get_facility_rating, set_favorite, submit_complaint, submit_review,
)
from shared.activity_logger import append_activity, log_activity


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

        init_storage()
        schedule_parking_automation(self)
        self.show_welcome()

    def clear_container(self):
        for widget in self.container.winfo_children():
            widget.destroy()

    def _on_inactivity_logout(self):
        if self.current_user:
            log_activity("User", self.current_user["user_id"], "Session expired")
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
            ("qrcodes",   "🎟 My QR Codes", self.show_my_qr_codes),
            ("favorites", "⭐ Favorites", self.show_favorites),
            ("waitlist",  "⏳ Waiting List", self.show_waitlist),
            ("complaints", "📝 Feedback & Complaints", self.show_feedback),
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

        try:
            with storage_transaction() as tx:
                users = tx.get("users")
                if any(u.get("username", "").lower() == username.lower() or u.get("email", "").lower() == email.lower() for u in users):
                    messagebox.showerror("Error", "Username or email is already registered.")
                    return
                uid = next_id(users, "user_id")
                users.append({
                    "user_id": uid,
                    "full_name": name,
                    "email": email,
                    "phone_number": phone,
                    "username": username,
                    "password_hash": hash_password(pwd),
                    "account_status": "Active",
                    "created_at": now_str(),
                })
                tx.mark_dirty("users")
                append_activity(tx, "User", uid, "Account registered")
                tx.commit()
        except Exception as e:
            messagebox.showerror("Storage Error", str(e))
            return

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

        locked, lock_msg = check_login_lockout("User", user_input)
        if locked:
            messagebox.showerror("Account Locked", lock_msg)
            return

        users = read_collection("users")
        row = next(
            (u for u in users if u.get("username") == user_input or u.get("email") == user_input),
            None
        )

        if not row or not verify_password(pwd, row.get("password_hash", "")):
            try:
                max_att = int(get_setting("max_login_attempts", "5") or 5)
                lock_m = int(get_setting("lockout_minutes", "5") or 5)
            except ValueError:
                max_att, lock_m = 5, 5
            messagebox.showerror("Error", record_failed_login("User", user_input, max_att, lock_m))
            return

        if row.get("account_status") != "Active":
            messagebox.showerror("Account Suspended",
                                 f"Your account status is: {row.get('account_status')}. Contact Admin.")
            return

        clear_login_attempts("User", user_input)
        upgrade_legacy_password_if_needed("users", "user_id", row["user_id"], pwd, row["password_hash"])
        self.current_user = dict(row)
        log_activity("User", row["user_id"], "Login")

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
            users = read_collection("users")
            row = next((u for u in users if u.get("email") == em), None)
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
            with storage_transaction() as tx:
                users = tx.get("users")
                for u in users:
                    if u.get("email") == self._fp_verified_email:
                        u["password_hash"] = hash_password(np)
                        tx.mark_dirty("users")
                        break
                tx.commit()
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

        uid = self.current_user["user_id"]
        reg_vehicles = sum(1 for v in read_collection("vehicles") if v.get("user_id") == uid)
        avail_slots = sum(1 for s in read_collection("parking_slots") if s.get("current_status") == "Available")
        user_bookings = [b for b in read_collection("bookings") if b.get("user_id") == uid]
        total_bookings = len(user_bookings)
        active_bookings = sum(1 for b in user_bookings if b.get("booking_status") in ("Confirmed", "Checked-in"))
        wl_count = sum(1 for w in read_collection("waitlist") if w.get("user_id") == uid and w.get("queue_status") in ("Waiting", "Notified"))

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
            ("🎟 My QR Codes", "Live entry and exit status", self.show_my_qr_codes),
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
            log_activity("User", self.current_user["user_id"], "Logout")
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
            with storage_transaction() as tx:
                users = tx.get("users")
                for u in users:
                    if u.get("user_id") == self.current_user["user_id"]:
                        u["full_name"] = fn
                        u["email"] = em
                        u["phone_number"] = ph
                        tx.mark_dirty("users")
                        break
                tx.commit()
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
                if np != cf:
                    messagebox.showerror("Error", "New passwords do not match.", parent=win)
                    return
                with storage_transaction() as tx:
                    users = tx.get("users")
                    u = next((x for x in users if x.get("user_id") == self.current_user["user_id"]), None)
                    if not u or not verify_password(cp, u.get("password_hash", "")):
                        messagebox.showerror("Error", "Current password is incorrect.", parent=win)
                        return
                    u["password_hash"] = hash_password(np)
                    tx.mark_dirty("users")
                    tx.commit()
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
            vehs = [v for v in read_collection("vehicles") if v.get("user_id") == self.current_user["user_id"]]
            vehs.sort(key=lambda v: v.get("vehicle_id", 0), reverse=True)
            for r in vehs:
                tree.insert("", "end", values=(
                    r["vehicle_id"], r["registration_number"], r["vehicle_type"],
                    r.get("model", ""), r.get("colour", ""), r.get("created_at", "")
                ))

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
            try:
                with storage_transaction() as tx:
                    vehs = tx.get("vehicles")
                    if any(v.get("registration_number", "").upper() == reg for v in vehs):
                        messagebox.showerror("Duplicate Vehicle", f"Vehicle {reg} is already registered.")
                        return
                    vehs.append({
                        "vehicle_id": next_id(vehs, "vehicle_id"),
                        "user_id": self.current_user["user_id"],
                        "registration_number": reg,
                        "vehicle_type": vtype,
                        "model": model,
                        "colour": colour,
                        "created_at": now_str(),
                    })
                    tx.mark_dirty("vehicles")
                    tx.commit()
                messagebox.showinfo("Success", f"Vehicle {reg} registered successfully!")
                clear_form()
                load_vehicles()
            except Exception as e:
                messagebox.showerror("Error", f"Failed to add vehicle: {e}")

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
                with storage_transaction() as tx:
                    vehs = tx.get("vehicles")
                    for v in vehs:
                        if v.get("vehicle_id") == v_id:
                            v["model"] = upd_model.get().strip()
                            v["colour"] = upd_colour.get().strip()
                            v["vehicle_type"] = upd_type.get()
                            tx.mark_dirty("vehicles")
                            break
                    tx.commit()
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
                with storage_transaction() as tx:
                    bookings = tx.get("bookings")
                    if any(b.get("vehicle_id") == v_id and b.get("booking_status") in ("Confirmed", "Checked-in") for b in bookings):
                        messagebox.showerror("Cannot Delete", "Vehicle has active or confirmed bookings.")
                        return
                    vehs = tx.get("vehicles")
                    new_vehs = [v for v in vehs if not (v.get("vehicle_id") == v_id and v.get("user_id") == self.current_user["user_id"])]
                    tx.set("vehicles", new_vehs)
                    tx.commit()
                load_vehicles()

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

        tk.Label(filter_card, text="Max ₹/hr:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).pack(side="left", padx=(8, 4))
        entry_max_rate = ttk.Entry(filter_card, width=8)
        entry_max_rate.pack(side="left", padx=4)
        available_only = tk.BooleanVar(value=True)
        ttk.Checkbutton(filter_card, text="Available only", variable=available_only).pack(side="left", padx=5)

        window_row = tk.Frame(filter_card, bg=COLORS["bg_card"])
        window_row.pack(fill="x", pady=(8, 0))
        window_start = datetime.datetime.now() + datetime.timedelta(hours=1)
        if window_start.date() != datetime.date.today() or window_start.hour >= 22:
            window_start = datetime.datetime.combine(
                datetime.date.today() + datetime.timedelta(days=1), datetime.time(8, 0)
            )
        window_end = window_start + datetime.timedelta(hours=2)
        tk.Label(window_row, text="Date:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).pack(side="left")
        entry_search_date = ttk.Entry(window_row, width=12)
        entry_search_date.insert(0, window_start.strftime("%Y-%m-%d"))
        entry_search_date.pack(side="left", padx=4)
        tk.Label(window_row, text="From:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).pack(side="left", padx=(8, 0))
        entry_search_start = ttk.Entry(window_row, width=7)
        entry_search_start.insert(0, window_start.strftime("%H:%M"))
        entry_search_start.pack(side="left", padx=4)
        tk.Label(window_row, text="To:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).pack(side="left", padx=(8, 0))
        entry_search_end = ttk.Entry(window_row, width=7)
        entry_search_end.insert(0, window_end.strftime("%H:%M"))
        entry_search_end.pack(side="left", padx=4)

        table_card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        table_card.pack(fill="both", expand=True)

        cols = ("slot_id", "facility", "location", "slot_num", "v_type", "floor", "rate", "status", "rating", "forecast")
        tree = ttk.Treeview(table_card, columns=cols, show="headings", height=10)
        for c, h, w in [
            ("slot_id", "Slot ID", 55), ("facility", "Facility Name", 180),
            ("location", "Location", 150), ("slot_num", "Slot", 80),
            ("v_type", "Type", 70), ("floor", "Floor / Zone", 100),
            ("rate", "Rate/Hr (₹)", 85), ("status", "Status", 95),
            ("rating", "Rating", 80), ("forecast", "Est. Free*", 90),
        ]:
            tree.heading(c, text=h)
            tree.column(c, width=w, anchor="center" if c not in ("facility", "location") else "w")
        tree.pack(fill="both", expand=True)
        tk.Label(
            table_card,
            text="* Historical weekday-based estimate only; availability is checked again before booking.",
            font=FONTS["small"], bg=COLORS["bg_card"], fg=COLORS["text_muted"],
        ).pack(anchor="w", pady=(6, 0))

        def search_slots():
            for r in tree.get_children():
                tree.delete(r)
            loc_f = entry_loc.get().strip().lower()
            fac_f = entry_facility.get().strip().lower()
            vt_f = combo_vtype.get()

            slots = read_collection("parking_slots")
            facs = {f["facility_id"]: f for f in read_collection("facilities")}
            rates = read_collection("rates")
            pricing_rules = read_collection("pricing_rules")
            try:
                max_rate = float(entry_max_rate.get()) if entry_max_rate.get().strip() else None
                if max_rate is not None and max_rate < 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Invalid filter", "Maximum hourly rate must be a non-negative number.")
                return
            booking_date = entry_search_date.get().strip()
            start_time = entry_search_start.get().strip()
            end_time = entry_search_end.get().strip()
            try:
                start_dt = datetime.datetime.strptime(f"{booking_date} {start_time}", "%Y-%m-%d %H:%M")
                end_dt = datetime.datetime.strptime(f"{booking_date} {end_time}", "%Y-%m-%d %H:%M")
                if end_dt <= start_dt or start_dt <= datetime.datetime.now():
                    raise ValueError
            except ValueError:
                messagebox.showerror(
                    "Invalid availability window",
                    "Choose a future date and a valid time range using YYYY-MM-DD and HH:MM.",
                )
                return

            reviews = read_collection("reviews")
            rating_totals = {}
            for review in reviews:
                facility_id = review.get("facility_id")
                total, count = rating_totals.get(facility_id, (0, 0))
                rating_totals[facility_id] = (total + int(review.get("rating", 0)), count + 1)
            forecasts = {}
            rows = []
            for ps in slots:
                if ps.get("current_status") == "Inactive":
                    continue
                fac = facs.get(ps.get("facility_id"))
                if not fac or fac.get("approval_status", "Approved") != "Approved":
                    continue
                if loc_f and loc_f not in fac.get("location", "").lower():
                    continue
                if fac_f and fac_f not in fac.get("name", "").lower():
                    continue
                if vt_f != "All" and ps.get("vehicle_type") != vt_f:
                    continue
                rate = get_booking_rate(
                    rates, pricing_rules, fac["facility_id"], ps["vehicle_type"],
                    booking_date, start_time,
                )
                if max_rate is not None and rate > max_rate:
                    continue
                can_book, _ = slot_available_for_window(
                    ps["slot_id"], booking_date, start_time, end_time
                )
                if available_only.get() and not can_book:
                    continue
                if fac["facility_id"] not in forecasts:
                    forecasts[fac["facility_id"]] = predict_facility_availability(
                        fac["facility_id"], booking_date, start_time, end_time
                    )
                forecast = forecasts[fac["facility_id"]]
                rating_sum, rating_count = rating_totals.get(fac["facility_id"], (0, 0))
                rating = f"{rating_sum / rating_count:.1f} ({rating_count})" if rating_count else "—"
                predicted = (
                    f"~{forecast['estimated_available']}"
                    if forecast["estimated_available"] is not None
                    else "No history"
                )
                rows.append((
                    ps["slot_id"], fac["name"], fac["location"], ps["slot_number"],
                    ps["vehicle_type"], ps.get("floor_zone", "Ground"), rate,
                    "Available" if can_book else ps["current_status"], rating, predicted
                ))
            rows.sort(key=lambda r: (0 if r[7] == "Available" else 1, r[1], r[3]))
            for row in rows:
                tree.insert("", "end", values=row)

        def smart_recommend():
            recs = recommend_smart_slots(
                combo_vtype.get(), entry_loc.get().strip(), limit=1,
                booking_date=entry_search_date.get().strip(),
                start_time=entry_search_start.get().strip(),
                end_time=entry_search_end.get().strip(),
            )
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
                    "vehicle_type": r["vehicle_type"], "rate": r["rate_per_hour"],
                    "booking_date": entry_search_date.get().strip(),
                    "start_time": entry_search_start.get().strip(),
                    "end_time": entry_search_end.get().strip(),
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
                "slot_number": item[3], "vehicle_type": item[4], "rate": item[6],
                "booking_date": entry_search_date.get().strip(),
                "start_time": entry_search_start.get().strip(),
                "end_time": entry_search_end.get().strip(),
            })

        ctk.CTkButton(filter_card, text="🔍 Search", width=95, height=30, command=search_slots).pack(side="left", padx=6)
        ctk.CTkButton(filter_card, text="✨ Smart Pick", width=110, height=30, fg_color="#7C3AED", hover_color="#6D28D9",
                      command=smart_recommend).pack(side="left", padx=4)
        ctk.CTkButton(filter_card, text="Reset", width=70, height=30, fg_color="#475569",
                      command=lambda: [entry_loc.delete(0, tk.END), entry_facility.delete(0, tk.END),
                                       entry_max_rate.delete(0, tk.END), available_only.set(True),
                                       combo_vtype.current(0), search_slots()]).pack(side="left", padx=4)

        btn_row = tk.Frame(table_card, bg=COLORS["bg_card"])
        btn_row.pack(fill="x", pady=(12, 0))
        ctk.CTkButton(btn_row, text="🔎 View Details", width=120, command=view_details).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="🅿️ Book Now", width=120, fg_color="#16A34A", hover_color="#15803D",
                      command=book_now).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="⏳ Join Waiting List", width=145, fg_color="#D97706", hover_color="#B45309",
                      command=self.show_waitlist).pack(side="left")
        ctk.CTkButton(btn_row, text="⭐ Save Facility", width=130, fg_color="#7C3AED",
                      command=lambda: self._favorite_selected_slot(tree)).pack(side="left", padx=6)

        search_slots()

    def _favorite_selected_slot(self, tree):
        selected = tree.selection()
        if not selected:
            messagebox.showwarning("Select parking", "Select a parking slot first.")
            return
        slot_id = tree.item(selected[0])["values"][0]
        slot = next((s for s in read_collection("parking_slots") if s.get("slot_id") == slot_id), None)
        if not slot:
            messagebox.showerror("Unavailable", "The selected parking slot no longer exists.")
            return
        try:
            set_favorite(self.current_user["user_id"], slot["facility_id"], True)
        except ValueError as exc:
            messagebox.showerror("Unable to save favorite", str(exc))
            return
        messagebox.showinfo("Favorite saved", "Parking location added to your favorites.")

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

        ParkingMapFrame(content, owner_id=None, on_slot_click=on_slot_click, dark_mode=False,
                        approved_only=True).pack(fill="both", expand=True)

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

        slot_record = next(
            (s for s in read_collection("parking_slots") if s.get("slot_id") == slot_data["slot_id"]),
            None,
        )
        if not slot_record:
            messagebox.showerror("Slot unavailable", "The selected parking slot no longer exists.")
            self.show_available_slots()
            return

        def rate_for_window(date_value, start_value):
            return get_booking_rate(
                read_collection("rates"),
                read_collection("pricing_rules"),
                slot_record["facility_id"],
                slot_record["vehicle_type"],
                date_value,
                start_value,
            )

        info_txt = (f"Facility: {slot_data['facility_name']}  |  Location: {slot_data['location']}\n"
                    f"Slot: {slot_data['slot_number']}  |  Type: {slot_data['vehicle_type']}  |  "
                    f"Dynamic rate is shown below")
        tk.Label(card, text=info_txt, font=FONTS["body"], bg="#EFF6FF", fg=COLORS["primary"],
                 relief="groove", padx=10, pady=8).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 15))

        vehicles = [v for v in read_collection("vehicles") if v.get("user_id") == self.current_user["user_id"]]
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

        start_default = datetime.datetime.now() + datetime.timedelta(minutes=5)
        if start_default.strftime("%Y-%m-%d") != datetime.date.today().strftime("%Y-%m-%d") or start_default.hour >= 21:
            start_default = datetime.datetime.combine(
                datetime.date.today() + datetime.timedelta(days=1), datetime.time(8, 0)
            )
        end_default = start_default + datetime.timedelta(hours=2)
        entry_date.delete(0, tk.END)
        entry_date.insert(0, start_default.strftime("%Y-%m-%d"))

        tk.Label(card, text="Start Time (HH:MM):*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=4, column=0, sticky="w", pady=6)
        entry_start = ttk.Entry(card, width=27)
        entry_start.insert(0, start_default.strftime("%H:%M"))
        entry_start.grid(row=4, column=1, pady=6)

        tk.Label(card, text="End Time (HH:MM):*", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=5, column=0, sticky="w", pady=6)
        entry_end = ttk.Entry(card, width=27)
        entry_end.insert(0, end_default.strftime("%H:%M"))
        if slot_data.get("booking_date"):
            entry_date.delete(0, tk.END)
            entry_date.insert(0, slot_data["booking_date"])
        if slot_data.get("start_time"):
            entry_start.delete(0, tk.END)
            entry_start.insert(0, slot_data["start_time"])
        if slot_data.get("end_time"):
            entry_end.delete(0, tk.END)
            entry_end.insert(0, slot_data["end_time"])
        entry_end.grid(row=5, column=1, pady=6)

        initial_rate = rate_for_window(entry_date.get(), entry_start.get())
        lbl_est = tk.Label(card, text=f"Estimated Parking Fee: ₹{2 * initial_rate:.2f} (2.0 hrs)",
                           font=FONTS["body_bold"], bg=COLORS["bg_card"], fg=COLORS["success"])
        lbl_est.grid(row=6, column=0, columnspan=2, pady=10)

        def calc_est(*_args):
            try:
                t1 = datetime.datetime.strptime(entry_start.get().strip(), "%H:%M")
                t2 = datetime.datetime.strptime(entry_end.get().strip(), "%H:%M")
                diff = (t2 - t1).total_seconds() / 3600.0
                if diff > 0:
                    hrs = max(1, math.ceil(diff))
                    rate = rate_for_window(entry_date.get().strip(), entry_start.get().strip())
                    lbl_est.config(text=f"Estimated Duration: {diff:.1f} hrs  |  Rate: ₹{rate:.2f}/hr  |  Estimated Fee: ₹{hrs * rate:.2f} ({hrs} billable hour(s))",
                                   fg=COLORS["success"])
                else:
                    lbl_est.config(text="End time must be after start time", fg=COLORS["danger"])
            except ValueError:
                lbl_est.config(text="Enter a valid date and time to estimate the fee.", fg=COLORS["danger"])

        entry_start.bind("<KeyRelease>", calc_est)
        entry_end.bind("<KeyRelease>", calc_est)
        entry_date.bind("<KeyRelease>", calc_est)
        calc_est()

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
            try:
                booking_rate = rate_for_window(b_date, s_time)
            except ValueError as exc:
                messagebox.showerror("Invalid pricing window", str(exc))
                return

            ok, msg, booking_id = create_booking_atomic(
                self.current_user["user_id"],
                veh_id,
                slot_data["slot_id"],
                b_date,
                s_time,
                e_time,
            )
            if not ok:
                messagebox.showerror("Slot Already Booked", msg)
                self.show_available_slots()
                return

            token, qr_path = generate_booking_qr(booking_id, self.current_user["user_id"], slot_data["slot_id"])
            duration = (t2 - t1).total_seconds() / 3600.0
            hrs = max(1, math.ceil(duration))
            est_fee = hrs * booking_rate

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
    # 10. MY QR CODES PAGE (LIVE ENTRY / EXIT STATUS)
    # =========================================================================
    def show_my_qr_codes(self):
        content = self._nav_shell("qrcodes")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)

        header = tk.Frame(main_area, bg=COLORS["bg_main"])
        header.pack(fill="x", pady=(0, 10))
        tk.Label(header, text="My QR Codes", font=FONTS["header"],
                 bg=COLORS["bg_main"], fg=COLORS["text_dark"]).pack(side="left")
        tk.Label(header, text="Booking status refreshes automatically",
                 font=FONTS["small"], bg=COLORS["bg_main"],
                 fg=COLORS["text_muted"]).pack(side="right", pady=(8, 0))

        qr_cards = ctk.CTkScrollableFrame(main_area, fg_color=COLORS["bg_main"])
        qr_cards.pack(fill="both", expand=True)
        qr_cache = {}

        def display_time(value):
            if not value:
                return "-"
            try:
                return datetime.datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S").strftime("%d %b %Y, %H:%M")
            except ValueError:
                return value

        def open_qr(booking_id, slot_id, displayed_token):
            latest = next(
                (b for b in read_collection("bookings")
                 if b.get("booking_id") == booking_id
                 and b.get("user_id") == self.current_user["user_id"]),
                None,
            )
            if not latest or latest.get("booking_status") not in ("Confirmed", "Checked-in"):
                messagebox.showinfo("QR Inactive", "This booking's QR code is no longer active.")
                render_cards()
                return
            try:
                token, path = generate_booking_qr(
                    booking_id, self.current_user["user_id"], slot_id
                )
            except ValueError as exc:
                messagebox.showerror("QR Unavailable", str(exc))
                render_cards()
                return
            if token != displayed_token or qr_cache.get(booking_id) != (token, path):
                qr_cache[booking_id] = (token, path)
            show_qr_popup(self, booking_id, path, token)

        def add_detail(parent, label, value, color=COLORS["text_dark"]):
            line = tk.Frame(parent, bg="#FFFFFF")
            line.pack(fill="x", pady=2)
            tk.Label(line, text=f"{label}:", width=18, anchor="w",
                     font=FONTS["small"], bg="#FFFFFF",
                     fg=COLORS["text_muted"]).pack(side="left")
            tk.Label(line, text=str(value), anchor="w", wraplength=460,
                     justify="left", font=FONTS["body_bold"],
                     bg="#FFFFFF", fg=color).pack(side="left", fill="x", expand=True)

        def render_cards():
            if not qr_cards.winfo_exists():
                return
            for child in qr_cards.winfo_children():
                child.destroy()

            user_id = self.current_user["user_id"]
            bookings = [
                b for b in read_collection("bookings")
                if b.get("user_id") == user_id
            ]
            bookings.sort(key=lambda b: b.get("booking_id", 0), reverse=True)
            slots = {s.get("slot_id"): s for s in read_collection("parking_slots")}
            facilities = {f.get("facility_id"): f for f in read_collection("facilities")}
            vehicles = {v.get("vehicle_id"): v for v in read_collection("vehicles")}
            sessions = read_collection("sessions")
            payments = read_collection("payments")

            if not bookings:
                tk.Label(qr_cards, text="No bookings yet. Book a parking slot to get a QR ticket.",
                         font=FONTS["body"], bg=COLORS["bg_main"],
                         fg=COLORS["text_muted"]).pack(pady=30)
                return

            for booking in bookings:
                booking_id = booking.get("booking_id")
                slot = slots.get(booking.get("slot_id"), {})
                facility = facilities.get(slot.get("facility_id"), {})
                vehicle = vehicles.get(booking.get("vehicle_id"), {})
                status = booking.get("booking_status", "Unknown")
                booking_sessions = sorted(
                    (s for s in sessions if s.get("booking_id") == booking_id),
                    key=lambda s: s.get("session_id", 0),
                    reverse=True,
                )
                session = booking_sessions[0] if booking_sessions else {}
                session_id = session.get("session_id")
                payment = next(
                    (p for p in reversed(payments)
                     if session_id is not None and p.get("session_id") == session_id),
                    {},
                )
                actual_entry = session.get("actual_entry")
                actual_exit = session.get("actual_exit")

                if status == "Checked-in":
                    status_color = "#15803D"
                    entry_status = "CHECKED IN"
                elif status == "Confirmed":
                    status_color = "#2563EB"
                    entry_status = "WAITING FOR ENTRY"
                elif status == "Completed":
                    status_color = "#64748B"
                    entry_status = "CHECKED IN" if actual_entry else "NOT ENTERED"
                else:
                    status_color = "#DC2626"
                    entry_status = "NOT ENTERED • INACTIVE"
                exit_status = "CHECKED OUT" if status == "Completed" or actual_exit else (
                    "WAITING FOR EXIT" if status == "Checked-in" else "NOT CHECKED OUT"
                )
                exit_color = "#64748B" if exit_status == "CHECKED OUT" else (
                    "#15803D" if status == "Checked-in" else COLORS["text_muted"]
                )

                card = tk.Frame(qr_cards, bg="#FFFFFF", bd=1, relief="solid", padx=14, pady=12)
                card.pack(fill="x", pady=(0, 12), padx=4)
                tk.Label(
                    card,
                    text=f"{facility.get('name', 'Parking location')} — Slot {slot.get('slot_number', '-')}",
                    font=FONTS["subtitle"], bg="#FFFFFF", fg=COLORS["text_dark"],
                ).pack(anchor="w", pady=(0, 8))
                body = tk.Frame(card, bg="#FFFFFF")
                body.pack(fill="x")
                details = tk.Frame(body, bg="#FFFFFF")
                details.pack(side="left", fill="both", expand=True, padx=(0, 12))

                add_detail(details, "Booking ID", f"#{booking_id}")
                add_detail(details, "Parking location", facility.get("location", "-"))
                add_detail(details, "Parking slot", slot.get("slot_number", "-"))
                add_detail(details, "Vehicle", vehicle.get("registration_number", "-"))
                add_detail(details, "Booking date", booking.get("booking_date", "-"))
                add_detail(details, "Booking time", f"{booking.get('start_time', '-')} – {booking.get('end_time', '-')}")
                add_detail(details, "Booking status", status, status_color)
                add_detail(
                    details, "Entry status",
                    f"{entry_status}{' • ' + display_time(actual_entry) if actual_entry else ''}",
                    "#15803D" if actual_entry else ("#D97706" if status == "Confirmed" else status_color),
                )
                add_detail(
                    details, "Exit status",
                    f"{exit_status}{' • ' + display_time(actual_exit) if actual_exit else ''}",
                    exit_color,
                )
                if actual_exit:
                    duration = payment.get("duration_hours")
                    amount = payment.get("amount")
                    add_detail(details, "Total duration", f"{float(duration):.2f} hours" if duration is not None else "-")
                    add_detail(details, "Final parking fee", f"₹{float(amount):.2f}" if amount is not None else "-")

                qr_panel = tk.Frame(body, bg="#FFFFFF", padx=10)
                qr_panel.pack(side="right", fill="y")
                qr_active = status in ("Confirmed", "Checked-in") and booking.get("qr_status") != "Inactive"
                if qr_active:
                    try:
                        cached = qr_cache.get(booking_id)
                        if (
                            not cached
                            or cached[0] != booking.get("qr_token")
                            or not os.path.isfile(cached[1])
                        ):
                            cached = generate_booking_qr(
                                booking_id, user_id, booking.get("slot_id")
                            )
                            qr_cache[booking_id] = cached
                        token, qr_path = cached
                        photo = tk.PhotoImage(file=qr_path)
                        factor = max(1, photo.width() // 128)
                        photo = photo.subsample(factor, factor)
                        qr_image = tk.Label(qr_panel, image=photo, bg="#FFFFFF")
                        qr_image.image = photo
                        qr_image.pack()
                        tk.Label(
                            qr_panel,
                            text=f"Booking #{booking_id}\n{facility.get('name', '-')} • Slot {slot.get('slot_number', '-')}\n{vehicle.get('registration_number', '-')}",
                            font=FONTS["small"], bg="#FFFFFF", fg=COLORS["text_muted"],
                            justify="center",
                        ).pack(pady=(4, 6))
                        ctk.CTkButton(
                            qr_panel, text="Open Larger QR", width=145,
                            command=lambda bid=booking_id, sid=booking.get("slot_id"), qr_token=token:
                                open_qr(bid, sid, qr_token),
                        ).pack()
                    except (OSError, tk.TclError, ValueError) as exc:
                        tk.Label(qr_panel, text=f"QR unavailable:\n{exc}", wraplength=150,
                                 font=FONTS["small"], bg="#FFFFFF", fg="#B91C1C").pack(pady=18)
                else:
                    tk.Label(qr_panel, text="QR INACTIVE", font=FONTS["body_bold"],
                             bg="#FFFFFF", fg="#DC2626").pack(pady=28)

        def poll_status():
            if not qr_cards.winfo_exists():
                return
            render_cards()
            self.after(4000, poll_status)

        render_cards()
        self.after(4000, poll_status)

    # =========================================================================
    # 11. MY BOOKINGS PAGE (+ QR PASS + PDF RECEIPT)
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
            bookings = [b for b in read_collection("bookings") if b.get("user_id") == self.current_user["user_id"]]
            bookings.sort(key=lambda b: b.get("booking_id", 0), reverse=True)
            slots = {s["slot_id"]: s for s in read_collection("parking_slots")}
            facs = {f["facility_id"]: f for f in read_collection("facilities")}
            vehs = {v["vehicle_id"]: v for v in read_collection("vehicles")}
            for b in bookings:
                sl = slots.get(b["slot_id"], {})
                fac = facs.get(sl.get("facility_id"), {})
                v = vehs.get(b["vehicle_id"], {})
                tree.insert("", "end", values=(
                    b["booking_id"], b["booking_date"], f"{b['start_time']} - {b['end_time']}",
                    fac.get("name", "-"), sl.get("slot_number", "-"),
                    v.get("registration_number", "-"), b["booking_status"]
                ))

        def view_qr():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Booking", "Select a booking to view its QR Pass.")
                return
            b_id = tree.item(sel[0])["values"][0]
            b = next((x for x in read_collection("bookings")
                      if x.get("booking_id") == b_id
                      and x.get("user_id") == self.current_user["user_id"]), None)
            if not b:
                messagebox.showerror("Booking not found", "The selected booking is unavailable.")
                return
            if b.get("booking_status") not in ("Confirmed", "Checked-in"):
                messagebox.showinfo("QR Inactive", "This booking's QR code is no longer active.")
                return
            try:
                token, path = generate_booking_qr(b_id, self.current_user["user_id"], b["slot_id"])
                show_qr_popup(self, b_id, path, token)
            except ValueError as exc:
                messagebox.showerror("QR Unavailable", str(exc))

        def download_qr():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Booking", "Select a booking to download its QR ticket.")
                return
            booking_id = tree.item(sel[0])["values"][0]
            booking = next(
                (b for b in read_collection("bookings")
                 if b.get("booking_id") == booking_id
                 and b.get("user_id") == self.current_user["user_id"]),
                None,
            )
            if not booking:
                messagebox.showerror("Booking not found", "The selected booking is unavailable.")
                return
            if booking.get("booking_status") not in ("Confirmed", "Checked-in"):
                messagebox.showinfo("QR Inactive", "This booking's QR code is no longer active.")
                return
            try:
                _token, qr_path = generate_booking_qr(
                    booking_id, self.current_user["user_id"], booking["slot_id"]
                )
            except ValueError as exc:
                messagebox.showerror("QR Unavailable", str(exc))
                return
            save_path = filedialog.asksaveasfilename(
                defaultextension=".png",
                filetypes=[("PNG Images", "*.png")],
                initialfile=f"ParkSlot_Ticket_B{booking_id}.png",
            )
            if save_path:
                shutil.copy2(qr_path, save_path)
                messagebox.showinfo("Ticket Downloaded", f"QR parking ticket saved to:\n{save_path}")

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
            ok, msg, _ = cancel_booking_atomic(b_id, reason="Cancelled by User", expected_user_id=self.current_user["user_id"])
            if not ok:
                messagebox.showerror("Error", msg)
                return

            messagebox.showinfo("Cancelled", msg)
            load_bookings()

        def extend_booking():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Booking", "Select a booking to extend.")
                return
            values = tree.item(sel[0])["values"]
            booking_id, current_status = values[0], values[6]
            if current_status not in ("Confirmed", "Checked-in"):
                messagebox.showerror("Cannot extend", f"Booking status is {current_status}.")
                return
            new_end = simpledialog.askstring(
                "Extend Parking",
                "Enter the new end time (HH:MM):",
                parent=self,
            )
            if not new_end:
                return
            ok, msg, _fee = extend_booking_atomic(
                booking_id, self.current_user["user_id"], new_end.strip()
            )
            if not ok:
                messagebox.showerror("Extension unavailable", msg)
                return
            messagebox.showinfo("Booking extended", msg)
            load_bookings()

        def rate_booking():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Select Booking", "Select a completed booking to review.")
                return
            values = tree.item(sel[0])["values"]
            booking_id, status = values[0], values[6]
            if status != "Completed":
                messagebox.showerror("Review unavailable", "You can review a location after completing a booking.")
                return
            rating = simpledialog.askinteger(
                "Parking Rating", "Rate this location from 1 to 5:", minvalue=1, maxvalue=5, parent=self
            )
            if rating is None:
                return
            comment = simpledialog.askstring(
                "Written Review", "Write a review (optional):", parent=self
            ) or ""
            try:
                submit_review(self.current_user["user_id"], booking_id, rating, comment)
            except ValueError as exc:
                messagebox.showerror("Review not saved", str(exc))
                return
            messagebox.showinfo("Thank you", "Your rating and review have been saved.")

        btn_row = tk.Frame(card, bg=COLORS["bg_card"])
        btn_row.pack(fill="x", pady=(12, 0))
        ctk.CTkButton(btn_row, text="📱 View QR Pass", width=130, command=view_qr).pack(side="left", padx=(0, 6))
        ctk.CTkButton(btn_row, text="⬇ Download QR", width=125, fg_color="#7C3AED",
                      command=download_qr).pack(side="left", padx=(0, 6))
        ctk.CTkButton(btn_row, text="📄 PDF Receipt", width=125, fg_color="#16A34A", hover_color="#15803D",
                      command=download_receipt).pack(side="left", padx=(0, 6))
        ctk.CTkButton(btn_row, text="💳 Fee Details", width=120, fg_color="#0EA5E9",
                      command=view_details).pack(side="left", padx=(0, 6))
        ctk.CTkButton(btn_row, text="❌ Cancel Booking", width=130, fg_color="#DC2626", hover_color="#B91C1C",
                      command=cancel_booking).pack(side="left")
        ctk.CTkButton(btn_row, text="⏱ Extend", width=100, fg_color="#0EA5E9",
                      command=extend_booking).pack(side="left", padx=6)
        ctk.CTkButton(btn_row, text="⭐ Rate Completed", width=140, fg_color="#7C3AED",
                      command=rate_booking).pack(side="left")

        load_bookings()

    def show_favorites(self):
        content = self._nav_shell("favorites")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)
        card = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        card.pack(fill="both", expand=True)

        cols = ("facility_id", "name", "location", "available", "rating")
        tree = ttk.Treeview(card, columns=cols, show="headings", height=12)
        for col, title, width in [
            ("facility_id", "ID", 55), ("name", "Parking Location", 220),
            ("location", "Address", 260), ("available", "Available Slots", 110),
            ("rating", "Average Rating", 120),
        ]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor="center" if col in ("facility_id", "available", "rating") else "w")
        tree.pack(fill="both", expand=True)

        def load_favorites():
            tree.delete(*tree.get_children())
            slots = read_collection("parking_slots")
            for facility in get_favorites(self.current_user["user_id"]):
                if facility.get("approval_status", "Approved") != "Approved":
                    continue
                available = sum(
                    1 for slot in slots
                    if slot.get("facility_id") == facility["facility_id"]
                    and slot.get("current_status") == "Available"
                )
                avg, count = get_facility_rating(facility["facility_id"])
                tree.insert("", "end", values=(
                    facility["facility_id"], facility["name"], facility["location"],
                    available, f"{avg:.1f} ({count})" if count else "No reviews",
                ))

        def remove_favorite():
            selected = tree.selection()
            if not selected:
                messagebox.showwarning("Select location", "Select a favorite location to remove.")
                return
            facility_id = tree.item(selected[0])["values"][0]
            set_favorite(self.current_user["user_id"], facility_id, False)
            load_favorites()

        ctk.CTkButton(card, text="Remove Favorite", fg_color="#DC2626",
                      command=remove_favorite).pack(anchor="w", pady=(10, 0))
        load_favorites()

    def show_feedback(self):
        content = self._nav_shell("complaints")
        main_area = tk.Frame(content, bg=COLORS["bg_main"], padx=20, pady=15)
        main_area.pack(fill="both", expand=True)
        form = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=18, pady=14)
        form.pack(fill="x", pady=(0, 12))

        tk.Label(form, text="Submit Feedback or Complaint", font=FONTS["subtitle"],
                 bg=COLORS["bg_card"], fg=COLORS["text_dark"]).grid(row=0, column=0, columnspan=2, sticky="w")
        tk.Label(form, text="Subject:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=1, column=0, sticky="w", pady=6)
        subject = ttk.Entry(form, width=60)
        subject.grid(row=1, column=1, sticky="w", pady=6)
        tk.Label(form, text="Booking:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=2, column=0, sticky="w", pady=6)
        bookings = [b for b in read_collection("bookings") if b.get("user_id") == self.current_user["user_id"]]
        booking_options = ["General"] + [f"#{b['booking_id']} ({b['booking_date']})" for b in bookings]
        booking_map = {f"#{b['booking_id']} ({b['booking_date']})": b["booking_id"] for b in bookings}
        combo_booking = ttk.Combobox(form, values=booking_options, state="readonly", width=24)
        combo_booking.current(0)
        combo_booking.grid(row=2, column=1, sticky="w", pady=6)
        tk.Label(form, text="Details:", font=FONTS["body_bold"], bg=COLORS["bg_card"]).grid(row=3, column=0, sticky="nw", pady=6)
        details = tk.Text(form, width=60, height=4, wrap="word")
        details.grid(row=3, column=1, sticky="w", pady=6)

        def submit():
            try:
                selected_booking = booking_map.get(combo_booking.get())
                complaint_id = submit_complaint(
                    self.current_user["user_id"], subject.get(), details.get("1.0", tk.END),
                    selected_booking,
                )
            except ValueError as exc:
                messagebox.showerror("Not submitted", str(exc))
                return
            messagebox.showinfo("Submitted", f"Complaint #{complaint_id} has been sent to ParkSlot support.")
            subject.delete(0, tk.END)
            details.delete("1.0", tk.END)
            load_complaints()

        ctk.CTkButton(form, text="Submit", command=submit).grid(row=4, column=1, sticky="e", pady=(6, 0))

        table = tk.Frame(main_area, bg=COLORS["bg_card"], bd=1, relief="solid", padx=15, pady=12)
        table.pack(fill="both", expand=True)
        columns = ("id", "subject", "status", "response", "updated")
        complaints_tree = ttk.Treeview(table, columns=columns, show="headings", height=8)
        for col, title, width in [
            ("id", "ID", 55), ("subject", "Subject", 220), ("status", "Status", 100),
            ("response", "Admin Response", 350), ("updated", "Updated", 150),
        ]:
            complaints_tree.heading(col, text=title)
            complaints_tree.column(col, width=width, anchor="center" if col == "id" else "w")
        complaints_tree.pack(fill="both", expand=True)

        def load_complaints():
            complaints_tree.delete(*complaints_tree.get_children())
            own = [
                complaint for complaint in read_collection("complaints")
                if complaint.get("user_id") == self.current_user["user_id"]
            ]
            own.sort(key=lambda complaint: complaint.get("complaint_id", 0), reverse=True)
            for complaint in own:
                complaints_tree.insert("", "end", values=(
                    complaint["complaint_id"], complaint["subject"], complaint["status"],
                    complaint.get("admin_response", ""), complaint.get("updated_at", ""),
                ))

        load_complaints()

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

        facs = sorted(
            [
                f for f in read_collection("facilities")
                if f.get("approval_status", "Approved") == "Approved"
            ],
            key=lambda f: f.get("name", ""),
        )
        vehs = [v for v in read_collection("vehicles") if v.get("user_id") == self.current_user["user_id"]]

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
            facs_by_id = {f["facility_id"]: f["name"] for f in read_collection("facilities")}
            wl = [w for w in read_collection("waitlist") if w.get("user_id") == self.current_user["user_id"]]
            wl.sort(key=lambda w: w.get("waitlist_id", 0), reverse=True)
            for w in wl:
                tree.insert("", "end", values=(
                    w["waitlist_id"], facs_by_id.get(w.get("facility_id"), "Any"), w.get("vehicle_type", "Car"),
                    w.get("booking_date") or "-", f"{w.get('requested_start', '')} - {w.get('requested_end', '')}",
                    w.get("priority_order", 1), w.get("queue_status", "Waiting")
                ))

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
            with storage_transaction() as tx:
                wl = tx.get("waitlist")
                for w in wl:
                    if w.get("waitlist_id") == wid and w.get("user_id") == self.current_user["user_id"]:
                        w["queue_status"] = "Cancelled"
                        tx.mark_dirty("waitlist")
                        break
                tx.commit()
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

        bookings = [b for b in read_collection("bookings") if b.get("user_id") == self.current_user["user_id"]]
        bookings.sort(key=lambda b: b.get("booking_id", 0), reverse=True)
        slots = {s["slot_id"]: s for s in read_collection("parking_slots")}
        facs = {f["facility_id"]: f for f in read_collection("facilities")}

        b_map = {}
        for b in bookings:
            sl = slots.get(b["slot_id"], {})
            fac = facs.get(sl.get("facility_id"), {})
            b_map[f"#{b['booking_id']} - {b['booking_date']} ({fac.get('name', '-')} / {sl.get('slot_number', '-')})"] = b["booking_id"]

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
            b = next((x for x in read_collection("bookings") if x.get("booking_id") == b_id), None)
            if not b:
                return
            sl = {s["slot_id"]: s for s in read_collection("parking_slots")}.get(b["slot_id"], {})
            fac = {f["facility_id"]: f for f in read_collection("facilities")}.get(sl.get("facility_id"), {})
            rate = float(b.get("rate_per_hour") or get_rate_for_slot(
                read_collection("rates"), sl.get("facility_id"), sl.get("vehicle_type")
            ))
            sessions = [s for s in read_collection("sessions") if s.get("booking_id") == b_id]
            sess = max(sessions, key=lambda x: x.get("session_id", 0)) if sessions else None
            fp = next((p for p in reversed(read_collection("payments")) if sess and p.get("session_id") == sess.get("session_id")), None)

            try:
                t1 = datetime.datetime.strptime(b["start_time"], "%H:%M")
                t2 = datetime.datetime.strptime(b["end_time"], "%H:%M")
                hrs = max(1.0, round((t2 - t1).total_seconds() / 3600.0, 1))
            except Exception:
                hrs = float((fp or {}).get("duration_hours") or 2.0)

            dur_hrs = float(fp["duration_hours"]) if fp and fp.get("duration_hours") is not None else hrs
            overstay_c = float((fp or {}).get("overstay_charge") or 0.0)
            est_fee = dur_hrs * rate + overstay_c
            final_str = f"₹{fp['amount']:.2f}" if fp and fp.get("amount") is not None else f"₹{est_fee:.2f} (Estimated)"
            pay_status = (fp or {}).get("payment_status") or "Unpaid / Pending"

            lbl_desc.config(text=(
                f"Booking Ref:       #{b['booking_id']} ({b['booking_status']})\n"
                f"Facility:          {fac.get('name', '-')} ({fac.get('location', '-')})\n"
                f"Slot Number:       {sl.get('slot_number', '-')}\n"
                f"Scheduled Time:    {b['booking_date']} | {b['start_time']} - {b['end_time']}\n"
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
