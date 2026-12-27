"""Armoplast Production Intelligence Dashboard & Forecasting Backend API."""

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, getdate, nowdate

from armoplast.armoplast.report.work_order_costing_and_variance import work_order_costing_and_variance as wocv


CLOSED_STATUSES = {"Completed", "Stopped", "Closed", "Cancelled"}


@frappe.whitelist()
def get_dashboard_data(company=None, from_date=None, to_date=None, customer=None, status=None, horizon_days=30):
	"""Return executive KPIs, chart datasets, delays, live shop-floor work, and forecasting."""
	frappe.has_permission("Work Order", "read", throw=True)
	today_d = getdate(nowdate())
	horizon = max(cint(horizon_days or 30), 7)

	filters = frappe._dict(
		{
			"company": company or None,
			"from_date": from_date or None,
			"to_date": to_date or None,
			"customer": customer or None,
			"status": status or "All",
		}
	)
	detail_rows = wocv.get_detail_rows(filters)
	summary_rows = wocv.aggregate_by_sales_order(detail_rows, filters)
	currency = wocv._currency(filters)

	wo_names = [r["work_order"] for r in detail_rows]
	wo_extra = {}
	so_del_map = {}
	shortage_by_wo = {}
	open_jc_by_wo = {}

	if wo_names:
		for w in frappe.get_all(
			"Work Order",
			filters={"name": ("in", wo_names)},
			fields=[
				"name",
				"planned_start_date",
				"planned_end_date",
				"actual_start_date",
				"actual_end_date",
				"expected_delivery_date",
				"sales_order",
				"sales_order_item",
				"source_warehouse",
			],
			page_length=0,
		):
			wo_extra[w.name] = w

		so_names = list({r["sales_order"] for r in detail_rows if r.get("sales_order")})
		if so_names:
			for so in frappe.get_all(
				"Sales Order",
				filters={"name": ("in", so_names)},
				fields=["name", "delivery_date"],
				page_length=0,
			):
				so_del_map[so.name] = so.delivery_date

		for jc in frappe.get_all(
			"Job Card",
			filters={"work_order": ("in", wo_names), "docstatus": 0},
			fields=["work_order"],
			page_length=0,
		):
			open_jc_by_wo[jc.work_order] = open_jc_by_wo.get(jc.work_order, 0) + 1

		open_wos = [r["work_order"] for r in detail_rows if r["status"] not in CLOSED_STATUSES]
		if open_wos:
			req_rows = frappe.get_all(
				"Work Order Item",
				filters={"parent": ("in", open_wos)},
				fields=["parent", "item_code", "required_qty", "consumed_qty", "source_warehouse"],
				page_length=0,
			)
			ic_list = list({r.item_code for r in req_rows if r.item_code})
			wh_list = list({r.source_warehouse or (wo_extra.get(r.parent) or {}).get("source_warehouse") for r in req_rows if (r.source_warehouse or (wo_extra.get(r.parent) or {}).get("source_warehouse"))})
			bin_map = {}
			if ic_list and wh_list:
				for b in frappe.get_all(
					"Bin",
					filters={"item_code": ("in", ic_list), "warehouse": ("in", wh_list)},
					fields=["item_code", "warehouse", "actual_qty"],
					page_length=0,
				):
					bin_map[(b.item_code, b.warehouse)] = flt(b.actual_qty)
			for req in req_rows:
				need = max(flt(req.required_qty) - flt(req.consumed_qty), 0.0)
				wh = req.source_warehouse or (wo_extra.get(req.parent) or {}).get("source_warehouse") or ""
				avail = max(flt(bin_map.get((req.item_code, wh))), 0.0)
				if need > avail + 1e-6:
					shortage_by_wo[req.parent] = shortage_by_wo.get(req.parent, 0) + 1

	# Enrich detail rows with schedule & delay flags
	health_counts = {"On Track": 0, "Delayed / At Risk": 0, "Completed On Time": 0, "Completed Late": 0}
	active_and_delayed = []
	delay_days_list = []

	for r in detail_rows:
		w = wo_extra.get(r["work_order"]) or frappe._dict()
		start_d = getdate(w.planned_start_date) if w.planned_start_date else None
		end_d = getdate(w.planned_end_date) if w.planned_end_date else None
		exp_d = getdate(w.expected_delivery_date) if w.expected_delivery_date else None
		so_del_d = getdate(so_del_map.get(r["sales_order"])) if so_del_map.get(r["sales_order"]) else None
		target_d = so_del_d or exp_d or end_d
		is_open = r["status"] not in CLOSED_STATUSES

		days_overdue = date_diff(today_d, target_d) if (is_open and target_d and target_d < today_d) else 0
		days_remaining = date_diff(target_d, today_d) if target_d else None
		schedule_slip = bool(is_open and so_del_d and end_d and end_d > so_del_d)
		shortages = shortage_by_wo.get(r["work_order"], 0)
		is_delayed = bool(days_overdue > 0 or schedule_slip or (is_open and shortages > 0 and days_remaining is not None and days_remaining <= 2))

		if is_open:
			if is_delayed:
				health_counts["Delayed / At Risk"] += 1
				if days_overdue > 0:
					delay_days_list.append(days_overdue)
			else:
				health_counts["On Track"] += 1
		elif r["status"] == "Completed":
			actual_end_d = getdate(w.actual_end_date) if w.actual_end_date else None
			if actual_end_d and target_d and actual_end_d > target_d:
				health_counts["Completed Late"] += 1
			else:
				health_counts["Completed On Time"] += 1

		pct = round((flt(r["produced_qty"]) / flt(r["qty"]) * 100.0), 1) if flt(r["qty"]) > 0 else 0.0
		r["planned_start_date"] = str(start_d) if start_d else ""
		r["planned_end_date"] = str(end_d) if end_d else ""
		r["expected_delivery_date"] = str(exp_d) if exp_d else ""
		r["so_delivery_date"] = str(so_del_d) if so_del_d else ""
		r["progress_pct"] = pct
		r["days_overdue"] = days_overdue
		r["days_remaining"] = days_remaining
		r["schedule_slip"] = schedule_slip
		r["shortage_count"] = shortages
		r["open_job_cards"] = open_jc_by_wo.get(r["work_order"], 0)
		r["is_delayed"] = is_delayed

		if is_open:
			active_and_delayed.append(r)

	# Sort active/delayed so most urgent appear first
	active_and_delayed.sort(
		key=lambda x: (0 if x["is_delayed"] else 1, -x["days_overdue"], x["so_delivery_date"] or "9999-99-99")
	)

	# Enrich summary rows with delay flag
	detail_by_so = {}
	for r in detail_rows:
		key = r["sales_order"] or f"__WO__:{r['work_order']}"
		detail_by_so.setdefault(key, []).append(r)
	for sr in summary_rows:
		key = sr["sales_order"] or f"__WO__:{sr['work_orders']}"
		children = detail_by_so.get(key, [])
		sr["is_delayed"] = any(c.get("is_delayed") for c in children)
		sr["max_days_overdue"] = max((c.get("days_overdue") or 0 for c in children), default=0)
		sr["so_delivery_date"] = next((c.get("so_delivery_date") for c in children if c.get("so_delivery_date")), "")

	# Forecasting: 1) Pending Sales Orders without full Work Orders, 2) Material Demand Forecast, 3) Workstation Load
	forecast_end = add_days(today_d, horizon)
	so_filters = {"docstatus": 1, "status": ("not in", ["Completed", "Closed", "Cancelled"])}
	if company:
		so_filters["company"] = company
	if customer:
		so_filters["customer"] = customer

	so_fields = ["name", "customer", "customer_name", "delivery_date", "base_net_total", "per_delivered", "status"]
	if frappe.db.has_column("Sales Order", "armo_wo_status"):
		so_fields.append("armo_wo_status")

	pending_sos = []
	pending_so_names_no_wo = []
	for so in frappe.get_all("Sales Order", filters=so_filters, fields=so_fields, order_by="delivery_date asc", page_length=100):
		wo_st = so.get("armo_wo_status") or ""
		if wo_st in ("Work Order Not Created", "Partially Created") or flt(so.per_delivered) < 100:
			del_d = getdate(so.delivery_date) if so.delivery_date else None
			pending_rem = flt(so.base_net_total) * (max(100.0 - flt(so.per_delivered), 0.0) / 100.0)
			pending_sos.append(
				{
					"sales_order": so.name,
					"customer": so.customer,
					"customer_name": so.customer_name or so.customer,
					"delivery_date": str(del_d) if del_d else "",
					"days_until_delivery": date_diff(del_d, today_d) if del_d else None,
					"net_total": round(flt(so.base_net_total), 2),
					"pending_amount": round(pending_rem, 2),
					"per_delivered": round(flt(so.per_delivered), 1),
					"armo_wo_status": wo_st or "Work Order Not Created",
					"within_horizon": bool(not del_d or del_d <= forecast_end),
				}
			)
			if wo_st in ("Work Order Not Created", "Partially Created", ""):
				pending_so_names_no_wo.append(so.name)

	# Material demand forecast: open WOs + pending SO lines with BOMs not yet turned into WOs
	demand_by_item = {}
	open_wo_all_filters = {"docstatus": ("<", 2), "status": ("not in", list(CLOSED_STATUSES))}
	if company:
		open_wo_all_filters["company"] = company
	all_open_wo_names = frappe.get_all("Work Order", filters=open_wo_all_filters, pluck="name", page_length=0)

	if all_open_wo_names:
		for req in frappe.get_all(
			"Work Order Item",
			filters={"parent": ("in", all_open_wo_names)},
			fields=["item_code", "item_name", "required_qty", "consumed_qty"],
			page_length=0,
		):
			need = max(flt(req.required_qty) - flt(req.consumed_qty), 0.0)
			if need > 0:
				b = demand_by_item.setdefault(req.item_code, {"item_code": req.item_code, "item_name": req.item_name or req.item_code, "open_wo_qty": 0.0, "pending_so_qty": 0.0})
				b["open_wo_qty"] += need

	# Add BOM demand for Sales Order items that do not have Work Orders yet
	if pending_so_names_no_wo:
		so_lines = frappe.get_all(
			"Sales Order Item",
			filters={"parent": ("in", pending_so_names_no_wo)},
			fields=["name", "parent", "item_code", "qty", "armo_bom_no", "bom_no"],
			page_length=0,
		)
		existing_wo_by_soi = {}
		if all_open_wo_names:
			for w in frappe.get_all("Work Order", filters={"sales_order": ("in", pending_so_names_no_wo), "docstatus": ("<", 2)}, fields=["sales_order_item", "qty"], page_length=0):
				if w.sales_order_item:
					existing_wo_by_soi[w.sales_order_item] = existing_wo_by_soi.get(w.sales_order_item, 0.0) + flt(w.qty)
		boms_needed = {}
		for sl in so_lines:
			uncovered = max(flt(sl.qty) - existing_wo_by_soi.get(sl.name, 0.0), 0.0)
			if uncovered <= 1e-6:
				continue
			bom = sl.get("armo_bom_no") or sl.get("bom_no") or frappe.db.get_value("BOM", {"item": sl.item_code, "is_active": 1, "is_default": 1, "docstatus": 1}, "name")
			if bom:
				boms_needed.setdefault(bom, 0.0)
				boms_needed[bom] += uncovered
		if boms_needed:
			bom_qtys = dict(frappe.get_all("BOM", filters={"name": ("in", list(boms_needed.keys()))}, fields=["name", "quantity"], as_list=True))
			for bi in frappe.get_all("BOM Item", filters={"parent": ("in", list(boms_needed.keys()))}, fields=["parent", "item_code", "item_name", "stock_qty", "qty"], page_length=0):
				bq = flt(bom_qtys.get(bi.parent)) or 1.0
				scale = boms_needed[bi.parent] / bq
				add_q = flt(bi.stock_qty or bi.qty) * scale
				b = demand_by_item.setdefault(bi.item_code, {"item_code": bi.item_code, "item_name": bi.item_name or bi.item_code, "open_wo_qty": 0.0, "pending_so_qty": 0.0})
				b["pending_so_qty"] += add_q

	material_forecast = []
	if demand_by_item:
		dem_codes = list(demand_by_item.keys())
		uom_map = dict(frappe.get_all("Item", filters={"name": ("in", dem_codes)}, fields=["name", "stock_uom"], as_list=True))
		wh_filter = {"is_group": 0, "disabled": 0}
		if company:
			wh_filter["company"] = company
		comp_whs = frappe.get_all("Warehouse", filters=wh_filter, pluck="name", page_length=0)
		stock_totals = {}
		if comp_whs:
			for row in frappe.db.sql(
				"SELECT item_code, SUM(actual_qty) AS qty FROM `tabBin` WHERE item_code IN %s AND warehouse IN %s GROUP BY item_code",
				(dem_codes, comp_whs),
				as_dict=True,
			):
				stock_totals[row.item_code] = max(flt(row.qty), 0.0)

		incoming_totals = {}
		for row in frappe.db.sql(
			"""
			SELECT mri.item_code, SUM(GREATEST(mri.qty - mri.received_qty, 0)) AS pending_qty
			FROM `tabMaterial Request Item` mri
			JOIN `tabMaterial Request` mr ON mr.name = mri.parent
			WHERE mr.docstatus = 1 AND mr.material_request_type = 'Purchase'
			  AND mr.status != 'Received' AND mr.status != 'Stopped'
			  AND mri.item_code IN %s
			GROUP BY mri.item_code
			""",
			(dem_codes,),
			as_dict=True,
		):
			incoming_totals[row.item_code] = flt(row.pending_qty)

		for code, d in demand_by_item.items():
			tot_req = flt(d["open_wo_qty"]) + flt(d["pending_so_qty"])
			in_stock = stock_totals.get(code, 0.0)
			incoming = incoming_totals.get(code, 0.0)
			net_short = max(tot_req - in_stock - incoming, 0.0)
			material_forecast.append(
				{
					"item_code": code,
					"item_name": d["item_name"],
					"uom": uom_map.get(code) or "Nos",
					"open_wo_qty": round(d["open_wo_qty"], 2),
					"pending_so_qty": round(d["pending_so_qty"], 2),
					"total_demand": round(tot_req, 2),
					"in_stock": round(in_stock, 2),
					"incoming_qty": round(incoming, 2),
					"net_shortage": round(net_short, 2),
				}
			)
		material_forecast.sort(key=lambda x: (-x["net_shortage"], -x["total_demand"]))

	# Workstation Load Forecast (Remaining vs Logged Hours across open/filtered WOs)
	ws_load = []
	ws_rows = frappe.db.sql(
		"""
		SELECT
			IFNULL(NULLIF(jc.workstation, ''), 'Unassigned') AS workstation,
			COUNT(CASE WHEN jc.docstatus = 0 THEN 1 END) AS open_cards,
			SUM(CASE WHEN jc.docstatus = 0 THEN GREATEST(jc.for_quantity - jc.total_completed_qty, 0) * (IFNULL(op.time_in_mins, 0) / GREATEST(wo.qty, 1)) ELSE 0 END) AS remaining_mins,
			SUM(CASE WHEN jc.docstatus = 1 THEN jc.total_time_in_mins ELSE 0 END) AS logged_mins
		FROM `tabJob Card` jc
		JOIN `tabWork Order` wo ON wo.name = jc.work_order
		LEFT JOIN `tabWork Order Operation` op ON op.name = jc.operation_id
		WHERE jc.docstatus < 2 AND wo.docstatus < 2
		  AND (%(company)s IS NULL OR wo.company = %(company)s)
		GROUP BY IFNULL(NULLIF(jc.workstation, ''), 'Unassigned')
		ORDER BY remaining_mins DESC
		""",
		{"company": company or None},
		as_dict=True,
	)
	for ws in ws_rows:
		ws_load.append(
			{
				"workstation": ws.workstation,
				"open_cards": int(ws.open_cards or 0),
				"remaining_hours": round(flt(ws.remaining_mins) / 60.0, 2),
				"logged_hours": round(flt(ws.logged_mins) / 60.0, 2),
			}
		)

	# KPI Aggregates
	produced_rows = [r for r in detail_rows if r.get("actual_total_cost") is not None]
	bom_planned = sum(flt(r["bom_total_cost"]) for r in produced_rows)
	actual_mfg = sum(flt(r["actual_total_cost"]) for r in produced_rows)
	selling_prod = sum(flt(r["selling_value"]) for r in produced_rows)
	invoiced_rev = sum(flt(r["invoiced_revenue"]) for r in detail_rows if r.get("invoiced_revenue"))
	actual_profit = sum(flt(r["actual_profit"]) for r in produced_rows if r.get("actual_profit") is not None)
	gp_base = invoiced_rev or selling_prod
	gp_pct = (actual_profit / gp_base * 100.0) if gp_base > 0 else 0.0
	plan_mins = sum(flt(r["planned_mins"]) for r in produced_rows)
	act_mins = sum(flt(r["actual_mins"]) for r in produced_rows if r.get("actual_mins") is not None)

	kpis = {
		"currency": currency,
		"total_orders": len(detail_rows),
		"active_orders": len(active_and_delayed),
		"completed_orders": sum(1 for r in detail_rows if r["status"] == "Completed"),
		"delayed_orders": sum(1 for r in active_and_delayed if r["is_delayed"]),
		"avg_delay_days": round(sum(delay_days_list) / len(delay_days_list), 1) if delay_days_list else 0.0,
		"bom_planned_cost": round(bom_planned, 2),
		"actual_mfg_cost": round(actual_mfg, 2),
		"cost_variance": round(actual_mfg - bom_planned, 2),
		"planned_mins": round(plan_mins, 1),
		"actual_mins": round(act_mins, 1),
		"time_variance_mins": round(act_mins - plan_mins, 1),
		"selling_value": round(selling_prod, 2),
		"invoiced_revenue": round(invoiced_rev, 2),
		"actual_profit": round(actual_profit, 2),
		"gross_margin_pct": round(gp_pct, 2),
		"pending_so_no_wo": len(pending_so_names_no_wo),
		"forecast_pipeline_revenue": round(sum(p["pending_amount"] for p in pending_sos), 2),
		"forecast_shortage_items": sum(1 for m in material_forecast if m["net_shortage"] > 0),
	}

	top_prod = produced_rows[:8]
	charts = {
		"cost_profit": {
			"labels": [r["work_order"] for r in top_prod],
			"datasets": [
				{"name": _("BOM Planned"), "values": [flt(r["bom_total_cost"]) for r in top_prod]},
				{"name": _("Actual Cost"), "values": [flt(r["actual_total_cost"]) for r in top_prod]},
				{"name": _("Selling Value"), "values": [flt(r["selling_value"]) for r in top_prod]},
				{"name": _("Actual Profit"), "values": [flt(r["actual_profit"]) for r in top_prod]},
			],
		},
		"variance": {
			"labels": [r["work_order"] for r in top_prod],
			"datasets": [
				{"name": _("Material Variance"), "values": [flt(r["material_variance"]) for r in top_prod]},
				{"name": _("Operating / JC Variance"), "values": [flt(r["operating_variance"]) for r in top_prod]},
			],
		},
		"schedule_health": {
			"labels": list(health_counts.keys()),
			"datasets": [{"name": _("Orders"), "values": list(health_counts.values())}],
		},
		"workstation_load": {
			"labels": [w["workstation"] for w in ws_load[:8]],
			"datasets": [
				{"name": _("Remaining Planned (hrs)"), "values": [w["remaining_hours"] for w in ws_load[:8]]},
				{"name": _("Logged Actual (hrs)"), "values": [w["logged_hours"] for w in ws_load[:8]]},
			],
		},
	}

	return {
		"kpis": kpis,
		"charts": charts,
		"summary_rows": summary_rows,
		"detail_rows": detail_rows,
		"active_and_delayed": active_and_delayed,
		"forecast": {
			"horizon_days": horizon,
			"pending_sales_orders": pending_sos,
			"material_demand": material_forecast,
			"workstation_load": ws_load,
		},
	}


@frappe.whitelist()
def get_order_drilldown(work_order=None, sales_order=None):
	"""Return item-level BOM vs Actual materials, Job Card operations, and linked documents for the drill-down drawer."""
	if work_order:
		frappe.has_permission("Work Order", "read", work_order, throw=True)
		wo_names = [work_order]
		so_name = frappe.db.get_value("Work Order", work_order, "sales_order") or sales_order
	elif sales_order:
		frappe.has_permission("Sales Order", "read", sales_order, throw=True)
		so_name = sales_order
		wo_names = frappe.get_all(
			"Work Order",
			filters={"sales_order": sales_order, "docstatus": ("<", 2)},
			pluck="name",
			order_by="creation asc",
		)
	else:
		frappe.throw(_("Select a Work Order or Sales Order to drill down."))

	filters = frappe._dict({"work_order": work_order} if work_order else {"sales_order": so_name})
	detail_rows = wocv.get_detail_rows(filters)

	# Raw materials: planned (Work Order Item) vs actual consumed (Manufacture Stock Entry Detail)
	mat_by_item = {}
	if wo_names:
		for wi in frappe.get_all(
			"Work Order Item",
			filters={"parent": ("in", wo_names)},
			fields=["item_code", "item_name", "required_qty", "amount", "rate"],
			page_length=0,
		):
			b = mat_by_item.setdefault(
				wi.item_code,
				{
					"item_code": wi.item_code,
					"item_name": wi.item_name or wi.item_code,
					"planned_qty": 0.0,
					"planned_cost": 0.0,
					"actual_qty": 0.0,
					"actual_cost": 0.0,
				},
			)
			b["planned_qty"] += flt(wi.required_qty)
			b["planned_cost"] += flt(wi.amount) or (flt(wi.required_qty) * flt(wi.rate))

		mfg_ses = frappe.get_all(
			"Stock Entry",
			filters={"work_order": ("in", wo_names), "docstatus": 1, "purpose": "Manufacture"},
			pluck="name",
		)
		if mfg_ses:
			for sei in frappe.get_all(
				"Stock Entry Detail",
				filters={"parent": ("in", mfg_ses), "s_warehouse": ("is", "set"), "is_finished_item": 0, "is_scrap_item": 0},
				fields=["item_code", "item_name", "qty", "amount"],
				page_length=0,
			):
				b = mat_by_item.setdefault(
					sei.item_code,
					{
						"item_code": sei.item_code,
						"item_name": sei.item_name or sei.item_code,
						"planned_qty": 0.0,
						"planned_cost": 0.0,
						"actual_qty": 0.0,
						"actual_cost": 0.0,
					},
				)
				b["actual_qty"] += flt(sei.qty)
				b["actual_cost"] += flt(sei.amount)

	materials = []
	for d in mat_by_item.values():
		materials.append(
			{
				**d,
				"planned_qty": round(d["planned_qty"], 3),
				"planned_cost": round(d["planned_cost"], 2),
				"actual_qty": round(d["actual_qty"], 3),
				"actual_cost": round(d["actual_cost"], 2),
				"qty_variance": round(d["actual_qty"] - d["planned_qty"], 3),
				"cost_variance": round(d["actual_cost"] - d["planned_cost"], 2),
			}
		)

	# Operations / Job Cards
	operations = []
	if wo_names:
		for jc in frappe.get_all(
			"Job Card",
			filters={"work_order": ("in", wo_names), "docstatus": ("<", 2)},
			fields=["name", "work_order", "operation", "workstation", "for_quantity", "total_completed_qty", "total_time_in_mins", "hour_rate", "status", "docstatus", "operation_id"],
			order_by="work_order asc, sequence_id asc, creation asc",
			page_length=0,
		):
			op_row = (
				frappe.db.get_value(
					"Work Order Operation",
					jc.operation_id,
					["time_in_mins", "planned_operating_cost", "actual_operating_cost"],
					as_dict=True,
				)
				if jc.operation_id
				else frappe._dict()
			) or frappe._dict()
			p_mins = flt(op_row.get("time_in_mins"))
			a_mins = flt(jc.total_time_in_mins)
			p_cost = flt(op_row.get("planned_operating_cost"))
			a_cost = (flt(jc.hour_rate) * a_mins / 60.0) if flt(jc.hour_rate) > 0 else flt(op_row.get("actual_operating_cost"))
			operations.append(
				{
					"job_card": jc.name,
					"work_order": jc.work_order,
					"operation": jc.operation,
					"workstation": jc.workstation,
					"status": "Submitted" if jc.docstatus == 1 else jc.status,
					"planned_mins": round(p_mins, 1),
					"actual_mins": round(a_mins, 1),
					"mins_variance": round(a_mins - p_mins, 1),
					"planned_cost": round(p_cost, 2),
					"actual_cost": round(a_cost, 2),
					"cost_variance": round(a_cost - p_cost, 2),
				}
			)

	# Linked Document lists
	docs = {
		"sales_order": [so_name] if so_name else [],
		"work_orders": wo_names,
		"material_requests": frappe.get_all("Material Request", filters={"work_order": ("in", wo_names), "docstatus": ("<", 2)}, pluck="name") if wo_names else [],
		"stock_entries": frappe.get_all("Stock Entry", filters={"work_order": ("in", wo_names), "docstatus": 1}, pluck="name") if wo_names else [],
		"purchase_receipts": sorted({tok.strip() for r in detail_rows for tok in (r.get("purchase_receipts") or "").split(",") if tok.strip()}),
		"delivery_notes": sorted({tok.strip() for r in detail_rows for tok in (r.get("delivery_notes") or "").split(",") if tok.strip()}),
		"invoices": sorted({tok.strip() for r in detail_rows for tok in (r.get("invoices") or "").split(",") if tok.strip()}),
	}

	return {
		"rows": detail_rows,
		"materials": materials,
		"operations": operations,
		"documents": docs,
	}
