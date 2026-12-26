from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSplitter,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QHeaderView)

from ..core.calc import compute_zones
from ..core import autoswap, cot_report, vna_config as vc
from .theme import get_pal

CARD_W = 178


def fmt_p(p):
    return str(int(round(p))) if p else "0"


class CopyTable(QTableWidget):
    """Bấm vào ô Email = copy ngay vào clipboard. Ctrl+C copy ô đang chọn (bất kỳ cột nào)."""
    copied = Signal(str)

    def __init__(self, rows, headers, email_col=0):
        super().__init__(len(rows), len(headers))
        self.email_col = email_col
        self.setHorizontalHeaderLabels(headers)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setSelectionBehavior(QTableWidget.SelectItems)
        self.setSelectionMode(QTableWidget.SingleSelection)
        self.setMouseTracking(True)
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                it = QTableWidgetItem(str(v))
                if c == email_col:
                    f = QFont(); f.setUnderline(True); it.setFont(f)
                    it.setForeground(QColor("#4A90D9"))
                    it.setToolTip("Bấm để copy email")
                self.setItem(r, c, it)
        self.cellClicked.connect(self._clicked)

    def _copy(self, text):
        QGuiApplication.clipboard().setText(text)
        self.copied.emit(text)

    def _clicked(self, r, c):
        it = self.item(r, c)
        if it and c == self.email_col:
            self._copy(it.text())

    def mouseMoveEvent(self, e):
        it = self.itemAt(e.position().toPoint())
        self.viewport().setCursor(Qt.PointingHandCursor if it is not None and it.column() == self.email_col
                                  else Qt.ArrowCursor)
        super().mouseMoveEvent(e)

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.Copy) and self.currentItem():
            return self._copy(self.currentItem().text())
        super().keyPressEvent(e)


class PickersDialog(QDialog):
    def __init__(self, title, rows, headers, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 400)
        lay = QVBoxLayout(self)
        self.hint = QLabel("Bấm vào email để copy")
        self.hint.setStyleSheet("background:transparent;")
        lay.addWidget(self.hint)
        self.table = CopyTable(rows, headers)
        self.table.copied.connect(lambda t: (self.hint.setText(f"✓ Đã copy: {t}"),
                                             self.hint.setStyleSheet("background:transparent;color:#1B8E3E;font-weight:bold;")))
        lay.addWidget(self.table)


class _NumericItem(QTableWidgetItem):
    """Sắp xếp đúng theo giá trị số (1, 2, ..., 10) thay vì chuỗi."""
    def __init__(self, value):
        super().__init__(str(value))
        self._val = int(value)
        self.setTextAlignment(Qt.AlignCenter)

    def __lt__(self, other):
        if isinstance(other, _NumericItem):
            return self._val < other._val
        return super().__lt__(other)


class DeviationsDialog(QDialog):
    """Hộp thoại Master-Detail tối ưu cho danh sách Picker gán thừa rule."""
    ROW_H = 36

    def __init__(self, devs, pal, parent=None):
        super().__init__(parent)
        self.devs = list(devs or [])
        self.filtered = []
        self.pal = pal
        self._is_dark = pal.get("bg", "#FFFFFF").lower() < "#505050"
        self._sel_bg = "#1A3152" if self._is_dark else "#E8F2FC"
        self._alt_bg = "#132642" if self._is_dark else "#F8FAFC"
        self._head_bg = "#162A47" if self._is_dark else "#F1F5F9"
        self._amber = "#FBBF24" if self._is_dark else "#B45309"

        self.setWindowTitle("Picker gán thừa rule so với config nhóm")
        self.resize(1100, 620)
        self.setMinimumSize(820, 460)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 10)
        root.setSpacing(10)

        # ---- 1. Thanh lọc Pill + Tìm kiếm + Copy hàng loạt ----
        total = len(self.devs)
        unk_cnt = sum(1 for d in self.devs if not d.get("group"))
        matched_cnt = total - unk_cnt

        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        self.filter_grp = QButtonGroup(self)
        self.filter_grp.setExclusive(True)

        self.btn_all = self._make_pill(f"Tất cả ({total})", "all", pal["accent"])
        self.btn_unk = self._make_pill(f"Không xác định ({unk_cnt})", "unk", pal["red_border"])
        self.btn_mat = self._make_pill(f"Có nhóm gần nhất ({matched_cnt})", "matched", pal["green_border"])
        for b in (self.btn_all, self.btn_unk, self.btn_mat):
            self.filter_grp.addButton(b)
            top_bar.addWidget(b)
        self.btn_all.setChecked(True)
        self.filter_grp.buttonClicked.connect(lambda _: self._apply_filter())

        top_bar.addStretch(1)

        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("Tìm email, tên, nhóm hoặc rule...")
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.setFixedHeight(32)
        self.ed_search.setMinimumWidth(240)
        self.ed_search.textChanged.connect(self._apply_filter)
        top_bar.addWidget(self.ed_search)

        self.btn_copy_all = QPushButton(f"Copy tất cả email ({total})")
        self.btn_copy_all.setFixedHeight(32)
        self.btn_copy_all.setCursor(Qt.PointingHandCursor)
        self.btn_copy_all.clicked.connect(self._copy_all_emails)
        top_bar.addWidget(self.btn_copy_all)
        root.addLayout(top_bar)

        # ---- 2. Splitter dọc: Master Table | Detail Panel ----
        split = QSplitter(Qt.Vertical)
        root.addWidget(split, 1)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Email", "Tên", "Nhóm gần nhất", "Số rule", "Tóm tắt rule thừa"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(self.ROW_H)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setCornerButtonEnabled(False)
        self.table.setMouseTracking(True)
        self.table.setSortingEnabled(True)

        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Interactive)
        hh.setSectionResizeMode(1, QHeaderView.Interactive)
        hh.setSectionResizeMode(2, QHeaderView.Interactive)
        hh.setSectionResizeMode(3, QHeaderView.Fixed)
        hh.setSectionResizeMode(4, QHeaderView.Stretch)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setColumnWidth(0, 235)
        self.table.setColumnWidth(1, 155)
        self.table.setColumnWidth(2, 175)
        self.table.setColumnWidth(3, 75)

        self.table.setStyleSheet(f"""
            QTableWidget {{
                background: {pal['panel']};
                alternate-background-color: {self._alt_bg};
                color: {pal['text']};
                border: 1px solid {pal['border']};
                border-radius: 8px;
                outline: 0;
            }}
            QTableWidget::item {{
                padding: 0 8px;
                border-bottom: 1px solid {pal['border']};
            }}
            QTableWidget::item:selected {{
                background: {self._sel_bg};
                color: {pal['text']};
            }}
            QHeaderView::section {{
                background: {self._head_bg};
                color: {pal['sub']};
                font-weight: bold;
                font-size: 12px;
                padding: 7px 8px;
                border: none;
                border-bottom: 1px solid {pal['border']};
            }}
        """)
        self.table.cellClicked.connect(self._on_cell_clicked)
        self.table.itemSelectionChanged.connect(self._update_detail)
        split.addWidget(self.table)

        # Panel chi tiết phía dưới
        detail = QFrame()
        detail.setObjectName("devDetail")
        detail.setStyleSheet(f"""
            QFrame#devDetail {{
                background: {pal['panel']};
                border: 1px solid {pal['border']};
                border-radius: 8px;
            }}
        """)
        dlay = QVBoxLayout(detail)
        dlay.setContentsMargins(12, 10, 12, 10)
        dlay.setSpacing(6)

        dhdr = QHBoxLayout()
        self.lbl_detail = QLabel("Chọn một picker ở bảng trên để xem đầy đủ danh sách rule thừa.")
        self.lbl_detail.setStyleSheet(f"font-weight:bold; color:{pal['text']}; background:transparent;")
        self.lbl_detail.setWordWrap(True)
        dhdr.addWidget(self.lbl_detail, 1)

        self.btn_copy_email = QPushButton("Copy email")
        self.btn_copy_email.setFixedHeight(28)
        self.btn_copy_email.setCursor(Qt.PointingHandCursor)
        self.btn_copy_email.setEnabled(False)
        self.btn_copy_email.clicked.connect(self._copy_selected_email)
        dhdr.addWidget(self.btn_copy_email)

        self.btn_copy_rules = QPushButton("Copy rule thừa")
        self.btn_copy_rules.setFixedHeight(28)
        self.btn_copy_rules.setCursor(Qt.PointingHandCursor)
        self.btn_copy_rules.setEnabled(False)
        self.btn_copy_rules.clicked.connect(self._copy_selected_rules)
        dhdr.addWidget(self.btn_copy_rules)
        dlay.addLayout(dhdr)

        self.lw_rules = QListWidget()
        self.lw_rules.setStyleSheet(f"""
            QListWidget {{
                background: transparent;
                border: none;
                color: {pal['text']};
                font-size: 12px;
            }}
            QListWidget::item {{
                padding: 4px 6px;
                border-bottom: 1px solid {pal['border']};
            }}
        """)
        dlay.addWidget(self.lw_rules, 1)
        split.addWidget(detail)
        split.setSizes([380, 165])

        # ---- 3. Footer ----
        foot = QHBoxLayout()
        self.lbl_status = QLabel("Bấm vào email để copy · Ctrl+C copy ô đang chọn · Bấm tiêu đề cột để sắp xếp")
        self.lbl_status.setStyleSheet(f"color:{pal['sub']}; background:transparent;")
        foot.addWidget(self.lbl_status, 1)
        b_close = QPushButton("Đóng")
        b_close.setFixedHeight(30)
        b_close.setFixedWidth(90)
        b_close.setCursor(Qt.PointingHandCursor)
        b_close.clicked.connect(self.accept)
        foot.addWidget(b_close)
        root.addLayout(foot)

        self._apply_filter()

    def _make_pill(self, text, mode, accent):
        b = QPushButton(text)
        b.setCheckable(True)
        b.setProperty("filter_mode", mode)
        b.setFixedHeight(32)
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(f"""
            QPushButton {{
                background: {self.pal['panel']};
                color: {self.pal['text']};
                border: 1px solid {self.pal['border']};
                border-radius: 16px;
                padding: 0 14px;
                font-weight: 600;
                font-size: 12px;
            }}
            QPushButton:hover {{ border-color: {accent}; }}
            QPushButton:checked {{
                background: {accent};
                color: #FFFFFF;
                border-color: {accent};
            }}
        """)
        return b

    def _summary_text(self, extra):
        if not extra:
            return "-"
        if len(extra) == 1:
            return extra[0]
        return f"{extra[0]}  (+{len(extra) - 1} rule khác)"

    def _current_mode(self):
        b = self.filter_grp.checkedButton()
        return b.property("filter_mode") if b else "all"

    def _apply_filter(self, *_):
        mode = self._current_mode()
        toks = cot_report.fold(self.ed_search.text()).split()
        out = []
        for d in self.devs:
            if mode == "unk" and d.get("group"):
                continue
            if mode == "matched" and not d.get("group"):
                continue
            if toks:
                blob = cot_report.fold(" ".join([d.get("email", ""), d.get("name", ""), d.get("group", ""), *d.get("extra", [])]))
                if not all(t in blob for t in toks):
                    continue
            out.append(d)
        self.filtered = out
        self.btn_copy_all.setText(f"Copy tất cả email ({len(out)})")
        self.btn_copy_all.setEnabled(bool(out))
        self._populate_table(out)

    def _populate_table(self, rows):
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for r, d in enumerate(rows):
            em_it = QTableWidgetItem(d.get("email", ""))
            em_it.setData(Qt.UserRole, d)
            f = QFont(em_it.font())
            f.setUnderline(True)
            em_it.setFont(f)
            em_it.setForeground(QColor(self.pal["accent"]))
            em_it.setToolTip("Bấm để copy email")
            self.table.setItem(r, 0, em_it)

            self.table.setItem(r, 1, QTableWidgetItem(d.get("name", "")))

            if d.get("group"):
                grp_txt = f"{d['group']} ({d.get('share', 0):.0%} rule)"
                grp_it = QTableWidgetItem(grp_txt)
            else:
                grp_it = QTableWidgetItem("Không xác định (≤50%)")
                grp_it.setForeground(QColor(self.pal["red_border"]))
                gf = QFont(grp_it.font())
                gf.setBold(True)
                grp_it.setFont(gf)
            self.table.setItem(r, 2, grp_it)

            extras = d.get("extra") or []
            self.table.setItem(r, 3, _NumericItem(len(extras)))

            sum_it = QTableWidgetItem(self._summary_text(extras))
            sum_it.setToolTip("\n".join(f"• {x}" for x in extras))
            self.table.setItem(r, 4, sum_it)

        self.table.setSortingEnabled(True)
        if rows:
            self.table.selectRow(0)
            self.table.setCurrentCell(0, 0)
        self._update_detail()

    def _selected_dev(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        it = self.table.item(row, 0)
        return it.data(Qt.UserRole) if it else None

    def _update_detail(self):
        d = self._selected_dev()
        self.lw_rules.clear()
        if not d:
            self.lbl_detail.setText("Không có picker nào khớp bộ lọc hiện tại.")
            self.btn_copy_email.setEnabled(False)
            self.btn_copy_rules.setEnabled(False)
            return
        grp = f"{d['group']} ({d.get('share', 0):.0%} rule)" if d.get("group") else "Không xác định (≤50%)"
        extras = d.get("extra") or []
        self.lbl_detail.setText(f"{d.get('name', '')}  ({d.get('email', '')})  ·  {grp}  ·  {len(extras)} rule thừa")
        self.btn_copy_email.setEnabled(True)
        self.btn_copy_rules.setEnabled(bool(extras))
        for x in extras:
            it = QListWidgetItem(f"• {x}")
            if "(thuộc " in x:
                it.setForeground(QColor(self._amber))
            elif "chưa thuộc nhóm nào" in x:
                it.setForeground(QColor(self.pal["sub"]))
            self.lw_rules.addItem(it)

    def _notify_copied(self, text):
        self.lbl_status.setText(f"✓ Đã copy: {text}")
        self.lbl_status.setStyleSheet(f"color:{self.pal['green_border']}; font-weight:bold; background:transparent;")

    def _on_cell_clicked(self, r, c):
        if c == 0:
            it = self.table.item(r, c)
            if it:
                QGuiApplication.clipboard().setText(it.text())
                self._notify_copied(it.text())

    def _copy_selected_email(self):
        d = self._selected_dev()
        if d:
            em = d.get("email", "")
            QGuiApplication.clipboard().setText(em)
            self._notify_copied(em)

    def _copy_selected_rules(self):
        d = self._selected_dev()
        if d and d.get("extra"):
            QGuiApplication.clipboard().setText("\n".join(d["extra"]))
            self._notify_copied(f"{len(d['extra'])} rule thừa của {d.get('email', '')}")

    def _copy_all_emails(self):
        emails = [d.get("email", "") for d in self.filtered if d.get("email")]
        if emails:
            QGuiApplication.clipboard().setText("\n".join(emails))
            self._notify_copied(f"{len(emails)} email")

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.Copy) and self.table.hasFocus() and self.table.currentItem():
            txt = self.table.currentItem().text()
            QGuiApplication.clipboard().setText(txt)
            self._notify_copied(txt)
            return
        super().keyPressEvent(e)


class ZoneCard(QFrame):
    def __init__(self, zv, pal, on_pickers):
        super().__init__()
        self.setFixedWidth(CARD_W)
        if zv.state == "green":
            border, bg = pal["green_border"], pal["green_bg"][zv.level - 1]
        elif zv.state == "red":
            border, bg = pal["red_border"], pal["red_bg"][zv.level - 1]
        else:   # No Picker: nền trắng, viền trung tính, chỉ chữ "No Picker" màu đỏ — ngoài phân loại xanh/đỏ
            border, bg = pal["border"], pal["panel"]
        self.setStyleSheet(f"ZoneCard{{background:{bg};border:2px solid {border};border-radius:10px;}}"
                           f"QLabel{{background:transparent;}}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(2)
        head = QHBoxLayout()
        name = QLabel(zv.zone)
        name.setStyleSheet("font-size:16px;font-weight:bold;")
        head.addWidget(name)
        head.addStretch()
        if zv.state == "no_picker":
            tag = QLabel("No Picker")
            tag.setStyleSheet(f"color:{pal['red_border']};font-weight:bold;font-size:12px;")
            head.addWidget(tag)
        lay.addLayout(head)
        lay.addWidget(QLabel(f"Flow: {zv.flow} đơn"))
        lay.addWidget(QLabel(f"Dyn: {zv.dyn} task"))
        lay.addWidget(QLabel(f"Wave: {zv.wave} task"))
        pk_count = len(zv.people) if zv.people else int(round(zv.pickers))
        if zv.state in ("no_picker", "idle") or pk_count <= 0:
            lay.addWidget(QLabel("Picker: 0"))
        else:
            btn = QPushButton(f"Picker: {pk_count}")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(f"QPushButton{{background:transparent;color:{border};text-align:left;padding:0;"
                              "text-decoration:underline;font-weight:bold;}")
            btn.clicked.connect(lambda: on_pickers(zv))
            lay.addWidget(btn)
        if zv.score is not None:
            tip = f"Điểm = (Flow/hệ số + Dyn)/Picker = {zv.score:.2f}"
        elif zv.state == "idle":
            tip = "Zone hiện chưa có đơn / task và chưa có picker"
        else:
            tip = "Zone có việc nhưng chưa có picker"
        self.setToolTip(tip)


class GroupButton(QFrame):
    clicked = Signal(str)

    def __init__(self, gid, name, color, pal):
        super().__init__()
        self.gid, self.color, self.pal = gid, color, pal
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        self.btn = QPushButton(name)
        self.btn.clicked.connect(lambda: self.clicked.emit(self.gid))
        main = QHBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(6)
        main.addWidget(self.btn, 1)
        self.out_badge = QLabel("Hết đơn")
        self.out_badge.setAlignment(Qt.AlignCenter)
        self.out_badge.setStyleSheet("background:#C62828;color:white;border:1px solid #FFFFFF;border-radius:10px;"
                                     "padding:3px 9px;font-size:10px;font-weight:800;")
        self.out_badge.hide()
        main.addWidget(self.out_badge, 0, Qt.AlignVCenter)
        self.badge = QLabel()
        self.badge.setWordWrap(True)
        self.badge.setStyleSheet("background:white;color:#C62828;border:1px solid #C62828;border-radius:8px;"
                                 "padding:2px 6px;font-size:11px;font-weight:bold;")
        self.badge.hide()
        lay.addLayout(main)
        lay.addWidget(self.badge)
        self.set_selected(False)

    def set_selected(self, sel):
        border = f"3px solid {self.pal['text']}" if sel else "3px solid transparent"
        self.btn.setStyleSheet(f"QPushButton{{background:{self.color};color:white;border:{border};border-radius:8px;"
                               "padding:10px;font-size:14px;font-weight:bold;text-align:left;}")

    def set_badge(self, text):
        self.badge.setText(text or "")
        self.badge.setVisible(bool(text))

    def set_out_of_work(self, active):
        self.out_badge.setVisible(bool(active))


class PickerTab(QWidget):
    refresh_requested = Signal()
    toggle_assign = Signal()
    open_auto_swap_log = Signal()

    def __init__(self):
        super().__init__()
        self.cfg, self.snap, self.theme, self.sel = None, None, "light", "total"
        self.cards, self.gbtns = [], {}
        root = QHBoxLayout(self)
        self.side = QVBoxLayout()
        self.side.setSpacing(8)
        side_w = QWidget()
        side_w.setFixedWidth(200)
        side_w.setLayout(self.side)
        self.log_btn = QPushButton("Auto Swap Log")
        self.log_btn.setCursor(Qt.PointingHandCursor)
        self.log_btn.setToolTip("Mở log các lượt quét và chuyển picker")
        self.log_btn.clicked.connect(self.open_auto_swap_log.emit)
        self.log_btn.setStyleSheet("QPushButton{padding:9px 8px;border-radius:8px;font-weight:bold;}")
        self.side.addWidget(self.log_btn)
        root.addWidget(side_w)

        right = QVBoxLayout()
        root.addLayout(right, 1)
        self.status = QLabel("Đang khởi động...")
        self.status.setWordWrap(True)
        self.status.setMinimumWidth(0)           # dòng trạng thái dài không được ép bề ngang tối thiểu của cả tab
        right.addWidget(self.status)
        bar = QHBoxLayout()
        bar.addStretch()
        b_multi = QPushButton("Picker nhiều zone")
        b_multi.clicked.connect(self._show_multi)
        self.b_dev = QPushButton("Picker thừa rule (0)")
        self.b_dev.clicked.connect(self._show_dev)
        b_ref = QPushButton("Làm mới ngay")
        b_ref.clicked.connect(self.refresh_requested.emit)
        b_asg = QPushButton("Assign ▸")
        b_asg.clicked.connect(self.toggle_assign.emit)
        for b in (self.b_dev, b_multi, b_ref, b_asg):
            bar.addWidget(b)
        right.addLayout(bar)
        self.cot_line = QLabel()
        self.cot_line.setWordWrap(True)
        right.addWidget(self.cot_line)
        self.warn = QLabel()
        self.warn.setWordWrap(True)
        self.warn.setStyleSheet("color:#C62828;")
        self.warn.setToolTip(
            "App xếp mỗi picker vào nhóm có >50% rule (Flow + Dynamic) trùng với cấu hình trong tab Setting. "
            "Nếu không nhóm nào >50% hoặc picker có rule thừa ngoài nhóm, bấm 'Picker thừa rule' để kiểm tra."
        )
        right.addWidget(self.warn)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.holder = QWidget()
        self.grid = QGridLayout(self.holder)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.area.setWidget(self.holder)
        right.addWidget(self.area, 1)

    # ---------- dữ liệu vào ----------
    def set_config(self, cfg):
        self.cfg, self.theme = cfg, cfg["theme"]
        ids = [g["id"] for g in cfg["groups"]]
        if self.sel not in ids:
            self.sel = ids[0] if ids else None
        while self.side.count():
            w = self.side.takeAt(0).widget()
            if w and w is not self.log_btn:
                w.hide()               # ẩn ngay: deleteLater chạy trễ nên nút cũ có thể còn hiện lại khi xem trước màu liên tục
                w.setParent(None)
                w.deleteLater()
        self.gbtns = {}
        for g in cfg["groups"]:
            gb = GroupButton(g["id"], g["name"], g["color"], get_pal(self.theme, cfg.get("theme_color")))
            gb.clicked.connect(self._select)
            self.side.addWidget(gb)
            self.gbtns[g["id"]] = gb
        self.side.addStretch()
        self.side.addWidget(self.log_btn)
        self.render()

    def set_snapshot(self, snap):
        self.snap = snap
        self.b_dev.setText(f"Picker thừa rule ({len(snap.get('deviations', []))})")
        self.render()

    def set_status(self, text):
        self.status.setText(text)

    def _select(self, gid):
        self.sel = gid
        self.render()

    # ---------- hiển thị ----------
    def _group_inputs(self, g):
        raw = (self.snap or {}).get("raw", {})
        if g["kind"] == "total":
            flow, dyn = {}, {}
            for v in raw.values():
                for z, n in v["flow"].items():
                    flow[z] = flow.get(z, 0) + n
                for z, n in v["dyn"].items():
                    dyn[z] = dyn.get(z, 0) + n
            return flow, dyn
        v = raw.get(g["id"], {"flow": {}, "dyn": {}})
        return v["flow"], v["dyn"]

    @staticmethod
    def _cot_badge(info):
        if not info:
            return ""
        late = " (trễ)" if info["late"] else ""
        nd = " D+1" if info.get("next_day") else ""
        return f"COT: {info['time'][:5]}{nd}{late} pending {info['pending']} Orders"

    def render(self):
        if not self.cfg:
            return
        pal = get_pal(self.theme, self.cfg.get("theme_color"))
        for gid, gb in self.gbtns.items():
            gb.set_selected(gid == self.sel)
            gb.set_badge(self._cot_badge((self.snap or {}).get("cot", {}).get(gid)))
            group = next((x for x in self.cfg["groups"] if x["id"] == gid), None)
            is_out = bool(self.snap and group and group["kind"] != "total"
                          and autoswap.out_of_work(self.snap, self.cfg, group))
            gb.set_out_of_work(is_out)
        g = next((x for x in self.cfg["groups"] if x["id"] == self.sel), None)
        for c in self.cards:
            c.hide()
            c.setParent(None)
            c.deleteLater()
        self.cards = []
        self.warn.setText(" · ".join((self.snap or {}).get("warnings", [])[:3]))
        if not g or not self.snap:
            self.cot_line.setText("")
            return
        info = self.snap["cot"].get(g["id"])
        if info and info["top"]:
            tops = " · ".join(f"{t['zone']} ({t['flow']}đ/{t['dyn']}t)" for t in info["top"])
            self.cot_line.setText(f"<b>COT {info['time'][:5]} pending tại zone — Top {len(info['top'])}:</b> {tops}")
        else:
            self.cot_line.setText(f"<b>COT {info['time'][:5]}:</b> chưa có đơn pending theo zone" if info else "")
        flow, dyn = self._group_inputs(g)
        pk = self.snap["pickers"].get("total" if g["kind"] == "total" else g["id"], {})
        is_vna = str(self.snap.get("whs") or "").strip().upper() == "VNA"
        all_zones = sorted(vc.ZONE_TO_BLOCK.keys()) if is_vna else None
        wave = self.snap.get("wave_by_zone", {}) if is_vna else {}
        zones = compute_zones(flow, dyn, pk, g["thr_flow"], g["thr_dyn"],
                              self.cfg["factor"] or 20, self.cfg["mode"],
                              wave=wave, all_zones=all_zones)
        for zv in zones:
            self.cards.append(ZoneCard(zv, pal, self._show_pickers))
        self._reflow()

    def _reflow(self):
        while self.grid.count():
            self.grid.takeAt(0)
        cols = max(1, (self.area.viewport().width() - 10) // (CARD_W + 10))
        for i, c in enumerate(self.cards):
            self.grid.addWidget(c, i // cols, i % cols)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._reflow()

    # ---------- dialog ----------
    def _show_pickers(self, zv):
        rows = [(p["email"], p["name"], p["n"], ", ".join(p.get("groups", []))) for p in zv.people]
        PickersDialog(f"Picker zone {zv.zone} ({len(rows)} picker)", rows,
                      ["Email", "Tên", "Số zone được gán", "Nhóm"], self).exec()

    def _show_dev(self):
        devs = (self.snap or {}).get("deviations", [])
        pal = get_pal(self.theme, (self.cfg or {}).get("theme_color"))
        DeviationsDialog(devs, pal, self).exec()

    def _show_multi(self):
        multi = (self.snap or {}).get("multi", [])
        rows = [(m["email"], m["name"], len(m["zones"]), ", ".join(m["zones"]), ", ".join(m.get("groups", []))) for m in multi]
        PickersDialog("Picker được gán nhiều zone", rows, ["Email", "Tên", "Số zone", "Zone", "Nhóm"], self).exec()

    @staticmethod
    def stamp(ts):
        return datetime.fromtimestamp(ts).strftime("%H:%M:%S")
