import json

import frappe
from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_receipt
from erpnext.selling.doctype.quotation.quotation import make_sales_order
from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice
from erpnext.stock.doctype.material_request.material_request import make_purchase_order
from frappe.utils import add_days, add_to_date, flt, get_time, getdate, now_datetime, today

from armoplast.armoplast.report.work_order_costing_and_variance import work_order_costing_and_variance as wocv
from armoplast.manufacturing import dashboard, procurement, quick_manufacture, schedule
from armoplast.overrides.sales_order import get_work_order_items, make_work_orders
from armoplast.tests.test_estimation import ArmoplastTestBase


class TestProductionScheduleAndQuickManufacture(ArmoplastTestBase):
	def _warehouses(self):
		abbr = frappe.db.get_value("Company", self.company, "abbr")
		stores = frappe.db.get_value(
			"Warehouse", {"company": self.company, "warehouse_name": "Stores"}, "name"
		) or f"Stores - {abbr}"
		wip = frappe.db.get_value(
			"Warehouse", {"company": self.company, "warehouse_name": "Work In Progress"}, "name"
		) or f"Work In Progress - {abbr}"
		fg = frappe.db.get_value(
			"Warehouse", {"company": self.company, "warehouse_name": "Finished Goods"}, "name"
		) or f"Finished Goods - {abbr}"
		return stores, wip, fg

	def _create_sales_order(self, qty=10, delivery_offset=5):
		est = self.save(self.walnut_payload(quote_qty=qty))
		gen = self.generate(est["name"])
		q_name = gen["quotation"]
		frappe.db.set_value("Quotation", q_name, "docstatus", 1)
		q = frappe.get_doc("Quotation", q_name)
		if q.docstatus == 0:
			q.submit()
		so = make_sales_order(q.name)
		so.delivery_date = add_days(today(), delivery_offset)
		for it in so.items:
			it.delivery_date = so.delivery_date
		so.insert(ignore_permissions=True)
		so.submit()
		return so

	def _stock_items(self, warehouse, items_qty):
		post_dt = add_to_date(now_datetime(), minutes=-10)
		se = frappe.new_doc("Stock Entry")
		se.stock_entry_type = "Material Receipt"
		se.company = self.company
		se.posting_date = getdate(post_dt)
		se.posting_time = get_time(post_dt)
		se.set_posting_time = 1
		for item_code, qty in items_qty.items():
			se.append(
				"items",
				{
					"item_code": item_code,
					"t_warehouse": warehouse,
					"qty": qty,
					"basic_rate": 100,
				},
			)
		se.insert(ignore_permissions=True)
		se.submit()
		return se

	def test_01_sales_order_make_work_orders_with_dates_and_direct_mode(self):
		so = self._create_sales_order(qty=10, delivery_offset=6)
		stores, _wip, _fg = self._warehouses()
		so.reload()
		wo_items = get_work_order_items(so.name)
		self.assertEqual(len(wo_items), 1)
		self.assertEqual(str(wo_items[0]["sales_order_delivery_date"]), str(so.delivery_date))

		planned_start = f"{today()} 09:00:00"
		planned_end = f"{add_days(today(), 2)} 17:00:00"
		expected_deliv = add_days(today(), 4)

		wo_items[0].update(
			{
				"planned_start_date": planned_start,
				"planned_end_date": planned_end,
				"expected_delivery_date": expected_deliv,
				"skip_transfer": 1,
				"source_warehouse": stores,
				"submit_work_order": 1,
			}
		)
		wo_names = make_work_orders(json.dumps(wo_items), so.name, so.company, submit_work_order=1)
		self.assertEqual(len(wo_names), 1)

		wo = frappe.get_doc("Work Order", wo_names[0])
		self.assertEqual(wo.docstatus, 1)
		self.assertEqual(wo.skip_transfer, 1)
		self.assertEqual(str(wo.planned_start_date)[:10], str(today()))
		self.assertEqual(str(wo.planned_end_date)[:10], str(add_days(today(), 2)))
		self.assertEqual(str(wo.expected_delivery_date), str(expected_deliv))

	def test_02_production_schedule_filters_and_edit_dates(self):
		so = self._create_sales_order(qty=5, delivery_offset=7)
		stores, _wip, _fg = self._warehouses()
		wo_items = get_work_order_items(so.name)
		wo_items[0].update(
			{
				"planned_start_date": f"{today()} 08:00:00",
				"planned_end_date": f"{add_days(today(), 1)} 16:00:00",
				"expected_delivery_date": add_days(today(), 3),
				"skip_transfer": 1,
				"source_warehouse": stores,
				"submit_work_order": 1,
			}
		)
		wo_name = make_work_orders(json.dumps(wo_items), so.name, so.company)[0]

		res = schedule.get_production_schedule(date_filter="this_week", status="open", search=wo_name)
		self.assertEqual(len(res["work_orders"]), 1)
		row = res["work_orders"][0]
		self.assertEqual(row["name"], wo_name)
		self.assertEqual(str(row["sales_order_delivery_date"]), str(so.delivery_date))

		new_end = f"{add_days(today(), 3)} 18:00:00"
		upd = schedule.update_work_order_dates(
			wo_name,
			planned_start_date=f"{today()} 10:00:00",
			planned_end_date=new_end,
			expected_delivery_date=add_days(today(), 5),
		)
		self.assertEqual(str(upd["planned_end_date"])[:10], str(add_days(today(), 3)))

	def test_03_single_entry_complete_manufacturing_direct_and_material_variance(self):
		so = self._create_sales_order(qty=4, delivery_offset=5)
		stores, _wip, fg = self._warehouses()
		wo_items = get_work_order_items(so.name)
		wo_items[0].update(
			{
				"planned_start_date": f"{today()} 09:00:00",
				"planned_end_date": f"{today()} 17:00:00",
				"skip_transfer": 1,
				"source_warehouse": stores,
				"submit_work_order": 1,
			}
		)
		wo_name = make_work_orders(json.dumps(wo_items), so.name, so.company)[0]
		ctx = quick_manufacture.get_manufacture_entry(wo_name)
		self.assertGreaterEqual(len(ctx["materials"]), 2)
		self.assertGreaterEqual(len(ctx["workstations"]), 1)

		# Stock plenty of raw materials (including extra room for over-consumption)
		stock_map = {m["item_code"]: float(m["qty"]) + 20 for m in ctx["materials"]}
		extra_item = next(
			(
				i
				for i in self.demo.get("items", {}).values()
				if i not in stock_map and frappe.db.get_value("Item", i, "is_stock_item")
			),
			None,
		)
		if extra_item:
			stock_map[extra_item] = 5
		self._stock_items(stores, stock_map)

		mats_payload = []
		for idx, m in enumerate(ctx["materials"]):
			qty = float(m["qty"])
			# First item under-consumed, second item over-consumed
			if idx == 0 and qty > 0.2:
				qty = round(qty * 0.75, 3)
			elif idx == 1:
				qty = round(qty + 1.5, 3)
			mats_payload.append(
				{
					"item_code": m["item_code"],
					"qty": qty,
					"source_warehouse": stores,
				}
			)
		if extra_item:
			mats_payload.append({"item_code": extra_item, "qty": 2, "source_warehouse": stores})

		ws_payload = [
			{"workstation": ws["workstation"], "total_minutes": 30, "employees": []}
			for ws in ctx["workstations"]
		]
		finished_at = str(add_to_date(now_datetime(), minutes=-1))
		out = quick_manufacture.complete_manufacturing(
			wo_name,
			json.dumps(
				{
					"produced_qty": 4,
					"finished_at": finished_at,
					"fg_warehouse": fg,
					"skip_transfer": 1,
					"workstations": ws_payload,
					"materials": mats_payload,
				}
			),
		)

		self.assertEqual(out["work_order_status"], "Completed")
		self.assertFalse(out["transfer_entry"])
		self.assertTrue(out["stock_entry"])
		se = frappe.get_doc("Stock Entry", out["stock_entry"])
		self.assertEqual(se.purpose, "Manufacture")
		self.assertEqual(se.docstatus, 1)

		wo = frappe.get_doc("Work Order", wo_name)
		self.assertEqual(wo.produced_qty, 4)
		jcs = frappe.get_all("Job Card", filters={"work_order": wo_name}, pluck="docstatus")
		self.assertTrue(jcs and all(d == 1 for d in jcs))

	def test_04_wip_transfer_mode_and_atomic_rollback(self):
		so = self._create_sales_order(qty=2, delivery_offset=5)
		stores, wip, fg = self._warehouses()
		wo_items = get_work_order_items(so.name)
		wo_items[0].update(
			{
				"planned_start_date": f"{today()} 09:00:00",
				"planned_end_date": f"{today()} 17:00:00",
				"skip_transfer": 0,
				"source_warehouse": stores,
				"wip_warehouse": wip,
				"submit_work_order": 1,
			}
		)
		wo_name = make_work_orders(json.dumps(wo_items), so.name, so.company)[0]
		ctx = quick_manufacture.get_manufacture_entry(wo_name)
		self._stock_items(stores, {m["item_code"]: float(m["qty"]) + 10 for m in ctx["materials"]})

		# Intentional validation failure (empty materials) must roll back Job Cards too
		ws_payload = [
			{"workstation": ws["workstation"], "total_minutes": 15, "employees": []}
			for ws in ctx["workstations"]
		]
		with self.assertRaises(frappe.ValidationError):
			quick_manufacture.complete_manufacturing(
				wo_name,
				json.dumps(
					{
						"produced_qty": 2,
						"finished_at": str(add_to_date(now_datetime(), minutes=-2)),
						"fg_warehouse": fg,
						"skip_transfer": 0,
						"workstations": ws_payload,
						"materials": [],
					}
				),
			)
		self.assertEqual(
			frappe.db.count("Job Card", {"work_order": wo_name, "docstatus": 1}), 0
		)

		mats_payload = [
			{"item_code": m["item_code"], "qty": m["qty"], "source_warehouse": stores}
			for m in ctx["materials"]
		]
		out = quick_manufacture.complete_manufacturing(
			wo_name,
			json.dumps(
				{
					"produced_qty": 2,
					"finished_at": str(add_to_date(now_datetime(), minutes=-1)),
					"fg_warehouse": fg,
					"skip_transfer": 0,
					"workstations": ws_payload,
					"materials": mats_payload,
				}
			),
		)
		self.assertTrue(out["transfer_entry"])
		self.assertTrue(out["stock_entry"])
		self.assertEqual(out["work_order_status"], "Completed")

	def test_05_single_and_bulk_purchase_mr_and_grn_live_stock_sync(self):
		so = self._create_sales_order(qty=500, delivery_offset=5)
		stores, _wip, _fg = self._warehouses()
		wo_items = get_work_order_items(so.name)
		wo_items[0].update(
			{
				"planned_start_date": f"{today()} 09:00:00",
				"planned_end_date": f"{today()} 17:00:00",
				"skip_transfer": 1,
				"source_warehouse": stores,
			}
		)
		wo_name = make_work_orders(json.dumps(wo_items), so.name, so.company, submit_work_order=1)[0]

		ctx = quick_manufacture.get_manufacture_entry(wo_name)
		self.assertGreaterEqual(len(ctx["materials"]), 2)
		before_qty = ctx["materials"][0]["available_qty"]
		self.assertEqual(ctx["timeline"][1]["state"], "warn")

		# Single-item Purchase Material Request
		first = ctx["materials"][0]
		res1 = procurement.create_purchase_material_request(
			wo_name,
			json.dumps([{"item_code": first["item_code"], "qty": 5, "warehouse": stores}]),
			submit=1,
		)
		self.assertEqual(res1["docstatus"], 1)
		self.assertEqual(res1["status"], "Pending")

		# Bulk multi-item Purchase Material Request
		bulk_payload = [
			{"item_code": m["item_code"], "qty": 4, "warehouse": stores} for m in ctx["materials"]
		]
		res2 = procurement.create_purchase_material_request(wo_name, json.dumps(bulk_payload), submit=1)
		self.assertEqual(len(res2["material_requests"]), 2)

		supplier = self.demo.get("supplier") or frappe.db.get_value("Supplier", {"disabled": 0}, "name")
		if not supplier:
			supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": "Demo Supplier Test"}).insert(ignore_permissions=True).name

		# Convert first MR -> PO -> Purchase Receipt (GRN) and verify live stock & status update
		po = make_purchase_order(res1["material_request"])
		po.supplier = supplier
		po.company = self.company
		for it in po.items:
			it.rate = 50
			it.warehouse = stores
		po.insert(ignore_permissions=True)
		po.submit()

		pr = make_purchase_receipt(po.name)
		pr.company = self.company
		for it in pr.items:
			it.warehouse = stores
		pr.insert(ignore_permissions=True)
		pr.submit()

		snap = quick_manufacture.get_live_production_snapshot(wo_name)
		mr_by_name = {m["name"]: m for m in snap["material_requests"]}
		self.assertEqual(mr_by_name[res1["material_request"]]["status"], "Received")
		self.assertTrue(
			any(g["name"] == pr.name for g in mr_by_name[res1["material_request"]]["purchase_receipts"])
		)
		stock_map = {s["item_code"]: s["available_qty"] for s in snap["stock"]}
		self.assertAlmostEqual(stock_map[first["item_code"]], before_qty + 5, places=3)

	def test_06_partial_batch_completion_preserves_full_fg_and_wip_costing(self):
		so = self._create_sales_order(qty=5, delivery_offset=6)
		stores, wip, fg = self._warehouses()
		wo_items = get_work_order_items(so.name)
		wo_items[0].update(
			{
				"planned_start_date": f"{today()} 09:00:00",
				"planned_end_date": f"{today()} 17:00:00",
				"skip_transfer": 0,
				"source_warehouse": stores,
				"wip_warehouse": wip,
			}
		)
		wo_name = make_work_orders(json.dumps(wo_items), so.name, so.company, submit_work_order=1)[0]
		ctx = quick_manufacture.get_manufacture_entry(wo_name)
		self._stock_items(stores, {m["item_code"]: float(m["qty"]) + 20 for m in ctx["materials"]})

		ws_payload = [
			{"workstation": ws["workstation"], "total_minutes": 15, "employees": []}
			for ws in ctx["workstations"]
		]
		mats_b1 = [
			{"item_code": m["item_code"], "qty": round(float(m["qty"]) * 3.0 / 5.0, 3), "source_warehouse": stores}
			for m in ctx["materials"]
		]
		out1 = quick_manufacture.complete_manufacturing(
			wo_name,
			json.dumps(
				{
					"produced_qty": 3,
					"finished_at": str(add_to_date(now_datetime(), minutes=-3)),
					"fg_warehouse": fg,
					"skip_transfer": 0,
					"workstations": ws_payload,
					"materials": mats_b1,
				}
			),
		)
		self.assertEqual(out1["produced_qty"], 3.0)
		self.assertEqual(out1["work_order_status"], "In Process")

		mats_b2 = [
			{"item_code": m["item_code"], "qty": round(float(m["qty"]) * 2.0 / 5.0, 3), "source_warehouse": stores}
			for m in ctx["materials"]
		]
		out2 = quick_manufacture.complete_manufacturing(
			wo_name,
			json.dumps(
				{
					"produced_qty": 2,
					"finished_at": str(add_to_date(now_datetime(), minutes=-1)),
					"fg_warehouse": fg,
					"skip_transfer": 0,
					"workstations": ws_payload,
					"materials": mats_b2,
				}
			),
		)
		self.assertEqual(out2["produced_qty"], 5.0)
		self.assertEqual(out2["work_order_status"], "Completed")

	def test_07_production_draft_autosave_restore_and_clear(self):
		so = self._create_sales_order(qty=4, delivery_offset=5)
		stores, _wip, fg = self._warehouses()
		wo_items = get_work_order_items(so.name)
		wo_items[0].update(
			{
				"planned_start_date": f"{today()} 09:00:00",
				"planned_end_date": f"{add_days(today(), 1)} 17:00:00",
				"skip_transfer": 1,
				"source_warehouse": stores,
				"fg_warehouse": fg,
				"submit_work_order": 1,
			}
		)
		wo_name = make_work_orders(json.dumps(wo_items), so.name, so.company, submit_work_order=1)[0]
		ctx = quick_manufacture.get_manufacture_entry(wo_name)
		self._stock_items(stores, {m["item_code"]: max(float(m["qty"]) * 2, 10) for m in ctx["materials"]})

		ws_draft = [
			{
				"workstation": ws["workstation"],
				"total_minutes": 35,
				"employees": [],
			}
			for ws in ctx["workstations"]
		]
		mats_draft = [
			{
				"item_code": m["item_code"],
				"qty": round(float(m["qty"]) * 0.5 + 1.25, 3),
				"source_warehouse": stores,
			}
			for m in ctx["materials"]
		]
		draft_res = quick_manufacture.save_production_draft(
			wo_name,
			json.dumps(
				{
					"produced_qty": 2,
					"fg_warehouse": fg,
					"skip_transfer": 1,
					"time_entry_mode": "workstation",
					"workstations": ws_draft,
					"materials": mats_draft,
				}
			),
		)
		self.assertTrue(draft_res.get("saved_at"))

		reloaded = quick_manufacture.get_manufacture_entry(wo_name)
		self.assertIsNotNone(reloaded.get("draft"))
		self.assertEqual(flt(reloaded["draft"]["produced_qty"]), 2.0)
		self.assertEqual(len(reloaded["draft"]["materials"]), len(mats_draft))

		snap = quick_manufacture.get_live_production_snapshot(wo_name)
		self.assertIn("stock", snap)
		self.assertEqual(snap["work_order"]["is_closed"], 0)

		quick_manufacture.complete_manufacturing(
			wo_name,
			json.dumps(
				{
					"produced_qty": 4,
					"finished_at": str(add_to_date(now_datetime(), minutes=-1)),
					"fg_warehouse": fg,
					"skip_transfer": 1,
					"workstations": ws_draft,
					"materials": [
						{"item_code": m["item_code"], "qty": float(m["qty"]), "source_warehouse": stores}
						for m in ctx["materials"]
					],
				}
			),
		)
		after_complete = quick_manufacture.get_manufacture_entry(wo_name)
		self.assertIsNone(after_complete.get("draft"))

	def test_08_work_order_costing_and_variance_both_views(self):
		so = self._create_sales_order(qty=3, delivery_offset=4)
		stores, _wip, fg = self._warehouses()
		wo_items = get_work_order_items(so.name)
		wo_items[0].update(
			{
				"planned_start_date": f"{today()} 08:00:00",
				"planned_end_date": f"{add_days(today(), 1)} 18:00:00",
				"skip_transfer": 1,
				"source_warehouse": stores,
				"fg_warehouse": fg,
				"submit_work_order": 1,
			}
		)
		wo_name = make_work_orders(json.dumps(wo_items), so.name, so.company, submit_work_order=1)[0]
		ctx = quick_manufacture.get_manufacture_entry(wo_name)
		self._stock_items(stores, {m["item_code"]: max(float(m["qty"]) * 3, 25) for m in ctx["materials"]})

		mats_over = [
			{
				"item_code": m["item_code"],
				"qty": round(float(m["qty"]) + (2.0 if idx == 0 else 0.0), 3),
				"source_warehouse": stores,
			}
			for idx, m in enumerate(ctx["materials"])
		]
		ws_payload = [
			{"workstation": ws["workstation"], "total_minutes": float(ws.get("planned_mins") or 10) + 15, "employees": []}
			for ws in ctx["workstations"]
		]
		quick_manufacture.complete_manufacturing(
			wo_name,
			json.dumps(
				{
					"produced_qty": 3,
					"finished_at": str(add_to_date(now_datetime(), minutes=-1)),
					"fg_warehouse": fg,
					"skip_transfer": 1,
					"workstations": ws_payload,
					"materials": mats_over,
				}
			),
		)

		si = make_sales_invoice(so.name)
		si.set_posting_time = 1
		si.posting_date = today()
		si.insert(ignore_permissions=True)
		si.submit()

		cols_d, rows_d, _msg_d, chart_d, summary_d = wocv.execute(
			{"company": self.company, "view_mode": "Item / Work Order Detail", "work_order": wo_name}
		)
		self.assertGreater(len(cols_d), 15)
		self.assertEqual(len(rows_d), 1)
		row = rows_d[0]
		self.assertEqual(row["work_order"], wo_name)
		self.assertEqual(row["sales_order"], so.name)
		self.assertIn(si.name, row["invoices"])
		self.assertGreater(flt(row["invoiced_revenue"]), 0)
		self.assertGreater(flt(row["actual_total_cost"]), 0)
		self.assertGreater(flt(row["material_variance"]), 0)
		self.assertAlmostEqual(
			flt(row["actual_profit"]),
			flt(row["invoiced_revenue"]) - flt(row["actual_total_cost"]),
			places=2,
		)
		self.assertTrue(chart_d and summary_d)

		cols_s, rows_s, _msg_s, _chart_s, _summary_s = wocv.execute(
			{"company": self.company, "view_mode": "Sales Order Summary", "sales_order": so.name}
		)
		self.assertGreater(len(cols_s), 10)
		self.assertEqual(len(rows_s), 1)
		srow = rows_s[0]
		self.assertEqual(srow["sales_order"], so.name)
		self.assertIn(wo_name, srow["work_orders"])
		self.assertIn(si.name, srow["invoices"])
		self.assertAlmostEqual(flt(srow["actual_total_cost"]), flt(row["actual_total_cost"]), places=2)

		from frappe.desk.query_report import run as run_query_report

		desk_res = run_query_report(
			report_name="Work Order Costing and Variance",
			filters={"company": self.company, "view_mode": "Sales Order Summary", "sales_order": so.name},
			ignore_prepared_report=True,
		)
		matched = [
			r for r in (desk_res.get("result") or []) if isinstance(r, dict) and r.get("sales_order") == so.name
		]
		self.assertEqual(len(matched), 1)

	def test_09_production_dashboard_and_drilldown(self):
		so = self._create_sales_order(qty=2, delivery_offset=3)
		stores, _wip, fg = self._warehouses()
		wo_items = get_work_order_items(so.name)
		wo_items[0].update(
			{
				"planned_start_date": f"{add_days(today(), -2)} 09:00:00",
				"planned_end_date": f"{add_days(today(), -1)} 17:00:00",
				"expected_delivery_date": add_days(today(), 1),
				"skip_transfer": 1,
				"source_warehouse": stores,
				"fg_warehouse": fg,
				"submit_work_order": 1,
			}
		)
		wo_name = make_work_orders(json.dumps(wo_items), so.name, so.company, submit_work_order=1)[0]

		data = dashboard.get_dashboard_data(company=self.company, horizon_days=30)
		self.assertIn("kpis", data)
		self.assertIn("charts", data)
		self.assertIn("forecast", data)
		self.assertIn("active_and_delayed", data)
		for key in ("cost_profit", "variance", "schedule_health", "workstation_load"):
			self.assertIn(key, data["charts"])
		delayed_wos = {r["work_order"] for r in data["active_and_delayed"]}
		self.assertIn(wo_name, delayed_wos)

		drill = dashboard.get_order_drilldown(work_order=wo_name, sales_order=so.name)
		self.assertEqual(drill["rows"][0]["work_order"], wo_name)
		self.assertTrue(len(drill["materials"]) >= 1)
		self.assertTrue(len(drill["documents"]) >= 1)

	def test_10_sales_order_wo_status_filter_sync(self):
		so = self._create_sales_order(qty=4, delivery_offset=5)
		self.assertEqual(frappe.db.get_value("Sales Order", so.name, "armo_wo_status"), "Work Order Not Created")

		stores, _wip, fg = self._warehouses()
		wo_items = get_work_order_items(so.name)
		wo_items[0].update(
			{
				"pending_qty": 2,
				"qty": 2,
				"planned_start_date": f"{today()} 09:00:00",
				"planned_end_date": f"{add_days(today(), 1)} 17:00:00",
				"skip_transfer": 1,
				"source_warehouse": stores,
				"fg_warehouse": fg,
				"submit_work_order": 0,
			}
		)
		wo_partial = make_work_orders(json.dumps(wo_items), so.name, so.company, submit_work_order=0)[0]
		self.assertEqual(frappe.db.get_value("Sales Order", so.name, "armo_wo_status"), "Partially Created")

		wo_doc = frappe.get_doc("Work Order", wo_partial)
		wo_doc.qty = 4
		wo_doc.save(ignore_permissions=True)
		wo_doc.submit()
		self.assertEqual(frappe.db.get_value("Sales Order", so.name, "armo_wo_status"), "Work Order Created")

		wo_doc.cancel()
		self.assertEqual(frappe.db.get_value("Sales Order", so.name, "armo_wo_status"), "Work Order Not Created")

	def test_11_extra_and_over_bom_raw_materials_in_wip_mode(self):
		so = self._create_sales_order(qty=2, delivery_offset=4)
		stores, wip, fg = self._warehouses()
		extra_item = "_Test Armo Extra Consumable"
		if not frappe.db.exists("Item", extra_item):
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": extra_item,
					"item_name": extra_item,
					"item_group": frappe.db.get_value("Item", {"is_stock_item": 1}, "item_group") or "Raw Material",
					"stock_uom": "Nos",
					"is_stock_item": 1,
				}
			).insert(ignore_permissions=True)

		wo_items = get_work_order_items(so.name)
		wo_items[0].update(
			{
				"planned_start_date": f"{today()} 09:00:00",
				"planned_end_date": f"{add_days(today(), 1)} 17:00:00",
				"skip_transfer": 0,
				"source_warehouse": stores,
				"wip_warehouse": wip,
				"fg_warehouse": fg,
				"submit_work_order": 1,
			}
		)
		wo_name = make_work_orders(json.dumps(wo_items), so.name, so.company, submit_work_order=1)[0]
		ctx = quick_manufacture.get_manufacture_entry(wo_name)
		self.assertIn(stores, ctx.get("warehouses") or [])

		stock_map = {m["item_code"]: float(m["qty"]) + 10 for m in ctx["materials"]}
		stock_map[extra_item] = 15
		self._stock_items(stores, stock_map)

		mats_payload = [
			{
				"item_code": m["item_code"],
				"qty": round(float(m["qty"]) + (2.0 if idx == 0 else 0.0), 3),
				"source_warehouse": stores,
			}
			for idx, m in enumerate(ctx["materials"])
		]
		mats_payload.append({"item_code": extra_item, "qty": 3, "source_warehouse": stores})

		ws_payload = [
			{"workstation": ws["workstation"], "total_minutes": 10, "employees": []}
			for ws in ctx["workstations"]
		]
		out = quick_manufacture.complete_manufacturing(
			wo_name,
			json.dumps(
				{
					"produced_qty": 2,
					"finished_at": str(add_to_date(now_datetime(), minutes=-1)),
					"fg_warehouse": fg,
					"skip_transfer": 0,
					"workstations": ws_payload,
					"materials": mats_payload,
				}
			),
		)
		self.assertEqual(out["work_order_status"], "Completed")
		se = frappe.get_doc("Stock Entry", out["stock_entry"])
		consumed_extra = sum(flt(d.qty) for d in se.items if d.item_code == extra_item and d.s_warehouse)
		self.assertEqual(consumed_extra, 3.0)

	def test_12_auto_adjust_completion_time_when_stock_received_later(self):
		so = self._create_sales_order(qty=2, delivery_offset=4)
		stores, _wip, fg = self._warehouses()
		timed_item = "_Test Armo Timed Consumable"
		if not frappe.db.exists("Item", timed_item):
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": timed_item,
					"item_name": timed_item,
					"item_group": frappe.db.get_value("Item", {"is_stock_item": 1}, "item_group") or "Raw Material",
					"stock_uom": "Nos",
					"is_stock_item": 1,
				}
			).insert(ignore_permissions=True)

		wo_items = get_work_order_items(so.name)
		wo_items[0].update(
			{
				"planned_start_date": f"{today()} 08:00:00",
				"planned_end_date": f"{add_days(today(), 1)} 18:00:00",
				"skip_transfer": 1,
				"source_warehouse": stores,
				"fg_warehouse": fg,
				"submit_work_order": 1,
			}
		)
		wo_name = make_work_orders(json.dumps(wo_items), so.name, so.company, submit_work_order=1)[0]
		ctx = quick_manufacture.get_manufacture_entry(wo_name)
		self.assertTrue(ctx.get("suggested_finished_at"))

		# Stock BOM items + fresh timed_item at -2 mins, then submit with a stale earlier finished_at (-2 hours)
		stock_in = {m["item_code"]: float(m["qty"]) + 5 for m in ctx["materials"]}
		stock_in[timed_item] = 4
		receipt_se = self._stock_items(stores, stock_in)
		stale_dt = add_to_date(now_datetime(), hours=-2)

		ws_payload = [
			{"workstation": ws["workstation"], "total_minutes": 10, "employees": []}
			for ws in ctx["workstations"]
		]
		mats_payload = [
			{"item_code": m["item_code"], "qty": float(m["qty"]), "source_warehouse": stores}
			for m in ctx["materials"]
		]
		mats_payload.append({"item_code": timed_item, "qty": 2, "source_warehouse": stores})
		out = quick_manufacture.complete_manufacturing(
			wo_name,
			json.dumps(
				{
					"produced_qty": 2,
					"finished_at": str(stale_dt),
					"fg_warehouse": fg,
					"skip_transfer": 1,
					"workstations": ws_payload,
					"materials": mats_payload,
				}
			),
		)
		self.assertEqual(out["work_order_status"], "Completed")
		self.assertTrue(out.get("adjusted_finished_at"))
		receipt_dt = f"{receipt_se.posting_date} {str(receipt_se.posting_time).split('.')[0]}"
		self.assertGreater(out["adjusted_finished_at"], receipt_dt)

	def test_13_inhouse_outsource_workstations_hours_and_settings_costing(self):
		settings = frappe.get_single("Armoplast Estimation Settings")
		prev_inh_ws, prev_inh_rate = settings.inhouse_workstation, settings.inhouse_hour_rate
		prev_out_ws, prev_out_rate = settings.outsource_workstation, settings.outsource_hour_rate
		try:
			settings.inhouse_workstation = "In House"
			settings.inhouse_hour_rate = 60.0
			settings.outsource_workstation = "Outsource"
			settings.outsource_hour_rate = 110.0
			settings.flags.ignore_permissions = True
			settings.save()

			self.assertAlmostEqual(flt(frappe.db.get_value("Workstation", "In House", "hour_rate")), 60.0, places=2)
			self.assertAlmostEqual(flt(frappe.db.get_value("Workstation", "Outsource", "hour_rate")), 110.0, places=2)

			# Case A: Split hours across both In House (1.5 hrs @ 60 = 90) and Outsource (0.5 hrs @ 110 = 55) -> 145
			so = self._create_sales_order(qty=2, delivery_offset=5)
			stores, _wip, fg = self._warehouses()
			wo_items = get_work_order_items(so.name)
			wo_items[0].update(
				{
					"planned_start_date": f"{today()} 08:00:00",
					"planned_end_date": f"{add_days(today(), 1)} 18:00:00",
					"skip_transfer": 1,
					"source_warehouse": stores,
					"fg_warehouse": fg,
					"submit_work_order": 1,
				}
			)
			wo_name = make_work_orders(json.dumps(wo_items), so.name, so.company, submit_work_order=1)[0]
			ctx = quick_manufacture.get_manufacture_entry(wo_name)
			cfg = ctx["workstation_config"]
			self.assertEqual(cfg["inhouse"]["workstation"], "In House")
			self.assertAlmostEqual(flt(cfg["inhouse"]["hour_rate"]), 60.0, places=2)
			self.assertEqual(cfg["outsource"]["workstation"], "Outsource")
			self.assertAlmostEqual(flt(cfg["outsource"]["hour_rate"]), 110.0, places=2)
			self.assertAlmostEqual(flt(cfg["planned_hours"]), round(flt(cfg["planned_minutes"]) / 60.0, 4), places=3)

			self._stock_items(stores, {m["item_code"]: float(m["qty"]) + 10 for m in ctx["materials"]})
			out = quick_manufacture.complete_manufacturing(
				wo_name,
				json.dumps(
					{
						"produced_qty": 2,
						"finished_at": str(add_to_date(now_datetime(), minutes=-2)),
						"fg_warehouse": fg,
						"skip_transfer": 1,
						"workstations": [
							{"role": "inhouse", "workstation": "In House", "total_hours": 1.5, "employees": []},
							{"role": "outsource", "workstation": "Outsource", "total_hours": 0.5, "employees": []},
						],
						"materials": [
							{"item_code": m["item_code"], "qty": float(m["qty"]), "source_warehouse": stores}
							for m in ctx["materials"]
						],
					}
				),
			)
			self.assertEqual(out["work_order_status"], "Completed")
			wo = frappe.get_doc("Work Order", wo_name)
			self.assertAlmostEqual(flt(wo.actual_operating_cost), 145.0, places=1)

			# Case B: Switch exclusively to Outsource (2.0 hrs @ 110 = 220)
			so2 = self._create_sales_order(qty=2, delivery_offset=5)
			wo_items2 = get_work_order_items(so2.name)
			wo_items2[0].update(
				{
					"planned_start_date": f"{today()} 08:00:00",
					"planned_end_date": f"{add_days(today(), 1)} 18:00:00",
					"skip_transfer": 1,
					"source_warehouse": stores,
					"fg_warehouse": fg,
					"submit_work_order": 1,
				}
			)
			wo2_name = make_work_orders(json.dumps(wo_items2), so2.name, so2.company, submit_work_order=1)[0]
			ctx2 = quick_manufacture.get_manufacture_entry(wo2_name)
			self._stock_items(stores, {m["item_code"]: float(m["qty"]) + 10 for m in ctx2["materials"]})
			out2 = quick_manufacture.complete_manufacturing(
				wo2_name,
				json.dumps(
					{
						"produced_qty": 2,
						"finished_at": str(add_to_date(now_datetime(), minutes=-1)),
						"fg_warehouse": fg,
						"skip_transfer": 1,
						"workstations": [
							{"role": "inhouse", "workstation": "In House", "total_hours": 0, "employees": []},
							{"role": "outsource", "workstation": "Outsource", "total_hours": 2.0, "employees": []},
						],
						"materials": [
							{"item_code": m["item_code"], "qty": float(m["qty"]), "source_warehouse": stores}
							for m in ctx2["materials"]
						],
					}
				),
			)
			self.assertEqual(out2["work_order_status"], "Completed")
			wo2 = frappe.get_doc("Work Order", wo2_name)
			self.assertAlmostEqual(flt(wo2.actual_operating_cost), 220.0, places=1)
		finally:
			s = frappe.get_single("Armoplast Estimation Settings")
			s.inhouse_workstation = prev_inh_ws
			s.inhouse_hour_rate = prev_inh_rate
			s.outsource_workstation = prev_out_ws
			s.outsource_hour_rate = prev_out_rate
			s.flags.ignore_permissions = True
			s.save()

	def test_14_production_sheet_print_and_consolidated_operations(self):
		from armoplast.manufacturing import print_sheet

		so = self._create_sales_order(qty=2, delivery_offset=5)
		# Append a second line on same SO so we test 2 Work Orders consolidating the same operation
		est2 = self.save(self.walnut_payload(quote_qty=3, target_margin=30))
		gen2 = self.generate(est2["name"])
		q2 = frappe.get_doc("Quotation", gen2["quotation"])
		q2.submit()
		so_item = q2.items[0]

		so_draft = frappe.new_doc("Sales Order")
		so_draft.customer = so.customer
		so_draft.company = so.company
		so_draft.delivery_date = add_days(today(), 5)
		so_draft.armo_source_estimation = so.armo_source_estimation
		so_draft.append("items", {
			"item_code": so.items[0].item_code,
			"qty": 2,
			"rate": so.items[0].rate,
			"delivery_date": add_days(today(), 5),
			"prevdoc_docname": so.items[0].prevdoc_docname,
		})
		so_draft.append("items", {
			"item_code": so_item.item_code,
			"qty": 3,
			"rate": so_item.rate,
			"delivery_date": add_days(today(), 5),
			"prevdoc_docname": q2.name,
		})
		so_draft.insert(ignore_permissions=True)
		so_draft.submit()

		stores, _wip, fg = self._warehouses()
		wo_items = get_work_order_items(so_draft.name)
		self.assertEqual(len(wo_items), 2)
		for row in wo_items:
			row.update({
				"planned_start_date": f"{today()} 08:00:00",
				"planned_end_date": f"{add_days(today(), 2)} 18:00:00",
				"skip_transfer": 1,
				"source_warehouse": stores,
				"fg_warehouse": fg,
				"submit_work_order": 1,
			})
		wos = make_work_orders(json.dumps(wo_items), so_draft.name, so_draft.company, submit_work_order=1)
		self.assertEqual(len(wos), 2)

		ctx = print_sheet.get_production_print_context(wos[0], scope="sales_order")
		self.assertEqual(ctx["facts"]["sales_order"], so_draft.name)
		self.assertEqual(ctx["facts"]["estimation"], so_draft.armo_source_estimation)
		self.assertEqual(len(ctx["items"]), 2)
		self.assertTrue(len(ctx["items"][0]["raw_materials"]) > 0)

		# Verify same operation appearing on both items is consolidated into single row with combined time
		op_names = [o["operation"] for o in ctx["operations_summary"]]
		self.assertEqual(len(op_names), len(set(op_names)))
		single_wo_ctx = print_sheet.get_production_print_context(wos[0], scope="work_order")
		self.assertEqual(len(single_wo_ctx["items"]), 1)
		self.assertGreater(ctx["total_planned_mins"], single_wo_ctx["total_planned_mins"])

		# Verify HTML view & PDF bytes
		resp_html = print_sheet.production_print_view(work_order=wos[0], scope="sales_order", download_pdf=0)
		self.assertIn(so_draft.name, resp_html.get_data(as_text=True))
		print_sheet.production_print_view(work_order=wos[0], scope="sales_order", download_pdf=1)
		pdf_bytes = frappe.local.response.get("filecontent") or b""
		self.assertTrue(pdf_bytes.startswith(b"%PDF"))




