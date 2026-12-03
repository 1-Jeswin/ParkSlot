import tkinter as tk
from tkinter import ttk, messagebox
import customtkinter as ctk
from shared.database import get_db_connection


STATUS_COLORS = {
    "Available":   ("#16A34A", "#FFFFFF", "Available"),
    "Occupied":    ("#DC2626", "#FFFFFF", "Occupied"),
    "Reserved":    ("#D97706", "#FFFFFF", "Reserved"),
    "Maintenance": ("#64748B", "#FFFFFF", "Maintenance"),
    "Inactive":    ("#64748B", "#FFFFFF", "Maintenance"),
}


class ParkingMapFrame(tk.Frame):
    """Visual grid layout of parking slots color-coded by live status."""

    def __init__(self, parent, owner_id: int = None, on_slot_click=None, dark_mode: bool = False):
        bg = "#0F172A" if dark_mode else "#F1F5F9"
        super().__init__(parent, bg=bg)
        self.owner_id = owner_id
        self.on_slot_click = on_slot_click
        self.dark_mode = dark_mode
        self.card_bg = "#111B38" if dark_mode else "#FFFFFF"
        self.fg = "#F8FAFC" if dark_mode else "#0F172A"
        self.fac_map = {}

        self._build_ui()
        self.refresh_map()

    def _build_ui(self):
        top = tk.Frame(self, bg=self.card_bg, bd=1, relief="solid", padx=15, pady=10)
        top.pack(fill="x", padx=20, pady=(15, 10))

        tk.Label(top, text="Facility:", font=("Segoe UI", 10, "bold"),
                 bg=self.card_bg, fg=self.fg).pack(side="left", padx=(0, 6))

        self.combo_fac = ttk.Combobox(top, state="readonly", width=28)
        self.combo_fac.pack(side="left", padx=(0, 12))
        self.combo_fac.bind("<<ComboboxSelected>>", lambda _e: self.refresh_map())

        ctk.CTkButton(top, text="🔄 Refresh Map", width=120, height=30,
                      command=self.refresh_map).pack(side="left", padx=4)

        # Legend
        legend = tk.Frame(top, bg=self.card_bg)
        legend.pack(side="right")
        for label, col in [("Available", "#16A34A"), ("Occupied", "#DC2626"),
                           ("Reserved", "#D97706"), ("Maintenance", "#64748B")]:
            box = tk.Frame(legend, bg=col, width=14, height=14)
            box.pack(side="left", padx=(10, 4))
            tk.Label(legend, text=label, font=("Segoe UI", 9),
                     bg=self.card_bg, fg=self.fg).pack(side="left")

        self.grid_scroll = ctk.CTkScrollableFrame(self, fg_color=self.card_bg, corner_radius=8)
        self.grid_scroll.pack(fill="both", expand=True, padx=20, pady=(0, 15))

        self._load_facilities()

    def _load_facilities(self):
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            if self.owner_id is not None:
                cur.execute("SELECT facility_id, name FROM parking_facilities WHERE owner_id = ? ORDER BY name;",
                            (self.owner_id,))
            else:
                cur.execute("SELECT facility_id, name FROM parking_facilities ORDER BY name;")
            rows = cur.fetchall()
        finally:
            conn.close()

        self.fac_map = {r["name"]: r["facility_id"] for r in rows}
        names = list(self.fac_map.keys())
        self.combo_fac["values"] = names
        if names and not self.combo_fac.get():
            self.combo_fac.current(0)

    def refresh_map(self):
        for w in self.grid_scroll.winfo_children():
            w.destroy()

        fac_name = self.combo_fac.get()
        if not fac_name or fac_name not in self.fac_map:
            tk.Label(self.grid_scroll, text="No parking facilities found.",
                     font=("Segoe UI", 11), bg=self.card_bg, fg=self.fg).pack(pady=30)
            return

        fac_id = self.fac_map[fac_name]
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """SELECT ps.slot_id, ps.slot_number, ps.vehicle_type, ps.floor_zone, ps.current_status,
                          pf.name AS facility_name, pf.location, COALESCE(pr.rate_per_hour, 30.0) AS rate
                   FROM parking_slots ps
                   JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
                   LEFT JOIN parking_rates pr ON (ps.facility_id = pr.facility_id AND ps.vehicle_type = pr.vehicle_type)
                   WHERE ps.facility_id = ?
                   ORDER BY ps.slot_number ASC;""",
                (fac_id,)
            )
            slots = [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()

        if not slots:
            tk.Label(self.grid_scroll, text="No slots configured for this facility.",
                     font=("Segoe UI", 11), bg=self.card_bg, fg=self.fg).pack(pady=30)
            return

        cols = 5
        for idx, s in enumerate(slots):
            bg_col, fg_col, label_stat = STATUS_COLORS.get(s["current_status"], ("#64748B", "#FFFFFF", s["current_status"]))
            icon = "🚗" if s["vehicle_type"] == "Car" else ("🏍️" if s["vehicle_type"] == "Bike" else "🚙")

            tile = tk.Frame(self.grid_scroll, bg=bg_col, width=148, height=96,
                            bd=0, highlightthickness=2, highlightbackground="#0F172A", cursor="hand2")
            tile.grid(row=idx // cols, column=idx % cols, padx=8, pady=8, sticky="nsew")
            tile.pack_propagate(False)

            l1 = tk.Label(tile, text=f"{icon} {s['slot_number']}", font=("Segoe UI", 12, "bold"),
                          bg=bg_col, fg=fg_col)
            l1.pack(pady=(10, 2))
            l2 = tk.Label(tile, text=f"{s['vehicle_type']} • {s['floor_zone']}", font=("Segoe UI", 8),
                          bg=bg_col, fg=fg_col)
            l2.pack()
            l3 = tk.Label(tile, text=f"{label_stat} (₹{s['rate']:.0f}/hr)", font=("Segoe UI", 8, "bold"),
                          bg=bg_col, fg=fg_col)
            l3.pack(pady=(2, 0))

            if self.on_slot_click:
                for widget in (tile, l1, l2, l3):
                    widget.bind("<Button-1>", lambda _e, slot=s: self.on_slot_click(slot, self.refresh_map))

        for c in range(cols):
            self.grid_scroll.grid_columnconfigure(c, weight=1)
