import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from omp.core import cot_report, settings, vna_config as vc, vna_logic as vl, vna_sync as vs


class TestVnaConfigAndSettings(unittest.TestCase):
    def test_vna_default_config(self):
        cfg = settings.default_config("VNA")
        self.assertEqual(cfg["picker_skill_rule_id"], "Pick0001")
        by_id = {g["id"]: g for g in cfg["groups"]}
        self.assertIn("VNAFPOG0390", by_id["sdd"]["flow_groups"])
        self.assertIn("VNAFPOG0352", by_id["normal"]["flow_groups"])
        self.assertIn("VNAFPOG0338", by_id["intra"]["flow_groups"])
        self.assertEqual([c["time"] for c in by_id["sdd"]["cots"]], ["10:15", "14:45"])
        self.assertIn("PP5", vc.BLOCK_ZONES["B1.3"])
        self.assertIn("Y", vc.BLOCK_ZONES["B1.3"])
        self.assertIn("R", vc.BLOCK_ZONES["B1.4"])
        self.assertIn("T", vc.BLOCK_ZONES["C1.2"])
        self.assertEqual(vc.ZONE_TO_BLOCK["PP5"], "B1.3")
        self.assertEqual(vc.ZONE_TO_BLOCK["Y"], "B1.3")
        self.assertEqual(vc.ZONE_TO_BLOCK["R"], "B1.4")
        self.assertEqual(vc.ZONE_TO_BLOCK["T"], "C1.2")

    def test_skill_rule_by_block(self):
        self.assertEqual(vc.skill_rule_for_block("B1.1"), "Pick0001")
        self.assertEqual(vc.skill_rule_for_block("B1.2"), "Pick0001")
        self.assertEqual(vc.skill_rule_for_block("C1.2"), "Pick0001")
        self.assertEqual(vc.skill_rule_for_block("B1.3"), "Pick0022")
        self.assertEqual(vc.skill_rule_for_block("B1.4"), "Pick0022")
        self.assertEqual(vc.skill_rule_for_block("B1.2", vc.MODE_FLOW, use_flow_rule=True), "Pick0002")


class TestVnaLogic(unittest.TestCase):
    def test_classify_and_count_tasks_by_exht(self):
        tasks = [
            {"sub_pickup_id": "T1", "task_status": 0, "zone_list": "G", "cut_off_time": 1000,
             "dynamic_wave_order_group": "SDD_COT_MSAQ", "channel_id_list": ["50051"]},
            {"sub_pickup_id": "T2", "task_status": 0, "zone_list": "A", "cut_off_time": 2000,
             "dynamic_wave_order_group": "SDH_COT_MSSQ", "channel_id_list": ["50021"]},
            {"sub_pickup_id": "T3", "task_status": 0, "zone_list": "S", "cut_off_time": 1000,
             "dynamic_wave_order_group": "SDH_COT_MSSQ", "channel_id_list": ["50021"]},
        ]
        res_all, _ = vl.count_tasks(tasks, [])
        self.assertEqual(res_all["B1.2"]["sdd"]["dynamic"], 1)
        self.assertEqual(res_all["B1.3"]["normal"]["dynamic"], 1)

        res_1000, _ = vl.count_tasks(tasks, [], slot=1000)
        self.assertEqual(res_1000["B1.2"]["sdd"]["dynamic"], 1)
        self.assertEqual(res_1000["B1.3"]["normal"]["dynamic"], 0)

    def test_active_flow_window(self):
        now = 10000
        tasks = [
            {"pick_type": 4, "task_status": 1, "operator": "a@wms", "zone_list": "C,ES", "ongoing_time": now - 600},
            {"pick_type": 4, "task_status": 10, "operator": "b@wms", "zone_list": "G", "assigned_time": now - 7200},
        ]
        act = vl.active_flow_by_zone(tasks, now, window_min=60)
        self.assertFalse(act["C"]["a@wms"]["stale"])
        self.assertTrue(act["G"]["b@wms"]["stale"])

    def test_carrier_match_without_state_restriction(self):
        self.assertTrue(cot_report.carrier_match("intra", "SPX Express", "Bắc Ninh", allowed_states=()))

    def test_parse_wave_progress_and_active_pickers(self):
        wave_resp = {
            "dimension_progress_list": [
                {"dimension_name": "Total", "pending_qty": 8, "ongoing_qty": 54, "picker_qty": 46, "progress": "36.24"},
                {"dimension_name": "B1.1_FBS Normal", "pending_qty": 5, "ongoing_qty": 17, "picker_qty": 20, "progress": "36.96"},
                {"dimension_name": "B1.2 _Mezzenine", "pending_qty": 0, "ongoing_qty": 6, "picker_qty": 4, "progress": "60.00"},
            ]
        }
        parsed = vl.parse_wave_progress(wave_resp)
        self.assertEqual(parsed["total"]["picker_qty"], 46)
        self.assertEqual(parsed["blocks"]["B1.1"]["picker_qty"], 20)
        self.assertEqual(parsed["blocks"]["B1.2 MEZ"]["progress"], "60.00")

        now = 10000
        tasks = [
            {"sub_pickup_id": "T1", "task_status": 1, "pick_type": 4, "operator": "p1@wms",
             "zone_list": "C,FA", "ongoing_time": now - 1020},
            {"sub_pickup_id": "T2", "task_status": 10, "pick_type": 4, "operator": "p2@wms",
             "zone_list": "C", "assigned_time": now - 180},
        ]
        act = vl.active_pickers_by_zone(tasks, now, flow=True)
        self.assertEqual(len(act["C"]), 2)
        self.assertEqual(act["C"][0]["email"], "p1@wms")
        self.assertEqual(act["C"][0]["elapsed_min"], 17)
        self.assertEqual(act["C"][1]["elapsed_min"], 3)


class TestVnaSync(unittest.TestCase):
    def test_build_rule_and_verify(self):
        p = vs.migrate_picker({
            "user_id": "S228341",
            "wms_id": "960496",
            "name": "Do Hong Phong",
            "email": "dohongphong3@wms-vn-bpo.com",
        })
        p = vs.set_slot(p, vc.MODE_NORMAL, "B1.3", "S")
        r = vs.build_rule(p, day_shift=True)
        self.assertEqual(r["rule_id"], "Pick0022")
        self.assertEqual(r["channel_id_list"], ["50051"])
        self.assertIn("PP1", r["zone_id_list"])

        tasks = [
            {"operator": "dohongphong3@wms-vn-bpo.com", "task_status": 1, "sub_pickup_id": "P1", "zone_list": "A"},
            {"operator": "dohongphong3@wms-vn-bpo.com", "task_status": 10, "sub_pickup_id": "P2", "zone_list": "G"},
        ]
        ver = vs.verify_on_tasks(p, tasks)
        self.assertFalse(ver["ok"])
        self.assertEqual(len(ver["outside"]), 1)
        self.assertEqual(ver["outside"][0][0], "P2")

        p_standby = vs.to_standby(p)
        self.assertTrue(vs.is_standby(p_standby, vc.MODE_NORMAL))
        r_standby = vs.build_rule(p_standby)
        self.assertEqual(r_standby["zone_id_list"], ["S"])
        batches = vs.group_mass_adjust([r_standby])
        self.assertTrue(any(b["staff_id_list"] == ["S228341"] for b in batches))


    def test_sub_picking_tasks_sends_time_range(self):
        from omp.core import api
        captured = []

        class FakeSession:
            def request(self, method, path, body=None):
                captured.append((method, path, body))
                return {"total": 0, "list": []}

        api.sub_picking_tasks(FakeSession(), task_statuses=(0, 1, 10), start_time=1797699600, end_time=1798304399)
        self.assertEqual(len(captured), 1)
        body = captured[0][2]
        self.assertEqual(body["start_time"], 1797699600)
        self.assertEqual(body["end_time"], 1798304399)
        self.assertEqual(body["fulfillment_chain_dest_zone_list"], [])
        self.assertEqual(body["task_status_list"], [0, 1, 10])


if __name__ == "__main__":
    unittest.main()
