"""Cấu hình chuẩn cho kho VNA (Shopee Warehouse VNA):
- Block & Zone mapping (FBS Pick0001, SBS Pick0022, Thử nghiệm Pick0002)
- Flow Pick Order Groups (search_flow_pick_setting)
- Dynamic Wave Order Groups (search_picker_skill / search_dynamic_wave_rule_list)
- Task Status mapping (0=Pending, 1=Ongoing, 2=Done, 3=Pick Fail, 10=Assign)
"""

# ----------------------------------------------------------------------------
# Task Status
# ----------------------------------------------------------------------------
STATUS_PENDING = 0
STATUS_ONGOING = 1
STATUS_DONE = 2
STATUS_FAILED = 3
STATUS_ASSIGNED = 10

STATUS_LABELS = {
    STATUS_PENDING: "Pending",
    STATUS_ONGOING: "Ongoing",
    STATUS_DONE: "Done",
    STATUS_FAILED: "Pick Fail",
    STATUS_ASSIGNED: "Assign",
}

# ----------------------------------------------------------------------------
# Mode & Block / Zone của kho VNA
# ----------------------------------------------------------------------------
MODE_NORMAL = "normal"
MODE_FLOW = "flow"
MODES = (MODE_NORMAL, MODE_FLOW)

STANDBY_ZONE = "S"
VIRTUAL_ZONES = {STANDBY_ZONE}
LEGACY_NORMAL_BLOCKS = {"Block B", "Block C", "Block A&B", "Block B&C", "Block A&B&C"}

VNA_RULE_FBS = "Pick0001"   # Kho B1.1, B1.2, B1.2 MEZ, C1.1, C1.2, C1.4, Block A
VNA_RULE_SBS = "Pick0022"   # Kho B1.3, B1.4
VNA_RULE_TEST = "Pick0002"  # Thử nghiệm / Flow

BLOCKS = ["B1.1", "B1.2", "B1.2 MEZ", "B1.3", "B1.4", "C1.1", "C1.2", "C1.4", "Block A"]

BLOCK_ZONES = {
    "B1.1": {"FA", "C", "FF", "D", "ES"},
    "B1.2": {"G", "H"},
    "B1.2 MEZ": {"G2"},
    "B1.3": {"A", "B", "F1", "PP1", "PP2", "PP5", "Y"},
    "B1.4": {"E", "F", "R"},
    "C1.1": {"U", "L", "O"},
    "C1.2": {"M", "Q", "QT", "T"},
    "C1.4": {"N", "P"},
    "Block A": {"X"},
}

ZONE_TO_BLOCK = {z: b for b, zs in BLOCK_ZONES.items() for z in zs}

BLOCK_SKILL_RULE = {
    "B1.1": VNA_RULE_FBS,
    "B1.2": VNA_RULE_FBS,
    "B1.2 MEZ": VNA_RULE_FBS,
    "C1.1": VNA_RULE_FBS,
    "C1.2": VNA_RULE_FBS,
    "C1.4": VNA_RULE_FBS,
    "Block A": VNA_RULE_FBS,
    "B1.3": VNA_RULE_SBS,
    "B1.4": VNA_RULE_SBS,
}

# ----------------------------------------------------------------------------
# Kênh vận chuyển (3PL) & Nhóm Rule thực tế của kho VNA
# ----------------------------------------------------------------------------
CHANNEL_NAMES = {
    "50011": "Giao Hàng Nhanh",
    "50021": "SPX Express",
    "50025": "SPX - Hàng Cồng Kềnh",
    "50032": "GHN - Hàng Cồng Kềnh",
    "50033": "Ahamove SBS - Trong Ngày",
    "50039": "Tủ nhận hàng - Viettel Smartbox",
    "50044": "Ahamove - Trong Ngày",
    "50051": "SPX Express SBS - Trong Ngày",
    "50052": "Tủ nhận hàng - SPX",
    "50053": "Điểm nhận hàng",
    "50057": "SPX Express NDD - Trong Ngày",
}

# Flow Pick Order Groups từ API search_flow_pick_setting (VNA)
VNA_FLOW_SDD = ["VNAFPOG0390"]
VNA_FLOW_NDD = ["VNAFPOG0338", "VNAFPOG0342"]
VNA_FLOW_NORMAL = ["VNAFPOG0352", "VNAFPOG0353", "VNAFPOG0335", "VNAFPOG0341", "VNAFPOG0394"]

FLOW_GROUP_CATEGORY = {
    "VNAFPOG0390": "sdd",
    "VNAFPOG0338": "intra",
    "VNAFPOG0342": "intra",
}

# Dynamic Wave Order Group IDs từ search_picker_skill (VNA)
VNA_DYN_SDD = [5124, 5125, 5710]
VNA_DYN_AHA = [5126, 5127]
VNA_DYN_EXPRESS = VNA_DYN_SDD + VNA_DYN_AHA
VNA_DYN_NDD = [5128, 5129, 5130, 5131, 5132, 5133]
VNA_DYN_NORMAL = [5123, 5134, 5135, 5136, 5137, 5138, 5139, 5140, 5141, 5353, 5356, 5709]

WAVE_DIM_TO_BLOCK = {
    "B1.1_FBS Normal": "B1.1",
    "B1.2_Rack,Pallet": "B1.2",
    "B1.2 _Mezzenine": "B1.2 MEZ",
    "B1.3_FBS Premium": "B1.3",
    "B1.4_SBS": "B1.4",
    "C1.1_Pallet": "C1.1",
    "C1.2_Pallet,Rack": "C1.2",
    "C1.4_Pallet": "C1.4",
    "A_Pallet": "Block A",
}
VNA_DYN_FLOW = [5123, 5139, 5141]

# COT mặc định của VNA (từ VNAPP0002 / VNAPP0003 & thực tế vận hành)
COTS = ["sdd", "aha", "intra", "normal"]
COT_LABEL = {"sdd": "SDD", "aha": "AHA", "intra": "NDD (Intra)", "normal": "Normal"}
SIDEBAR_COTS = ["sdd", "intra", "aha", "normal"]

VNA_DEFAULT_STOPS = {
    ("sdd", "09:00"): "08:35",
    ("sdd", "13:30"): "13:05",
    ("sdd", "18:00"): "17:35",
    ("aha", "07:30"): "07:05",
    ("aha", "13:30"): "13:05",
    ("intra", "03:00"): "00:35",
    ("intra", "06:00"): "03:35",
    ("intra", "20:00"): "17:35",
    ("intra", "23:50"): "21:35",
    ("normal", "23:59:59"): "22:35",
}


def skill_rule_for_block(block, mode=MODE_NORMAL, use_flow_rule=False):
    """Trả về Rule ID (Pick0001 / Pick0022 / Pick0002) cho 1 block VNA."""
    if use_flow_rule and mode == MODE_FLOW:
        return VNA_RULE_TEST
    return BLOCK_SKILL_RULE.get(block, VNA_RULE_FBS)
