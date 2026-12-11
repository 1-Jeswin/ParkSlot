import tkinter as tk
from tkinter import ttk, messagebox
import os
from PIL import Image, ImageTk
import customtkinter as ctk
from shared.config import COLORS, FONTS, ICON_PNG_PATH, ICON_ICO_PATH
from shared.notification_service import get_notifications, mark_all_read
from shared.storage import read_collection


def set_window_icon(window):
    """Applies the official ParkSlot application icon to any Tkinter window."""
    try:
        if os.path.exists(ICON_ICO_PATH):
            window.iconbitmap(ICON_ICO_PATH)
        if os.path.exists(ICON_PNG_PATH):
            icon_img = tk.PhotoImage(file=ICON_PNG_PATH)
            window.iconphoto(True, icon_img)
            window._app_icon_ref = icon_img
    except Exception:
        pass


def apply_global_styles(root):
    """Applies modern ttk & CustomTkinter styles and window icon across the application."""
    set_window_icon(root)
    try:
        ctk.deactivate_automatic_dpi_awareness()
    except Exception:
        pass
    ctk.set_appearance_mode("light")
    ctk.set_default_color_theme("blue")
    root.configure(bg=COLORS["bg_main"])
    style = ttk.Style()
    try:
        style.theme_use("clam")
    except Exception:
        pass

    style.configure("Main.TFrame", background=COLORS["bg_main"])
    style.configure("Card.TFrame", background=COLORS["bg_card"], relief="solid", borderwidth=1)
    style.configure("Title.TLabel", background=COLORS["header_bg"], foreground=COLORS["header_text"], font=FONTS["title"])
    style.configure("SubTitle.TLabel", background=COLORS["header_bg"], foreground=COLORS["accent"], font=FONTS["subtitle"])
    style.configure("CardTitle.TLabel", background=COLORS["bg_card"], foreground=COLORS["text_dark"], font=FONTS["subtitle"])
    style.configure("CardBody.TLabel", background=COLORS["bg_card"], foreground=COLORS["text_dark"], font=FONTS["body"])
    style.configure("Muted.TLabel", background=COLORS["bg_card"], foreground=COLORS["text_muted"], font=FONTS["small"])

    style.configure("Primary.TButton", font=FONTS["body_bold"], background=COLORS["primary"], foreground="#FFFFFF")
    style.map("Primary.TButton", background=[("active", COLORS["primary_hover"])])
    style.configure("Success.TButton", font=FONTS["body_bold"], background=COLORS["success"], foreground="#FFFFFF")
    style.configure("Danger.TButton", font=FONTS["body_bold"], background=COLORS["danger"], foreground="#FFFFFF")
    style.configure("Secondary.TButton", font=FONTS["body"], background=COLORS["secondary"], foreground="#FFFFFF")

    style.configure("TEntry", padding=5, font=FONTS["body"])
    style.configure("TCombobox", padding=5, font=FONTS["body"])

    style.configure("Treeview.Heading", font=FONTS["body_bold"], background=COLORS["header_bg"], foreground=COLORS["header_text"])
    style.configure("Treeview", font=FONTS["body"], rowheight=28, background="#FFFFFF", fieldbackground="#FFFFFF")
    style.map("Treeview", background=[("selected", COLORS["primary"])], foreground=[("selected", "#FFFFFF")])


def center_window(window, width: int, height: int):
    """Centers a Tkinter window on the primary display."""
    window.update_idletasks()
    screen_width = window.winfo_screenwidth()
    screen_height = window.winfo_screenheight()
    x = max(0, int((screen_width - width) / 2))
    y = max(0, int((screen_height - height) / 2))
    window.geometry(f"{width}x{height}+{x}+{y}")


def create_header(parent, title_text: str, subtitle_text: str = "", on_logout=None):
    """Creates a consistent top navigation banner."""
    header = tk.Frame(parent, bg=COLORS["header_bg"], height=70, padx=20, pady=10)
    header.pack(fill="x", side="top")

    text_frame = tk.Frame(header, bg=COLORS["header_bg"])
    text_frame.pack(side="left", fill="y")

    title = tk.Label(text_frame, text=title_text, font=FONTS["title"], fg=COLORS["header_text"], bg=COLORS["header_bg"])
    title.pack(anchor="w")

    if subtitle_text:
        sub = tk.Label(text_frame, text=subtitle_text, font=FONTS["small"], fg=COLORS["accent"], bg=COLORS["header_bg"])
        sub.pack(anchor="w")

    if on_logout:
        btn_logout = tk.Button(
            header, text="Logout", font=FONTS["body_bold"],
            bg=COLORS["danger"], fg="#FFFFFF", activebackground="#B91C1C",
            activeforeground="#FFFFFF", bd=0, padx=14, pady=5, cursor="hand2",
            command=on_logout
        )
        btn_logout.pack(side="right", pady=5)

    return header


def create_card(parent, padx=15, pady=15):
    """Creates a card frame with border and white background."""
    card = tk.Frame(parent, bg=COLORS["bg_card"], bd=1, relief="solid", highlightthickness=0)
    card.pack(fill="both", expand=True, padx=padx, pady=pady)
    return card


class InactivityManager:
    """Automatically logs out an authenticated session after inactivity."""

    def __init__(self, root: tk.Tk, timeout_minutes: int, on_timeout):
        self.root = root
        self.timeout_ms = max(1, int(timeout_minutes)) * 60 * 1000
        self.on_timeout = on_timeout
        self._after_id = None
        self._active = False

    def start(self):
        self._active = True
        for ev in ("<Motion>", "<KeyPress>", "<ButtonPress>"):
            self.root.bind_all(ev, self._reset, add="+")
        self._schedule()

    def stop(self):
        self._active = False
        if self._after_id:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _reset(self, _event=None):
        if self._active:
            self._schedule()

    def _schedule(self):
        if self._after_id:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
        self._after_id = self.root.after(self.timeout_ms, self._trigger)

    def _trigger(self):
        if self._active:
            self.stop()
            self.on_timeout()


def create_sidebar_shell(container, portal_name: str, user_label: str,
                         nav_items: list[tuple], active_key: str,
                         on_logout, dark_mode: bool = False):
    """
    Builds a modern CustomTkinter sidebar + scrollable/expandable main content shell.
    nav_items: list of (key, label, command)
    Returns (content_frame, top_bar_frame).
    """
    sb_bg = "#0B132B" if dark_mode else "#1E293B"
    main_bg = "#0F172A" if dark_mode else COLORS["bg_main"]
    top_bg = "#111B38" if dark_mode else "#FFFFFF"
    top_fg = "#F8FAFC" if dark_mode else COLORS["text_dark"]
    sub_fg = "#94A3B8" if dark_mode else COLORS["text_muted"]

    shell = tk.Frame(container, bg=main_bg)
    shell.pack(fill="both", expand=True)

    # Left Sidebar
    sidebar = tk.Frame(shell, bg=sb_bg, width=225)
    sidebar.pack(side="left", fill="y")
    sidebar.pack_propagate(False)

    brand = tk.Frame(sidebar, bg=sb_bg, padx=16, pady=18)
    brand.pack(fill="x")
    tk.Label(brand, text="🅿️  PARKSLOT", font=("Segoe UI", 16, "bold"),
             bg=sb_bg, fg="#38BDF8").pack(anchor="w")
    tk.Label(brand, text=portal_name, font=("Segoe UI", 9),
             bg=sb_bg, fg="#94A3B8").pack(anchor="w", pady=(2, 0))

    tk.Frame(sidebar, bg="#334155", height=1).pack(fill="x", padx=12, pady=(0, 8))

    nav_scroll = ctk.CTkScrollableFrame(sidebar, fg_color=sb_bg, corner_radius=0)
    nav_scroll.pack(fill="both", expand=True, padx=6, pady=4)

    for key, label, cmd in nav_items:
        is_active = (key == active_key)
        btn = ctk.CTkButton(
            nav_scroll,
            text=label,
            anchor="w",
            height=36,
            corner_radius=8,
            font=("Segoe UI", 12, "bold" if is_active else "normal"),
            fg_color="#2563EB" if is_active else "transparent",
            hover_color="#1D4ED8" if is_active else "#334155",
            text_color="#FFFFFF" if is_active else "#CBD5E1",
            command=cmd
        )
        btn.pack(fill="x", pady=2, padx=4)

    footer = tk.Frame(sidebar, bg=sb_bg, padx=12, pady=12)
    footer.pack(fill="x", side="bottom")
    ctk.CTkButton(
        footer, text="🚪 Logout", height=34, corner_radius=8,
        fg_color="#DC2626", hover_color="#B91C1C",
        font=("Segoe UI", 12, "bold"), command=on_logout
    ).pack(fill="x")

    # Right side: Top Bar + Content Area
    right = tk.Frame(shell, bg=main_bg)
    right.pack(side="left", fill="both", expand=True)

    topbar = tk.Frame(right, bg=top_bg, height=54, padx=20)
    topbar.pack(fill="x")
    topbar.pack_propagate(False)

    tk.Label(topbar, text=user_label, font=("Segoe UI", 11, "bold"),
             bg=top_bg, fg=top_fg).pack(side="left", pady=14)
    tk.Label(topbar, text="Parking Made Easy!", font=("Segoe UI", 9),
             bg=top_bg, fg=sub_fg).pack(side="right", pady=14)

    tk.Frame(right, bg="#CBD5E1" if not dark_mode else "#1E2E56", height=1).pack(fill="x")

    content = tk.Frame(right, bg=main_bg)
    content.pack(fill="both", expand=True)
    return content, topbar


def show_qr_popup(parent, booking_id: int, qr_path: str, token: str):
    """Displays a modal popup with the booking QR code image and copyable token."""
    booking = next(
        (b for b in read_collection("bookings") if b.get("booking_id") == booking_id),
        None,
    )
    if not booking:
        raise ValueError(f"Booking #{booking_id} not found.")
    slot = next(
        (s for s in read_collection("parking_slots") if s.get("slot_id") == booking.get("slot_id")),
        {},
    )
    facility = next(
        (f for f in read_collection("facilities") if f.get("facility_id") == slot.get("facility_id")),
        {},
    )
    vehicle = next(
        (v for v in read_collection("vehicles") if v.get("vehicle_id") == booking.get("vehicle_id")),
        {},
    )
    user = next(
        (u for u in read_collection("users") if u.get("user_id") == booking.get("user_id")),
        {},
    )
    win = tk.Toplevel(parent)
    win.title(f"Booking QR Pass — #{booking_id}")
    win.geometry("420x590")
    win.resizable(False, False)
    win.configure(bg="#FFFFFF")
    win.grab_set()

    tk.Label(win, text=f"ParkSlot QR Pass #{booking_id}", font=("Segoe UI", 14, "bold"),
             bg="#FFFFFF", fg="#0F172A").pack(pady=(16, 4))
    ticket_text = (
        f"{user.get('full_name', '-')}  •  {vehicle.get('registration_number', '-')}\n"
        f"{facility.get('name', '-')} — {facility.get('location', '-')}\n"
        f"Slot {slot.get('slot_number', '-')}  •  {booking.get('booking_date', '')}\n"
        f"{booking.get('start_time', '')} - {booking.get('end_time', '')}"
    )
    tk.Label(win, text=ticket_text, font=("Segoe UI", 9), bg="#FFFFFF",
             fg="#334155", justify="center", wraplength=380).pack(pady=(0, 8))
    tk.Label(win, text="Present this QR code at the parking gate for Entry & Exit.",
             font=("Segoe UI", 8), bg="#FFFFFF", fg="#64748B").pack(pady=(0, 8))

    if os.path.exists(qr_path):
        pil_img = Image.open(qr_path).resize((220, 220))
        tk_img = ImageTk.PhotoImage(pil_img)
        lbl = tk.Label(win, image=tk_img, bg="#FFFFFF", bd=1, relief="solid")
        lbl.image = tk_img
        lbl.pack(pady=6)

    tk.Label(win, text="Verification Token:", font=("Segoe UI", 9, "bold"),
             bg="#FFFFFF", fg="#334155").pack(pady=(8, 2))
    ent = ttk.Entry(win, width=38)
    ent.insert(0, token)
    ent.config(state="readonly")
    ent.pack(pady=(0, 10))

    def copy_tok():
        win.clipboard_clear()
        win.clipboard_append(token)
        messagebox.showinfo("Copied", "QR Verification token copied to clipboard.", parent=win)

    btn_row = tk.Frame(win, bg="#FFFFFF")
    btn_row.pack(pady=6)
    ctk.CTkButton(btn_row, text="Copy Token", width=110, command=copy_tok).pack(side="left", padx=6)
    ctk.CTkButton(btn_row, text="Close", width=90, fg_color="#475569", command=win.destroy).pack(side="left", padx=6)


def render_notifications_panel(parent, role: str, recipient_id: int, dark_mode: bool = False):
    """Renders an in-app notification center inside the given parent frame."""
    bg = "#111B38" if dark_mode else "#FFFFFF"
    fg = "#F8FAFC" if dark_mode else "#0F172A"
    muted = "#94A3B8" if dark_mode else "#64748B"

    card = tk.Frame(parent, bg=bg, bd=1, relief="solid", padx=16, pady=14)
    card.pack(fill="both", expand=True, padx=20, pady=15)

    hdr = tk.Frame(card, bg=bg)
    hdr.pack(fill="x", pady=(0, 10))
    tk.Label(hdr, text="🔔 In-App Notifications", font=("Segoe UI", 13, "bold"),
             bg=bg, fg=fg).pack(side="left")

    cols = ("id", "status", "title", "message", "time")
    tree = ttk.Treeview(card, columns=cols, show="headings", height=12)
    tree.heading("id", text="ID")
    tree.heading("status", text="State")
    tree.heading("title", text="Title")
    tree.heading("message", text="Message")
    tree.heading("time", text="Timestamp")

    tree.column("id", width=50, anchor="center")
    tree.column("status", width=70, anchor="center")
    tree.column("title", width=170)
    tree.column("message", width=420)
    tree.column("time", width=140, anchor="center")
    tree.pack(fill="both", expand=True)

    def load():
        for r in tree.get_children():
            tree.delete(r)
        for n in get_notifications(role, recipient_id):
            st = "Read" if n["is_read"] else "NEW"
            tree.insert("", "end", values=(n["notification_id"], st, n["title"], n["message"], n["created_at"]))

    def mark_read():
        mark_all_read(role, recipient_id)
        load()

    btn_row = tk.Frame(card, bg=bg)
    btn_row.pack(fill="x", pady=(10, 0))
    ctk.CTkButton(btn_row, text="✓ Mark All Read", width=130, command=mark_read).pack(side="left", padx=(0, 8))
    ctk.CTkButton(btn_row, text="🔄 Refresh", width=100, fg_color="#475569", command=load).pack(side="left")
    tk.Label(btn_row, text="Email alerts are also sent automatically when SMTP is configured in Admin Settings.",
             font=("Segoe UI", 8), bg=bg, fg=muted).pack(side="right")

    load()
