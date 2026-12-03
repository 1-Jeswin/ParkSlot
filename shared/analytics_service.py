import tkinter as tk
import customtkinter as ctk
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from shared.database import get_db_connection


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
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            owner_filter = "WHERE pf.owner_id = ?" if self.owner_id is not None else ""
            params = (self.owner_id,) if self.owner_id is not None else ()

            cur.execute(
                f"""SELECT ps.current_status, COUNT(*)
                    FROM parking_slots ps
                    JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
                    {owner_filter}
                    GROUP BY ps.current_status;""",
                params
            )
            slot_counts = dict(cur.fetchall())

            cur.execute(
                f"""SELECT COUNT(b.booking_id)
                    FROM bookings b
                    JOIN parking_slots ps ON b.slot_id = ps.slot_id
                    JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
                    {owner_filter};""",
                params
            )
            total_bookings = cur.fetchone()[0]

            # Daily revenue (last 14 days)
            cur.execute(
                f"""SELECT date(fp.paid_at) AS d, COALESCE(SUM(fp.amount), 0.0)
                    FROM fees_payments fp
                    JOIN parking_sessions sess ON fp.session_id = sess.session_id
                    JOIN bookings b ON sess.booking_id = b.booking_id
                    JOIN parking_slots ps ON b.slot_id = ps.slot_id
                    JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
                    {owner_filter}
                    GROUP BY date(fp.paid_at)
                    ORDER BY d ASC LIMIT 14;""",
                params
            )
            daily_rev = cur.fetchall()

            # Monthly revenue
            cur.execute(
                f"""SELECT strftime('%Y-%m', fp.paid_at) AS m, COALESCE(SUM(fp.amount), 0.0)
                    FROM fees_payments fp
                    JOIN parking_sessions sess ON fp.session_id = sess.session_id
                    JOIN bookings b ON sess.booking_id = b.booking_id
                    JOIN parking_slots ps ON b.slot_id = ps.slot_id
                    JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
                    {owner_filter}
                    GROUP BY m
                    ORDER BY m ASC LIMIT 12;""",
                params
            )
            monthly_rev = cur.fetchall()

            # Top facilities
            cur.execute(
                f"""SELECT pf.name, COUNT(b.booking_id) AS cnt
                    FROM parking_facilities pf
                    LEFT JOIN parking_slots ps ON pf.facility_id = ps.facility_id
                    LEFT JOIN bookings b ON ps.slot_id = b.slot_id
                    {owner_filter}
                    GROUP BY pf.facility_id
                    ORDER BY cnt DESC LIMIT 6;""",
                params
            )
            top_facs = cur.fetchall()

            # Vehicle type stats
            cur.execute(
                f"""SELECT v.vehicle_type, COUNT(b.booking_id)
                    FROM bookings b
                    JOIN vehicles v ON b.vehicle_id = v.vehicle_id
                    JOIN parking_slots ps ON b.slot_id = ps.slot_id
                    JOIN parking_facilities pf ON ps.facility_id = pf.facility_id
                    {owner_filter}
                    GROUP BY v.vehicle_type;""",
                params
            )
            veh_stats = cur.fetchall()

            return {
                "slot_counts": slot_counts,
                "total_bookings": total_bookings,
                "daily_rev": daily_rev,
                "monthly_rev": monthly_rev,
                "top_facs": top_facs,
                "veh_stats": veh_stats,
            }
        finally:
            conn.close()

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
