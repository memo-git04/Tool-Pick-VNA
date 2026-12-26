"""Gán Picker kho VNA -> WMS theo hàng đợi tuần tự (port từ cp_assign.py + wms_sync.py),
sử dụng WmsSession (Playwright) thay vì cookie thủ công.

- Hỗ trợ Dual-mode (Normal Dynamic + Flow Pick), tự động gộp rule tránh ghi đè.
- Tự động chọn Skill Rule theo Block: Pick0001 (FBS), Pick0022 (SBS B1.3/B1.4), Pick0002 (Thử nghiệm/Flow).
- Hàng đợi tuần tự gộp theo user_id: kéo nhanh A->B->C chỉ đẩy trạng thái cuối.
- Kiểm chứng ngược trên sub_picking_task (status 1/10) để phát hiện picker nhận nhầm zone.
"""
import json
import os
import threading
import time
from PySide6.QtCore import QThread, Signal

from .api import APPS
from .settings import APP_DIR
from .vna_config import (
    BLOCK_ZONES, STANDBY_ZONE, MODE_FLOW, MODE_NORMAL, MODES,
    VNA_DYN_AHA, VNA_DYN_EXPRESS, VNA_DYN_FLOW, VNA_DYN_NDD, VNA_DYN_NORMAL, VNA_DYN_SDD,
    VNA_FLOW_NDD, VNA_FLOW_NORMAL,
    skill_rule_for_block,
)
from .vna_logic import normalize_picker

ROLE_NORMAL = ("N", "Y", "A", "S", "V")
ROLE_FLOW = ("N", "Q")

BITS_FLOW = 31
BITS_DYNAMIC = 103
BITS_CHANNEL = 4

MASS_ADJUST_BASE = {
    "zone_hard_restrict": 1,
    "zone_hard_restrict_apply_urgent": 1,
    "channel_hard_restrict": 1,
    "channel_hard_restrict_apply_urgent": 1,
    "shop_id_list": [],
    "shop_hard_restrict": 0,
    "shop_hard_restrict_apply_urgent": 0,
    "cross_zone_level": 0,
    "cross_zone_control": 0,
    "preferred_area_level": 0,
    "wave_type_hard_restrict": 0,
    "wave_type_hard_restrict_apply_urgent": 0,
}

DROP_SKILL_KEYS = (
    "id", "whs_id",
    "min_item_qty_per_mix_task", "min_item_qty_per_single_task",
    "simplified_checking", "hide_close_device",
    "task_min_score", "std_complete_info_display",
    "department_id", "individual_target_rule_id", "task_min_score_display",
)


def normal_channels(day_shift):
    return ["50011", "50021", "50032", "50057"] if day_shift else ["50011", "50021", "50032"]


def _role(mode, urgent, day_shift):
    nc = normal_channels(day_shift)
    if mode == MODE_FLOW:
        if urgent == "Q":
            return ["50057", "50021"], VNA_FLOW_NDD, VNA_DYN_NDD
        return nc, VNA_FLOW_NORMAL, VNA_DYN_FLOW
    return {
        "Y": (["50033", "50044", "50051"], [], VNA_DYN_EXPRESS),
        "A": (["50033", "50044"], [], VNA_DYN_AHA),
        "S": (["50051"], [], VNA_DYN_SDD),
        "V": (["50057", "50021"], VNA_FLOW_NDD, VNA_DYN_NDD),
    }.get(urgent, (nc, VNA_FLOW_NORMAL, VNA_DYN_NORMAL))


def _uniq(seq):
    out, seen = [], set()
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _slot(block, urgent, mode):
    block = block if block in BLOCK_ZONES else ""
    allowed = ROLE_FLOW if mode == MODE_FLOW else ROLE_NORMAL
    urgent = urgent if (block and urgent in allowed) else "N"
    return {"block": block, "urgent": urgent}


def migrate_picker(raw):
    d = dict(raw)
    if isinstance(d.get(MODE_NORMAL), dict) or isinstance(d.get(MODE_FLOW), dict):
        for m in MODES:
            s = d.get(m) or {}
            d[m] = _slot(s.get("block", ""), s.get("urgent", "N"), m)
    else:
        old = normalize_picker(d)
        d[MODE_NORMAL] = _slot("", "N", MODE_NORMAL)
        d[MODE_FLOW] = _slot("", "N", MODE_FLOW)
        if old["block"]:
            d[old["mode"]] = _slot(old["block"], old["urgent"], old["mode"])
    for k in ("block", "mode", "urgent"):
        d.pop(k, None)
    return d


def view(picker, mode):
    s = picker.get(mode) or {}
    v = {k: val for k, val in picker.items() if k not in MODES}
    v.update({"mode": mode, "block": s.get("block", ""), "urgent": s.get("urgent", "N")})
    return v


def set_slot(picker, mode, block, urgent="N"):
    p = dict(picker)
    p[mode] = _slot(block, urgent, mode)
    return p


def is_standby(picker, mode):
    return not (picker.get(mode) or {}).get("block")


def to_standby(picker):
    return set_slot(set_slot(picker, MODE_NORMAL, ""), MODE_FLOW, "")


def build_rule(picker, day_shift=True, use_flow_rule=False):
    """Tính toàn bộ rule WMS cho 1 picker (gộp Normal + Flow). Trả None nếu thiếu ID hợp lệ."""
    staff_no = str(picker.get("user_id") or picker.get("staff_id") or "").strip()
    wms_id = str(picker.get("wms_id") or picker.get("user_id_num") or "").strip()
    if not staff_no or not wms_id.isdigit():
        return None

    n = picker.get(MODE_NORMAL) or {}
    f = picker.get(MODE_FLOW) or {}
    nb, fb_ = n.get("block", ""), f.get("block", "")
    n_zones = sorted(BLOCK_ZONES.get(nb, ()))
    f_zones = sorted(BLOCK_ZONES.get(fb_, ()))

    channels, follow, dyn = [], [], []
    if nb:
        c, fo, dy = _role(MODE_NORMAL, n.get("urgent", "N"), day_shift)
        channels += c
        dyn += dy
        if not fb_:
            follow += fo
    if fb_:
        c, fo, dy = _role(MODE_FLOW, f.get("urgent", "N"), day_shift)
        channels += c
        follow += fo
        if not nb:
            dyn += dy
    if not nb and not fb_:
        channels, _fo, _dy = _role(MODE_NORMAL, "N", day_shift)
        follow, dyn = list(VNA_FLOW_NORMAL), []
        zone_ids, flow_wz = [STANDBY_ZONE], [STANDBY_ZONE]
        rule_id = skill_rule_for_block("", MODE_NORMAL, False)
    else:
        zone_ids = sorted(set(n_zones) | set(f_zones))
        flow_wz = [str(z) for z in (f_zones if fb_ else n_zones)] if follow else []
        primary_block = fb_ or nb
        primary_mode = MODE_FLOW if fb_ else MODE_NORMAL
        rule_id = skill_rule_for_block(primary_block, primary_mode, use_flow_rule=use_flow_rule)

    return {
        "staff_no": staff_no,
        "wms_id": int(wms_id),
        "rule_id": rule_id,
        "zone_id_list": zone_ids,
        "flow_pick_working_zone_list": flow_wz,
        "channel_id_list": _uniq(channels),
        "flow_pick_order_group_id_list": _uniq(follow),
        "dynamic_wave_order_group_id_list": _uniq(dyn),
    }


_SPECS = (
    ("dynamic", BITS_DYNAMIC, ("zone_id_list", "channel_id_list", "dynamic_wave_order_group_id_list"),
     lambda r: True),
    ("flow", BITS_FLOW, ("zone_id_list", "channel_id_list",
                         "flow_pick_working_zone_list", "flow_pick_order_group_id_list"),
     lambda r: bool(r["flow_pick_order_group_id_list"] and r["flow_pick_working_zone_list"])),
    ("channel", BITS_CHANNEL, ("channel_id_list",), lambda r: True),
)


def group_mass_adjust(rules):
    out = []
    for kind, bits, fields, wanted in _SPECS:
        groups = {}
        for r in rules:
            if not wanted(r):
                continue
            vals = {k: r[k] for k in fields}
            if kind == "dynamic":
                vals["dynamic_wave_order_group_id_list"] = vals["dynamic_wave_order_group_id_list"] or [0]
            groups.setdefault(json.dumps(vals, sort_keys=True), []).append((r, vals))
        for items in groups.values():
            p = dict(MASS_ADJUST_BASE)
            p.update(items[0][1])
            p["checkbox_bit_set"] = bits
            p["staff_id_list"] = [r["staff_no"] for r, _ in items]
            if kind == "dynamic":
                p["preferred_wave_type_list"] = []
            if kind == "channel" or not p.get("zone_id_list"):
                p["zone_hard_restrict"] = 0
                p["zone_hard_restrict_apply_urgent"] = 0
            p["_kind"] = kind
            out.append(p)
    return out


def verify_on_tasks(picker, tasks):
    """So sánh task picker đang nhận (status 1 & 10) với block đã gán ở cả 2 mode."""
    email = (picker.get("email") or "").strip().lower()
    if not email:
        return {"tasks": 0, "outside": [], "ok": None}
    allowed = set()
    for m in MODES:
        allowed |= BLOCK_ZONES.get((picker.get(m) or {}).get("block", ""), set())

    standby = not allowed
    mine, outside = 0, []
    for t in tasks or []:
        op = (t.get("operator") or "").strip().lower()
        st = t.get("task_status")
        if op != email or st not in (1, 10):
            continue
        mine += 1
        if standby:
            if st == 10:
                outside.append((t.get("sub_pickup_id"), t.get("zone_list")))
            continue
        zs = [z.strip() for z in (t.get("zone_list") or "").split(",") if z.strip()]
        if not any(z in allowed for z in zs):
            outside.append((t.get("sub_pickup_id"), t.get("zone_list")))
    return {"tasks": mine, "outside": outside, "ok": not outside}


class VnaSyncWorker(QThread):
    """Hàng đợi đẩy rule tuần tự lên WMS qua WmsSession (an toàn, không xung đột)."""
    synced = Signal(str, bool, str)  # staff_no, ok, message

    def __init__(self, session, dry_run=None):
        super().__init__()
        self.session = session
        if dry_run is None:
            dry_run = os.getenv("DRY_RUN", "0").strip() == "1"
        self.dry_run = dry_run
        self._pending = {}
        self._cv = threading.Condition()
        self._stop = False
        self._skill_done = {}

    def enqueue(self, pickers, day_shift=True, use_flow_rule=False):
        with self._cv:
            for p in pickers:
                uid = str(p.get("user_id") or p.get("staff_id") or "").strip()
                if uid:
                    self._pending[uid] = (dict(p), bool(day_shift), bool(use_flow_rule))
            self._cv.notify()

    def stop(self):
        with self._cv:
            self._stop = True
            self._cv.notify()

    def run(self):
        while True:
            with self._cv:
                while not self._pending and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                batch, self._pending = self._pending, {}
            try:
                self._process(batch)
            except Exception as e:
                self._log("worker", ",".join(batch), e, {})
                for uid in batch:
                    self.synced.emit(uid, False, f"Lỗi khi đẩy WMS: {e}")

    def _log(self, api_name, uid, err, extra):
        try:
            APP_DIR.mkdir(parents=True, exist_ok=True)
            log_path = APP_DIR / "vna_sync_error.log"
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "api": api_name,
                    "staff_no": uid,
                    "error": str(err),
                    **extra,
                }, ensure_ascii=False, default=str) + "\n")
        except Exception:
            pass

    def _set_skill(self, rule):
        if self.dry_run:
            print("[DRY_RUN][create_picker_skill]", rule["staff_no"], rule["rule_id"])
            return
        data = self.session.request(
            "GET",
            f"{APPS}/process/outbound/pickingrule/get_picking_rule_detail"
            f"?rule_id={rule['rule_id']}&user_id={rule['wms_id']}",
        )
        if not data:
            raise RuntimeError("get_picking_rule_detail rỗng")
        payload = {k: v for k, v in data.items() if k not in DROP_SKILL_KEYS and v is not None}
        payload.update({
            "user_id": rule["wms_id"],
            "rule_id": rule["rule_id"],
            "working_zone_list": [],
            "shared_outbound_request": 5,
        })
        for qty_key in ("mass_picking_order_qty", "max_item_qty_per_mix_task",
                        "pick_qty_threshold", "max_task_qty", "max_number_of_totes"):
            if qty_key in payload and (not isinstance(payload[qty_key], int) or payload[qty_key] < 1):
                payload[qty_key] = 5
        self.session.request("POST", f"{APPS}/process/outbound/pickerskill/create_picker_skill", payload)

    def _process(self, batch):
        if not self.dry_run and self.session.state != "ready":
            for uid in batch:
                self.synced.emit(uid, False, "Chưa đăng nhập WMS hoặc chưa chọn kho")
            return
        rules = []
        for uid, (p, day_shift, use_flow_rule) in batch.items():
            r = build_rule(p, day_shift=day_shift, use_flow_rule=use_flow_rule)
            if r is None:
                self.synced.emit(uid, False, "Thiếu wms_id hợp lệ")
                continue
            if self._skill_done.get(uid) != r["rule_id"]:
                try:
                    self._set_skill(r)
                    self._skill_done[uid] = r["rule_id"]
                except Exception as e:
                    self._log("create_picker_skill", uid, e, {"rule": r})
                    self.synced.emit(uid, False, f"Lỗi Skill ({r['rule_id']}): {e}")
                    continue
            rules.append(r)

        if not rules:
            return

        failed_staff = set()
        for p in group_mass_adjust(rules):
            kind = p.pop("_kind", "mass_adjust")
            if self.dry_run:
                print(f"[DRY_RUN][mass_adjust:{kind}]", p["staff_id_list"], p.get("zone_id_list"))
                continue
            try:
                self.session.request("POST", f"{APPS}/process/outbound/pickingrule/mass_adjust_staff_picking_rule", p)
            except Exception as e:
                self._log(f"mass_adjust:{kind}", ",".join(p["staff_id_list"]), e, {"payload": p})
                for sid in p["staff_id_list"]:
                    failed_staff.add(sid)
                    self.synced.emit(sid, False, f"Lỗi {kind}: {e}")

        for r in rules:
            if r["staff_no"] not in failed_staff:
                self.synced.emit(r["staff_no"], True, f"Đã đồng bộ ({r['rule_id']})")
