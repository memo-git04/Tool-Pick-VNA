"""Backlog toàn kho theo Create Time. Chỉ ĐỌC WMS (tạo export report của chính user)."""
import collections
import json
import time
from datetime import datetime, timedelta

from . import cot_report as cr

GROUPS = ["Kho B", "Block C", "Block A"]
SUMS = {"Kho B": ["Kho B"], "Block C": ["Block C"], "Block A": ["Block A"], "Kho B + C": ["Kho B", "Block C"],
        "Kho A + C": ["Block A", "Block C"], "Kho A + B + C": GROUPS}
CHAINS = ["FBS", "FBS - VNM", "SBS"]
STATUSES = [s for s in cr.STATUSES if s not in ("Outbound", "Cancel")]
TEAMS = {"Pick": ["Created", "Pending Pick", "Picking", "Pick Fail"],
         "Check and Pack": ["Picked"] + STATUSES[5:11], "Ship/ WIS": STATUSES[11:]}
WAVES = {"": "Pending Wave", "single sku single qty": "SSSQ", "single sku any qty": "SSAQ",
         "mix sku single qty": "MSSQ", "mix sku any qty": "MSAQ"}
WAVE_COLS = ["Pending Wave", "SSSQ", "SSAQ", "MSSQ", "Khác", "MSAQ"]


def _id(v):
    s = str(v if v is not None else "").strip()
    return s[:-2] if s.endswith(".0") else s


def _rows(data):
    """Mọi dòng (dict theo header) của mọi sheet trong file xlsx hoặc ZIP."""
    for _name, book in cr.report_files(data):
        for _title, rows in cr.report_sheets(book):
            head = [str(h or "").strip() for h in next(rows, [])]
            for r in rows:
                yield dict(zip(head, r))


def parse_shops(data):
    """Shop list WMS -> {merchant_id: [shop_id, tên]} (merchant nhiều shop: lấy shop đầu, giống Sheet)."""
    out = {}
    for r in _rows(data):
        m = _id(r.get("Merchant ID"))
        if m:
            out.setdefault(m, [_id(r.get("Shop ID")), str(r.get("Name") or "")])
    if not out:
        raise ValueError("Shop list không có cột Merchant ID / Shop ID.")
    return out


def parse_blocks(data):
    """File VNA Block A-C: cột A = Shop ID, cột D = block -> {shop_id: "Block A" | "Block C"}."""
    out = {}
    for _name, book in cr.report_files(data):
        for _title, rows in cr.report_sheets(book):
            for r in rows:
                if len(r) > 3 and _id(r[0]).isdigit():
                    out.setdefault(_id(r[0]), str(r[3] or "").strip().title())
            break                                   # chỉ đọc sheet đầu
    if not any(b in ("Block A", "Block C") for b in out.values()):
        raise ValueError("Không thấy shop nào thuộc Block A/C — kiểm tra lại file (cột A, cột D).")
    return out


def compute(data, shops, blocks, day=None):
    """-> dict: status[(kho, chain, status)], wave[(kho, status, wave)]. day=None: ngày Create Time mới nhất."""
    orders = {}
    for r in _rows(data):
        ob = str(r.get("WMS Order No") or "").strip()
        if ob and ob not in orders:
            ct = r.get("Create Time")
            if isinstance(ct, str):
                ct = datetime.fromisoformat(ct.strip())
            orders[ob] = (str(r.get("Status") or "").strip(), _id(r.get("Merchant ID")), ct,
                          str(r.get("Fulfillment Chain") or "").strip(), str(r.get("Wave Type") or "").strip().lower())
    if not orders:
        raise ValueError("Report không có đơn nào (thiếu cột WMS Order No?).")
    latest = max(o[2] for o in orders.values() if o[2])
    cutoff = datetime.combine(day or latest.date(), datetime.min.time()) + timedelta(hours=18)
    status, wave = collections.Counter(), collections.Counter()
    no_shop, unknown = 0, collections.Counter()
    for st, merchant, ct, chain, wv in orders.values():
        if st in ("Outbound", "Cancel") or not ct or ct > cutoff:
            continue
        if st not in STATUSES:
            unknown[st] += 1
            continue
        shop_id, name = shops.get(merchant, ("", ""))
        no_shop += not shop_id
        kho = blocks.get(shop_id)
        kho = kho if kho in ("Block A", "Block C") else "Kho B"     # Block B, trống, không thấy -> Kho B
        chain = "FBS - VNM" if name == "vinamilk_official" else "SBS" if chain == "SBS" else "FBS"
        status[kho, chain, st] += 1
        wave[kho, st, WAVES.get(wv, "Khác")] += 1
    return {"status": status, "wave": wave, "latest": latest, "cutoff": cutoff,
            "no_shop": no_shop, "unknown": dict(unknown)}


# ---------- export WMS ----------
def export(session, module, task_type, extra, progress, max_polls=200):
    """Tạo export -> chờ (tối đa ~10 phút) -> tải. Trả bytes."""
    url = ("/api/v2/apps/basic/reportcenter/search_export_task"
           f"?pageno=1&count=20&export_module={module}&task_type={task_type}&is_myself=1")
    old = {str(j.get("task_id")) for j in session.request("GET", url).get("list") or []}
    started = time.time()
    extra = dict(extra, module=module, taskType=task_type)
    made = session.request("POST", cr.URL_EXPORT, {"export_module": module, "task_type": task_type,
                                                   "extra_data": json.dumps(extra, separators=(",", ":"))})
    task_id = made.get("task_id") or made.get("export_task_id")
    for _ in range(max_polls):
        job = cr.choose_job(session.request("GET", url).get("list") or [], old, started, task_id)
        if job and int(job.get("task_status") or 0) == 2:
            if not job.get("download_link"):
                raise ValueError("Export xong nhưng WMS không trả link tải.")
            progress("Đang tải file…")
            return session.download(job["download_link"], timeout=660)
        progress(f"WMS đang tạo file… {(job or {}).get('processed_percentage') or 0}%")
        time.sleep(3)
    raise ValueError("Export quá 10 phút chưa xong.")


def export_orders(session, progress, now=None):
    now = now or datetime.now()
    start = datetime.combine(now.date(), datetime.min.time()) - timedelta(days=2)
    end = datetime.combine(now.date(), datetime.max.time())
    return export(session, 2, 701, {"timeRange": 0, "status_list": [-1], "order_type": 0, "include_sku_list": 1,
                                    "date_ref": 0, "time_from": int(start.timestamp()),
                                    "time_to": int(end.timestamp())}, progress)


def export_shops(session, progress):
    return export(session, 8, 88, {"timeRange": 1, "status": 1}, progress)
