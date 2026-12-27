"""Procurement helpers for Armoplast Production: Purchase Material Requests & GRN tracking."""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate


def _safe_schedule_date(raw_date):
	today_d = getdate(nowdate())
	if not raw_date:
		return today_d
	d = getdate(raw_date)
	return d if d >= today_d else today_d


def get_work_order_material_requests(work_order, sales_order=None, item_codes=None):
	"""Return Purchase Material Requests linked to a Work Order (or its Sales Order raw materials) with PO & Purchase Receipt status."""
	if not work_order:
		return []

	item_set = set(item_codes or [])
	mr_names = set(
		frappe.get_all(
			"Material Request",
			filters={"work_order": work_order, "material_request_type": "Purchase", "docstatus": ("<", 2)},
			pluck="name",
		)
	)

	if sales_order:
		so_item_filters = {"sales_order": sales_order, "docstatus": ("<", 2)}
		if item_set:
			so_item_filters["item_code"] = ("in", list(item_set))
		candidate_parents = frappe.get_all("Material Request Item", filters=so_item_filters, pluck="parent")
		if candidate_parents:
			for p in frappe.get_all(
				"Material Request",
				filters={
					"name": ("in", list(set(candidate_parents))),
					"material_request_type": "Purchase",
					"docstatus": ("<", 2),
					"work_order": ("in", ["", work_order, None]),
				},
				pluck="name",
			):
				mr_names.add(p)

	if not mr_names:
		return []

	mrs = frappe.get_all(
		"Material Request",
		filters={"name": ("in", list(mr_names))},
		fields=[
			"name",
			"status",
			"docstatus",
			"transaction_date",
			"schedule_date",
			"per_ordered",
			"per_received",
			"work_order",
			"creation",
		],
		order_by="creation desc",
	)
	mr_items = frappe.get_all(
		"Material Request Item",
		filters={"parent": ("in", list(mr_names))},
		fields=[
			"name",
			"parent",
			"item_code",
			"item_name",
			"qty",
			"uom",
			"stock_uom",
			"ordered_qty",
			"received_qty",
			"warehouse",
			"schedule_date",
		],
		order_by="idx asc",
		page_length=0,
	)

	mri_names = [i.name for i in mr_items]
	po_by_mri = {}
	poi_names = []
	if mri_names:
		po_rows = frappe.db.sql(
			"""
			SELECT poi.name AS poi_name, poi.material_request_item, poi.parent AS po_name,
			       poi.qty, poi.received_qty,
			       po.supplier, po.supplier_name, po.status, po.docstatus, po.transaction_date
			FROM `tabPurchase Order Item` poi
			JOIN `tabPurchase Order` po ON po.name = poi.parent
			WHERE poi.material_request_item IN %s AND po.docstatus < 2
			ORDER BY po.creation DESC
			""",
			(mri_names,),
			as_dict=True,
		)
		for row in po_rows:
			poi_names.append(row.poi_name)
			po_by_mri.setdefault(row.material_request_item, []).append(
				{
					"name": row.po_name,
					"supplier": row.supplier_name or row.supplier,
					"status": "Draft" if row.docstatus == 0 else row.status,
					"docstatus": row.docstatus,
					"qty": flt(row.qty),
					"received_qty": flt(row.received_qty),
					"transaction_date": str(row.transaction_date or ""),
				}
			)

	pr_by_mri = {}
	if mri_names:
		conditions = ["pri.material_request_item IN %(mri)s"]
		params = {"mri": mri_names}
		if poi_names:
			conditions.append("pri.purchase_order_item IN %(poi)s")
			params["poi"] = poi_names
		where_link = " OR ".join(conditions)
		pr_rows = frappe.db.sql(
			f"""
			SELECT pri.name AS pri_name, pri.material_request_item, pri.purchase_order_item,
			       pri.item_code, pri.qty, pri.stock_qty, pri.uom, pri.warehouse,
			       pr.name AS pr_name, pr.posting_date, pr.supplier, pr.supplier_name, pr.status
			FROM `tabPurchase Receipt Item` pri
			JOIN `tabPurchase Receipt` pr ON pr.name = pri.parent
			WHERE pr.docstatus = 1 AND ({where_link})
			ORDER BY pr.posting_date DESC, pr.creation DESC
			""",
			params,
			as_dict=True,
		)
		poi_to_mri = {}
		if poi_names:
			for row in frappe.get_all(
				"Purchase Order Item",
				filters={"name": ("in", poi_names)},
				fields=["name", "material_request_item"],
			):
				poi_to_mri[row.name] = row.material_request_item

		for row in pr_rows:
			mri_key = row.material_request_item or poi_to_mri.get(row.purchase_order_item)
			if not mri_key:
				continue
			pr_by_mri.setdefault(mri_key, []).append(
				{
					"name": row.pr_name,
					"posting_date": str(row.posting_date or ""),
					"supplier": row.supplier_name or row.supplier,
					"qty": flt(row.qty),
					"stock_qty": flt(row.stock_qty),
					"uom": row.uom,
					"warehouse": row.warehouse,
					"status": row.status,
				}
			)

	items_by_mr = {}
	for it in mr_items:
		item_dict = {
			"name": it.name,
			"item_code": it.item_code,
			"item_name": it.item_name or it.item_code,
			"qty": flt(it.qty),
			"uom": it.uom,
			"stock_uom": it.stock_uom,
			"ordered_qty": flt(it.ordered_qty),
			"received_qty": flt(it.received_qty),
			"warehouse": it.warehouse,
			"schedule_date": str(it.schedule_date or ""),
			"purchase_orders": po_by_mri.get(it.name, []),
			"purchase_receipts": pr_by_mri.get(it.name, []),
		}
		items_by_mr.setdefault(it.parent, []).append(item_dict)

	out = []
	for mr in mrs:
		rows = items_by_mr.get(mr.name, [])
		pos = {}
		prs = {}
		for r in rows:
			for p in r["purchase_orders"]:
				pos[p["name"]] = p
			for g in r["purchase_receipts"]:
				prs[g["name"]] = g
		out.append(
			{
				"name": mr.name,
				"status": "Draft" if mr.docstatus == 0 else mr.status,
				"docstatus": mr.docstatus,
				"transaction_date": str(mr.transaction_date or ""),
				"schedule_date": str(mr.schedule_date or ""),
				"per_ordered": flt(mr.per_ordered),
				"per_received": flt(mr.per_received),
				"work_order": mr.work_order or "",
				"items": rows,
				"purchase_orders": list(pos.values()),
				"purchase_receipts": list(prs.values()),
			}
		)
	return out


@frappe.whitelist(methods=["POST"])
def create_purchase_material_request(work_order, items, schedule_date=None, submit=1):
	"""Create a Purchase Material Request for one or multiple Work Order raw materials."""
	frappe.has_permission("Work Order", "read", work_order, throw=True)
	frappe.has_permission("Material Request", "create", throw=True)
	wo = frappe.get_doc("Work Order", work_order)
	wo.check_permission("read")

	parsed = json.loads(items) if isinstance(items, str) else items
	rows = [frappe._dict(r) for r in (parsed or []) if r and r.get("item_code") and flt(r.get("qty")) > 0]
	if not rows:
		frappe.throw(_("Select at least one material with quantity greater than zero."))

	sched_d = _safe_schedule_date(schedule_date or wo.planned_start_date)
	default_wh = (
		wo.source_warehouse
		or frappe.db.get_value(
			"Warehouse",
			{"company": wo.company, "warehouse_name": "Stores", "is_group": 0, "disabled": 0},
			"name",
		)
	)

	mr = frappe.new_doc("Material Request")
	mr.material_request_type = "Purchase"
	mr.company = wo.company
	mr.work_order = wo.name
	mr.transaction_date = getdate(nowdate())
	mr.schedule_date = sched_d
	if default_wh:
		mr.set_warehouse = default_wh

	for r in rows:
		wh = r.get("warehouse") or default_wh
		if not wh:
			frappe.throw(_("Select a target warehouse for {0}.").format(r.item_code))
		stock_uom = frappe.get_cached_value("Item", r.item_code, "stock_uom") or "Nos"
		mr.append(
			"items",
			{
				"item_code": r.item_code,
				"qty": flt(r.qty),
				"uom": r.get("uom") or stock_uom,
				"warehouse": wh,
				"schedule_date": _safe_schedule_date(r.get("schedule_date") or sched_d),
				"sales_order": wo.sales_order or None,
			},
		)

	mr.insert()
	if cint(submit) and frappe.has_permission("Material Request", "submit", mr):
		mr.submit()

	notify_production_stock_update(mr)

	item_codes = [r.item_code for r in (wo.get("required_items") or []) if r.item_code]
	return {
		"material_request": mr.name,
		"docstatus": mr.docstatus,
		"status": "Draft" if mr.docstatus == 0 else mr.status,
		"material_requests": get_work_order_material_requests(wo.name, wo.sales_order, item_codes),
	}


def build_production_timeline(wo, materials, material_requests, stock_entries, sales_order_delivery_date=None):
	"""Build 4-step lifecycle timeline (WO Created -> Materials/GRN -> Production -> Delivery Target)."""
	short_count = sum(
		1 for m in (materials or []) if flt(m.get("qty")) > max(flt(m.get("available_qty")), 0.0) + 1e-6
	)
	all_prs = []
	for mr in material_requests or []:
		all_prs.extend(mr.get("purchase_receipts") or [])
	all_prs.sort(key=lambda g: g.get("posting_date") or "", reverse=True)
	latest_pr = all_prs[0] if all_prs else None
	latest_mr = (material_requests or [None])[0]

	if short_count == 0 and latest_pr:
		mat_step = {
			"key": "materials",
			"title": _("Purchase Receipt Received"),
			"state": "done",
			"date": latest_pr["posting_date"],
			"detail": _("{0} · Ready in stock").format(latest_pr["name"]),
		}
	elif short_count == 0:
		mat_step = {
			"key": "materials",
			"title": _("Materials Ready"),
			"state": "done",
			"date": str(wo.planned_start_date or wo.creation)[:10],
			"detail": _("All required stock available"),
		}
	elif latest_pr:
		mat_step = {
			"key": "materials",
			"title": _("Partially Received (PR)"),
			"state": "active",
			"date": latest_pr["posting_date"],
			"detail": _("{0} · {1} item(s) still short").format(latest_pr["name"], short_count),
		}
	elif latest_mr:
		mat_step = {
			"key": "materials",
			"title": _("Material Request: {0}").format(latest_mr["status"]),
			"state": "active",
			"date": latest_mr["transaction_date"],
			"detail": _("{0} · Waiting for receipt").format(latest_mr["name"]),
		}
	else:
		mat_step = {
			"key": "materials",
			"title": _("Material Shortage"),
			"state": "warn",
			"date": "",
			"detail": _("{0} item(s) need Purchase MR").format(short_count),
		}

	mfg_entries = [se for se in (stock_entries or []) if se.get("purpose") == "Manufacture"]
	latest_mfg = mfg_entries[0] if mfg_entries else None
	if wo.status == "Completed":
		prod_step = {
			"key": "production",
			"title": _("Production Completed"),
			"state": "done",
			"date": (latest_mfg or {}).get("posting_date") or str(wo.actual_end_date or "")[:10],
			"detail": (latest_mfg or {}).get("name") or _("{0} / {1} {2}").format(flt(wo.produced_qty), flt(wo.qty), wo.stock_uom or ""),
		}
	elif flt(wo.produced_qty) > 0 or wo.status == "In Process":
		prod_step = {
			"key": "production",
			"title": _("In Process"),
			"state": "active",
			"date": (latest_mfg or {}).get("posting_date") or str(wo.actual_start_date or wo.planned_start_date or "")[:10],
			"detail": _("{0} / {1} {2} produced").format(flt(wo.produced_qty), flt(wo.qty), wo.stock_uom or ""),
		}
	else:
		prod_step = {
			"key": "production",
			"title": _("Scheduled Production"),
			"state": "pending",
			"date": str(wo.planned_start_date or "")[:10],
			"detail": _("Not Started · {0} {1}").format(flt(wo.qty), wo.stock_uom or ""),
		}

	target_date = str(sales_order_delivery_date or wo.expected_delivery_date or wo.planned_end_date or "")[:10]
	today_d = getdate(nowdate())
	is_overdue = bool(wo.status not in ("Completed", "Stopped", "Closed", "Cancelled") and target_date and getdate(target_date) < today_d)
	deliv_step = {
		"key": "delivery",
		"title": _("SO Delivery Target") if sales_order_delivery_date else _("Expected Delivery"),
		"state": "done" if wo.status == "Completed" else ("warn" if is_overdue else "pending"),
		"date": target_date,
		"detail": _("Overdue") if is_overdue else (wo.sales_order or _("Work Order target")),
	}

	return [
		{
			"key": "created",
			"title": _("Work Order Created"),
			"state": "done",
			"date": str(wo.creation)[:10],
			"detail": wo.sales_order or wo.name,
		},
		mat_step,
		prod_step,
		deliv_step,
	]


def notify_production_stock_update(doc, method=None):
	"""Broadcast live stock & procurement refresh event after commit for open Work Order pages."""
	work_orders = set()
	if doc.get("work_order"):
		work_orders.add(doc.work_order)
	items = list({d.item_code for d in (doc.get("items") or []) if d.get("item_code")})
	frappe.publish_realtime(
		"armoplast_production_stock_updated",
		{
			"doctype": doc.doctype,
			"name": doc.name,
			"work_orders": list(work_orders),
			"items": items,
		},
		after_commit=True,
	)
