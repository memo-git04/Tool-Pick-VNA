"""Cài đặt lưu theo máy + theo kho (whs_id): %APPDATA%/OutboundMasterPicking/settings_<whs>.json"""
import copy
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

APP_DIR = Path(os.environ.get("APPDATA") or (Path.home() / ".config")) / "OutboundMasterPicking"


COT_STOP_VER = 2   # 2 = giờ ngừng báo nằm TRƯỚC giờ COT (bản cũ: ngừng sau COT 30')

# Giờ ngừng báo mặc định (sửa được trong Setting). Khóa: (id nhóm, giờ COT)
DEFAULT_STOPS = {
    ("sdd", "10:15"): "09:20", ("sdd", "14:45"): "14:20",
    ("intra", "03:00"): "00:35", ("intra", "06:00"): "03:35", ("intra", "20:00"): "17:35", ("intra", "23:50"): "21:35",
    ("normal", "23:59:59"): "22:35",
}


def _minus(t, minutes):
    p = [int(x) for x in t.split(":")]
    dt = datetime(2000, 1, 1, p[0], p[1], p[2] if len(p) > 2 else 0) - timedelta(minutes=minutes)
    return dt.strftime("%H:%M")


def _cots(gid, *ts, stops=None):
    st = stops or DEFAULT_STOPS
    return [{"time": t, "stop": st.get((gid, t)) or _minus(t, 25)} for t in ts]


def migrate_cot_stops(groups):
    """Cấu hình cũ (giờ ngừng báo sau COT) -> kiểu mới (trước COT). COT mặc định lấy giờ mặc định mới;
    COT tự thêm được đặt ngừng báo trước COT 25 phút — vào Setting chỉnh lại nếu cần."""
    for g in groups:
        for c in g.get("cots", []):
            c["stop"] = DEFAULT_STOPS.get((g.get("id"), c["time"])) or _minus(c["time"], 25)


def _group(gid, name, color, cots, kind="normal", channels=None, flow_groups=None, dyn_groups=None):
    return {"id": gid, "kind": kind, "name": name, "color": color,
            "thr_flow": 20, "thr_dyn": 1,
            "flow_groups": list(flow_groups or []),
            "dyn_groups": [str(x) for x in (dyn_groups or [])],
            "cots": cots,
            "channels": channels or []}   # channels = Preferred 3PL (channel_id) khi Assign


def default_config(whs=None):
    from . import vna_config
    is_vna = str(whs or "").strip().upper() == "VNA"
    if is_vna:
        groups = [
            _group("total", "Total", "#1C2C5B", [], kind="total"),
            _group("sdd", "SDD", "#F59E0B",
                   _cots("sdd", "10:15", "14:45"),
                   channels=["50051"], flow_groups=vna_config.VNA_FLOW_SDD, dyn_groups=vna_config.VNA_DYN_SDD),
            _group("aha", "AHA", "#EC4899",
                   _cots("aha", "07:30", "13:30", stops=vna_config.VNA_DEFAULT_STOPS),
                   channels=["50033", "50044"], flow_groups=[], dyn_groups=vna_config.VNA_DYN_AHA),
            _group("intra", "NDD (Intra)", "#8B5CF6",
                   _cots("intra", "03:00", "06:00", "20:00", "23:50"),
                   channels=["50021", "50057"], flow_groups=vna_config.VNA_FLOW_NDD, dyn_groups=vna_config.VNA_DYN_NDD),
            _group("normal", "Normal", "#2E86DE",
                   _cots("normal", "23:59:59"),
                   channels=["50011", "50021", "50032", "50057"],
                   flow_groups=vna_config.VNA_FLOW_NORMAL, dyn_groups=vna_config.VNA_DYN_NORMAL),
        ]
    else:
        groups = [
            _group("total", "Total", "#1C2C5B", [], kind="total"),
            _group("sdd", "SDD", "#F59E0B", _cots("sdd", "10:15", "14:45"), channels=["50051"]),
            _group("intra", "Intra", "#8B5CF6", _cots("intra", "03:00", "06:00", "20:00", "23:50"), channels=["50021", "50057"]),
            _group("normal", "Normal", "#2E86DE", _cots("normal", "23:59:59"),
                   channels=["50011", "50021", "50025", "50032", "50039", "50052", "50053", "50057"]),
        ]
    return {
        "factor": 20,          # Flow / factor + Dynamics
        "mode": "OR",          # xanh khi đạt 1 trong 2 ngưỡng (OR) hoặc cả hai (AND)
        "refresh_min": 5,
        "theme": "light",
        "theme_color": "",     # màu chủ đạo người dùng chọn (#RRGGBB); trống = xanh biển mặc định (theo từng máy)
        "user_email": "",
        "picker_ttl_min": 5,   # 0 = tra lại skill mọi lần refresh
        "cot_stop_v": COT_STOP_VER,
        "groups": groups,
        "picker_skill_rule_id": vna_config.VNA_RULE_FBS if is_vna else "Pick0452",
        "operator_email": "",                # Assign: hỏi qua hộp thoại lúc cần, rồi nhớ
        "day_shift": True,                   # VNA Picker Control: ca ngày thêm 50057 vào Normal
        "use_flow_skill_when_flow": False,   # True = ép Pick0002 khi gán Flow
        "cot_windows": {},     # khung giờ COT (tab ⚡ COT) người dùng đã sửa; trống = mặc định
        "catalog": {"flow": [], "dyn": [], "zones": [], "clusters": {}},   # lấy từ Sync
    }


def _path(whs, name="settings"):
    return APP_DIR / f"{name}_{whs or '_default'}.json"


def load_json(whs, name, default):
    try:
        return json.loads(_path(whs, name).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(whs, name, data):
    APP_DIR.mkdir(parents=True, exist_ok=True)
    _path(whs, name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load(whs):
    cfg = default_config(whs)
    saved = load_json(whs, "settings", {})
    cfg.update(saved)
    if saved and saved.get("cot_stop_v") != COT_STOP_VER:      # file cài đặt từ bản cũ
        migrate_cot_stops(cfg["groups"])
        cfg["cot_stop_v"] = COT_STOP_VER
    for k, v in default_config()["catalog"].items():
        cfg["catalog"].setdefault(k, v)
    for g in cfg["groups"]:
        g.setdefault("channels", [])
    return cfg


def save(whs, cfg):
    save_json(whs, "settings", cfg)


def structure_signature(cfg):
    """Phần cấu hình ảnh hưởng tới việc lấy dữ liệu (đổi thì phải refresh)."""
    return json.dumps([[g["id"], g["flow_groups"], g["dyn_groups"], g["cots"]] for g in cfg["groups"]],
                      sort_keys=True) + str(cfg["factor"])
