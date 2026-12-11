import tkinter as tk
import customtkinter as ctk
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from shared.storage import read_collection


class AnalyticsDashboardFrame(tk.Frame):
    """Matplotlib-powered analytics dashboard for Owner (scoped) or Admin (global)."""

    def __init__(self, parent, owner_id: int = None, dark_mode: bool = False):
        self.bg = "#0F172A" if dark_mode else "#F1F5F9"
        self.card_bg = "#111B38" if dark_mode else "#FFFFFF"
        self.fg = "#F8FAFC" if dark_mode else "#0F172A"
        self.owner_id = owner_id
        self.dark_mode = dark_mode
        super().__init__(parent, bg=self.bg)
        self._build_ui()

    def _query_metrics(self) -> dict:
        facs = read_collection("facilities")
        if self.owner_id is not None:
            fac_ids = {f["facility_id"] for f in facs if f.get("owner_id") == self.owner_id}
            scoped_facs = [f for f in facs if f.get("owner_id") == self.owner_id]
        else:
            fac_ids = {f["facility_id"] for f in facs}
            scoped_facs = facs

        slots = [s for s in read_collection("parking_slots") if s.get("facility_id") in fac_ids]
        slot_map = {s["slot_id"]: s for s in slots}
        fac_map = {f["facility_id"]: f for f in scoped_facs}

        slot_counts = {}
        for s in slots:
            st = s.get("current_status", "Available")
            slot_counts[st] = slot_counts.get(st, 0) + 1

        bookings = [b for b in read_collection("bookings") if b.get("slot_id") in slot_map]
        booking_map = {b["booking_id"]: b for b in bookings}
        total_bookings = len(bookings)

        sessions = {s["session_id"]: s for s in read_collection("sessions") if s.get("booking_id") in booking_map}
        payments = [p for p in read_collection("payments") if p.get("session_id") in sessions]

        daily_totals = {}
        monthly_totals = {}
        for p in payments:
            paid_at = str(p.get("paid_at") or "")
            amt = float(p.get("amount") or 0.0)
            if len(paid_at) >= 10:
                d = paid_at[:10]
                m = paid_at[:7]
                daily_totals[d] = daily_totals.get(d, 0.0) + amt
                monthly_totals[m] = monthly_totals.get(m, 0.0) + amt

        daily_rev = sorted(daily_totals.items())[-14:]
        monthly_rev = sorted(monthly_totals.items())[-12:]

        fac_booking_counts = {f["facility_id"]: 0 for f in scoped_facs}
        for b in bookings:
            sl = slot_map.get(b["slot_id"])
            if sl and sl["facility_id"] in fac_booking_counts:
                fac_booking_counts[sl["facility_id"]] += 1
        top_facs = sorted(
            [(fac_map[fid]["name"], cnt) for fid, cnt in fac_booking_counts.items()],
            key=lambda x: x[1],
            reverse=True
        )[:6]

        vehicles = {v["vehicle_id"]: v for v in read_collection("vehicles")}
        veh_counts = {}
        for b in bookings:
            vt = vehicles.get(b["vehicle_id"], {}).get("vehicle_type", "Other")
            veh_counts[vt] = veh_counts.get(vt, 0) + 1
        veh_stats = list(veh_counts.items())

        return {
            "slot_counts": slot_counts,
            "total_bookings": total_bookings,
            "daily_rev": daily_rev,
            "monthly_rev": monthly_rev,
            "top_facs": top_facs,
            "veh_stats": veh_stats,
        }

    def _build_ui(self):
        scroll = ctk.CTkScrollableFrame(self, fg_color=self.bg, corner_radius=0)
        scroll.pack(fill="both", expand=True, padx=15, pady=10)

        m = self._query_metrics()
        sc = m["slot_counts"]
        total_slots = sum(sc.values())
        avail = sc.get("Available", 0)
        occ = sc.get("Occupied", 0)
        res = sc.get("Reserved", 0)
        maint = sc.get("Maintenance", 0) + sc.get("Inactive", 0)
        today_rev = sum(r[1] for r in m["daily_rev"][-1:]) if m["daily_rev"] else 0.0
        month_rev = sum(r[1] for r in m["monthly_rev"][-1:]) if m["monthly_rev"] else 0.0

        # KPI Row
        kpi_row = tk.Frame(scroll, bg=self.bg)
        kpi_row.pack(fill="x", pady=(0, 12))
        for title, val, col in [
            ("Total Slots", total_slots, "#2563EB"),
            ("Available", avail, "#16A34A"),
            ("Occupied", occ, "#DC2626"),
            ("Reserved", res, "#D97706"),
            ("Maintenance", maint, "#64748B"),
            ("Total Bookings", m["total_bookings"], "#7C3AED"),
            ("Latest Daily Rev", f"₹{today_rev:.0f}", "#059669"),
            ("Latest Monthly Rev", f"₹{month_rev:.0f}", "#0EA5E9"),
        ]:
            box = tk.Frame(kpi_row, bg=self.card_bg, bd=1, relief="solid", padx=10, pady=8)
            box.pack(side="left", fill="both", expand=True, padx=4)
            tk.Label(box, text=str(val), font=("Segoe UI", 14, "bold"), bg=self.card_bg, fg=col).pack()
            tk.Label(box, text=title, font=("Segoe UI", 8), bg=self.card_bg, fg=self.fg).pack()

        # Matplotlib Figure (2x2 Grid)
        fig = Figure(figsize=(10.5, 6.8), dpi=95, facecolor=self.card_bg)
        ax1 = fig.add_subplot(221)
        ax2 = fig.add_subplot(222)
        ax3 = fig.add_subplot(223)
        ax4 = fig.add_subplot(224)

        txt_col = "#F8FAFC" if self.dark_mode else "#0F172A"
        for ax in (ax1, ax2, ax3, ax4):
            ax.set_facecolor(self.card_bg)
            ax.tick_params(colors=txt_col, labelsize=8)
            for spine in ax.spines.values():
                spine.set_color("#475569")

        # 1. Pie Chart: Slot Status
        pie_labels, pie_vals, pie_cols = [], [], []
        for lbl, val, col in [("Available", avail, "#16A34A"), ("Occupied", occ, "#DC2626"),
                              ("Reserved", res, "#D97706"), ("Maintenance", maint, "#64748B")]:
            if val > 0:
                pie_labels.append(f"{lbl} ({val})")
                pie_vals.append(val)
                pie_cols.append(col)
        if pie_vals:
            ax1.pie(pie_vals, labels=pie_labels, colors=pie_cols, autopct="%1.0f%%",
                    textprops={"color": txt_col, "fontsize": 8})
        else:
            ax1.text(0.5, 0.5, "No Slots Data", ha="center", va="center", color=txt_col)
        ax1.set_title("Slot Utilization Breakdown", color=txt_col, fontsize=10, fontweight="bold")

        # 2. Line Chart: Daily Revenue
        if m["daily_rev"]:
            days = [r[0][-5:] for r in m["daily_rev"]]
            revs = [float(r[1]) for r in m["daily_rev"]]
            ax2.plot(days, revs, marker="o", color="#38BDF8", linewidth=2)
            ax2.fill_between(days, revs, color="#38BDF8", alpha=0.15)
        else:
            ax2.text(0.5, 0.5, "No Revenue Data Yet", ha="center", va="center", color=txt_col)
        ax2.set_title("Daily Revenue Trend (₹)", color=txt_col, fontsize=10, fontweight="bold")
        ax2.tick_params(axis="x", rotation=25)

        # 3. Bar Chart: Top Booked Facilities
        if m["top_facs"]:
            f_names = [r[0][:14] for r in m["top_facs"]]
            f_cnts = [int(r[1]) for r in m["top_facs"]]
            ax3.bar(f_names, f_cnts, color="#2563EB")
        else:
            ax3.text(0.5, 0.5, "No Facility Data", ha="center", va="center", color=txt_col)
        ax3.set_title("Most Booked Facilities", color=txt_col, fontsize=10, fontweight="bold")
        ax3.tick_params(axis="x", rotation=15)

        # 4. Bar Chart: Vehicle-Type & Monthly Stats
        if m["veh_stats"]:
            v_types = [r[0] for r in m["veh_stats"]]
            v_cnts = [int(r[1]) for r in m["veh_stats"]]
            ax4.bar(v_types, v_cnts, color=["#16A34A", "#F59E0B", "#7C3AED"][:len(v_types)])
        else:
            ax4.text(0.5, 0.5, "No Vehicle Booking Data", ha="center", va="center", color=txt_col)
        ax4.set_title("Bookings by Vehicle Type", color=txt_col, fontsize=10, fontweight="bold")

        fig.tight_layout(pad=2.0)

        chart_card = tk.Frame(scroll, bg=self.card_bg, bd=1, relief="solid")
        chart_card.pack(fill="both", expand=True, padx=4, pady=4)
        canvas = FigureCanvasTkAgg(fig, master=chart_card)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True, padx=8, pady=8)
