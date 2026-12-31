import io
import pathlib
import sys
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from openpyxl import Workbook
from omp.core import backlog as bl


def xlsx(rows):
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_compute():
    shops = bl.parse_shops(xlsx([["Shop ID", "Name", "Merchant ID"], ["1", "a", "10"], ["2", "vinamilk_official", "20"]]))
    blocks = bl.parse_blocks(xlsx([["x"], ["Block C", "shop_name"], [1, "a", "v", "block C"]]))
    head = ["WMS Order No", "Status", "Merchant ID", "Create Time", "Fulfillment Chain", "Wave Type"]
    t = lambda h: datetime(2026, 12, 26, h, 0)
    data = xlsx([head,
                 ["A", "Created", "10", t(9), "FBS", None],
                 ["A", "Created", "10", t(9), "FBS", None],                       # dòng SKU thứ 2: tính 1 đơn
                 ["B", "Picked", "20", t(10), "FBS", "Mix SKU Any QTY"],
                 ["C", "Picked", "99", t(10), "SBS", "Mix SKU Single QTY"],       # không thấy shop -> Kho B
                 ["D", "Outbound", "10", t(9), "FBS", None],
                 ["E", "Created", "10", t(19), "FBS", None]])                     # sau 18:00
    r = bl.compute(data, shops, blocks)
    assert r["status"] == {("Block C", "FBS", "Created"): 1, ("Kho B", "FBS - VNM", "Picked"): 1,
                           ("Kho B", "SBS", "Picked"): 1}
    assert r["wave"]["Block C", "Created", "Pending Wave"] == 1 and r["no_shop"] == 1
    assert sorted(s for v in bl.TEAMS.values() for s in v) == sorted(bl.STATUSES) and bl.TEAMS["Check and Pack"][0] == "Picked"


if __name__ == "__main__":
    test_compute()
    print("PASS")
