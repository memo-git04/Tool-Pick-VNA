"""Panel hiển thị Productivity Realtime theo Picker (1 Giờ & Tổng ca) cho tab Picker Control (VNA)."""
from datetime import datetime, timedelta
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..core import api, vna_config as vc, vna_logic as vl


class _NumItem(QTableWidgetItem):
    """Item bảng hỗ trợ sort đúng theo giá trị số thực."""

    def __init__(self, text, num_val=0.0):
        super().__init__(text)
        self._num = float(num_val)
        self.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def __lt__(self, other):
        if isinstance(other, _NumItem):
            return self._num < other._num
        return super().__lt__(other)


class ProdFetchJob(QThread):
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, session, total_from, total_to, hour_from, hour_to, email):
        super().__init__()
        self.session = session
        self.total_from = int(total_from)
        self.total_to = int(total_to)
        self.hour_from = int(hour_from)
        self.hour_to = int(hour_to)
        self.email = email

    def run(self):
        try:
            total_data = api.productivity_range(self.session, self.total_from, self.total_to, self.email)
            hour_data = api.productivity_range(self.session, self.hour_from, self.hour_to, self.email)
            self.done.emit({"total": total_data, "hour": hour_data})
        except Exception as e:
            self.failed.emit(f"{type(e).__name__}: {e}")


class VnaProductivityPanel(QWidget):
    """View Productivity Realtime: so sánh 1 Giờ vs Tổng ca với Target (Xanh/Đỏ)."""

    status_message = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._total_data = None
        self._hour_data = None
        self._merged = {"summary_total": {}, "summary_hour": {}, "rows": []}
        self._search_text = ""
        self._total_start_hr = 7
        self._day_shift = True
        self._fetch_job = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # ---- 1. Thanh lọc thời gian & Target ----
        flt = QFrame()
        flt.setObjectName("vnaCard")
        flay = QHBoxLayout(flt)
        flay.setContentsMargins(10, 6, 10, 6)
        flay.setSpacing(6)

        flay.addWidget(QLabel("Ca / Tổng:"))
        self.cb_preset = QComboBox()
        self.cb_preset.addItems([
            "Ca ngày (07:00 → nay)",
            "Ca đêm (19:00 → nay)",
            "Từ 00:00 → nay",
            "Tùy chỉnh",
        ])
        self.cb_preset.currentIndexChanged.connect(self._on_preset_changed)
        flay.addWidget(self.cb_preset)

        self.cb_from = QComboBox()
        self.cb_to = QComboBox()
        for h in range(24):
            self.cb_from.addItem(f"{h:02d}:00", h)
            self.cb_to.addItem(f"{h:02d}:59", h)
        self.cb_from.setCurrentIndex(7)
        self.cb_to.setCurrentIndex(datetime.now().hour)
        self.cb_from.currentIndexChanged.connect(self._on_custom_range_changed)
        self.cb_to.currentIndexChanged.connect(self._on_custom_range_changed)
        flay.addWidget(self.cb_from)
        flay.addWidget(QLabel("→"))
        flay.addWidget(self.cb_to)

        flay.addSpacing(8)
        flay.addWidget(QLabel("Khung 1h:"))
        self.btn_prev_hr = QPushButton("◀")
        self.btn_prev_hr.setFixedWidth(28)
        self.btn_prev_hr.setCursor(Qt.PointingHandCursor)
        self.btn_prev_hr.clicked.connect(lambda: self._shift_hour(-1))
        flay.addWidget(self.btn_prev_hr)

        self.cb_hour = QComboBox()
        for h in range(24):
            self.cb_hour.addItem(f"{h:02d}:00–{h:02d}:59", h)
        self.cb_hour.setCurrentIndex(datetime.now().hour)
        self.cb_hour.currentIndexChanged.connect(self._on_hour_changed)
        flay.addWidget(self.cb_hour)

        self.btn_next_hr = QPushButton("▶")
        self.btn_next_hr.setFixedWidth(28)
        self.btn_next_hr.setCursor(Qt.PointingHandCursor)
        self.btn_next_hr.clicked.connect(lambda: self._shift_hour(1))
        flay.addWidget(self.btn_next_hr)

        flay.addSpacing(8)
        flay.addWidget(QLabel("Target:"))
        self.sp_target = QSpinBox()
        self.sp_target.setRange(10, 2000)
        self.sp_target.setSingleStep(10)
        self.sp_target.setValue(vc.DEFAULT_PROD_TARGET)
        self.sp_target.setSuffix(" /h")
        self.sp_target.valueChanged.connect(self._recompute_and_render)
        flay.addWidget(self.sp_target)

        self.cb_filter = QComboBox()
        self.cb_filter.addItems(["Tất cả", "🔴 Chưa đạt (<Target)", "🟢 Đạt (>=Target)"])
        self.cb_filter.currentIndexChanged.connect(self._render_table)
        flay.addWidget(self.cb_filter)
        flay.addStretch()
        root.addWidget(flt)

        # ---- 2. 2 Thẻ KPI Tổng quan (Tổng ca & 1 Giờ) ----
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)
        self.card_total, self.lbl_kpi_total_title, self.lbl_kpi_total_val, self.lbl_kpi_total_sub = self._make_kpi_card(
            "Tổng ca (07:00 → nay)"
        )
        self.card_hour, self.lbl_kpi_hour_title, self.lbl_kpi_hour_val, self.lbl_kpi_hour_sub = self._make_kpi_card(
            "Khung 1 giờ"
        )
        kpi_row.addWidget(self.card_total, 1)
        kpi_row.addWidget(self.card_hour, 1)
        root.addLayout(kpi_row)

        # ---- 3. Bảng Productivity ----
        self.tbl = QTableWidget(0, 9)
        self.tbl.setHorizontalHeaderLabels([
            "#", "Picker",
            "1h Items", "1h Man Hr", "1h Prod (/h)",
            "Total Items", "Total Man Hr", "Total Prod (/h)",
            "Đánh giá",
        ])
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setSortingEnabled(True)
        self.tbl.verticalHeader().setVisible(False)
        hdr = self.tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        for col in range(2, 9):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.tbl.itemSelectionChanged.connect(self._on_row_selected)
        root.addWidget(self.tbl, 1)

        # ---- 4. Dải chi tiết từng giờ của picker đang chọn ----
        self.lbl_hourly = QLabel("Chọn một dòng Picker để xem sản lượng từng giờ trong ca.")
        self.lbl_hourly.setWordWrap(True)
        self.lbl_hourly.setStyleSheet(
            "background:#F8FAFC; border:1px solid #E2E8F0; border-radius:6px; padding:6px 10px; color:#334155; font-size:12px;"
        )
        root.addWidget(self.lbl_hourly)

        self._sync_preset_combos()

    def _make_kpi_card(self, title):
        card = QFrame()
        card.setStyleSheet("QFrame { background:#F8FAFC; border:1px solid #CBD5E1; border-radius:8px; }")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(10)

        left = QVBoxLayout()
        left.setSpacing(2)
        lbl_t = QLabel(title)
        lbl_t.setStyleSheet("font-size:12px; font-weight:600; color:#334155; border:none; background:transparent;")
        lbl_s = QLabel("Chưa tải dữ liệu")
        lbl_s.setStyleSheet("font-size:11px; color:#64748B; border:none; background:transparent;")
        left.addWidget(lbl_t)
        left.addWidget(lbl_s)
        lay.addLayout(left, 1)

        lbl_v = QLabel("—")
        lbl_v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lbl_v.setStyleSheet("font-size:20px; font-weight:700; color:#0F172A; border:none; background:transparent;")
        lay.addWidget(lbl_v)
        return card, lbl_t, lbl_v, lbl_s

    def set_day_shift(self, day_shift):
        self._day_shift = bool(day_shift)
        if self.cb_preset.currentIndex() in (0, 1):
            self.cb_preset.blockSignals(True)
            self.cb_preset.setCurrentIndex(0 if self._day_shift else 1)
            self.cb_preset.blockSignals(False)
            self._sync_preset_combos()

    def _sync_preset_combos(self):
        idx = self.cb_preset.currentIndex()
        now_hr = datetime.now().hour
        custom = idx == 3
        self.cb_from.setEnabled(custom)
        self.cb_to.setEnabled(custom)
        if custom:
            return
        self.cb_from.blockSignals(True)
        self.cb_to.blockSignals(True)
        if idx == 0:
            self.cb_from.setCurrentIndex(7)
            self.cb_to.setCurrentIndex(max(7, now_hr))
        elif idx == 1:
            self.cb_from.setCurrentIndex(19)
            self.cb_to.setCurrentIndex(now_hr)
        elif idx == 2:
            self.cb_from.setCurrentIndex(0)
            self.cb_to.setCurrentIndex(now_hr)
        self.cb_from.blockSignals(False)
        self.cb_to.blockSignals(False)

    def _on_preset_changed(self):
        self._sync_preset_combos()
        self.refresh_from_host()

    def _on_custom_range_changed(self):
        if self.cb_preset.currentIndex() == 3:
            self.refresh_from_host()

    def _on_hour_changed(self):
        self.refresh_from_host()

    def _shift_hour(self, delta):
        idx = (self.cb_hour.currentIndex() + delta) % 24
        self.cb_hour.setCurrentIndex(idx)

    def _compute_time_windows(self):
        now = datetime.now()
        today_0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        from_hr = int(self.cb_from.currentData())
        to_hr = int(self.cb_to.currentData())
        if self.cb_preset.currentIndex() == 1 and now.hour < 19:
            # Ca đêm qua ngày mới (vd 19:00 hôm qua -> hiện tại)
            total_start = (today_0 - timedelta(days=1)).replace(hour=from_hr)
            total_end = today_0.replace(hour=to_hr, minute=59, second=59)
        else:
            total_start = today_0.replace(hour=from_hr)
            if to_hr < from_hr:
                to_hr = from_hr
            total_end = today_0.replace(hour=to_hr, minute=59, second=59)

        one_hr = int(self.cb_hour.currentData())
        if self.cb_preset.currentIndex() == 1 and now.hour < 19 and one_hr >= 19:
            hr_start = (today_0 - timedelta(days=1)).replace(hour=one_hr)
        else:
            hr_start = today_0.replace(hour=one_hr)
        hr_end = hr_start + timedelta(seconds=3599)

        self._total_start_hr = from_hr
        return int(total_start.timestamp()), int(total_end.timestamp()), int(hr_start.timestamp()), int(hr_end.timestamp())

    def refresh_from_host(self):
        """Gọi API Productivity nếu session đã sẵn sàng (tìm parent VnaControlTab)."""
        p = self.parent()
        while p is not None and not hasattr(p, "host"):
            p = p.parent()
        if p is not None and p.host.session.state == "ready":
            email = p.host.cfg.get("user_email") or p.host.session.user_email
            self.fetch(p.host.session, email)

    def fetch(self, session, email):
        if not email:
            self.status_message.emit("Thiếu user_email (vào Setting nhập Email hoặc mở trang Productivity trên Chrome).")
            return
        if self._fetch_job and self._fetch_job.isRunning():
            return
        t_from, t_to, h_from, h_to = self._compute_time_windows()
        self.status_message.emit("Đang tải Productivity realtime (Tổng ca & 1 Giờ)...")
        self._fetch_job = ProdFetchJob(session, t_from, t_to, h_from, h_to, email)
        self._fetch_job.done.connect(self._on_fetched)
        self._fetch_job.failed.connect(self._on_failed)
        self._fetch_job.start()

    def _on_fetched(self, payload):
        self._total_data = payload.get("total")
        self._hour_data = payload.get("hour")
        self._recompute_and_render()
        cnt = len(self._merged.get("rows") or [])
        self.status_message.emit(f"Đã tải Productivity: {cnt} picker.")

    def _on_failed(self, err):
        self.status_message.emit(f"Lỗi tải Productivity: {err}")

    def apply_search_filter(self, text):
        self._search_text = str(text or "").strip().lower()
        self._render_table()

    def _recompute_and_render(self):
        target = int(self.sp_target.value())
        self._merged = vl.merge_productivity_views(self._total_data, self._hour_data, target=target)
        self._render_kpis(target)
        self._render_table()

    def _style_kpi_card(self, card, lbl_val, hit, has_data):
        if not has_data:
            card.setStyleSheet("QFrame { background:#F8FAFC; border:1px solid #CBD5E1; border-radius:8px; }")
            lbl_val.setStyleSheet("font-size:20px; font-weight:700; color:#475569; border:none; background:transparent;")
        elif hit:
            card.setStyleSheet("QFrame { background:#ECFDF5; border:1px solid #6EE7B7; border-radius:8px; }")
            lbl_val.setStyleSheet("font-size:20px; font-weight:700; color:#065F46; border:none; background:transparent;")
        else:
            card.setStyleSheet("QFrame { background:#FEF2F2; border:1px solid #FCA5A5; border-radius:8px; }")
            lbl_val.setStyleSheet("font-size:20px; font-weight:700; color:#991B1B; border:none; background:transparent;")

    def _render_kpis(self, target):
        from_hr = int(self.cb_from.currentData())
        to_hr = int(self.cb_to.currentData())
        one_hr_txt = self.cb_hour.currentText()

        st = self._merged.get("summary_total") or {}
        sh = self._merged.get("summary_hour") or {}

        self.lbl_kpi_total_title.setText(f"Tổng ca ({from_hr:02d}:00–{to_hr:02d}:59)")
        if st.get("picker_count"):
            self.lbl_kpi_total_val.setText(f"{st['efficiency']:.2f} / {target}")
            self.lbl_kpi_total_sub.setText(
                f"Throughput: {st['items']:,} · Man Hr: {st['man_hour']:.2f}h · Đạt target: {st['hit_count']}/{st['picker_count']}"
            )
            self._style_kpi_card(self.card_total, self.lbl_kpi_total_val, st["hit"], True)
        else:
            self.lbl_kpi_total_val.setText("—")
            self.lbl_kpi_total_sub.setText("Chưa có dữ liệu")
            self._style_kpi_card(self.card_total, self.lbl_kpi_total_val, False, False)

        self.lbl_kpi_hour_title.setText(f"Khung 1 giờ ({one_hr_txt})")
        if sh.get("picker_count"):
            self.lbl_kpi_hour_val.setText(f"{sh['efficiency']:.2f} / {target}")
            self.lbl_kpi_hour_sub.setText(
                f"Throughput: {sh['items']:,} · Man Hr: {sh['man_hour']:.2f}h · Đạt target: {sh['hit_count']}/{sh['picker_count']}"
            )
            self._style_kpi_card(self.card_hour, self.lbl_kpi_hour_val, sh["hit"], True)
        else:
            self.lbl_kpi_hour_val.setText("—")
            self.lbl_kpi_hour_sub.setText("Không có picker hoạt động trong giờ này")
            self._style_kpi_card(self.card_hour, self.lbl_kpi_hour_val, False, False)

    def _render_table(self):
        rows = self._merged.get("rows") or []
        flt_idx = self.cb_filter.currentIndex()
        q = self._search_text

        filtered = []
        for r in rows:
            if q and q not in r["name"].lower() and q not in r["email"].lower():
                continue
            # Đánh giá ưu tiên 1h nếu picker có làm trong khung 1h, ngược lại lấy Total
            effective_hit = r["hour_hit"] if r["hour_hit"] is not None else r["total_hit"]
            if flt_idx == 1 and effective_hit:
                continue
            if flt_idx == 2 and not effective_hit:
                continue
            filtered.append(r)

        bold = QFont()
        bold.setBold(True)
        green_fg, green_bg = QColor("#065F46"), QColor("#ECFDF5")
        red_fg, red_bg = QColor("#991B1B"), QColor("#FEF2F2")
        muted_fg = QColor("#94A3B8")

        self.tbl.setSortingEnabled(False)
        self.tbl.setRowCount(len(filtered))
        for idx, r in enumerate(filtered):
            rank_it = _NumItem(str(idx + 1), idx + 1)
            rank_it.setTextAlignment(Qt.AlignCenter)

            picker_it = QTableWidgetItem(f"{r['name']}\n{r['email']}")
            picker_it.setData(Qt.UserRole, r)

            has_1h = r["hour_hit"] is not None
            h_items_it = _NumItem(f"{r['hour_items']:,}" if has_1h else "—", r["hour_items"] if has_1h else -1)
            h_mh_it = _NumItem(f"{r['hour_man_hour']:.2f}" if has_1h else "—", r["hour_man_hour"] if has_1h else -1)
            h_prod_it = _NumItem(f"{r['hour_prod']:.2f}" if has_1h else "—", r["hour_prod"] if has_1h else -1)
            h_prod_it.setFont(bold)
            if has_1h:
                h_prod_it.setForeground(green_fg if r["hour_hit"] else red_fg)
                h_prod_it.setBackground(green_bg if r["hour_hit"] else red_bg)
            else:
                h_items_it.setForeground(muted_fg)
                h_mh_it.setForeground(muted_fg)
                h_prod_it.setForeground(muted_fg)

            t_items_it = _NumItem(f"{r['total_items']:,}", r["total_items"])
            t_mh_it = _NumItem(f"{r['total_man_hour']:.2f}", r["total_man_hour"])
            t_prod_it = _NumItem(f"{r['total_prod']:.2f}", r["total_prod"])
            t_prod_it.setFont(bold)
            t_prod_it.setForeground(green_fg if r["total_hit"] else red_fg)
            t_prod_it.setBackground(green_bg if r["total_hit"] else red_bg)

            if has_1h:
                if r["hour_hit"] and r["total_hit"]:
                    st_txt, st_fg, st_bg = "🟢 Đạt", green_fg, green_bg
                elif not r["hour_hit"] and not r["total_hit"]:
                    st_txt, st_fg, st_bg = "🔴 Chưa đạt", red_fg, red_bg
                elif not r["hour_hit"]:
                    st_txt, st_fg, st_bg = "🔴 1h Chưa đạt", red_fg, red_bg
                else:
                    st_txt, st_fg, st_bg = "🟡 Tổng chưa đạt", red_fg, red_bg
            else:
                st_txt, st_fg, st_bg = ("🟢 Đạt", green_fg, green_bg) if r["total_hit"] else ("🔴 Chưa đạt", red_fg, red_bg)

            st_it = QTableWidgetItem(st_txt)
            st_it.setTextAlignment(Qt.AlignCenter)
            st_it.setFont(bold)
            st_it.setForeground(st_fg)
            st_it.setBackground(st_bg)

            for col, item in enumerate((
                rank_it, picker_it,
                h_items_it, h_mh_it, h_prod_it,
                t_items_it, t_mh_it, t_prod_it,
                st_it,
            )):
                self.tbl.setItem(idx, col, item)
            self.tbl.setRowHeight(idx, 38)

        self.tbl.setSortingEnabled(True)

    def _on_row_selected(self):
        items = self.tbl.selectedItems()
        if not items:
            return
        r = self.tbl.item(items[0].row(), 1).data(Qt.UserRole)
        if not isinstance(r, dict):
            return
        detail = r.get("hourly_detail") or []
        if not detail:
            self.lbl_hourly.setText(f"{r['name']} ({r['email']}): Không có dữ liệu chi tiết theo giờ.")
            return
        parts = [f"{(self._total_start_hr + idx) % 24:02d}h: {cnt:,}" for idx, cnt in detail]
        self.lbl_hourly.setText(
            f"<b>{r['name']}</b> ({r['email']}) · Sản lượng từng giờ: " + " | ".join(parts)
        )
