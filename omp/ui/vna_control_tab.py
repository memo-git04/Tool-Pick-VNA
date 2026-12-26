"""Tab Kiểm soát Picker kho VNA (Giao diện hiện đại + Wave Progress + Flow Pick + Search 6 số/Email)."""
import time
from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox,
    QPushButton, QScrollArea, QSplitter, QVBoxLayout, QWidget,
)

from ..core import api, vna_config as vc, vna_logic as vl, vna_sync as vs

AUTO_REFRESH_SEC = 60

ROLE_LABELS_NORMAL = [
    ("N", "N — Thường (Normal)"),
    ("Y", "Y — Express (SDD + AHA)"),
    ("A", "A — AhaMove"),
    ("S", "S — SDD"),
    ("V", "V — NDD (Intra)"),
]
ROLE_LABELS_FLOW = [
    ("N", "N — Flow Thường"),
    ("Q", "Q — Flow NDD"),
]


class VnaFetchJob(QThread):
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, session):
        super().__init__()
        self.session = session

    def run(self):
        tasks, wave, flow, errors = [], {}, {}, {}
        try:
            tasks = api.sub_picking_tasks(self.session, task_statuses=(0, 1, 3, 10), max_pages=12, count=100)
        except Exception as e:
            errors["tasks"] = f"{type(e).__name__}: {e}"
        try:
            wave = api.wave_progress_monitoring(self.session)
        except Exception as e:
            errors["wave"] = f"{type(e).__name__}: {e}"
        try:
            flow = api.flow_progress_monitoring(self.session)
        except Exception as e:
            errors["flow"] = f"{type(e).__name__}: {e}"
        if len(errors) == 3:
            self.failed.emit(" · ".join(f"{k}: {v}" for k, v in errors.items()))
            return
        self.done.emit({"tasks": tasks, "wave": wave, "flow": flow, "errors": errors})


class PickerSearchJob(QThread):
    done = Signal(object, str)
    failed = Signal(str)

    def __init__(self, session, query):
        super().__init__()
        self.session, self.query = session, query

    def run(self):
        try:
            row = api.search_picker_by_query(self.session, self.query)
            self.done.emit(row, self.query)
        except Exception as e:
            self.failed.emit(f"{type(e).__name__}: {e}")


class VnaControlTab(QWidget):
    """Bảng kiểm soát Picker theo 9 Block VNA: Wave Progress + Flow Pick + Zone Click + Search Picker."""

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.mode = vc.MODE_NORMAL
        self.tasks = []
        self.wave_data = {"total": {}, "blocks": {}}
        self.flow_agg = {"blocks": {b: {"pool": {}, "zones": {}} for b in vc.BLOCKS}, "total": None}
        self.active_by_zone = {}
        self.email_to_id = {}      # email -> 6-digit user_id (cache khi tra cứu)
        self.selected_zone = None
        self.searched_picker = None
        self.fetch_job = None
        self.search_job = None
        self._day_shift = True
        self._last_update_str = ""
        self._last_task_count = 0
        self._last_errors = {}
        self._countdown = AUTO_REFRESH_SEC
        self._auto_timer = QTimer(self)
        self._auto_timer.timeout.connect(self._tick_auto_refresh)
        self._auto_timer.start(1000)
        self.sync_worker = vs.VnaSyncWorker(host.session)
        self.sync_worker.synced.connect(self._on_synced)
        self.sync_worker.start()

        self.setStyleSheet("""
            QFrame#vnaCard {
                background: palette(base);
                border: 1px solid #CBD5E1;
                border-radius: 10px;
            }
            QFrame#vnaSummary {
                background: #EFF6FF;
                border: 1px solid #BFDBFE;
                border-radius: 8px;
            }
            QPushButton#zoneChipOk {
                background: #ECFDF5; color: #065F46; border: 1px solid #6EE7B7;
                border-radius: 6px; padding: 4px 6px; font-weight: 600; font-size: 11px;
            }
            QPushButton#zoneChipOk:hover { background: #D1FAE5; }
            QPushButton#zoneChipWarn {
                background: #FEF2F2; color: #991B1B; border: 1px solid #FCA5A5;
                border-radius: 6px; padding: 4px 6px; font-weight: 600; font-size: 11px;
            }
            QPushButton#zoneChipWarn:hover { background: #FEE2E2; }
            QPushButton#zoneChipIdle {
                background: #F8FAFC; color: #475569; border: 1px solid #E2E8F0;
                border-radius: 6px; padding: 4px 6px; font-size: 11px;
            }
            QPushButton#zoneChipIdle:hover { background: #E2E8F0; }
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        # ---- 1. Thanh công cụ trên cùng ----
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.btn_normal = QPushButton("Normal (Wave)")
        self.btn_flow = QPushButton("Flow Pick")
        for b, m in ((self.btn_normal, vc.MODE_NORMAL), (self.btn_flow, vc.MODE_FLOW)):
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, mode=m: self.set_mode(mode))
            bar.addWidget(b)
        self.btn_normal.setChecked(True)

        bar.addStretch()
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("Tìm Picker: mã 6 số hoặc email...")
        self.ed_search.setMinimumWidth(220)
        self.ed_search.returnPressed.connect(self.search_picker)
        bar.addWidget(self.ed_search)

        self.btn_search = QPushButton("🔍 Tìm")
        self.btn_search.setCursor(Qt.PointingHandCursor)
        self.btn_search.clicked.connect(self.search_picker)
        bar.addWidget(self.btn_search)

        self.btn_fetch = QPushButton("↻ Tải dữ liệu WMS")
        self.btn_fetch.setCursor(Qt.PointingHandCursor)
        self.btn_fetch.clicked.connect(self.fetch_all)
        bar.addWidget(self.btn_fetch)
        root.addLayout(bar)

        # ---- 2. Thanh KPI Tổng quan ----
        sum_frame = QFrame()
        sum_frame.setObjectName("vnaSummary")
        sum_lay = QHBoxLayout(sum_frame)
        sum_lay.setContentsMargins(12, 6, 12, 6)
        self.lbl_summary = QLabel("Tổng quan: Chưa tải dữ liệu WMS (bấm '↻ Tải dữ liệu WMS').")
        self.lbl_summary.setStyleSheet("color:#1E3A8A; font-weight:600;")
        sum_lay.addWidget(self.lbl_summary, 1)
        self.lbl_status = QLabel("Sẵn sàng")
        self.lbl_status.setStyleSheet("color:#475569; font-size:11px;")
        sum_lay.addWidget(self.lbl_status)
        root.addWidget(sum_frame)

        # ---- 3. Bố cục chính 2 cột: Trái (Grid 9 Block) | Phải (Chi tiết Zone / Search Picker) ----
        split = QSplitter(Qt.Horizontal)
        root.addWidget(split, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setSpacing(10)
        grid.setContentsMargins(2, 2, 6, 2)

        self.block_cards = {}
        for idx, bname in enumerate(vc.BLOCKS):
            card = QFrame()
            card.setObjectName("vnaCard")
            clay = QVBoxLayout(card)
            clay.setContentsMargins(10, 8, 10, 8)
            clay.setSpacing(5)

            hdr_row = QHBoxLayout()
            lbl_title = QLabel(f"<b>{bname}</b> · 👤 0")
            lbl_title.setStyleSheet("font-size:13px;")
            hdr_row.addWidget(lbl_title)
            hdr_row.addStretch()
            lbl_badge = QLabel("0.00%")
            lbl_badge.setStyleSheet("color:#1D4ED8; background:#DBEAFE; border-radius:4px; padding:1px 6px; font-size:11px; font-weight:600;")
            hdr_row.addWidget(lbl_badge)
            clay.addLayout(hdr_row)

            lbl_wave = QLabel("Pending: 0 · Ongoing: 0 · Assign: 0")
            lbl_wave.setStyleSheet("color:#475569; font-size:11px;")
            clay.addWidget(lbl_wave)

            z_grid = QGridLayout()
            z_grid.setSpacing(4)
            zone_btns = {}
            zones_sorted = sorted(vc.BLOCK_ZONES[bname])
            for z_idx, z in enumerate(zones_sorted):
                zb = QPushButton(f"{z}\n👤 0 · 📦 0")
                zb.setObjectName("zoneChipIdle")
                zb.setCursor(Qt.PointingHandCursor)
                zb.clicked.connect(lambda _=False, zone=z: self._select_zone(zone))
                z_grid.addWidget(zb, z_idx // 3, z_idx % 3)
                zone_btns[z] = zb
            clay.addLayout(z_grid)
            clay.addStretch()

            grid.addWidget(card, idx // 3, idx % 3)
            self.block_cards[bname] = {
                "title": lbl_title,
                "badge": lbl_badge,
                "wave": lbl_wave,
                "zones": zone_btns,
            }
        scroll.setWidget(grid_host)
        split.addWidget(scroll)

        # Panel phải: Chi tiết Zone hoặc Kết quả Search Picker
        right = QFrame()
        right.setObjectName("vnaCard")
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(10, 10, 10, 10)
        rlay.setSpacing(6)

        self.lbl_detail_title = QLabel("Chi tiết Zone / Picker")
        self.lbl_detail_title.setStyleSheet("font-size:13px; font-weight:bold;")
        self.lbl_detail_title.setWordWrap(True)
        rlay.addWidget(self.lbl_detail_title)

        self.lbl_detail_sub = QLabel("Bấm vào bất kỳ Zone nào ở bên trái để xem danh sách picker đang làm (mã 6 số, tên, thời gian đi task), hoặc gõ mã 6 số/email vào ô Tìm kiếm.")
        self.lbl_detail_sub.setWordWrap(True)
        self.lbl_detail_sub.setStyleSheet("color:#64748B; font-size:11px;")
        rlay.addWidget(self.lbl_detail_sub)

        self.lw_detail = QListWidget()
        self.lw_detail.setContextMenuPolicy(Qt.CustomContextMenu)
        self.lw_detail.customContextMenuRequested.connect(self._detail_menu)
        rlay.addWidget(self.lw_detail, 1)

        self.btn_move_picker = QPushButton("Chuyển Block / Gán vai trò cho Picker đang chọn...")
        self.btn_move_picker.setEnabled(False)
        self.btn_move_picker.clicked.connect(self._open_assign_for_searched)
        rlay.addWidget(self.btn_move_picker)

        split.addWidget(right)
        split.setSizes([760, 360])

    def load_warehouse(self, _whs, cfg):
        self._day_shift = bool(cfg.get("day_shift", True))
        self._render_all()
        if self.host.session.state == "ready":
            self.fetch_all()

    def _tick_auto_refresh(self):
        if self.host.session.state != "ready":
            return
        if self.fetch_job and self.fetch_job.isRunning():
            return
        self._countdown -= 1
        if self._countdown <= 0:
            self._countdown = AUTO_REFRESH_SEC
            self.fetch_all()
            return
        if self._last_update_str:
            err_txt = f" · Lỗi: {', '.join(self._last_errors.keys())}" if self._last_errors else ""
            self.lbl_status.setText(
                f"Cập nhật lúc {self._last_update_str} ({self._last_task_count} task){err_txt} · tự làm mới sau {self._countdown}s"
            )

    def set_snapshot(self, snap):
        # Lưu map email -> user_id nếu có từ PickerManager
        for zdict in (snap.get("pickers") or {}).get("total", {}).values():
            for p in zdict.get("list") or []:
                em = (p.get("email") or "").strip().lower()
                if em and p.get("name"):
                    self.email_to_id.setdefault(em, {"name": p["name"], "wms_id": p.get("user_id", "")})
        self._render_all()

    def set_mode(self, mode):
        self.mode = mode
        self.btn_normal.setChecked(mode == vc.MODE_NORMAL)
        self.btn_flow.setChecked(mode == vc.MODE_FLOW)
        self._render_all()

    def fetch_all(self):
        if self.host.session.state != "ready":
            return QMessageBox.warning(self, "WMS", "Chưa đăng nhập WMS hoặc chưa chọn kho trên Chrome.")
        if self.fetch_job and self.fetch_job.isRunning():
            return
        self.btn_fetch.setEnabled(False)
        self.lbl_status.setText("Đang tải Wave Progress, Flow Pick & Sub-Picking Tasks...")
        self.fetch_job = VnaFetchJob(self.host.session)
        self.fetch_job.done.connect(self._on_fetched)
        self.fetch_job.failed.connect(self._on_fetch_failed)
        self.fetch_job.start()

    def _on_fetched(self, payload):
        self.btn_fetch.setEnabled(True)
        errors = payload.get("errors") or {}
        self._last_errors = errors
        if "tasks" not in errors:
            self.tasks = payload.get("tasks") or []
        if "wave" not in errors:
            self.wave_data = vl.parse_wave_progress(payload.get("wave"))
        if "flow" not in errors:
            area_list = (payload.get("flow") or {}).get("area_stat_list") or []
            self.flow_agg = vl.aggregate_flow(area_list)
        self._last_update_str = time.strftime('%H:%M:%S')
        self._last_task_count = len(self.tasks)
        self._countdown = AUTO_REFRESH_SEC
        err_note = f" · Lỗi: {'; '.join(f'{k}: {v}' for k, v in errors.items())}" if errors else ""
        self.lbl_status.setText(
            f"Cập nhật lúc {self._last_update_str} ({self._last_task_count} task){err_note} · tự làm mới sau {self._countdown}s"
        )
        self._render_all()
        if self.selected_zone:
            self._select_zone(self.selected_zone)

    def _on_fetch_failed(self, err):
        self.btn_fetch.setEnabled(True)
        self._countdown = AUTO_REFRESH_SEC
        self.lbl_status.setText(f"Lỗi tải WMS: {err} · thử lại sau {self._countdown}s")

    def search_picker(self):
        q = self.ed_search.text().strip()
        if not q:
            return
        if self.host.session.state != "ready":
            return QMessageBox.warning(self, "WMS", "Chưa đăng nhập WMS hoặc chưa chọn kho trên Chrome.")
        if self.search_job and self.search_job.isRunning():
            return
        self.btn_search.setEnabled(False)
        self.lbl_detail_title.setText(f"Đang tìm '{q}' trên WMS...")
        self.search_job = PickerSearchJob(self.host.session, q)
        self.search_job.done.connect(self._on_search_done)
        self.search_job.failed.connect(self._on_search_failed)
        self.search_job.start()

    def _on_search_failed(self, err):
        self.btn_search.setEnabled(True)
        self.lbl_detail_title.setText("Lỗi tìm kiếm")
        self.lbl_detail_sub.setText(err)

    def _on_search_done(self, row, query):
        self.btn_search.setEnabled(True)
        self.lw_detail.clear()
        if not row:
            self.searched_picker = None
            self.btn_move_picker.setEnabled(False)
            self.lbl_detail_title.setText(f"Không tìm thấy '{query}'")
            self.lbl_detail_sub.setText("Kiểm tra lại mã 6 số (user_id) hoặc email WMS.")
            return

        uid = str(row.get("user_id") or "")
        email = (row.get("user_email") or "").strip().lower()
        zones = [z for c in row.get("working_zone_detail_list") or [] for z in c.get("zone_list") or []]
        if not zones:
            zones = [z.strip() for z in str(row.get("zones") or "").split(",") if z.strip()]
        blocks = sorted({vc.ZONE_TO_BLOCK[z] for z in zones if z in vc.ZONE_TO_BLOCK})
        rule_id = row.get("rule_id") or "-"
        self.email_to_id[email] = {"wms_id": uid, "name": email.split("@")[0]}

        self.searched_picker = {
            "user_id": uid,
            "wms_id": uid,
            "email": email,
            "name": email.split("@")[0],
            "zones": zones,
            "blocks": blocks,
            "rule_id": rule_id,
        }
        self.btn_move_picker.setEnabled(True)
        self.lbl_detail_title.setText(f"Picker {uid} · {email}")
        self.lbl_detail_sub.setText(
            f"Skill: {rule_id} | Block: {', '.join(blocks) or 'Chưa gán'} | Zones: {', '.join(zones) or '-'}"
        )

        now_ts = time.time()
        mine = [t for t in self.tasks if (t.get("operator") or "").strip().lower() == email]
        if not mine:
            self.lw_detail.addItem("Hiện không có task Ongoing/Assign nào trong danh sách vừa tải.")
            return
        for t in mine:
            st = t.get("task_status")
            st_lbl = vc.STATUS_LABELS.get(st, str(st))
            start_ts = (t.get("ongoing_time") or 0) if st == vc.STATUS_ONGOING else (t.get("assigned_time") or t.get("ctime") or 0)
            mins = max(0, int((now_ts - start_ts) // 60)) if start_ts else 0
            icon = "🟢" if st == vc.STATUS_ONGOING else ("🟡" if st == vc.STATUS_ASSIGNED else "⚪")
            self.lw_detail.addItem(
                f"{icon} [{st_lbl}] {t.get('sub_pickup_id')} · Zone {t.get('zone_list')} · đã {mins} phút"
            )

    def _select_zone(self, zone):
        self.selected_zone = zone
        self.searched_picker = None
        self.btn_move_picker.setEnabled(False)
        self.lw_detail.clear()

        block = vc.ZONE_TO_BLOCK.get(zone, "")
        recs = self.active_by_zone.get(zone, [])
        flow_z = (self.flow_agg.get("blocks", {}).get(block, {}).get("zones", {}).get(zone) or {})
        wms_pk = flow_z.get("pickers", len(recs)) if self.mode == vc.MODE_FLOW else len(recs)
        orders = flow_z.get("orders", 0) if self.mode == vc.MODE_FLOW else sum(
            1 for t in self.tasks if t.get("task_status") == vc.STATUS_PENDING and zone in vl.zones_of(t.get("zone_list"))
        )

        self.lbl_detail_title.setText(f"Zone {zone} ({block}) — {len(recs)} picker active")
        self.lbl_detail_sub.setText(
            f"WMS ghi nhận: {wms_pk} picker · {orders} {'pool đơn Flow (Total Order)' if self.mode == vc.MODE_FLOW else 'task Pending'}"
        )
        if not recs:
            self.lw_detail.addItem("Chưa có picker nào đang Ongoing / Assign trong zone này.")
            return

        for r in recs:
            em = r["email"]
            cached = self.email_to_id.get(em, {})
            wms_id = cached.get("wms_id") or "-"
            name = cached.get("name") or em.split("@")[0]
            if r["status"] == vc.STATUS_ONGOING:
                st_txt = f"🟢 Đang pick · {r['elapsed_min']}' trước"
            else:
                st_txt = f"🟡 Đã nhận · {r['elapsed_min']}' trước"
            extra = f" · task gồm {','.join(r['zones'])}" if len(r["zones"]) > 1 else ""
            it = QListWidgetItem(f"[{wms_id}] {name} — {st_txt}{extra}\n    {em} | Task: {r['task_id']}")
            it.setData(Qt.UserRole, {"email": em, "wms_id": wms_id, "name": name})
            self.lw_detail.addItem(it)

    def _detail_menu(self, pos):
        it = self.lw_detail.itemAt(pos)
        if not it:
            return
        data = it.data(Qt.UserRole)
        if not isinstance(data, dict):
            return
        self._show_assign_menu(data, self.lw_detail.mapToGlobal(pos))

    def _open_assign_for_searched(self):
        if self.searched_picker:
            pos = self.btn_move_picker.mapToGlobal(self.btn_move_picker.rect().topLeft())
            self._show_assign_menu(self.searched_picker, pos)

    def _show_assign_menu(self, picker_info, global_pos):
        wms_id = str(picker_info.get("wms_id") or "")
        if not wms_id.isdigit():
            return QMessageBox.information(self, "Assign", "Hãy gõ Email vào ô Tìm kiếm để lấy mã 6 số trước khi chuyển Block.")
        menu = QMenu(self)
        roles = ROLE_LABELS_FLOW if self.mode == vc.MODE_FLOW else ROLE_LABELS_NORMAL
        for b in vc.BLOCKS:
            sub = menu.addMenu(f"Chuyển sang {b}")
            for code, label in roles:
                act = sub.addAction(label)
                act.triggered.connect(lambda _=False, blk=b, rc=code: self._push_assign(picker_info, blk, rc))
        menu.exec(global_pos)

    def _push_assign(self, picker_info, block, role_code):
        p = vs.migrate_picker({
            "user_id": str(picker_info["wms_id"]),
            "wms_id": str(picker_info["wms_id"]),
            "email": picker_info.get("email", ""),
            "name": picker_info.get("name", ""),
        })
        p = vs.set_slot(p, self.mode, block, role_code)
        self.lbl_status.setText(f"Đang đẩy WMS: {p['wms_id']} -> {block} ({role_code})...")
        self.sync_worker.enqueue([p], day_shift=self._day_shift, use_flow_rule=False)

    def _on_synced(self, uid, ok, msg):
        self.lbl_status.setText(f"[{uid}] {msg}")
        if not ok:
            QMessageBox.warning(self, "Lỗi đẩy WMS", f"Picker {uid}: {msg}")

    def _render_all(self):
        now_ts = time.time()
        is_flow = self.mode == vc.MODE_FLOW
        self.active_by_zone = vl.active_pickers_by_zone(self.tasks, now_ts, flow=is_flow)

        # Thanh KPI tổng
        if is_flow:
            tot = self.flow_agg.get("total") or {}
            unm = self.flow_agg.get("unmapped") or {}
            unm_txt = f" · Zone chưa map: {', '.join(f'{k}({v})' for k, v in sorted(unm.items()))}" if unm else ""
            self.lbl_summary.setText(
                f"FLOW PICK · Tổng pool đơn (Total Order): {tot.get('order_qty', 0):,} · Picker active: {tot.get('picker_qty', 0)}{unm_txt}"
            )
        else:
            wt = self.wave_data.get("total") or {}
            self.lbl_summary.setText(
                f"WAVE PROGRESS · Picker: {wt.get('picker_qty', 0)} · Pending: {wt.get('pending_qty', 0)} · "
                f"Ongoing: {wt.get('ongoing_qty', 0)} · Assigned: {wt.get('assigned_qty', 0)} · "
                f"Unfinished: {wt.get('unfinished_qty', 0)} · Tiến độ: {wt.get('progress', '0.00')}%"
            )

        dyn_pending = [t for t in self.tasks if not vl.is_flow_task(t) and t.get("task_status") == vc.STATUS_PENDING]

        pending_by_zone = {}
        for t in dyn_pending:
            for z in vl.zones_of(t.get("zone_list")):
                pending_by_zone[z] = pending_by_zone.get(z, 0) + 1

        for bname, ui in self.block_cards.items():
            wb = self.wave_data.get("blocks", {}).get(bname, {})
            fb = self.flow_agg.get("blocks", {}).get(bname, {})
            pool = fb.get("pool") or {}
            fzones = fb.get("zones") or {}

            if is_flow:
                pk_cnt = sum((fzones.get(z) or {}).get("pickers", 0) for z in vc.BLOCK_ZONES[bname])
                ui["title"].setText(f"<b>{bname}</b> · 👤 {pk_cnt}")
                ui["badge"].setText(f"📦 {pool.get('total', 0)}")
                ui["wave"].setText(
                    f"SSSQ {pool.get('sssq', 0)} · MSSQ {pool.get('mssq', 0)} · SSAQ {pool.get('ssaq', 0)} · MSAQ {pool.get('msaq', 0)}"
                )
            else:
                pk_cnt = wb.get("picker_qty") or 0
                ui["title"].setText(f"<b>{bname}</b> · 👤 {pk_cnt}")
                ui["badge"].setText(f"{wb.get('progress', '0.00')}%")
                ui["wave"].setText(
                    f"Pending: {wb.get('pending_qty', 0)} · Ongoing: {wb.get('ongoing_qty', 0)} · Assign: {wb.get('assigned_qty', 0)}"
                )

            for z, btn in ui["zones"].items():
                if is_flow:
                    fz = fzones.get(z) or {}
                    zp = fz.get("pickers", 0)
                    zo = fz.get("orders", 0)
                    excess = fz.get("excess", 0)
                    obj = "zoneChipWarn" if (zo > 0 and zp == 0 or excess == 1) else ("zoneChipOk" if zp > 0 else "zoneChipIdle")
                    btn.setToolTip(f"Zone {z}: {zp} picker · Pool đơn (Total Order): {zo}")
                else:
                    zp = len(self.active_by_zone.get(z, []))
                    zo = pending_by_zone.get(z, 0)
                    obj = "zoneChipWarn" if (zo > 0 and zp == 0) else ("zoneChipOk" if zp > 0 else "zoneChipIdle")
                    btn.setToolTip(f"Zone {z}: {zp} picker active · {zo} task Pending")
                btn.setText(f"{z}\n👤 {zp} · 📦 {zo}")
                if btn.objectName() != obj:
                    btn.setObjectName(obj)
                    btn.style().unpolish(btn)
                    btn.style().polish(btn)

    def stop(self):
        self._auto_timer.stop()
        self.sync_worker.stop()
        self.sync_worker.wait(1500)
