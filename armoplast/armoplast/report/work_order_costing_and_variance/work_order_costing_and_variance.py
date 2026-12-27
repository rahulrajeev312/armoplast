"""Work Order & Sales Order Costing, BOM Variance, Job Card Time/Cost & Invoice Profit Report.

Supports two switchable views from the report toolbar:
- Item / Work Order Detail (default): row per Work Order & Sales Order Item with BOM vs Actual breakdown.
- Sales Order Summary: row per Sales Order (or standalone Work Order) aggregating total costs, variances, invoiced revenue, and profit.
"""

import frappe
from frappe import _
from frappe.utils import flt


def execute(filters=None):
	filters = frappe._dict(filters or {})
	view_mode = filters.get("view_mode") or "Item / Work Order Detail"
	detail_rows = get_detail_rows(filters)

	if view_mode == "Sales Order Summary":
		columns = get_summary_columns()
		data = aggregate_by_sales_order(detail_rows, filters)
	else:
		columns = get_detail_columns()
		data = detail_rows

	chart = get_chart(data, view_mode)
	summary = get_report_summary(data, filters)
	return columns, data, None, chart, summary


def _currency(filters):
	if filters.get("company"):
		return frappe.get_cached_value("Company", filters.company, "default_currency")
	return frappe.defaults.get_global_default("currency") or "AED"


def get_detail_columns():
	return [
		{"label": _("Work Order"), "fieldname": "work_order", "fieldtype": "Link", "options": "Work Order", "width": 145},
		{"label": _("Status"), "fieldname": "status", "fieldtype": "Data", "width": 100},
		{"label": _("Sales Order"), "fieldname": "sales_order", "fieldtype": "Link", "options": "Sales Order", "width": 145},
		{"label": _("Customer"), "fieldname": "customer", "fieldtype": "Link", "options": "Customer", "width": 145},
		{"label": _("Item"), "fieldname": "production_item", "fieldtype": "Link", "options": "Item", "width": 135},
		{"label": _("Item Name"), "fieldname": "item_name", "fieldtype": "Data", "width": 175},
		{"label": _("BOM"), "fieldname": "bom_no", "fieldtype": "Link", "options": "BOM", "width": 150},
		{"label": _("WO Qty"), "fieldname": "qty", "fieldtype": "Float", "width": 80},
		{"label": _("Produced"), "fieldname": "produced_qty", "fieldtype": "Float", "width": 85},
		{"label": _("BOM Mat Cost"), "fieldname": "bom_material_cost", "fieldtype": "Currency", "options": "currency", "width": 115},
		{"label": _("Actual Mat Cost"), "fieldname": "actual_material_cost", "fieldtype": "Currency", "options": "currency", "width": 120},
		{"label": _("Mat Variance"), "fieldname": "material_variance", "fieldtype": "Currency", "options": "currency", "width": 110},
		{"label": _("JC Plan (min)"), "fieldname": "planned_mins", "fieldtype": "Float", "width": 100},
		{"label": _("JC Actual (min)"), "fieldname": "actual_mins", "fieldtype": "Float", "width": 105},
		{"label": _("JC Plan Cost"), "fieldname": "bom_operating_cost", "fieldtype": "Currency", "options": "currency", "width": 110},
		{"label": _("JC Actual Cost"), "fieldname": "actual_operating_cost", "fieldtype": "Currency", "options": "currency", "width": 115},
		{"label": _("JC Variance"), "fieldname": "operating_variance", "fieldtype": "Currency", "options": "currency", "width": 110},
		{"label": _("BOM Total Cost"), "fieldname": "bom_total_cost", "fieldtype": "Currency", "options": "currency", "width": 120},
		{"label": _("Actual Mfg Cost"), "fieldname": "actual_total_cost", "fieldtype": "Currency", "options": "currency", "width": 125},
		{"label": _("Total Cost Var"), "fieldname": "total_cost_variance", "fieldtype": "Currency", "options": "currency", "width": 115},
		{"label": _("Selling Value (SO)"), "fieldname": "selling_value", "fieldtype": "Currency", "options": "currency", "width": 130},
		{"label": _("Invoiced Revenue"), "fieldname": "invoiced_revenue", "fieldtype": "Currency", "options": "currency", "width": 130},
		{"label": _("Expected Profit"), "fieldname": "expected_profit", "fieldtype": "Currency", "options": "currency", "width": 125},
		{"label": _("Actual Profit"), "fieldname": "actual_profit", "fieldtype": "Currency", "options": "currency", "width": 120},
		{"label": _("Gross Margin %"), "fieldname": "gross_margin_pct", "fieldtype": "Percent", "width": 110},
		{"label": _("Profit Variance"), "fieldname": "profit_variance", "fieldtype": "Currency", "options": "currency", "width": 120},
		{"label": _("Job Cards"), "fieldname": "job_card_summary", "fieldtype": "Data", "width": 90},
		{"label": _("Mfg Stock Entries"), "fieldname": "stock_entries", "fieldtype": "Data", "width": 160},
		{"label": _("Purchase Receipts"), "fieldname": "purchase_receipts", "fieldtype": "Data", "width": 160},
		{"label": _("Delivery Notes"), "fieldname": "delivery_notes", "fieldtype": "Data", "width": 150},
		{"label": _("Sales Invoices"), "fieldname": "invoices", "fieldtype": "Data", "width": 160},
	]


def get_summary_columns():
	return [
		{"label": _("Sales Order"), "fieldname": "sales_order", "fieldtype": "Link", "options": "Sales Order", "width": 150},
		{"label": _("Customer"), "fieldname": "customer", "fieldtype": "Link", "options": "Customer", "width": 155},
		{"label": _("Status"), "fieldname": "status", "fieldtype": "Data", "width": 105},
		{"label": _("Work Orders"), "fieldname": "work_orders", "fieldtype": "Data", "width": 180},
		{"label": _("WO Qty"), "fieldname": "qty", "fieldtype": "Float", "width": 85},
		{"label": _("Produced"), "fieldname": "produced_qty", "fieldtype": "Float", "width": 90},
		{"label": _("BOM Mat Cost"), "fieldname": "bom_material_cost", "fieldtype": "Currency", "options": "currency", "width": 120},
		{"label": _("Actual Mat Cost"), "fieldname": "actual_material_cost", "fieldtype": "Currency", "options": "currency", "width": 125},
		{"label": _("JC Plan Cost"), "fieldname": "bom_operating_cost", "fieldtype": "Currency", "options": "currency", "width": 115},
		{"label": _("JC Actual Cost"), "fieldname": "actual_operating_cost", "fieldtype": "Currency", "options": "currency", "width": 120},
		{"label": _("BOM Total Cost"), "fieldname": "bom_total_cost", "fieldtype": "Currency", "options": "currency", "width": 125},
		{"label": _("Actual Mfg Cost"), "fieldname": "actual_total_cost", "fieldtype": "Currency", "options": "currency", "width": 130},
		{"label": _("Total Cost Var"), "fieldname": "total_cost_variance", "fieldtype": "Currency", "options": "currency", "width": 120},
		{"label": _("Selling Value (SO)"), "fieldname": "selling_value", "fieldtype": "Currency", "options": "currency", "width": 135},
		{"label": _("Invoiced Revenue"), "fieldname": "invoiced_revenue", "fieldtype": "Currency", "options": "currency", "width": 135},
		{"label": _("Expected Profit"), "fieldname": "expected_profit", "fieldtype": "Currency", "options": "currency", "width": 130},
		{"label": _("Actual Profit"), "fieldname": "actual_profit", "fieldtype": "Currency", "options": "currency", "width": 125},
		{"label": _("Gross Margin %"), "fieldname": "gross_margin_pct", "fieldtype": "Percent", "width": 115},
		{"label": _("Profit Variance"), "fieldname": "profit_variance", "fieldtype": "Currency", "options": "currency", "width": 125},
		{"label": _("BOMs"), "fieldname": "boms", "fieldtype": "Data", "width": 160},
		{"label": _("Mfg Stock Entries"), "fieldname": "stock_entries", "fieldtype": "Data", "width": 165},
		{"label": _("Purchase Receipts"), "fieldname": "purchase_receipts", "fieldtype": "Data", "width": 165},
		{"label": _("Delivery Notes"), "fieldname": "delivery_notes", "fieldtype": "Data", "width": 150},
		{"label": _("Sales Invoices"), "fieldname": "invoices", "fieldtype": "Data", "width": 165},
	]


def get_detail_rows(filters):
	conditions = ["wo.docstatus < 2"]
	params = {}

	if filters.get("company"):
		conditions.append("wo.company = %(company)s")
		params["company"] = filters.company
	if filters.get("from_date"):
		conditions.append("DATE(wo.creation) >= %(from_date)s")
		params["from_date"] = filters.from_date
	if filters.get("to_date"):
		conditions.append("DATE(wo.creation) <= %(to_date)s")
		params["to_date"] = filters.to_date
	if filters.get("work_order"):
		conditions.append("wo.name = %(work_order)s")
		params["work_order"] = filters.work_order
	if filters.get("sales_order"):
		conditions.append("wo.sales_order = %(sales_order)s")
		params["sales_order"] = filters.sales_order
	if filters.get("production_item"):
		conditions.append("wo.production_item = %(production_item)s")
		params["production_item"] = filters.production_item

	status_filter = filters.get("status")
	if status_filter == "Completed":
		conditions.append("wo.status = 'Completed'")
	elif status_filter == "Open":
		conditions.append("wo.status NOT IN ('Completed', 'Stopped', 'Closed', 'Cancelled')")
	elif status_filter and status_filter != "All":
		conditions.append("wo.status = %(status)s")
		params["status"] = status_filter

	if filters.get("customer"):
		conditions.append("so.customer = %(customer)s")
		params["customer"] = filters.customer

	where_sql = " AND ".join(conditions)
	work_orders = frappe.db.sql(
		f"""
		SELECT
			wo.name, wo.status, wo.docstatus, wo.company, wo.production_item, wo.item_name,
			wo.bom_no, wo.qty, wo.produced_qty, wo.sales_order, wo.sales_order_item,
			wo.planned_operating_cost, wo.actual_operating_cost, wo.total_operating_cost,
			so.customer, so.customer_name
		FROM `tabWork Order` wo
		LEFT JOIN `tabSales Order` so ON so.name = wo.sales_order
		WHERE {where_sql}
		ORDER BY wo.creation DESC
		""",
		params,
		as_dict=True,
	)

	if not work_orders:
		return []

	wo_names = [w.name for w in work_orders]
	bom_names = list({w.bom_no for w in work_orders if w.bom_no})
	so_names = list({w.sales_order for w in work_orders if w.sales_order})

	# 1. BOM planned cost & mins
	bom_map = {}
	bom_mins_map = {}
	if bom_names:
		for b in frappe.get_all(
			"BOM",
			filters={"name": ("in", bom_names)},
			fields=["name", "quantity", "raw_material_cost", "operating_cost", "total_cost"],
			page_length=0,
		):
			bom_map[b.name] = b
		for row in frappe.db.sql(
			"SELECT parent, SUM(time_in_mins) AS mins FROM `tabBOM Operation` WHERE parent IN %s GROUP BY parent",
			(bom_names,),
			as_dict=True,
		):
			bom_mins_map[row.parent] = flt(row.mins)

	# 2. Job Cards
	jc_map = {}
	for jc in frappe.db.sql(
		"""
		SELECT work_order,
		       COUNT(*) AS total_cards,
		       SUM(CASE WHEN docstatus = 1 THEN 1 ELSE 0 END) AS submitted_cards,
		       SUM(CASE WHEN docstatus = 1 THEN total_time_in_mins ELSE 0 END) AS actual_mins
		FROM `tabJob Card`
		WHERE work_order IN %s AND docstatus < 2
		GROUP BY work_order
		""",
		(wo_names,),
		as_dict=True,
	):
		jc_map[jc.work_order] = jc

	# 3. Manufacture Stock Entries (cost + entry names)
	mfg_map = {}
	for row in frappe.db.sql(
		"""
		SELECT
			se.work_order,
			GROUP_CONCAT(se.name ORDER BY se.creation ASC SEPARATOR ', ') AS se_names,
			SUM(se.total_incoming_value) AS fg_incoming_value,
			SUM(se.total_additional_costs) AS addl_operating_cost,
			SUM(
				COALESCE((
					SELECT SUM(sei.amount)
					FROM `tabStock Entry Detail` sei
					WHERE sei.parent = se.name
					  AND IFNULL(sei.s_warehouse, '') != ''
					  AND IFNULL(sei.is_finished_item, 0) = 0
					  AND IFNULL(sei.is_scrap_item, 0) = 0
				), 0)
			) AS actual_material_cost
		FROM `tabStock Entry` se
		WHERE se.work_order IN %s AND se.docstatus = 1 AND se.purpose = 'Manufacture'
		GROUP BY se.work_order
		""",
		(wo_names,),
		as_dict=True,
	):
		mfg_map[row.work_order] = row

	# 4. Linked Purchase Receipts via Material Requests tagged to Work Order
	pr_by_wo = {}
	for pr in frappe.db.sql(
		"""
		SELECT DISTINCT mr.work_order, pr.name AS pr_name
		FROM `tabMaterial Request` mr
		JOIN `tabMaterial Request Item` mri ON mri.parent = mr.name
		LEFT JOIN `tabPurchase Order Item` poi ON poi.material_request_item = mri.name AND poi.docstatus < 2
		JOIN `tabPurchase Receipt Item` pri
		  ON (pri.material_request_item = mri.name OR pri.purchase_order_item = poi.name)
		JOIN `tabPurchase Receipt` pr ON pr.name = pri.parent
		WHERE mr.work_order IN %s AND mr.docstatus < 2 AND pr.docstatus = 1
		""",
		(wo_names,),
		as_dict=True,
	):
		pr_by_wo.setdefault(pr.work_order, []).append(pr.pr_name)

	# 5. Sales Order Items, Delivery Notes, and Sales Invoices
	soi_by_name = {}
	soi_by_pair = {}
	dn_by_so_item = {}
	dn_by_pair = {}
	inv_by_so_item = {}
	inv_by_pair = {}
	if so_names:
		for s in frappe.get_all(
			"Sales Order Item",
			filters={"parent": ("in", so_names)},
			fields=["name", "parent", "item_code", "qty", "base_rate", "base_net_amount"],
			page_length=0,
		):
			soi_by_name[s.name] = s
			soi_by_pair[(s.parent, s.item_code)] = s

		for dn in frappe.db.sql(
			"""
			SELECT dni.against_sales_order AS sales_order, dni.so_detail, dni.item_code, dn.name AS dn_name
			FROM `tabDelivery Note Item` dni
			JOIN `tabDelivery Note` dn ON dn.name = dni.parent
			WHERE dn.docstatus = 1 AND dni.against_sales_order IN %s
			""",
			(so_names,),
			as_dict=True,
		):
			if dn.so_detail:
				dn_by_so_item.setdefault(dn.so_detail, set()).add(dn.dn_name)
			dn_by_pair.setdefault((dn.sales_order, dn.item_code), set()).add(dn.dn_name)

		si_rows = frappe.db.sql(
			"""
			SELECT
				si.name AS invoice,
				sii.item_code,
				COALESCE(NULLIF(sii.sales_order, ''), dni.against_sales_order) AS sales_order,
				COALESCE(NULLIF(sii.so_detail, ''), dni.so_detail) AS so_detail,
				sii.qty,
				sii.base_net_amount
			FROM `tabSales Invoice Item` sii
			JOIN `tabSales Invoice` si ON si.name = sii.parent
			LEFT JOIN `tabDelivery Note Item` dni ON dni.name = sii.dn_detail
			WHERE si.docstatus = 1
			  AND COALESCE(NULLIF(sii.sales_order, ''), dni.against_sales_order) IN %s
			""",
			(so_names,),
			as_dict=True,
		)
		for inv in si_rows:
			if inv.so_detail:
				b = inv_by_so_item.setdefault(inv.so_detail, {"qty": 0.0, "amount": 0.0, "names": []})
				b["qty"] += flt(inv.qty)
				b["amount"] += flt(inv.base_net_amount)
				if inv.invoice not in b["names"]:
					b["names"].append(inv.invoice)
			pair = (inv.sales_order, inv.item_code)
			bp = inv_by_pair.setdefault(pair, {"qty": 0.0, "amount": 0.0, "names": []})
			bp["qty"] += flt(inv.qty)
			bp["amount"] += flt(inv.base_net_amount)
			if inv.invoice not in bp["names"]:
				bp["names"].append(inv.invoice)

	currency = _currency(filters)
	out = []
	for wo in work_orders:
		qty = flt(wo.qty)
		produced = flt(wo.produced_qty)
		eval_qty = produced if produced > 0 else qty

		bom = bom_map.get(wo.bom_no)
		bom_qty = flt(bom.quantity) if bom and flt(bom.quantity) > 0 else 1.0
		scale = eval_qty / bom_qty if bom else 0.0

		bom_mat_cost = flt(bom.raw_material_cost) * scale if bom else 0.0
		bom_op_cost = flt(bom.operating_cost) * scale if bom else flt(wo.planned_operating_cost)
		if bom and flt(wo.planned_operating_cost) > 0 and bom_op_cost == 0:
			bom_op_cost = flt(wo.planned_operating_cost) * (eval_qty / qty if qty > 0 else 1.0)
		bom_total_cost = bom_mat_cost + bom_op_cost
		planned_mins = bom_mins_map.get(wo.bom_no, 0.0) * scale

		jc = jc_map.get(wo.name) or {}
		actual_mins = flt(jc.get("actual_mins")) if produced > 0 or flt(jc.get("submitted_cards")) > 0 else None
		jc_summary = f"{int(jc.get('submitted_cards') or 0)}/{int(jc.get('total_cards') or 0)}"

		mfg = mfg_map.get(wo.name)
		if produced > 0 and mfg:
			act_mat = flt(mfg.actual_material_cost)
			act_op = flt(mfg.addl_operating_cost) or flt(wo.actual_operating_cost)
			act_total = flt(mfg.fg_incoming_value) or (act_mat + act_op)
			mat_var = act_mat - bom_mat_cost
			op_var = act_op - bom_op_cost
			tot_var = act_total - bom_total_cost
		else:
			act_mat = act_op = act_total = mat_var = op_var = tot_var = None

		soi = soi_by_name.get(wo.sales_order_item) or soi_by_pair.get((wo.sales_order, wo.production_item))
		selling_rate = flt(soi.base_rate) if soi else 0.0
		so_selling_val = selling_rate * eval_qty if soi else 0.0

		inv_info = inv_by_so_item.get(wo.sales_order_item) or inv_by_pair.get((wo.sales_order, wo.production_item))
		invoiced_rev = flt(inv_info["amount"]) if inv_info else 0.0
		invoices_str = ", ".join(inv_info["names"]) if inv_info else ""
		dn_set = dn_by_so_item.get(wo.sales_order_item) or dn_by_pair.get((wo.sales_order, wo.production_item)) or set()

		if invoiced_rev > 0 and inv_info and flt(inv_info["qty"]) > 0:
			effective_selling = (invoiced_rev / flt(inv_info["qty"])) * eval_qty
		else:
			effective_selling = so_selling_val

		expected_profit = (so_selling_val - bom_total_cost) if soi else None
		if produced > 0 and mfg and (soi or invoiced_rev > 0):
			actual_profit = effective_selling - act_total
			gross_margin = (actual_profit / effective_selling * 100.0) if effective_selling > 0 else 0.0
			profit_var = (actual_profit - expected_profit) if expected_profit is not None else None
		else:
			actual_profit = gross_margin = profit_var = None

		out.append(
			{
				"work_order": wo.name,
				"status": wo.status,
				"sales_order": wo.sales_order or "",
				"customer": wo.customer or "",
				"production_item": wo.production_item,
				"item_name": wo.item_name or wo.production_item,
				"bom_no": wo.bom_no or "",
				"qty": qty,
				"produced_qty": produced,
				"bom_material_cost": round(bom_mat_cost, 2),
				"actual_material_cost": round(act_mat, 2) if act_mat is not None else None,
				"material_variance": round(mat_var, 2) if mat_var is not None else None,
				"planned_mins": round(planned_mins, 1),
				"actual_mins": round(actual_mins, 1) if actual_mins is not None else None,
				"bom_operating_cost": round(bom_op_cost, 2),
				"actual_operating_cost": round(act_op, 2) if act_op is not None else None,
				"operating_variance": round(op_var, 2) if op_var is not None else None,
				"bom_total_cost": round(bom_total_cost, 2),
				"actual_total_cost": round(act_total, 2) if act_total is not None else None,
				"total_cost_variance": round(tot_var, 2) if tot_var is not None else None,
				"selling_value": round(so_selling_val, 2) if soi else None,
				"invoiced_revenue": round(invoiced_rev, 2) if invoiced_rev > 0 else None,
				"expected_profit": round(expected_profit, 2) if expected_profit is not None else None,
				"actual_profit": round(actual_profit, 2) if actual_profit is not None else None,
				"gross_margin_pct": round(gross_margin, 2) if gross_margin is not None else None,
				"profit_variance": round(profit_var, 2) if profit_var is not None else None,
				"job_card_summary": jc_summary,
				"stock_entries": (mfg.se_names if mfg and mfg.se_names else ""),
				"purchase_receipts": ", ".join(sorted(set(pr_by_wo.get(wo.name, [])))),
				"delivery_notes": ", ".join(sorted(dn_set)),
				"invoices": invoices_str,
				"currency": currency,
			}
		)
	return out


def aggregate_by_sales_order(detail_rows, filters):
	"""Group detailed Work Order rows into one Sales Order Summary row per Sales Order (or standalone WO)."""
	currency = _currency(filters)
	groups = {}
	order_keys = []

	def split_csv(val):
		return [x.strip() for x in (val or "").split(",") if x.strip()]

	for r in detail_rows:
		key = r["sales_order"] or f"__WO__:{r['work_order']}"
		if key not in groups:
			groups[key] = {
				"sales_order": r["sales_order"],
				"customer": r["customer"],
				"statuses": set(),
				"work_orders": [],
				"boms": [],
				"stock_entries": [],
				"purchase_receipts": [],
				"delivery_notes": [],
				"invoices": [],
				"qty": 0.0,
				"produced_qty": 0.0,
				"bom_material_cost": 0.0,
				"actual_material_cost": 0.0,
				"bom_operating_cost": 0.0,
				"actual_operating_cost": 0.0,
				"bom_total_cost": 0.0,
				"actual_total_cost": 0.0,
				"has_actual": False,
				"selling_value": 0.0,
				"has_selling": False,
				"invoiced_revenue": 0.0,
				"has_invoiced": False,
				"expected_profit": 0.0,
				"has_expected_profit": False,
				"actual_profit": 0.0,
				"has_actual_profit": False,
			}
			order_keys.append(key)

		g = groups[key]
		g["statuses"].add(r["status"])
		if r["work_order"] not in g["work_orders"]:
			g["work_orders"].append(r["work_order"])
		if r["bom_no"] and r["bom_no"] not in g["boms"]:
			g["boms"].append(r["bom_no"])
		for field in ("stock_entries", "purchase_receipts", "delivery_notes", "invoices"):
			for tok in split_csv(r.get(field)):
				if tok not in g[field]:
					g[field].append(tok)

		g["qty"] += flt(r["qty"])
		g["produced_qty"] += flt(r["produced_qty"])
		g["bom_material_cost"] += flt(r["bom_material_cost"])
		g["bom_operating_cost"] += flt(r["bom_operating_cost"])
		g["bom_total_cost"] += flt(r["bom_total_cost"])

		if r.get("actual_total_cost") is not None:
			g["has_actual"] = True
			g["actual_material_cost"] += flt(r["actual_material_cost"])
			g["actual_operating_cost"] += flt(r["actual_operating_cost"])
			g["actual_total_cost"] += flt(r["actual_total_cost"])
		if r.get("selling_value") is not None:
			g["has_selling"] = True
			g["selling_value"] += flt(r["selling_value"])
		if r.get("invoiced_revenue") is not None:
			g["has_invoiced"] = True
			g["invoiced_revenue"] += flt(r["invoiced_revenue"])
		if r.get("expected_profit") is not None:
			g["has_expected_profit"] = True
			g["expected_profit"] += flt(r["expected_profit"])
		if r.get("actual_profit") is not None:
			g["has_actual_profit"] = True
			g["actual_profit"] += flt(r["actual_profit"])

	out = []
	for k in order_keys:
		g = groups[k]
		statuses = g["statuses"]
		if statuses == {"Completed"}:
			st = "Completed"
		elif "In Process" in statuses or ("Completed" in statuses and len(statuses) > 1):
			st = "In Process"
		else:
			st = ", ".join(sorted(statuses))

		tot_var = (g["actual_total_cost"] - g["bom_total_cost"]) if g["has_actual"] else None
		base_rev = g["invoiced_revenue"] if g["has_invoiced"] else g["selling_value"]
		gp_pct = (g["actual_profit"] / base_rev * 100.0) if (g["has_actual_profit"] and base_rev > 0) else None
		profit_var = (
			(g["actual_profit"] - g["expected_profit"])
			if (g["has_actual_profit"] and g["has_expected_profit"])
			else None
		)

		out.append(
			{
				"sales_order": g["sales_order"],
				"customer": g["customer"],
				"status": st,
				"work_orders": ", ".join(g["work_orders"]),
				"qty": g["qty"],
				"produced_qty": g["produced_qty"],
				"bom_material_cost": round(g["bom_material_cost"], 2),
				"actual_material_cost": round(g["actual_material_cost"], 2) if g["has_actual"] else None,
				"bom_operating_cost": round(g["bom_operating_cost"], 2),
				"actual_operating_cost": round(g["actual_operating_cost"], 2) if g["has_actual"] else None,
				"bom_total_cost": round(g["bom_total_cost"], 2),
				"actual_total_cost": round(g["actual_total_cost"], 2) if g["has_actual"] else None,
				"total_cost_variance": round(tot_var, 2) if tot_var is not None else None,
				"selling_value": round(g["selling_value"], 2) if g["has_selling"] else None,
				"invoiced_revenue": round(g["invoiced_revenue"], 2) if g["has_invoiced"] else None,
				"expected_profit": round(g["expected_profit"], 2) if g["has_expected_profit"] else None,
				"actual_profit": round(g["actual_profit"], 2) if g["has_actual_profit"] else None,
				"gross_margin_pct": round(gp_pct, 2) if gp_pct is not None else None,
				"profit_variance": round(profit_var, 2) if profit_var is not None else None,
				"boms": ", ".join(g["boms"]),
				"stock_entries": ", ".join(g["stock_entries"]),
				"purchase_receipts": ", ".join(g["purchase_receipts"]),
				"delivery_notes": ", ".join(g["delivery_notes"]),
				"invoices": ", ".join(g["invoices"]),
				"currency": currency,
			}
		)
	return out


def get_chart(data, view_mode):
	rows = [r for r in data if r.get("actual_total_cost") is not None][:10]
	if not rows:
		return None
	label_key = "sales_order" if view_mode == "Sales Order Summary" else "work_order"
	return {
		"data": {
			"labels": [r.get(label_key) or r.get("work_orders") or "—" for r in rows],
			"datasets": [
				{"name": _("BOM Planned Cost"), "values": [flt(r["bom_total_cost"]) for r in rows]},
				{"name": _("Actual Mfg Cost"), "values": [flt(r["actual_total_cost"]) for r in rows]},
				{"name": _("Selling Value"), "values": [flt(r["selling_value"]) for r in rows]},
				{"name": _("Actual Profit"), "values": [flt(r["actual_profit"]) for r in rows]},
			],
		},
		"type": "bar",
	}


def get_report_summary(data, filters):
	currency = _currency(filters)
	produced_rows = [r for r in data if r.get("actual_total_cost") is not None]
	tot_bom = sum(flt(r["bom_total_cost"]) for r in produced_rows)
	tot_actual = sum(flt(r["actual_total_cost"]) for r in produced_rows)
	tot_var = tot_actual - tot_bom
	tot_selling = sum(flt(r["selling_value"]) for r in produced_rows)
	tot_invoiced = sum(flt(r["invoiced_revenue"]) for r in data)
	tot_profit = sum(flt(r["actual_profit"]) for r in produced_rows if r.get("actual_profit") is not None)
	gp_pct = (tot_profit / (tot_invoiced or tot_selling) * 100.0) if (tot_invoiced or tot_selling) > 0 else 0.0

	return [
		{"value": tot_bom, "label": _("BOM Planned Cost (Produced)"), "datatype": "Currency", "currency": currency},
		{"value": tot_actual, "label": _("Actual Mfg Cost"), "datatype": "Currency", "currency": currency},
		{
			"value": tot_var,
			"label": _("Cost Variance (Act - Plan)"),
			"datatype": "Currency",
			"currency": currency,
			"indicator": "Red" if tot_var > 0.01 else "Green",
		},
		{"value": tot_invoiced or tot_selling, "label": _("Invoiced Revenue"), "datatype": "Currency", "currency": currency, "indicator": "Blue"},
		{
			"value": tot_profit,
			"label": _("Actual Profit"),
			"datatype": "Currency",
			"currency": currency,
			"indicator": "Green" if tot_profit >= 0 else "Red",
		},
		{
			"value": round(gp_pct, 2),
			"label": _("Actual Gross Margin %"),
			"datatype": "Percent",
			"indicator": "Green" if gp_pct >= 20 else "Orange",
		},
	]
