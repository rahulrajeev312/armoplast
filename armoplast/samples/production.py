"""Sample production, raw material issue, Purchase Material Request, and cost sync.

Uses no per-sample Item codes or dummy BOMs. Production runs inside /app/armoplast-production
as SAMPLE cards, posting a Stock Entry (Material Issue) from Stores for actual raw materials
consumed and tracking maker / workstation hours.
"""

import json
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate, nowtime

from armoplast.estimation.costing import D, money
from armoplast.estimation.settings import get_settings
from armoplast.samples import source

SAMPLE_DT = "Armoplast Sample Request"


def _precision(company):
	currency = frappe.get_cached_value("Company", company, "default_currency") if company else None
	return cint(frappe.get_cached_value("Currency", currency, "fraction_units") and 2) or 2


def _default_material_rate(item_code, company, warehouse=None):
	if not item_code:
		return 0.0
	if warehouse:
		val = frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "valuation_rate")
		if flt(val) > 0:
			return flt(val)
	val = frappe.db.get_value("Item", item_code, ["valuation_rate", "last_purchase_rate"], as_dict=True) or {}
	if flt(val.get("valuation_rate")) > 0:
		return flt(val.get("valuation_rate"))
	if flt(val.get("last_purchase_rate")) > 0:
		return flt(val.get("last_purchase_rate"))
	price_list = get_settings().rate_price_list or "Standard Buying"
	rate = frappe.db.get_value("Item Price", {"item_code": item_code, "price_list": price_list, "buying": 1}, "price_list_rate")
	return flt(rate)


def recalculate_sample_costs(doc):
	prec = _precision(doc.company)
	mat_total = Decimal("0")
	for m in doc.get("materials") or []:
		if not m.source_warehouse and doc.stores_warehouse:
			m.source_warehouse = doc.stores_warehouse
		if flt(m.rate) == 0 and m.item_code:
			m.rate = _default_material_rate(m.item_code, doc.company, m.source_warehouse)
		amt = D(m.qty) * D(m.rate)
		m.amount = money(amt, prec)
		mat_total += amt

	settings = get_settings()
	if flt(doc.inhouse_rate) == 0:
		doc.inhouse_rate = flt(settings.inhouse_hour_rate) or (
			flt(frappe.get_cached_value("Workstation", settings.inhouse_workstation, "hour_rate"))
			if settings.inhouse_workstation
			else 0.0
		)
	if flt(doc.outsource_rate) == 0:
		doc.outsource_rate = flt(settings.outsource_hour_rate) or (
			flt(frappe.get_cached_value("Workstation", settings.outsource_workstation, "hour_rate"))
			if settings.outsource_workstation
			else 0.0
		)

	in_cost = D(doc.inhouse_hours) * D(doc.inhouse_rate)
	out_cost = D(doc.outsource_hours) * D(doc.outsource_rate)
	doc.inhouse_cost = money(in_cost, prec)
	doc.outsource_cost = money(out_cost, prec)
	doc.hours_spent = flt(D(doc.inhouse_hours) + D(doc.outsource_hours), 3)

	labour = in_cost + out_cost
	est_mat = money(mat_total, prec)
	est_lab = money(labour, prec)

	fallback_item_cost = sum(D(i.estimated_cost) for i in (doc.get("items") or []))
	if est_mat == 0 and est_lab == 0 and fallback_item_cost > 0:
		est_total = money(fallback_item_cost, prec)
	else:
		est_total = money(mat_total + labour, prec)

	doc.estimated_material_cost = est_mat
	doc.estimated_labour_cost = est_lab
	doc.estimated_total_cost = est_total

	actual_mat = D(doc.actual_material_cost)
	actual_lab = labour if flt(doc.hours_spent) > 0 else D(doc.actual_labour_cost)
	doc.actual_labour_cost = money(actual_lab, prec)
	if actual_mat > 0 or actual_lab > 0:
		doc.actual_total_cost = money(actual_mat + actual_lab, prec)
	else:
		doc.actual_total_cost = 0.0


def get_sample_purchase_mrs(sample_request):
	"""Return Purchase Material Requests linked to a Sample Request with PO & Purchase Receipt status."""
	if not sample_request or not frappe.db.has_column("Material Request", "armo_sample_request"):
		return []
	mr_names = frappe.get_all(
		"Material Request",
		filters={"armo_sample_request": sample_request, "material_request_type": "Purchase", "docstatus": ("<", 2)},
		pluck="name",
		order_by="creation desc",
	)
	if not mr_names:
		return []
	mrs = frappe.get_all(
		"Material Request",
		filters={"name": ("in", mr_names)},
		fields=["name", "status", "docstatus", "transaction_date", "schedule_date", "per_ordered", "per_received"],
		order_by="creation desc",
	)
	mr_items = frappe.get_all(
		"Material Request Item",
		filters={"parent": ("in", mr_names)},
		fields=["name", "parent", "item_code", "item_name", "qty", "uom", "ordered_qty", "received_qty", "warehouse", "schedule_date"],
		order_by="idx asc",
		page_length=0,
	)
	mri_names = [i.name for i in mr_items]
	po_by_mri = {}
	poi_names = []
	if mri_names:
		for row in frappe.db.sql(
			"""
			SELECT poi.name AS poi_name, poi.material_request_item, poi.parent AS po_name,
			       poi.qty, poi.received_qty, po.supplier, po.supplier_name, po.status, po.docstatus
			FROM `tabPurchase Order Item` poi
			JOIN `tabPurchase Order` po ON po.name = poi.parent
			WHERE poi.material_request_item IN %s AND po.docstatus < 2
			ORDER BY po.creation DESC
			""",
			(mri_names,),
			as_dict=True,
		):
			poi_names.append(row.poi_name)
			po_by_mri.setdefault(row.material_request_item, []).append(
				{
					"name": row.po_name,
					"supplier": row.supplier_name or row.supplier,
					"status": "Draft" if row.docstatus == 0 else row.status,
					"qty": flt(row.qty),
					"received_qty": flt(row.received_qty),
				}
			)

	pr_by_mri = {}
	if mri_names:
		conditions = ["pri.material_request_item IN %(mri)s"]
		params = {"mri": mri_names}
		if poi_names:
			conditions.append("pri.purchase_order_item IN %(poi)s")
			params["poi"] = poi_names
		poi_to_mri = (
			dict(frappe.get_all("Purchase Order Item", filters={"name": ("in", poi_names)}, fields=["name", "material_request_item"], as_list=True))
			if poi_names
			else {}
		)
		for row in frappe.db.sql(
			f"""
			SELECT pri.material_request_item, pri.purchase_order_item, pri.qty, pr.name AS pr_name, pr.posting_date, pr.supplier_name, pr.supplier
			FROM `tabPurchase Receipt Item` pri
			JOIN `tabPurchase Receipt` pr ON pr.name = pri.parent
			WHERE pr.docstatus = 1 AND ({' OR '.join(conditions)})
			ORDER BY pr.posting_date DESC
			""",
			params,
			as_dict=True,
		):
			mri_key = row.material_request_item or poi_to_mri.get(row.purchase_order_item)
			if mri_key:
				pr_by_mri.setdefault(mri_key, []).append(
					{
						"name": row.pr_name,
						"supplier": row.supplier_name or row.supplier,
						"qty": flt(row.qty),
						"posting_date": str(row.posting_date or ""),
					}
				)

	items_by_mr = {}
	for it in mr_items:
		it["purchase_orders"] = po_by_mri.get(it.name, [])
		it["purchase_receipts"] = pr_by_mri.get(it.name, [])
		items_by_mr.setdefault(it.parent, []).append(it)
	for mr in mrs:
		mr["items"] = items_by_mr.get(mr.name, [])
	return mrs


@frappe.whitelist()
def get_sample_production_entry(sample_request):
	"""Return everything the /app/armoplast-production Sample Production screen needs."""
	frappe.has_permission(SAMPLE_DT, "read", sample_request, throw=True)
	doc = frappe.get_doc(SAMPLE_DT, sample_request)
	doc.check_permission("read")

	default_stores = doc.stores_warehouse or source.default_stores_warehouse(doc.company)
	item_codes = [m.item_code for m in (doc.materials or []) if m.item_code]
	whs = list({m.source_warehouse or default_stores for m in (doc.materials or []) if (m.source_warehouse or default_stores)})
	bins = {}
	if item_codes and whs:
		for b in frappe.get_all("Bin", filters={"item_code": ("in", item_codes), "warehouse": ("in", whs)}, fields=["item_code", "warehouse", "actual_qty"]):
			bins[(b.item_code, b.warehouse)] = flt(b.actual_qty)

	materials = []
	for m in doc.materials or []:
		wh = m.source_warehouse or default_stores
		materials.append(
			{
				"name": m.name,
				"item_code": m.item_code,
				"item_name": m.item_name,
				"qty": flt(m.qty),
				"issued_qty": flt(m.issued_qty),
				"remaining_qty": max(flt(m.qty) - flt(m.issued_qty), 0.0),
				"uom": m.uom,
				"source_warehouse": wh,
				"rate": flt(m.rate),
				"amount": flt(m.amount),
				"available_qty": flt(bins.get((m.item_code, wh))),
				"notes": m.notes or "",
			}
		)

	stock_entries = []
	if frappe.db.has_column("Stock Entry", "armo_sample_request"):
		stock_entries = frappe.get_all(
			"Stock Entry",
			filters={"armo_sample_request": doc.name, "docstatus": ("<", 2)},
			fields=["name", "stock_entry_type", "posting_date", "docstatus", "total_outgoing_value"],
			order_by="creation desc",
		)

	warehouses = frappe.get_all(
		"Warehouse",
		filters={"company": doc.company, "is_group": 0, "disabled": 0},
		pluck="name",
		order_by="name asc",
		page_length=0,
	)

	employees = [
		{"value": e.name, "label": f"{e.employee_name} ({e.name})" if e.employee_name != e.name else e.name}
		for e in frappe.db.get_all(
			"Employee",
			filters={"status": "Active", "company": doc.company},
			fields=["name", "employee_name"],
			order_by="employee_name asc",
			limit=200,
		)
	]

	purchase_mrs = get_sample_purchase_mrs(doc.name)
	mr_done = bool(purchase_mrs)
	mr_all_received = mr_done and all(flt(m.get("per_received")) >= 100 for m in purchase_mrs)
	sales_invoices = []
	if frappe.db.has_column("Sales Invoice", "armo_sample_request"):
		sales_invoices = frappe.get_all(
			"Sales Invoice",
			filters={"armo_sample_request": doc.name, "docstatus": ("<", 2)},
			fields=["name", "posting_date", "docstatus", "grand_total", "outstanding_amount", "status", "is_return", "return_against"],
			order_by="creation desc",
		)
	is_ready = doc.production_status in ("Ready", "Completed", "Dispatched", "Customer Approved")
	is_dispatched = doc.production_status in ("Completed", "Dispatched", "Customer Approved")
	step4_detail = doc.production_status or _("Approved / Queued")
	if doc.sample_type in ("Paid", "Paid - Deductible", "Paid - Separate Invoice"):
		step4_detail = f"{step4_detail} · {doc.billing_status or _('To Invoice')}"
	timeline = [
		{
			"title": _("Sample Requested"),
			"state": "done",
			"date": str(doc.request_date or ""),
			"detail": f"{doc.source_doctype}: {doc.source_name}",
		},
		{
			"title": _("Material Request"),
			"state": "done" if mr_all_received else ("warn" if mr_done else "pending"),
			"date": str(purchase_mrs[0].get("transaction_date") or "") if mr_done else "",
			"detail": (
				_("Received")
				if mr_all_received
				else (_("{0} MR(s) Pending").format(len(purchase_mrs)) if mr_done else _("Not Needed / None"))
			),
		},
		{
			"title": _("Sample Production"),
			"state": "done" if is_ready else ("active" if flt(doc.hours_spent) > 0 or doc.production_status == "In Production" else "pending"),
			"date": str(stock_entries[0].get("posting_date") or "") if stock_entries else "",
			"detail": _("{0} hrs · {1} SE").format(flt(doc.hours_spent, 2), len(stock_entries)),
		},
		{
			"title": _("Ready / Completed"),
			"state": "done" if is_dispatched else ("active" if is_ready else "pending"),
			"date": str(doc.dispatched_on or doc.required_by or ""),
			"detail": step4_detail,
		},
	]

	settings = get_settings()
	return {
		"sample": doc.as_dict(),
		"materials": materials,
		"warehouses": warehouses,
		"employees": employees,
		"default_stores": default_stores,
		"timeline": timeline,
		"workstation_config": {
			"currency": frappe.get_cached_value("Company", doc.company, "default_currency") or "AED",
			"inhouse_workstation": settings.inhouse_workstation or "In House",
			"inhouse_hour_rate": flt(settings.inhouse_hour_rate),
			"outsource_workstation": settings.outsource_workstation or "Outsource",
			"outsource_hour_rate": flt(settings.outsource_hour_rate),
		},
		"stock_entries": stock_entries,
		"purchase_mrs": purchase_mrs,
		"sales_invoices": sales_invoices,
		"can_write": bool(frappe.has_permission(SAMPLE_DT, "write", doc.name)),
		"can_create_stock_entry": bool(frappe.has_permission("Stock Entry", "create")),
		"can_submit_stock_entry": bool(frappe.has_permission("Stock Entry", "submit")),
		"can_create_mr": bool(frappe.has_permission("Material Request", "create")),
		"can_create_invoice": bool(frappe.has_permission("Sales Invoice", "create")),
		"can_submit_invoice": bool(frappe.has_permission("Sales Invoice", "submit")),
		"can_create_dn": bool(frappe.has_permission("Delivery Note", "create")),
	}


def _apply_production_payload(doc, payload):
	data = json.loads(payload) if isinstance(payload, str) else (payload or {})
	for field in ("maker", "stores_warehouse", "expense_account", "notes"):
		if field in data:
			doc.set(field, data.get(field))
	for field in ("inhouse_hours", "inhouse_rate", "outsource_hours", "outsource_rate"):
		if field in data:
			doc.set(field, flt(data.get(field)))
	# Backwards compatibility if only hours_spent / hourly_rate was passed
	if "hours_spent" in data and "inhouse_hours" not in data and "outsource_hours" not in data:
		doc.inhouse_hours = flt(data.get("hours_spent"))
	if "hourly_rate" in data and "inhouse_rate" not in data:
		doc.inhouse_rate = flt(data.get("hourly_rate"))

	if "materials" in data:
		existing_issued = {m.name: flt(m.issued_qty) for m in (doc.materials or []) if m.name}
		doc.set("materials", [])
		for m in data.get("materials") or []:
			if not m.get("item_code"):
				continue
			doc.append(
				"materials",
				{
					"item_code": m["item_code"],
					"qty": flt(m.get("qty")),
					"uom": m.get("uom") or frappe.db.get_value("Item", m["item_code"], "stock_uom"),
					"source_warehouse": m.get("source_warehouse") or doc.stores_warehouse,
					"rate": flt(m.get("rate")),
					"issued_qty": flt(m.get("issued_qty") or existing_issued.get(m.get("name"), 0)),
					"notes": m.get("notes") or "",
				},
			)


@frappe.whitelist(methods=["POST"])
def save_sample_production_work(sample_request, payload):
	"""Update maker, workstation hours, and raw materials on a Sample Request from /app/armoplast-production."""
	frappe.has_permission(SAMPLE_DT, "write", sample_request, throw=True)
	doc = frappe.get_doc(SAMPLE_DT, sample_request)
	doc.check_permission("write")
	if doc.docstatus == 2 or doc.production_status == "Cancelled":
		frappe.throw(_("Cancelled Sample Requests cannot be modified."))
	if doc.production_status in ("Ready", "Completed", "Dispatched", "Customer Approved"):
		frappe.throw(_("Sample {0} is {1}. Reopen Sample Production to edit hours or materials.").format(doc.name, doc.production_status))

	_apply_production_payload(doc, payload)
	recalculate_sample_costs(doc)
	if doc.production_status in (None, "", "Not Started", "Approved / Queued"):
		doc.production_status = "In Production"
	if doc.docstatus == 1:
		doc.flags.ignore_validate_update_after_submit = True
	doc.save()
	_sync_sample_issued_qty_from_stock_entries(doc)
	return get_sample_production_entry(doc.name)


@frappe.whitelist(methods=["POST"])
def reopen_sample_production(sample_request):
	"""Reopen a Ready Sample Request back to In Production so additional hours or materials can be recorded."""
	frappe.has_permission(SAMPLE_DT, "write", sample_request, throw=True)
	doc = frappe.get_doc(SAMPLE_DT, sample_request)
	doc.check_permission("write")
	if doc.docstatus != 1:
		frappe.throw(_("Only submitted Sample Requests can be reopened."))
	if doc.production_status not in ("Ready",):
		frappe.throw(_("Only samples with status Ready can be reopened from production (current: {0}).").format(doc.production_status))
	doc.production_status = "In Production"
	doc.flags.ignore_validate_update_after_submit = True
	doc.save()
	return get_sample_production_entry(doc.name)


@frappe.whitelist(methods=["POST"])
def create_sample_purchase_mr(sample_request, items, schedule_date=None, submit=1):
	"""Raise a Purchase Material Request for missing raw materials of a Sample Request."""
	frappe.has_permission(SAMPLE_DT, "read", sample_request, throw=True)
	frappe.has_permission("Material Request", "create", throw=True)
	if cint(submit):
		frappe.has_permission("Material Request", "submit", throw=True)

	doc = frappe.get_doc(SAMPLE_DT, sample_request)
	rows = json.loads(items) if isinstance(items, str) else (items or [])
	if not rows:
		frappe.throw(_("Select at least one raw material to request purchase."))

	req_date = schedule_date or doc.required_by or nowdate()
	if str(req_date) < str(nowdate()):
		req_date = nowdate()

	mr = frappe.new_doc("Material Request")
	mr.update(
		{
			"material_request_type": "Purchase",
			"company": doc.company,
			"transaction_date": nowdate(),
			"schedule_date": req_date,
			"armo_sample_request": doc.name,
		}
	)
	for r in rows:
		if not r.get("item_code") or flt(r.get("qty")) <= 0:
			continue
		wh = r.get("warehouse") or r.get("source_warehouse") or doc.stores_warehouse
		uom = r.get("uom") or frappe.db.get_value("Item", r["item_code"], "stock_uom") or "Nos"
		mr.append(
			"items",
			{
				"item_code": r["item_code"],
				"qty": flt(r["qty"]),
				"uom": uom,
				"warehouse": wh,
				"schedule_date": req_date,
			},
		)
	if not mr.items:
		frappe.throw(_("No valid items with positive quantity to request."))
	mr.insert()
	if cint(submit):
		mr.submit()
	return {"name": mr.name, "docstatus": mr.docstatus}


def _sync_sample_issued_qty_from_stock_entries(sr_doc):
	"""Recompute issued_qty on Sample Material rows from submitted Material Issue Stock Entries."""
	if not sr_doc.materials or not frappe.db.has_column("Stock Entry", "armo_sample_request"):
		return
	issued_rows = frappe.db.sql(
		"""
		SELECT sed.item_code, sed.s_warehouse, COALESCE(SUM(sed.qty), 0) AS qty
		FROM `tabStock Entry Detail` sed
		JOIN `tabStock Entry` se ON se.name = sed.parent
		WHERE se.armo_sample_request = %s
		  AND se.docstatus = 1
		  AND se.purpose = 'Material Issue'
		GROUP BY sed.item_code, sed.s_warehouse
		""",
		(sr_doc.name,),
		as_dict=True,
	)
	pool_by_wh = {(r.item_code, r.s_warehouse or ""): flt(r.qty) for r in issued_rows}
	for m in sr_doc.materials:
		wh = m.source_warehouse or sr_doc.stores_warehouse or ""
		avail = flt(pool_by_wh.get((m.item_code, wh), 0.0))
		matching_rows = [
			r
			for r in sr_doc.materials
			if r.item_code == m.item_code and (r.source_warehouse or sr_doc.stores_warehouse or "") == wh
		]
		alloc = avail if len(matching_rows) == 1 else min(flt(m.qty), avail)
		pool_by_wh[(m.item_code, wh)] = max(avail - alloc, 0.0)
		m.issued_qty = flt(alloc)
		if m.name:
			frappe.db.set_value("Armoplast Sample Material", m.name, "issued_qty", flt(alloc), update_modified=False)


@frappe.whitelist(methods=["POST"])
def complete_sample_production(
	sample_request,
	payload=None,
	issue_materials=1,
	create_invoice=0,
	submit_invoice=1,
	item_rates=None,
	mark_dispatched=0,
	dispatched_on=None,
	dispatch_reference=None,
	create_dn=0,
):
	"""Save hours/materials, post Material Issue Stock Entry, optionally dispatch and create Sales Invoice."""
	frappe.has_permission(SAMPLE_DT, "write", sample_request, throw=True)
	# Lock row to serialize concurrent double-clicks / duplicate Stock Entry creation
	frappe.db.sql(
		"SELECT name FROM `tabArmoplast Sample Request` WHERE name = %s FOR UPDATE",
		(sample_request,),
	)
	doc = frappe.get_doc(SAMPLE_DT, sample_request)
	doc.check_permission("write")
	if doc.docstatus != 1:
		frappe.throw(_("Submit Sample Request {0} before completing production.").format(doc.name))
	if doc.production_status in ("Ready", "Completed", "Dispatched", "Customer Approved", "Cancelled"):
		frappe.throw(
			_("Sample {0} is already {1}. Reopen Sample Production if you need to issue additional materials.").format(
				doc.name, doc.production_status
			)
		)

	if payload:
		_apply_production_payload(doc, payload)
		doc.flags.ignore_validate_update_after_submit = True
		doc.save()

	_sync_sample_issued_qty_from_stock_entries(doc)

	to_issue = []
	for m in doc.materials or []:
		rem = max(flt(m.qty) - flt(m.issued_qty), 0.0)
		if rem > 1e-6:
			to_issue.append((m, rem))

	se_name = None
	if cint(issue_materials) and to_issue:
		frappe.has_permission("Stock Entry", "create", throw=True)
		frappe.has_permission("Stock Entry", "submit", throw=True)
		exp_account = doc.expense_account or source.default_sample_expense_account(doc.company)
		se = frappe.new_doc("Stock Entry")
		se.update(
			{
				"stock_entry_type": "Material Issue",
				"purpose": "Material Issue",
				"company": doc.company,
				"posting_date": nowdate(),
				"posting_time": nowtime(),
				"armo_sample_request": doc.name,
				"remarks": _("Sample Request {0} ({1})").format(doc.name, doc.customer_name or doc.party_name or ""),
			}
		)
		for m, rem in to_issue:
			wh = m.source_warehouse or doc.stores_warehouse
			if not wh:
				frappe.throw(_("Set a Source Warehouse for material {0}").format(m.item_code))
			se.append(
				"items",
				{
					"item_code": m.item_code,
					"qty": rem,
					"uom": m.uom,
					"s_warehouse": wh,
					"expense_account": exp_account,
				},
			)
		se.insert()
		se.submit()
		se_name = se.name

	doc.reload()
	_sync_sample_issued_qty_from_stock_entries(doc)
	recalculate_sample_costs(doc)
	doc.production_status = "Ready"
	if doc.sample_type == "Free" and flt(doc.actual_total_cost) > 0:
		doc.billing_status = "Written Off"
	doc.flags.ignore_validate_update_after_submit = True
	doc.save()

	dn_name = None
	if cint(mark_dispatched):
		disp_out = mark_sample_dispatched(
			doc.name,
			dispatched_on=dispatched_on,
			dispatch_reference=dispatch_reference,
			create_dn=cint(create_dn),
		)
		dn_name = disp_out.get("delivery_note")
		doc.reload()

	from armoplast.samples import billing

	si_name = None
	si_docstatus = None
	if cint(create_invoice) and doc.sample_type in ("Paid", "Paid - Deductible", "Paid - Separate Invoice"):
		si_out = billing.create_sample_sales_invoice(
			doc.name,
			submit=cint(submit_invoice),
			item_rates=item_rates,
		)
		si_name = si_out.get("name")
		si_docstatus = si_out.get("docstatus")
		doc.reload()

	billing.recheck_linked_orders_for_sample(doc)
	return {
		"sample": doc.name,
		"stock_entry": se_name,
		"delivery_note": dn_name,
		"sales_invoice": si_name,
		"sales_invoice_docstatus": si_docstatus,
		"actual_total_cost": doc.actual_total_cost,
	}


def sync_sample_costs(doc, method=None):
	"""Sync actual_material_cost and issued_qty on Armoplast Sample Request when a linked Stock Entry submits/cancels."""
	sr_name = doc.get("armo_sample_request")
	if not sr_name or not frappe.db.exists(SAMPLE_DT, sr_name):
		return
	total_out = flt(
		frappe.db.sql(
			"""
			SELECT COALESCE(SUM(total_outgoing_value), 0)
			FROM `tabStock Entry`
			WHERE armo_sample_request = %s AND docstatus = 1
			""",
			(sr_name,),
		)[0][0]
	)
	sr = frappe.get_doc(SAMPLE_DT, sr_name)
	_sync_sample_issued_qty_from_stock_entries(sr)
	sr.actual_material_cost = total_out
	recalculate_sample_costs(sr)
	sr.db_set(
		{
			"actual_material_cost": sr.actual_material_cost,
			"actual_labour_cost": sr.actual_labour_cost,
			"actual_total_cost": sr.actual_total_cost,
		},
		update_modified=False,
	)
	source.sync_source_sample_totals(sr)
	from armoplast.samples import billing

	billing.recheck_linked_orders_for_sample(sr)


@frappe.whitelist(methods=["POST"])
def mark_sample_dispatched(sample_request, dispatched_on=None, dispatch_reference=None, create_dn=0):
	"""Mark sample Dispatched and optionally create a draft Delivery Note using the non-stock Sample item."""
	frappe.has_permission(SAMPLE_DT, "write", sample_request, throw=True)
	doc = frappe.get_doc(SAMPLE_DT, sample_request)
	doc.check_permission("write")
	if doc.docstatus != 1:
		frappe.throw(_("Submit Sample Request {0} before dispatching.").format(doc.name))

	dn_name = None
	if cint(create_dn):
		frappe.has_permission("Delivery Note", "create", throw=True)
		if doc.party_type != "Customer" or not doc.party_name:
			frappe.throw(_("Delivery Note requires a Customer party (convert Lead to Customer or dispatch without DN)."))
		sample_item = get_settings().default_sample_service_item
		if not sample_item or frappe.db.get_value("Item", sample_item, "disabled"):
			sample_item = (
				"ARM-SAMPLE"
				if frappe.db.exists("Item", {"name": "ARM-SAMPLE", "disabled": 0})
				else ("Sample" if frappe.db.exists("Item", {"name": "Sample", "disabled": 0}) else None)
			)
		if not sample_item:
			frappe.throw(_("Set an enabled Default Sample Billing Item (Maintain Stock = No) in Armoplast Estimation Settings."))
		selling_pl = (
			frappe.db.get_value("Customer", doc.party_name, "default_price_list")
			or get_settings().default_selling_price_list
			or frappe.db.get_single_value("Selling Settings", "selling_price_list")
			or frappe.db.get_value("Price List", {"enabled": 1, "selling": 1, "currency": doc.currency}, "name")
			or frappe.db.get_value("Price List", {"enabled": 1, "selling": 1}, "name")
		)
		dn = frappe.new_doc("Delivery Note")
		dn.update(
			{
				"customer": doc.party_name,
				"company": doc.company,
				"currency": doc.currency,
				"selling_price_list": selling_pl,
				"ignore_pricing_rule": 1,
				"posting_date": dispatched_on or nowdate(),
				"armo_sample_request": doc.name,
			}
		)
		for row in doc.items or []:
			desc = row.sample_title or "Sample"
			if row.sample_spec:
				desc += f"\n{row.sample_spec}"
			rate = flt(row.quoted_sample_price) if doc.sample_type in ("Paid", "Paid - Deductible", "Paid - Separate Invoice") else 0.0
			dn.append(
				"items",
				{
					"item_code": sample_item,
					"item_name": row.sample_title[:140],
					"description": desc,
					"qty": flt(row.qty) or 1,
					"uom": row.uom or "Nos",
					"rate": rate,
				},
			)
		dn.insert()
		dn_name = dn.name

	doc.dispatched_on = dispatched_on or nowdate()
	if dispatch_reference:
		doc.dispatch_reference = dispatch_reference
	doc.production_status = "Completed"
	doc.flags.ignore_validate_update_after_submit = True
	doc.save()
	return {"sample": doc.name, "delivery_note": dn_name, "production_status": doc.production_status}
