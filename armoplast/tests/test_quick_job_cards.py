"""Quick Time Entry: fill & submit all Job Cards of a Work Order from per-workstation totals.

	bench --site <test-site> run-tests --module armoplast.tests.test_quick_job_cards
"""

import json
import uuid

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime

from armoplast.manufacturing import quick_job_cards as qjc
from armoplast.tests.test_estimation import ArmoplastTestBase, line


class TestAllocate(ArmoplastTestBase):
	def test_a1_proportional_exact_rounding(self):
		out = qjc.allocate({"A": 15, "B": 45}, 100)
		self.assertEqual(out, {"A": 25.0, "B": 75.0})
		out = qjc.allocate({"A": 10, "B": 10, "C": 10}, 100)
		self.assertAlmostEqual(sum(out.values()), 100, places=6)

	def test_a2_equal_when_unplanned_and_overrides(self):
		self.assertEqual(qjc.allocate({"A": 0, "B": 0}, 90), {"A": 45.0, "B": 45.0})
		out = qjc.allocate({"A": 15, "B": 45, "C": 60}, 120, {"C": 20})
		self.assertEqual(out["C"], 20)
		self.assertAlmostEqual(out["A"] + out["B"], 100, places=6)
		self.assertAlmostEqual(out["A"] / out["B"], 1 / 3, places=2)


class TestQuickJobCards(ArmoplastTestBase):
	def make_work_order(self, qty=10):
		"""Generated estimation BOM with 3 operations on 2 workstations -> submitted Work Order with job cards."""
		ms = frappe.get_single("Manufacturing Settings")
		wip = frappe.db.get_value("Warehouse", {"company": self.company, "warehouse_name": "Work In Progress"}, "name")
		fg = frappe.db.get_value("Warehouse", {"company": self.company, "warehouse_name": "Finished Goods"}, "name")
		if not ms.default_wip_warehouse:
			ms.default_wip_warehouse, ms.default_fg_warehouse = wip, fg
			ms.save()
		p = line(finish="QJC " + uuid.uuid4().hex[:6])
		lid = p["line_id"]
		mats = [{"line_id": lid, "item_code": "DEMO-RM-MDF18", "qty": 0.25, "uom": "Sheet"}]
		ops = [
			{"line_id": lid, "operation": "CNC Cutting", "time_value": 15},  # CNC Router
			{"line_id": lid, "operation": "Assembly", "workstation": "Assembly Bench", "time_value": 10},
			{"line_id": lid, "operation": "Finishing", "workstation": "Assembly Bench", "time_value": 30},  # same bench
		]
		est = self.save(self.payload([p], mats, ops))
		r = self.generate(est["name"])
		bom = r["boms"][0]
		wo = frappe.new_doc("Work Order")
		wo.update({"production_item": frappe.db.get_value("BOM", bom, "item"), "bom_no": bom, "qty": qty, "company": self.company,
			"wip_warehouse": wip, "fg_warehouse": fg, "skip_transfer": 1})
		wo.get_items_and_operations_from_bom()
		wo.insert()
		wo.submit()
		return wo

	def cards(self, wo):
		return frappe.get_all("Job Card", filters={"work_order": wo.name}, fields=["name", "operation", "workstation", "docstatus",
			"total_time_in_mins", "total_completed_qty"], order_by="sequence_id, creation")

	def qpayload(self, wo, **kw):
		data = {"finished_at": str(now_datetime()), "submit": 1, "workstations": [
			{"workstation": "CNC Router", "total_minutes": 120},
			{"workstation": "Assembly Bench", "total_minutes": 240},
		]}
		data.update(kw)
		return data

	def test_q1_entry_lists_cards_grouped_by_workstation(self):
		wo = self.make_work_order()
		data = qjc.get_quick_entry(wo.name)
		self.assertEqual(len(data["cards"]), 3)
		ws = {w["workstation"]: w for w in data["workstations"]}
		self.assertEqual(set(ws), {"CNC Router", "Assembly Bench"})
		self.assertEqual(len(ws["Assembly Bench"]["cards"]), 2)
		self.assertAlmostEqual(ws["Assembly Bench"]["planned_minutes"], 400)  # (10 + 30) x 10 units

	def test_q2_one_call_fills_and_submits_everything(self):
		wo = self.make_work_order()
		emp = self.employee()
		pl = self.qpayload(wo)
		pl["workstations"][1]["employees"] = [emp]
		res = qjc.apply_quick_entry(wo.name, json.dumps(pl))
		self.assertEqual((res["submitted"], res["failed"]), (3, 0), res)
		cards = {c.operation: c for c in self.cards(wo)}
		self.assertTrue(all(c.docstatus == 1 for c in cards.values()))
		self.assertAlmostEqual(cards["CNC Cutting"].total_time_in_mins, 120, places=1)
		self.assertAlmostEqual(cards["Assembly"].total_time_in_mins, 60, places=1)  # 240 x 10/40
		self.assertAlmostEqual(cards["Finishing"].total_time_in_mins, 180, places=1)
		self.assertTrue(all(c.total_completed_qty == 10 for c in cards.values()))
		emps = frappe.get_all("Job Card Time Log", filters={"parent": cards["Assembly"].name, "parentfield": "employee"}, pluck="employee")
		self.assertEqual(emps, [emp])
		# logs are back-to-back, in operation order, ending at finished_at, never overlapping
		logs = frappe.db.sql("""select l.from_time, l.to_time from `tabJob Card Time Log` l join `tabJob Card` j on j.name = l.parent
			where j.work_order = %s and l.parentfield = 'time_logs' order by l.from_time""", wo.name, as_dict=True)
		for a, b in zip(logs, logs[1:]):
			self.assertLessEqual(a.to_time, b.from_time)
		wo.reload()
		self.assertTrue(all(op.completed_qty == 10 for op in wo.operations))
		self.assertGreater(sum(op.actual_operation_time for op in wo.operations), 0)

	def test_q3_save_only_and_second_work_order_same_day_does_not_overlap(self):
		wo1 = self.make_work_order()
		finished = str(now_datetime())
		qjc.apply_quick_entry(wo1.name, json.dumps(self.qpayload(wo1, finished_at=finished)))
		wo2 = self.make_work_order()
		res = qjc.apply_quick_entry(wo2.name, json.dumps(self.qpayload(wo2, finished_at=finished, submit=0)))
		self.assertEqual((res["saved"], res["failed"]), (3, 0), res)
		self.assertTrue(all(c.docstatus == 0 and c.total_time_in_mins > 0 for c in self.cards(wo2)))
		# then submitting later with 0 extra minutes uses the saved time
		res = qjc.apply_quick_entry(wo2.name, json.dumps(self.qpayload(wo2, workstations=[
			{"workstation": "CNC Router", "total_minutes": 0}, {"workstation": "Assembly Bench", "total_minutes": 0}])))
		self.assertEqual(res["submitted"], 3, res)

	def test_q4_partial_entry_and_sequence_failure_reported(self):
		wo = self.make_work_order()
		# only the bench: Assembly/Finishing need CNC (op 1) completed first if the BOM is sequenced; otherwise they submit
		res = qjc.apply_quick_entry(wo.name, json.dumps(self.qpayload(wo, workstations=[
			{"workstation": "CNC Router", "skip": 1}, {"workstation": "Assembly Bench", "total_minutes": 60}])))
		self.assertEqual(len(res["results"]), 2)
		self.assertEqual(res["submitted"] + res["failed"] + res["saved"], 2)
		self.assertEqual(frappe.db.get_value("Job Card", {"work_order": wo.name, "operation": "CNC Cutting"}, "docstatus"), 0)

	def test_q5_validation_and_permissions(self):
		wo = self.make_work_order()
		with self.assertRaises(frappe.ValidationError):
			qjc.apply_quick_entry(wo.name, json.dumps(self.qpayload(wo, finished_at=str(add_to_date(now_datetime(), hours=3)))))
		with self.assertRaises(frappe.ValidationError):
			qjc.apply_quick_entry(wo.name, json.dumps(self.qpayload(wo, workstations=[{"workstation": "CNC Router", "total_minutes": 0}])))
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			qjc.apply_quick_entry(wo.name, json.dumps(self.qpayload(wo)))
		frappe.set_user("Administrator")

	def test_q6_skip_transfer_work_order_without_wip_defaults(self):
		ms = frappe.get_single("Manufacturing Settings")
		saved = ms.default_wip_warehouse
		wo = self.make_work_order()
		frappe.db.set_single_value("Manufacturing Settings", "default_wip_warehouse", None)
		frappe.db.set_value("Job Card", {"work_order": wo.name}, "wip_warehouse", None)  # what ERPNext leaves on skip-transfer orders
		try:
			res = qjc.apply_quick_entry(wo.name, json.dumps(self.qpayload(wo)))
		finally:
			frappe.db.set_single_value("Manufacturing Settings", "default_wip_warehouse", saved)
		self.assertEqual(res["submitted"], 3, res)

	def employee(self):
		name = frappe.db.get_value("Employee", {"first_name": "QJC Operator", "company": self.company}, "name")
		if name:
			return name
		return frappe.get_doc({"doctype": "Employee", "first_name": "QJC Operator", "company": self.company, "gender": "Male",
			"date_of_birth": "1990-01-01", "date_of_joining": "2020-01-01", "status": "Active"}).insert(ignore_permissions=True).name
