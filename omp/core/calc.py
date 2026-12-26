from dataclasses import dataclass, field


@dataclass
class ZoneView:
    zone: str
    flow: int
    dyn: int
    pickers: float
    work: float                 # Flow/factor + Dynamics
    score: float | None         # work / picker (thấp = dư người = rủi ro)
    state: str                  # "no_picker" | "red" | "green" | "idle"
    level: int                  # 1..3 độ đậm; 0 = No Picker / Idle (không thuộc phân loại xanh/đỏ)
    ratio: float = 0.0
    people: list = field(default_factory=list)
    wave: int = 0


def _ratio(per_picker, thr):
    return None if thr is None or thr <= 0 else per_picker / thr


def compute_zones(flow, dyn, pickers, thr_flow, thr_dyn, factor, mode="OR", wave=None, all_zones=None):
    """flow/dyn/wave: {zone: n}; pickers: {zone: {"p": float, "list": [...]}}"""
    wave = wave or {}
    zones = set(flow) | set(dyn) | set(wave) | set(pickers) | set(all_zones or ())
    out = []
    for z in zones:
        f, d, w = flow.get(z, 0), dyn.get(z, 0), wave.get(z, 0)
        pk = pickers.get(z, {"p": 0.0, "list": []})
        p = pk["p"]
        work = f / factor + d
        if p <= 0:
            if work > 0:
                out.append(ZoneView(z, f, d, 0.0, work, None, "no_picker", 0, 0.0, pk["list"], w))
            elif all_zones is not None or w > 0:
                out.append(ZoneView(z, f, d, 0.0, 0.0, None, "idle", 0, 0.0, pk["list"], w))
            continue
        rf, rd = _ratio(f / p, thr_flow), _ratio(d / p, thr_dyn)
        rs = [r for r in (rf, rd) if r is not None]
        if not rs:
            ok, ratio = True, 1.0
        elif mode == "AND":
            ratio = min(rs); ok = ratio >= 1
        else:
            ratio = max(rs); ok = ratio >= 1
        if ok:
            state, level = "green", (2 if ratio >= 2 else 1)
        else:
            state, level = "red", (3 if ratio < 0.34 else 2 if ratio < 0.67 else 1)
        out.append(ZoneView(z, f, d, p, work, work / p, state, level, ratio, pk["list"], w))
    # No Picker lên đầu (nhiều việc nhất trước), sau đó điểm thấp (rủi ro) -> cao (an toàn), cuối cùng Idle theo tên zone
    out.sort(key=lambda v: (0, -v.work, v.zone) if v.state == "no_picker"
             else (2, 0, v.zone) if v.state == "idle"
             else (1, v.score, v.zone))
    return out
