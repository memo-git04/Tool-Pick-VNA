"""Tab Backlog COT: hiển thị overall 3x3 toàn kho (Kho B, Block C, Block A & các tổ hợp) nổi bật, trực quan."""
from datetime import date

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..core import backlog as bl, settings

# Màu sắc nổi bật theo bảng overall Excel
C_YELLOW = "#FFF176"       # nền tiêu đề khối đơn & header cột
C_YELLOW_HDR = "#FEF08A"   # header cột
C_GREEN_HDR = "#86EFAC"    # tiêu đề khối tổng hợp (B+C, A+C, A+B+C) & ô grand total
C_GREEN_SOFT = "#BBF7D0"   # header cột Total
C_GREEN_COL = "#F0FDF4"    # nền cột Total
C_BLUE_BADGE = "#DBEAFE"   # nhãn "Backlog Orders"
C_TEAM_PICK = "#FFFFFF"
C_TEAM_CHECK = "#F8FAFC"
C_TEAM_SHIP = "#F1F5F9"
C_RED_TXT = "#DC2626"      # số tổng nổi bật
C_DARK_TXT = "#0F172A"
C_GREEN_TXT = "#14532D"
C_MUTED_TXT = "#94A3B8"    # dấu "-" khi = 0
C_BORDER = "#CBD5E1"

ROW_H_TITLE = 26
ROW_H_HDR = 26
ROW_H_DATA = 23

TEAM_ORDER = list(bl.TEAMS.items())
ALL_STATUSES = [s for _, ss in TEAM_ORDER for s in ss]
TEAM_BG = {
    "Pick": C_TEAM_PICK,
    "Check and Pack": C_TEAM_CHECK,
    "Ship/ WIS": C_TEAM_SHIP,
}

# Bố cục lưới 3x3: mỗi hàng gồm (khối đơn Status, khối đơn Wave, khối gộp Status)
MATRIX_ROWS = [
    ("Kho B", "Kho B", "Kho B + C"),
    ("Block C", "Block C", "Kho A + C"),
    ("Block A", "Block A", "Kho A + B + C"),
]


class _Job(QThread):
    progress = Signal(str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn(self.progress.emit))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"{type(e).__name__}: {e}")


def _fmt(n):
    return f"{n:,}" if n else "-"


def _cell(text, bg=None, fg=C_DARK_TXT, bold=False, align=Qt.AlignCenter, size=10):
    it = QTableWidgetItem(str(text))
    it.setTextAlignment(align)
    if bg:
        it.setBackground(QBrush(QColor(bg)))
    if fg:
        it.setForeground(QBrush(QColor(fg)))
    f = QFont()
    f.setBold(bold)
    f.setPixelSize(size)
    it.setFont(f)
    return it


class _MatrixTable(QTableWidget):
    """Bảng ma trận gọn nhẹ, không có scrollbar nội bộ (chiều cao cố định vừa khít số dòng)."""

    def __init__(self, rows, cols, col_widths):
        super().__init__(rows, cols)
        self.horizontalHeader().setVisible(False)
        self.verticalHeader().setVisible(False)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setSelectionMode(QTableWidget.NoSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setShowGrid(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet(f"""
            QTableWidget {{
                background: #FFFFFF;
                gridline-color: {C_BORDER};
                border: 1.5px solid #64748B;
                border-radius: 4px;
                color: {C_DARK_TXT};
            }}
        """)
        hh = self.horizontalHeader()
        for c, w in enumerate(col_widths):
            hh.setSectionResizeMode(c, QHeaderView.Interactive if isinstance(w, int) else QHeaderView.Stretch)
            if isinstance(w, int):
                self.setColumnWidth(c, w)
        self.setRowHeight(0, ROW_H_TITLE)
        self.setRowHeight(1, ROW_H_HDR)
        for r in range(2, rows):
            self.setRowHeight(r, ROW_H_DATA)
        total_h = ROW_H_TITLE + ROW_H_HDR + max(0, rows - 2) * ROW_H_DATA + 4
        self.setFixedHeight(total_h)
        min_w = sum(w if isinstance(w, int) else 72 for w in col_widths) + 4
        self.setMinimumWidth(min_w)


class BacklogTab(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host, self.job, self.result = host, None, None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        # ---- 1. Thanh công cụ trên cùng (bỏ dropdown Chọn kho) ----
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_load = QPushButton("↻ Tải từ WMS")
        self.btn_file = QPushButton("Mở file report (ZIP)")
        self.btn_block = QPushButton("Import file Block A-C")
        for b in (self.btn_load, self.btn_file, self.btn_block):
            b.setCursor(Qt.PointingHandCursor)
            bar.addWidget(b)
        bar.addStretch(1)
        self.status = QLabel("Import file Block A-C (lần đầu), rồi bấm Tải từ WMS.")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#475569; font-weight:600;")
        bar.addWidget(self.status)
        lay.addLayout(bar)

        # ---- 2. Dải KPI tổng hợp nổi bật ----
        self.kpi_row = QHBoxLayout()
        self.kpi_row.setSpacing(8)
        self.kpi_labels = {}
        for name in bl.SUMS:
            is_combined = "+" in name
            card = QFrame()
            bg = C_GREEN_SOFT if is_combined else C_YELLOW_HDR
            bd = "#22C55E" if is_combined else "#EAB308"
            txt_c = C_GREEN_TXT if is_combined else "#713F12"
            card.setStyleSheet(f"""
                QFrame {{
                    background: {bg};
                    border: 1px solid {bd};
                    border-radius: 6px;
                }}
                QLabel {{ background: transparent; border: none; }}
            """)
            cl = QHBoxLayout(card)
            cl.setContentsMargins(10, 4, 10, 4)
            cl.setSpacing(6)
            lbl_n = QLabel(name)
            lbl_n.setStyleSheet(f"color:{txt_c}; font-weight:bold; font-size:12px;")
            lbl_v = QLabel("-")
            lbl_v.setStyleSheet(f"color:{C_RED_TXT if not is_combined else C_GREEN_TXT}; font-weight:900; font-size:13px;")
            cl.addWidget(lbl_n)
            cl.addWidget(lbl_v)
            self.kpi_row.addWidget(card)
            self.kpi_labels[name] = lbl_v
        self.kpi_row.addStretch(1)
        lay.addLayout(self.kpi_row)

        # ---- 3. Khung cuộn chứa toàn bộ lưới Overall 3×3 ----
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.board = QWidget()
        self.grid = QGridLayout(self.board)
        self.grid.setContentsMargins(0, 2, 0, 8)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(12)

        n_rows = 2 + len(ALL_STATUSES)
        self.status_tables = {}   # key -> _MatrixTable
        self.wave_tables = {}     # key -> _MatrixTable

        # 7 cột: Team | Total Backlog/Team | Status | FBS | FBS-VNM | SBS | Total
        st_widths = [88, 66, 92, 54, 64, 48, 56]
        # 8 cột: Wave Type | Pending Wave | SSSQ | SSAQ | MSSQ | Khác | MSAQ | Total
        wv_widths = [88, 62, 46, 46, 48, 44, 48, 54]

        for r_idx, (single_name, wave_name, comb_name) in enumerate(MATRIX_ROWS):
            t_single = _MatrixTable(n_rows, 7, st_widths)
            t_wave = _MatrixTable(n_rows, 8, wv_widths)
            t_comb = _MatrixTable(n_rows, 7, st_widths)
            self.grid.addWidget(t_single, r_idx, 0)
            self.grid.addWidget(t_wave, r_idx, 1)
            self.grid.addWidget(t_comb, r_idx, 2)
            self.status_tables[single_name] = t_single
            self.wave_tables[wave_name] = t_wave
            self.status_tables[comb_name] = t_comb

        self.grid.setColumnStretch(0, 7)
        self.grid.setColumnStretch(1, 8)
        self.grid.setColumnStretch(2, 7)
        self.grid.setRowStretch(len(MATRIX_ROWS), 1)

        self.scroll.setWidget(self.board)
        lay.addWidget(self.scroll, 1)

        # Khởi tạo khung tiêu đề ban đầu để người dùng nhìn thấy overall layout ngay cả khi chưa tải data
        self._render_empty()

        self.btn_load.clicked.connect(lambda: self.load(None))
        self.btn_file.clicked.connect(self.open_file)
        self.btn_block.clicked.connect(self.import_blocks)

    def _render_empty(self):
        for name, tbl in self.status_tables.items():
            self._populate_status(tbl, name, None)
        for name, tbl in self.wave_tables.items():
            self._populate_wave(tbl, name, None)

    def import_blocks(self):
        path, _ = QFileDialog.getOpenFileName(self, "File VNA Block A-C", "", "Excel (*.xlsx)")
        if not path:
            return
        try:
            with open(path, "rb") as f:
                blocks = bl.parse_blocks(f.read())
            settings.save_json(self.host.whs, "backlog_blocks", blocks)
            self.status.setText(f"✓ Đã lưu {len(blocks)} shop vào danh sách Block.")
        except Exception as e:  # noqa: BLE001
            self.status.setText(f"LỖI: {e}")

    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Outbound SKU Report", "", "Report (*.zip *.xlsx)")
        if path:
            self.load(path)

    def load(self, path):
        if self.job and self.job.isRunning():
            return
        s, whs = self.host.session, self.host.whs
        if s.state != "ready" or str(whs).upper() != "VNA":
            return self.status.setText("Đăng nhập WMS và chọn kho VNA trước.")
        blocks = settings.load_json(whs, "backlog_blocks", None)
        if not blocks:
            return self.status.setText("Chưa có danh sách Block — bấm Import file Block A-C.")

        def work(progress):
            cache = settings.load_json(whs, "backlog_shops", {})
            if cache.get("day") != date.today().isoformat():
                progress("Đang export shop list (1 lần/ngày)…")
                cache = {"day": date.today().isoformat(), "shops": bl.parse_shops(bl.export_shops(s, progress))}
                settings.save_json(whs, "backlog_shops", cache)
            if path:
                with open(path, "rb") as f:
                    data = f.read()
            else:
                progress("Đang export đơn…")
                data = bl.export_orders(s, progress)
            progress("Đang đọc Excel và tính backlog (vài phút với file lớn)…")
            return bl.compute(data, cache["shops"], blocks, None if path else date.today())

        self._busy(True)
        self.job = _Job(work)
        self.job.progress.connect(self.status.setText)
        self.job.done.connect(self._done)
        self.job.failed.connect(self._failed)
        self.job.start()

    def _busy(self, on):
        for b in (self.btn_load, self.btn_file, self.btn_block):
            b.setEnabled(not on)

    def _failed(self, msg):
        self._busy(False)
        self.status.setText(f"LỖI: {msg}")

    def _done(self, res):
        self._busy(False)
        self.result = res
        note = f" · {res['no_shop']} đơn không thấy shop (tính Kho B)" if res["no_shop"] else ""
        note += f" · Status lạ bị bỏ: {res['unknown']}" if res["unknown"] else ""
        self.status.setText(f"✓ Data đến {res['latest']:%d/%m %H:%M} · cutoff {res['cutoff']:%d/%m %H:%M}{note}")
        self.render()

    def render(self, *_):
        if not self.result:
            self._render_empty()
            return
        st, wv = self.result["status"], self.result["wave"]
        for name, khos in bl.SUMS.items():
            tot = sum(n for k, n in st.items() if k[0] in khos)
            self.kpi_labels[name].setText(f"{tot:,}")
        for name, tbl in self.status_tables.items():
            self._populate_status(tbl, name, st)
        for name, tbl in self.wave_tables.items():
            self._populate_wave(tbl, name, wv)

    def _populate_status(self, tbl, name, st_counter):
        khos = bl.SUMS[name]
        is_combined = "+" in name
        tbl.clearSpans()

        chain_sums = [0] * len(bl.CHAINS)
        row_data = []
        for team, statuses in TEAM_ORDER:
            team_total = 0
            for s in statuses:
                vals = [sum(st_counter[k, c, s] for k in khos) if st_counter else 0 for c in bl.CHAINS]
                row_tot = sum(vals)
                team_total += row_tot
                for i, v in enumerate(vals):
                    chain_sums[i] += v
                row_data.append((team, s, vals, row_tot))
            # lưu tạm để gán sau khi merge
            row_data.append(("__TEAM_TOT__", team, team_total, len(statuses)))

        grand_total = sum(chain_sums)

        # Row 0: Tiêu đề khối + tổng từng cột
        title_bg = C_GREEN_HDR if is_combined else C_YELLOW
        title_fg = C_GREEN_TXT if is_combined else C_DARK_TXT
        tbl.setItem(0, 0, _cell(name, bg=title_bg, fg=title_fg, bold=True, align=Qt.AlignLeft | Qt.AlignVCenter, size=11))
        if is_combined:
            tbl.setItem(0, 1, _cell(_fmt(grand_total), bg=C_GREEN_SOFT, fg=C_GREEN_TXT, bold=True, size=11))
        else:
            tbl.setItem(0, 1, _cell("Backlog Orders", bg=C_BLUE_BADGE, fg="#1E3A8A", bold=True, size=9))
        tbl.setItem(0, 2, _cell("", bg="#F8FAFC"))
        for i, cs in enumerate(chain_sums):
            tbl.setItem(0, 3 + i, _cell(_fmt(cs), bg="#F8FAFC", fg=C_RED_TXT if cs else C_MUTED_TXT, bold=True, size=11))
        tbl.setItem(0, 6, _cell(_fmt(grand_total), bg=C_GREEN_HDR, fg=C_GREEN_TXT, bold=True, size=11))

        # Row 1: Header cột màu vàng nổi bật
        headers = ["Team", "Total\nBacklog", "Status"] + bl.CHAINS + ["Total"]
        for c, h in enumerate(headers):
            bg = C_GREEN_SOFT if c == 6 else C_YELLOW_HDR
            fg = C_GREEN_TXT if c == 6 else C_DARK_TXT
            tbl.setItem(1, c, _cell(h.replace("\n", " "), bg=bg, fg=fg, bold=True, size=10))

        # Rows 2..: dữ liệu theo team (merge cột Team & Total Backlog/Team)
        r = 2
        team_start = 2
        for entry in row_data:
            if entry[0] == "__TEAM_TOT__":
                _, team, team_tot, span = entry
                tbg = TEAM_BG.get(team, "#FFFFFF")
                tbl.setSpan(team_start, 0, span, 1)
                tbl.setSpan(team_start, 1, span, 1)
                tbl.setItem(team_start, 0, _cell(team, bg=tbg, fg=C_DARK_TXT, bold=True, align=Qt.AlignLeft | Qt.AlignVCenter, size=10))
                tbl.setItem(team_start, 1, _cell(_fmt(team_tot), bg=tbg, fg=C_RED_TXT if team_tot else C_MUTED_TXT, bold=True, size=11))
                team_start = r
                continue
            team, status_name, vals, row_tot = entry
            tbg = TEAM_BG.get(team, "#FFFFFF")
            tbl.setItem(r, 2, _cell(status_name, bg=tbg, fg=C_DARK_TXT, bold=False, align=Qt.AlignLeft | Qt.AlignVCenter, size=10))
            for i, v in enumerate(vals):
                tbl.setItem(r, 3 + i, _cell(_fmt(v), bg=tbg, fg=C_DARK_TXT if v else C_MUTED_TXT, bold=bool(v), size=10))
            tbl.setItem(r, 6, _cell(_fmt(row_tot), bg=C_GREEN_COL, fg=C_RED_TXT if row_tot else C_MUTED_TXT, bold=True, size=10))
            r += 1

    def _populate_wave(self, tbl, name, wv_counter):
        khos = bl.SUMS[name]
        wave_sums = [0] * len(bl.WAVE_COLS)
        rows = []
        for s in ALL_STATUSES:
            vals = [sum(wv_counter[k, s, col] for k in khos) if wv_counter else 0 for col in bl.WAVE_COLS]
            for i, v in enumerate(vals):
                wave_sums[i] += v
            rows.append((s, vals, sum(vals)))
        grand_total = sum(wave_sums)

        # Row 0: Tiêu đề khối + tổng từng cột wave
        tbl.setItem(0, 0, _cell(name, bg=C_YELLOW, fg=C_DARK_TXT, bold=True, align=Qt.AlignLeft | Qt.AlignVCenter, size=11))
        for i, ws in enumerate(wave_sums):
            tbl.setItem(0, 1 + i, _cell(_fmt(ws), bg="#F8FAFC", fg=C_RED_TXT if ws else C_MUTED_TXT, bold=True, size=11))
        tbl.setItem(0, 7, _cell(_fmt(grand_total), bg=C_GREEN_HDR, fg=C_GREEN_TXT, bold=True, size=11))

        # Row 1: Header cột vàng nổi bật
        headers = ["Wave Type"] + bl.WAVE_COLS + ["Total"]
        for c, h in enumerate(headers):
            bg = C_GREEN_SOFT if c == 7 else C_YELLOW_HDR
            fg = C_GREEN_TXT if c == 7 else C_DARK_TXT
            tbl.setItem(1, c, _cell(h, bg=bg, fg=fg, bold=True, size=10))

        # Rows 2..: dữ liệu
        for idx, (status_name, vals, row_tot) in enumerate(rows):
            r = 2 + idx
            rbg = "#FFFFFF" if idx % 2 == 0 else "#F8FAFC"
            tbl.setItem(r, 0, _cell(status_name, bg=rbg, fg=C_DARK_TXT, bold=False, align=Qt.AlignLeft | Qt.AlignVCenter, size=10))
            for i, v in enumerate(vals):
                tbl.setItem(r, 1 + i, _cell(_fmt(v), bg=rbg, fg=C_DARK_TXT if v else C_MUTED_TXT, bold=bool(v), size=10))
            tbl.setItem(r, 7, _cell(_fmt(row_tot), bg=C_GREEN_COL, fg=C_RED_TXT if row_tot else C_MUTED_TXT, bold=True, size=10))
