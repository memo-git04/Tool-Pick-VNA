"""Logic thuần cho kiểm soát Picker kho VNA (port từ assign picker tool/cp_logic.py):
- Phân bổ 9 Block VNA + Chờ phân bổ (Zone S)
- Gom Flow Pick & Dynamic Wave theo Block & COT (SDD / AHA / NDD / Normal)
- Lọc & đếm task theo mốc ExHT (cut_off_time)
- Kiểm tra active flow 60 phút, phân loại trạng thái task (0/1/2/3/10)
"""
import datetime
import unicodedata

from .vna_config import (
    BLOCKS, BLOCK_ZONES, ZONE_TO_BLOCK, WAVE_DIM_TO_BLOCK,
    MODE_NORMAL, MODE_FLOW,
    STANDBY_ZONE, VIRTUAL_ZONES, LEGACY_NORMAL_BLOCKS,
    FLOW_GROUP_CATEGORY, COTS, SIDEBAR_COTS,
    STATUS_PENDING, STATUS_ONGOING, STATUS_DONE, STATUS_FAILED, STATUS_ASSIGNED,
)

CH_SDD = {"50051"}
CH_AHA = {"50033", "50044"}
CH_INTRA = {"50057", "50021"}
PICK_TYPE_FLOW = 4
ACTIVE_WINDOW_MIN = 60

URGENT_COTS = {"N": ["normal"], "Y": ["sdd", "aha"], "A": ["aha"], "S": ["sdd"], "V": ["intra"]}


def lw_key(mode, block):
    return "" if not block else f"{mode}:{block}"


def split_key(key):
    if not key:
        return None, ""
    mode, _, block = key.partition(":")
    return mode, block


def zones_of(zone_list):
    return [z.strip() for z in (zone_list or "").split(",") if z.strip()]


def task_block(zone_list):
    for z in zones_of(zone_list):
        b = ZONE_TO_BLOCK.get(z)
        if b:
            return b
    return None


def normalize_picker(data):
    d = dict(data)
    block = str(d.get("block", "") or "").strip()
    mode = d.get("mode")
    if block in LEGACY_NORMAL_BLOCKS or (block and block not in BLOCK_ZONES):
        block = ""
    if not block:
        d["block"] = ""
        d["mode"] = mode if mode in (MODE_NORMAL, MODE_FLOW) else MODE_NORMAL
        d["urgent"] = "N"
        return d
    if mode not in (MODE_NORMAL, MODE_FLOW):
        mode = MODE_NORMAL if block == "Block A" else MODE_FLOW
    d["block"] = block
    d["mode"] = mode
    urgent = d.get("urgent", "N") or "N"
    if mode == MODE_FLOW and urgent not in ("N", "Q"):
        urgent = "N"
    if mode == MODE_NORMAL and urgent == "Q":
        urgent = "N"
    d["urgent"] = urgent
    return d


# ----------------------------------------------------------------------------
# Flow aggregation by VNA Blocks
# ----------------------------------------------------------------------------
def _empty_pool():
    return {"total": 0, "sssq": 0, "mssq": 0, "ssaq": 0, "msaq": 0, "other": 0}


def aggregate_flow(area_stat_list):
    blocks = {b: {"pool": _empty_pool(), "zones": {}} for b in BLOCKS}
    total = None
    unmapped = {}
    for it in area_stat_list or []:
        if it.get("is_total") == 1:
            total = {
                "order_qty": it.get("order_qty", 0) or 0,
                "picker_qty": it.get("picker_qty", 0) or 0,
            }
            continue
        name = (it.get("area_name") or "").strip()
        if not name or name in VIRTUAL_ZONES:
            continue
        b = ZONE_TO_BLOCK.get(name)
        if not b:
            unmapped[name] = unmapped.get(name, 0) + (it.get("order_qty", 0) or 0)
            continue
        pool = blocks[b]["pool"]
        oq = it.get("order_qty", 0) or 0
        four = 0
        for key, field in (("sssq", "single_order_qty"), ("mssq", "mix_order_qty"),
                           ("ssaq", "ssaq_order_qty"), ("msaq", "msaq_order_qty")):
            v = it.get(field, 0) or 0
            pool[key] += v
            four += v
        pool["total"] += oq
        pool["other"] += max(0, oq - four)
        blocks[b]["zones"][name] = {
            "orders": oq,
            "pickers": it.get("picker_qty", 0) or 0,
            "excess": 1 if it.get("is_excess_picking_productivity") == 1 else 0,
        }
    return {"blocks": blocks, "total": total, "unmapped": unmapped}


def flow_category_pool(per_group_areas, agg_blocks=None):
    out = {b: {"sdd": 0, "intra": 0, "normal": 0} for b in BLOCKS}
    for gid, areas in (per_group_areas or {}).items():
        cat = FLOW_GROUP_CATEGORY.get(gid)
        if not cat:
            continue
        for it in areas or []:
            if it.get("is_total") == 1:
                continue
            name = (it.get("area_name") or "").strip()
            if not name or name in VIRTUAL_ZONES:
                continue
            b = ZONE_TO_BLOCK.get(name)
            if b:
                out[b][cat] += it.get("order_qty", 0) or 0
    if agg_blocks is not None:
        for b in BLOCKS:
            tot = ((agg_blocks.get(b) or {}).get("pool") or {}).get("total", 0) or 0
            out[b]["normal"] = max(0, tot - out[b]["sdd"] - out[b]["intra"])
    return out


# ----------------------------------------------------------------------------
# Dynamic / Wave COT Classification & ExHT (cut_off_time)
# ----------------------------------------------------------------------------
def classify_dynamic(task):
    grp = str(task.get("dynamic_wave_order_group") or "").strip().upper()
    rule = str(task.get("dynamic_wave_rule_id") or "").strip().upper()
    tag = grp or rule
    if tag.startswith("SDD_"):
        return "sdd"
    if tag.startswith("AHA_"):
        return "aha"
    if tag.startswith("NDD_"):
        return "intra"
    if tag:
        return "normal"
    ch = {str(c) for c in (task.get("channel_id_list") or [])}
    if ch & CH_SDD and not (ch - CH_SDD):
        return "sdd"
    if ch & CH_AHA and not (ch - CH_AHA):
        return "aha"
    if ch == {"50057"}:
        return "intra"
    return "normal"


def classify_wave(task):
    sgf = str(task.get("sub_group_factor") or "").upper()
    rule = sgf.split("]")[0] if sgf.startswith("RULE[") else ""
    if "_AHA" in rule or rule.endswith("AHA"):
        return "aha"
    if "_SDD" in rule or rule.endswith("SDD"):
        return "sdd"
    if "_NDD" in rule or rule.endswith("NDD"):
        return "intra"
    ch = {str(c) for c in (task.get("channel_id_list") or [])}
    if ch & CH_SDD:
        return "sdd"
    if ch & CH_AHA:
        return "aha"
    if ch == {"50057"}:
        return "intra"
    return "normal"


def count_tasks(dynamic_tasks, wave_tasks, slot=None):
    res = {b: {c: {"dynamic": 0, "wave": 0} for c in COTS} for b in BLOCKS}
    unmapped = 0
    seen = set()
    for kind, tasks, clf in (("dynamic", dynamic_tasks, classify_dynamic),
                             ("wave", wave_tasks, classify_wave)):
        for t in tasks or []:
            if slot is not None and t.get("cut_off_time") != slot:
                continue
            sid = (kind, t.get("sub_pickup_id") or t.get("pickup_id"))
            if sid[1] in (None, ""):
                continue
            zs = zones_of(t.get("zone_list"))
            if zs and all(z in VIRTUAL_ZONES for z in zs):
                continue
            if sid in seen:
                continue
            seen.add(sid)
            b = task_block(t.get("zone_list"))
            if not b:
                unmapped += 1
                continue
            res[b][clf(t)][kind] += 1
    return res, unmapped


def collect_slots(dynamic_tasks, wave_tasks):
    cnt = {}
    for tasks in (dynamic_tasks, wave_tasks):
        for t in tasks or []:
            c = t.get("cut_off_time")
            if c:
                cnt[c] = cnt.get(c, 0) + 1
    return sorted(cnt.items())


def nearest_slot(slots, now_ts):
    ts = [s for s, _ in slots]
    if not ts:
        return None
    upcoming = [s for s in ts if s >= now_ts]
    return min(upcoming) if upcoming else max(ts)


def slot_status(cut_ts, now_ts, near_minutes=60):
    if cut_ts < now_ts:
        return "overdue"
    if cut_ts - now_ts <= near_minutes * 60:
        return "near"
    return "ok"


def slot_label(cut_ts, now_ts=None):
    dt = datetime.datetime.fromtimestamp(cut_ts)
    ref = datetime.datetime.fromtimestamp(now_ts) if now_ts else datetime.datetime.now()
    hm = dt.strftime("%H:%M:%S") if dt.second else dt.strftime("%H:%M")
    if dt.date() != ref.date():
        return f"{dt.strftime('%d/%m')} {hm}"
    return hm


def time_left_text(cut_ts, now_ts):
    d = int(cut_ts - now_ts)
    sign = "-" if d < 0 else ""
    d = abs(d)
    return f"{sign}{d // 3600:02d}:{(d % 3600) // 60:02d}"


def orders_by_cot_slot(dynamic_tasks, wave_tasks):
    res = {c: {} for c in COTS}
    seen = set()
    for kind, tasks, clf in (("dynamic", dynamic_tasks, classify_dynamic), ("wave", wave_tasks, classify_wave)):
        for t in tasks or []:
            sid = t.get("sub_pickup_id") or t.get("pickup_id")
            if sid in (None, "") or (kind, sid) in seen:
                continue
            seen.add((kind, sid))
            slot = t.get("cut_off_time") or 0
            cell = res[clf(t)].setdefault(slot, {"dynamic": 0, "wave": 0})
            cell[kind] += t.get("order_qty", 0) or 0
    return res


def flow_orders_by_cot(flow_data):
    out = {c: 0 for c in COTS}
    if not flow_data:
        return out
    for b in flow_data["cat"].values():
        out["sdd"] += b["sdd"]
        out["intra"] += b["intra"]
        out["normal"] += b["normal"]
    tot = (flow_data["agg"].get("total") or {}).get("order_qty")
    if tot is not None:
        rest = tot - sum(out.values())
        if rest > 0:
            out["normal"] += rest
    return out


# ----------------------------------------------------------------------------
# Picker task & active window
# ----------------------------------------------------------------------------
def split_picker_tasks(tasks):
    working = [t for t in tasks if t.get("task_status") in (STATUS_ONGOING, STATUS_ASSIGNED)]
    failed = [t for t in tasks if t.get("task_status") == STATUS_FAILED]
    return working, failed


def is_flow_task(task):
    try:
        return int(task.get("pick_type")) == PICK_TYPE_FLOW
    except (TypeError, ValueError):
        return False


def _task_last_ts(t):
    return max(t.get("ongoing_time") or 0, t.get("assigned_time") or 0, t.get("ctime") or 0)


def active_flow_by_zone(tasks, now_ts, window_min=ACTIVE_WINDOW_MIN):
    limit = now_ts - window_min * 60
    out = {}
    for t in tasks or []:
        st = t.get("task_status")
        if st not in (STATUS_ONGOING, STATUS_ASSIGNED) or not is_flow_task(t):
            continue
        op = (t.get("operator") or "").strip().lower()
        if not op:
            continue
        zs = zones_of(t.get("zone_list"))
        last = _task_last_ts(t)
        for z in zs:
            rec = out.setdefault(z, {}).setdefault(
                op, {"ongoing": 0, "assigned": 0, "last": 0, "stale": True, "zones": set()})
            rec["ongoing" if st == STATUS_ONGOING else "assigned"] += 1
            rec["last"] = max(rec["last"], last)
            rec["zones"].update(zs)
            if last >= limit:
                rec["stale"] = False
    for z in out.values():
        for rec in z.values():
            rec["zones"] = sorted(rec["zones"])
    return out


def _fold(s):
    s = unicodedata.normalize("NFD", str(s or "").replace("đ", "d").replace("Đ", "D"))
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn").lower()


def match_person(email, candidates):
    e = (email or "").strip().lower()
    if not e:
        return None
    for p in candidates:
        if (p.get("email") or "").strip().lower() == e:
            return p
    local = e.split("@")[0]
    base = local.split(".")[0]
    hits = []
    for p in candidates:
        nm = _fold(p.get("name", "")).replace(" ", "").split("]")[-1]
        if nm and (base == nm or local == nm):
            hits.append(p)
    return hits[0] if len(hits) == 1 else None


def is_assigned_order(picker):
    if not isinstance(picker, dict):
        return False
    urg = str(picker.get("urgent") or "N").strip()
    return urg not in ("", "N")


def sort_block_pickers(pickers):
    return sorted(pickers or [], key=lambda p: 1 if is_assigned_order(p) else 0)


def parse_wave_progress(data):
    """Chuyển response wave/get_progress_monitoring -> {'total': dict, 'blocks': {block: dict}}."""
    total = {}
    blocks = {}
    for row in (data or {}).get("dimension_progress_list") or []:
        name = (row.get("dimension_name") or "").strip()
        if name == "Total":
            total = row
        elif name in WAVE_DIM_TO_BLOCK:
            blocks[WAVE_DIM_TO_BLOCK[name]] = row
    return {"total": total, "blocks": blocks}


def active_pickers_by_zone(tasks, now_ts, flow=None, window_min=ACTIVE_WINDOW_MIN):
    """Gom picker đang có task Ongoing (1) / Assign (10) theo từng zone, kèm thời gian đã đi task (phút).
    flow=True: chỉ Flow (pick_type=4); flow=False: chỉ Normal/Wave; flow=None: tất cả.
    -> {zone: [{"email": str, "status": int, "elapsed_min": int, "task_id": str, "zones": [str], "stale": bool}]}
    """
    limit = now_ts - window_min * 60
    by_zone_op = {}
    for t in tasks or []:
        st = t.get("task_status")
        if st not in (STATUS_ONGOING, STATUS_ASSIGNED):
            continue
        if flow is not None and is_flow_task(t) != flow:
            continue
        op = (t.get("operator") or "").strip().lower()
        if not op:
            continue
        zs = zones_of(t.get("zone_list"))
        start_ts = (t.get("ongoing_time") or 0) if st == STATUS_ONGOING else (t.get("assigned_time") or t.get("ctime") or 0)
        last_ts = _task_last_ts(t)
        elapsed_min = max(0, int((now_ts - start_ts) // 60)) if start_ts else 0
        for z in zs:
            rec = by_zone_op.setdefault(z, {}).get(op)
            if rec is None or st == STATUS_ONGOING or last_ts > rec["_last"]:
                by_zone_op.setdefault(z, {})[op] = {
                    "email": op,
                    "status": st,
                    "elapsed_min": elapsed_min,
                    "task_id": str(t.get("sub_pickup_id") or t.get("pickup_id") or ""),
                    "zones": sorted(set(zs)),
                    "stale": last_ts < limit,
                    "_last": last_ts,
                }
    out = {}
    for z, ops in by_zone_op.items():
        items = list(ops.values())
        items.sort(key=lambda r: (0 if r["status"] == STATUS_ONGOING else 1, -r["elapsed_min"], r["email"]))
        out[z] = items
    return out
