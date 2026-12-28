"""Single-entry Complete Manufacturing for Armoplast Work Orders.

Completes open Job Cards (total workstation/batch time; employees optional) and posts
a single Manufacture Stock Entry (supporting both Direct Stores -> Finished Goods with
skip_transfer=1 and WIP transfer mode with skip_transfer=0), while letting operators
increase, decrease, or add raw material quantities freely.
"""

import json
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, flt, get_datetime, get_time, getdate, now_datetime

from armoplast.manufacturing import procurement, quick_job_cards as qjc


def _suggested_finished_at(item_wh_pairs):
	"""Return current time or 1s after the latest positive stock receipt for these (item, warehouse) pairs."""
	pairs = [(ic, wh) for (ic, wh) in (item_wh_pairs or []) if ic and wh]
	now_dt = now_datetime()
	if not pairs:
		return now_dt.strftime("%Y-%m-%d %H:%M:%S")
	row = frappe.db.sql(
		"""
		SELECT MAX(posting_datetime) AS max_dt
		FROM `tabStock Ledger Entry`
		WHERE is_cancelled = 0 AND actual_qty > 0
		  AND (item_code, warehouse) IN %s
		""",
		(tuple(pairs),),
		as_dict=True,
	)
	max_dt = row[0].max_dt if row else None
	if max_dt:
		after_receipt = add_to_date(get_datetime(max_dt), seconds=1)
		if after_receipt > now_dt:
			return after_receipt.strftime("%Y-%m-%d %H:%M:%S")
	return now_dt.strftime("%Y-%m-%d %H:%M:%S")


def _resolve_completion_datetime(requested_dt, materials, default_stores, skip_transfer, wo):
	"""If any material is short at `requested_dt` but stocked by later receipts, advance to 1s after that receipt."""
	effective_dt = get_datetime(requested_dt)
	needed_by_pair = defaultdict(float)

	wip_wh = None
	already_wip = defaultdict(float)
	if not cint(skip_transfer):
		wip_wh = wo.wip_warehouse or qjc._fallback_wip(wo.name, wo.company)
		for r in wo.get("required_items") or []:
			already_wip[r.item_code] += max(flt(r.transferred_qty) - flt(r.consumed_qty), 0.0)

	for m in materials or []:
		src_wh = m.get("source_warehouse") or default_stores
		qty_needed = flt(m.get("qty"))
		if not m.get("item_code") or qty_needed <= 0:
			continue
		if wip_wh and not cint(skip_transfer) and src_wh != wip_wh:
			used_wip = min(already_wip[m.item_code], qty_needed)
			already_wip[m.item_code] -= used_wip
			if used_wip > 1e-6:
				needed_by_pair[(m.item_code, wip_wh)] += used_wip
			rem = qty_needed - used_wip
			if rem > 1e-6 and src_wh:
				needed_by_pair[(m.item_code, src_wh)] += rem
		elif src_wh:
			needed_by_pair[(m.item_code, src_wh)] += qty_needed

	for (item_code, wh), req_qty in needed_by_pair.items():
		bal_at_req = flt(
			frappe.db.sql(
				"""
				SELECT COALESCE(SUM(actual_qty), 0)
				FROM `tabStock Ledger Entry`
				WHERE item_code = %s AND warehouse = %s
				  AND is_cancelled = 0 AND posting_datetime <= %s
				""",
				(item_code, wh, effective_dt),
			)[0][0]
		)
		if bal_at_req >= req_qty - 1e-6:
			continue

		later_rows = frappe.db.sql(
			"""
			SELECT posting_datetime, actual_qty
			FROM `tabStock Ledger Entry`
			WHERE item_code = %s AND warehouse = %s
			  AND is_cancelled = 0 AND posting_datetime > %s
			ORDER BY posting_datetime ASC, creation ASC
			""",
			(item_code, wh, effective_dt),
			as_dict=True,
		)
		running = bal_at_req
		for r in later_rows:
			running += flt(r.actual_qty)
			if running >= req_qty - 1e-6:
				cand = add_to_date(get_datetime(r.posting_datetime), seconds=1)
				if cand > effective_dt:
					effective_dt = cand
				break

	return effective_dt


def _default_warehouse(company, preferred, names):
	if preferred:
		return preferred
	for n in names:
		wh = frappe.db.get_value(
			"Warehouse",
			{"company": company, "warehouse_name": n, "is_group": 0, "disabled": 0},
			"name",
		)
		if wh:
			return wh
	return frappe.db.get_value("Warehouse", {"company": company, "is_group": 0, "disabled": 0}, "name")


@frappe.whitelist()
def get_manufacture_entry(work_order):
	"""Return Work Order details, workstation time groups, editable raw materials, timeline, and Purchase MRs."""
	frappe.has_permission("Work Order", "read", work_order, throw=True)
	wo = frappe.get_doc("Work Order", work_order)
	wo.check_permission("read")
	if wo.docstatus == 2:
		frappe.throw(_("Work Order {0} is Cancelled.").format(wo.name))

	is_closed = wo.status in ("Completed", "Stopped", "Closed", "Cancelled")
	remaining_qty = max(flt(wo.qty) - flt(wo.produced_qty), 0.0)
	ratio = (remaining_qty / flt(wo.qty)) if (flt(wo.qty) > 0 and not is_closed) else 1.0

	default_stores = _default_warehouse(
		wo.company,
		wo.source_warehouse,
		("Stores", "Raw Material"),
	)
	default_fg = _default_warehouse(
		wo.company,
		wo.fg_warehouse or frappe.db.get_single_value("Manufacturing Settings", "default_fg_warehouse"),
		("Finished Goods", "Stores"),
	)
	default_wip = qjc._fallback_wip(wo.name, wo.company) or default_stores

	# Workstations / Job Cards
	workstations = []
	open_cards = []
	if wo.docstatus == 1 and not is_closed:
		jc_data = qjc.get_quick_entry(wo.name)
		open_cards = jc_data["cards"]
		workstations = jc_data["workstations"]
	else:
		by_ws = {}
		for op in wo.get("operations") or []:
			ws_name = op.workstation or ""
			g = by_ws.setdefault(
				ws_name,
				{
					"workstation": ws_name,
					"cards": [],
					"planned_minutes": 0.0,
					"hour_rate": flt(frappe.get_cached_value("Workstation", ws_name, "hour_rate")) if ws_name else 0.0,
				},
			)
			planned = flt(op.time_in_mins) * ratio
			g["planned_minutes"] += planned
			g["cards"].append({"name": op.name, "operation": op.operation, "planned_minutes": planned, "remaining_qty": remaining_qty})
		workstations = list(by_ws.values())

	# Raw materials (scaled to remaining qty, plus current Bin stock)
	mat_rows = []
	raw_items = wo.get("required_items") or []
	warehouses = frappe.get_all(
		"Warehouse",
		filters={"company": wo.company, "is_group": 0, "disabled": 0},
		pluck="name",
		order_by="name asc",
		page_length=0,
	)
	raw_draft = wo.get("armo_production_draft")
	draft_data = None
	if raw_draft and not is_closed:
		try:
			draft_data = json.loads(raw_draft)
		except Exception:
			draft_data = None

	item_codes = list(
		{r.item_code for r in raw_items if r.item_code}
		| {m.get("item_code") for m in ((draft_data or {}).get("materials") or []) if m and m.get("item_code")}
	)
	wh_set = list(
		{r.source_warehouse or default_stores for r in raw_items if (r.source_warehouse or default_stores)}
		| {
			m.get("source_warehouse") or default_stores
			for m in ((draft_data or {}).get("materials") or [])
			if m and (m.get("source_warehouse") or default_stores)
		}
	)
	bin_qty = {}
	if item_codes and wh_set:
		for b in frappe.get_all(
			"Bin",
			filters={"item_code": ("in", item_codes), "warehouse": ("in", wh_set)},
			fields=["item_code", "warehouse", "actual_qty"],
			page_length=0,
		):
			bin_qty[(b.item_code, b.warehouse)] = flt(b.actual_qty)

	item_uoms = (
		dict(frappe.get_all("Item", filters={"name": ("in", item_codes)}, fields=["name", "stock_uom"], as_list=True))
		if item_codes
		else {}
	)

	for r in raw_items:
		src_wh = r.source_warehouse or default_stores or ""
		bom_rem = max(flt(r.required_qty) - flt(r.consumed_qty), 0.0)
		suggested = round(flt(r.required_qty) * ratio, 6) if flt(wo.produced_qty) == 0 else bom_rem
		mat_rows.append(
			{
				"item_code": r.item_code,
				"item_name": r.item_name or r.item_code,
				"stock_uom": item_uoms.get(r.item_code) or "Nos",
				"required_qty": flt(r.required_qty),
				"transferred_qty": flt(r.transferred_qty),
				"consumed_qty": flt(r.consumed_qty),
				"qty": suggested,
				"source_warehouse": src_wh,
				"available_qty": flt(bin_qty.get((r.item_code, src_wh))),
			}
		)

	so_info = {}
	if wo.sales_order:
		so_info = frappe.db.get_value(
			"Sales Order",
			wo.sales_order,
			["customer", "customer_name", "delivery_date"],
			as_dict=True,
		) or {}
	so_item_del = (
		frappe.db.get_value("Sales Order Item", wo.sales_order_item, "delivery_date")
		if wo.sales_order_item
		else None
	)
	so_delivery_date = so_item_del or so_info.get("delivery_date")

	stock_entries = frappe.get_all(
		"Stock Entry",
		filters={"work_order": wo.name, "docstatus": 1},
		fields=["name", "purpose", "posting_date", "posting_time", "fg_completed_qty"],
		order_by="posting_date desc, posting_time desc, creation desc",
	)
	for se in stock_entries:
		se["posting_date"] = str(se.get("posting_date") or "")

	material_requests = procurement.get_work_order_material_requests(wo.name, wo.sales_order, item_codes)
	timeline = procurement.build_production_timeline(wo, mat_rows, material_requests, stock_entries, so_delivery_date)

	return {
		"work_order": {
			"name": wo.name,
			"production_item": wo.production_item,
			"item_name": wo.item_name or wo.production_item,
			"qty": flt(wo.qty),
			"produced_qty": flt(wo.produced_qty),
			"remaining_qty": remaining_qty,
			"stock_uom": wo.stock_uom,
			"company": wo.company,
			"docstatus": wo.docstatus,
			"status": wo.status,
			"is_closed": 1 if is_closed else 0,
			"skip_transfer": cint(wo.skip_transfer),
			"bom_no": wo.bom_no,
			"sales_order": wo.sales_order or "",
			"customer": so_info.get("customer") or "",
			"customer_name": so_info.get("customer_name") or "",
			"creation": str(wo.creation)[:10] if wo.creation else "",
			"planned_start_date": str(wo.planned_start_date) if wo.planned_start_date else "",
			"planned_end_date": str(wo.planned_end_date) if wo.planned_end_date else "",
			"expected_delivery_date": str(wo.expected_delivery_date) if wo.expected_delivery_date else "",
			"sales_order_delivery_date": str(so_delivery_date) if so_delivery_date else "",
			"source_warehouse": default_stores or "",
			"wip_warehouse": default_wip or "",
			"fg_warehouse": default_fg or "",
		},
		"workstations": workstations,
		"open_cards_count": len(open_cards),
		"materials": mat_rows,
		"warehouses": warehouses,
		"draft_bin_qty": {f"{k[0]}::{k[1]}": v for k, v in bin_qty.items()},
		"material_requests": material_requests,
		"stock_entries": stock_entries,
		"timeline": timeline,
		"draft": draft_data,
		"now": now_datetime().strftime("%Y-%m-%d %H:%M:%S"),
		"suggested_finished_at": _suggested_finished_at(
			[(m["item_code"], m["source_warehouse"]) for m in mat_rows]
		),
	}


@frappe.whitelist(methods=["POST"])
def save_production_draft(work_order, payload):
	"""Auto-save / save operator's in-progress quantities, extra materials, and time entries on Work Order."""
	frappe.has_permission("Work Order", "write", work_order, throw=True)
	wo = frappe.get_doc("Work Order", work_order)
	wo.check_permission("write")
	if wo.docstatus == 2 or wo.status in ("Completed", "Stopped", "Closed", "Cancelled"):
		frappe.throw(_("Work Order {0} cannot be edited in status {1}.").format(wo.name, wo.status))

	data = json.loads(payload) if isinstance(payload, str) else (payload or {})
	saved_at = now_datetime().strftime("%Y-%m-%d %H:%M:%S")
	clean = {
		"produced_qty": flt(data.get("produced_qty")),
		"fg_warehouse": data.get("fg_warehouse") or "",
		"finished_at": data.get("finished_at") or "",
		"finished_at_custom": bool(data.get("finished_at_custom")),
		"skip_transfer": cint(data.get("skip_transfer")),
		"time_entry_mode": data.get("time_entry_mode") or "Total Batch Time (mins)",
		"employees": [e for e in (data.get("employees") or []) if e],
		"workstations": [
			{
				"workstation": w.get("workstation") or "",
				"entered_minutes": flt(w.get("entered_minutes")),
				"skip": cint(w.get("skip")),
			}
			for w in (data.get("workstations") or [])
		],
		"materials": [
			{
				"item_code": m.get("item_code"),
				"item_name": m.get("item_name") or m.get("item_code"),
				"stock_uom": m.get("stock_uom") or "Nos",
				"required_qty": flt(m.get("required_qty")),
				"qty": flt(m.get("qty")),
				"base_qty": flt(m.get("base_qty")),
				"source_warehouse": m.get("source_warehouse") or "",
				"is_extra": bool(m.get("is_extra")),
				"edited": bool(m.get("edited")),
				"selected": bool(m.get("selected")),
			}
			for m in (data.get("materials") or [])
			if m and m.get("item_code")
		],
		"saved_at": saved_at,
		"saved_by": frappe.session.user,
	}
	frappe.db.set_value(
		"Work Order",
		wo.name,
		"armo_production_draft",
		json.dumps(clean),
		update_modified=False,
	)
	return {"saved_at": saved_at, "saved_by": frappe.session.user}


@frappe.whitelist()
def get_live_production_snapshot(work_order, items_warehouses=None):
	"""Return fresh Bin stock, Material Request / Purchase Receipt statuses, and timeline without touching user form edits."""
	frappe.has_permission("Work Order", "read", work_order, throw=True)
	wo = frappe.get_doc("Work Order", work_order)
	wo.check_permission("read")

	default_stores = _default_warehouse(wo.company, wo.source_warehouse, ("Stores", "Raw Material"))
	req_pairs = []
	if items_warehouses:
		parsed = json.loads(items_warehouses) if isinstance(items_warehouses, str) else items_warehouses
		for row in parsed or []:
			if row and row.get("item_code"):
				req_pairs.append(
					{
						"item_code": row["item_code"],
						"source_warehouse": row.get("source_warehouse") or default_stores or "",
						"qty": flt(row.get("qty")),
					}
				)
	else:
		remaining_qty = max(flt(wo.qty) - flt(wo.produced_qty), 0.0)
		ratio = (remaining_qty / flt(wo.qty)) if flt(wo.qty) > 0 else 1.0
		for r in wo.get("required_items") or []:
			bom_rem = max(flt(r.required_qty) - flt(r.consumed_qty), 0.0)
			suggested = round(flt(r.required_qty) * ratio, 6) if flt(wo.produced_qty) == 0 else bom_rem
			req_pairs.append(
				{
					"item_code": r.item_code,
					"source_warehouse": r.source_warehouse or default_stores or "",
					"qty": suggested,
				}
			)

	item_codes = list({p["item_code"] for p in req_pairs})
	wh_set = list({p["source_warehouse"] for p in req_pairs if p["source_warehouse"]})
	bin_qty = {}
	if item_codes and wh_set:
		for b in frappe.get_all(
			"Bin",
			filters={"item_code": ("in", item_codes), "warehouse": ("in", wh_set)},
			fields=["item_code", "warehouse", "actual_qty"],
			page_length=0,
		):
			bin_qty[(b.item_code, b.warehouse)] = flt(b.actual_qty)

	stock_rows = [
		{
			"item_code": p["item_code"],
			"source_warehouse": p["source_warehouse"],
			"available_qty": flt(bin_qty.get((p["item_code"], p["source_warehouse"]))),
			"qty": p["qty"],
		}
		for p in req_pairs
	]

	so_del = (
		(frappe.db.get_value("Sales Order Item", wo.sales_order_item, "delivery_date") if wo.sales_order_item else None)
		or (frappe.db.get_value("Sales Order", wo.sales_order, "delivery_date") if wo.sales_order else None)
	)
	stock_entries = frappe.get_all(
		"Stock Entry",
		filters={"work_order": wo.name, "docstatus": 1},
		fields=["name", "purpose", "posting_date", "posting_time", "fg_completed_qty"],
		order_by="posting_date desc, posting_time desc, creation desc",
	)
	for se in stock_entries:
		se["posting_date"] = str(se.get("posting_date") or "")

	material_requests = procurement.get_work_order_material_requests(wo.name, wo.sales_order, item_codes)
	timeline = procurement.build_production_timeline(wo, stock_rows, material_requests, stock_entries, so_del)
	is_closed = wo.docstatus == 2 or wo.status in ("Completed", "Stopped", "Closed", "Cancelled")

	return {
		"work_order": {
			"status": wo.status,
			"docstatus": wo.docstatus,
			"produced_qty": flt(wo.produced_qty),
			"remaining_qty": max(flt(wo.qty) - flt(wo.produced_qty), 0.0),
			"is_closed": 1 if is_closed else 0,
		},
		"stock": stock_rows,
		"material_requests": material_requests,
		"stock_entries": stock_entries,
		"timeline": timeline,
		"now": now_datetime().strftime("%Y-%m-%d %H:%M:%S"),
		"suggested_finished_at": _suggested_finished_at(
			[(p["item_code"], p["source_warehouse"]) for p in req_pairs]
		),
	}


def _safe_jc_finished_at(workstations, target_end, total_needed_mins, exclude_wo):
	"""Step back before conflicting Job Card actual or scheduled windows so batch completion never fails on overlap."""
	ws_list = list({w for w in workstations if w})
	cursor = get_datetime(target_end)
	if not ws_list:
		return cursor

	horizon = add_to_date(cursor, days=2)
	busy = frappe.db.sql(
		"""
		SELECT l.from_time, l.to_time
		FROM `tabJob Card Time Log` l
		JOIN `tabJob Card` j ON j.name = l.parent
		WHERE j.docstatus < 2 AND j.work_order != %(wo)s AND j.workstation IN %(ws)s
		  AND l.from_time IS NOT NULL AND l.to_time IS NOT NULL AND l.from_time <= %(horizon)s
		UNION ALL
		SELECT s.from_time, s.to_time
		FROM `tabJob Card Scheduled Time` s
		JOIN `tabJob Card` j ON j.name = s.parent
		WHERE j.docstatus = 0 AND IFNULL(j.total_time_in_mins, 0) = 0
		  AND j.work_order != %(wo)s AND j.workstation IN %(ws)s
		  AND s.from_time IS NOT NULL AND s.to_time IS NOT NULL AND s.from_time <= %(horizon)s
		""",
		{"wo": exclude_wo, "ws": ws_list, "horizon": horizon},
		as_dict=True,
	)
	if not busy:
		return cursor

	intervals = sorted(
		((get_datetime(b.from_time), get_datetime(b.to_time)) for b in busy),
		key=lambda x: x[1],
		reverse=True,
	)
	span_mins = max(flt(total_needed_mins), 1.0)
	for _ in range(len(intervals) + 2):
		window_start = add_to_date(cursor, minutes=-span_mins)
		conflict = next((iv for iv in intervals if iv[0] < cursor and iv[1] > window_start), None)
		if not conflict:
			break
		cursor = conflict[0]
	return cursor


@frappe.whitelist(methods=["POST"])
def complete_manufacturing(work_order, payload):
	"""Atomically submit Job Cards (optional time/employees) and post Manufacture Stock Entry."""
	frappe.has_permission("Work Order", "write", work_order, throw=True)
	frappe.has_permission("Stock Entry", "create", throw=True)
	frappe.has_permission("Stock Entry", "submit", throw=True)

	data = frappe._dict(json.loads(payload) if isinstance(payload, str) else payload)
	wo = frappe.get_doc("Work Order", work_order)
	wo.check_permission("write")
	if wo.docstatus == 2 or wo.status in ("Completed", "Stopped", "Closed", "Cancelled"):
		frappe.throw(_("Work Order {0} cannot be manufactured in status {1}.").format(wo.name, wo.status))

	produced_qty = flt(data.get("produced_qty"))
	if produced_qty <= 0:
		frappe.throw(_("Produced Quantity must be greater than zero."))

	requested_dt = get_datetime(data.get("finished_at") or now_datetime())
	fg_warehouse = data.get("fg_warehouse") or _default_warehouse(
		wo.company,
		wo.fg_warehouse or frappe.db.get_single_value("Manufacturing Settings", "default_fg_warehouse"),
		("Finished Goods", "Stores"),
	)
	if not fg_warehouse:
		frappe.throw(_("Select a Finished Goods warehouse."))

	materials = [frappe._dict(m) for m in (data.get("materials") or []) if m.get("item_code") and flt(m.get("qty")) > 0]
	default_stores = _default_warehouse(wo.company, wo.source_warehouse, ("Stores", "Raw Material"))
	effective_skip = cint(data.get("skip_transfer")) if wo.docstatus == 0 and data.get("skip_transfer") is not None else cint(wo.skip_transfer)
	finished_at = _resolve_completion_datetime(requested_dt, materials, default_stores, effective_skip, wo)
	adjusted_finished_at = finished_at.strftime("%Y-%m-%d %H:%M:%S") if finished_at != requested_dt else None

	sp = "armo_mfg_" + frappe.generate_hash(length=8)
	frappe.db.savepoint(sp)
	try:
		# 1. Submit Work Order if still Draft (creates Job Cards if BOM has operations)
		if wo.docstatus == 0:
			frappe.has_permission("Work Order", "submit", wo.name, throw=True)
			if "skip_transfer" in data and data.get("skip_transfer") is not None:
				wo.skip_transfer = cint(data.get("skip_transfer"))
			if fg_warehouse and not wo.fg_warehouse:
				wo.fg_warehouse = fg_warehouse
			if default_stores and not wo.source_warehouse:
				wo.source_warehouse = default_stores
			if not wo.skip_transfer and not wo.wip_warehouse:
				wo.wip_warehouse = qjc._fallback_wip(wo.name, wo.company)
			wo.save()
			wo.submit()
			wo.reload()

		transfer_entry_name = None
		wip_consume_alloc = []
		# 2. If WIP mode (skip_transfer == 0), transfer up to pending BOM qty into WIP and draw extra/over-BOM qty from source warehouse
		if not cint(wo.skip_transfer) and materials:
			wip_wh = wo.wip_warehouse or qjc._fallback_wip(wo.name, wo.company)
			if not wip_wh:
				frappe.throw(_("A Work In Progress warehouse is required when Skip Transfer is disabled."))

			# Calculate net remaining transferred qty already sitting in WIP & pending BOM transfer capacity
			already_transferred = defaultdict(float)
			pending_bom_transfer = defaultdict(float)
			for r in wo.get("required_items") or []:
				already_transferred[r.item_code] += max(flt(r.transferred_qty) - flt(r.consumed_qty), 0.0)
				pending_bom_transfer[r.item_code] += max(flt(r.required_qty) - flt(r.transferred_qty), 0.0)

			transfer_rows = []
			for m in materials:
				src_wh = m.get("source_warehouse") or default_stores
				if not src_wh:
					frappe.throw(_("Select a source warehouse for {0}.").format(m.item_code))
				qty_needed = flt(m.qty)
				if src_wh == wip_wh:
					wip_consume_alloc.append((m, wip_wh, qty_needed, 0.0, src_wh))
					continue
				used_from_wip = min(already_transferred[m.item_code], qty_needed)
				already_transferred[m.item_code] -= used_from_wip
				rem_after_wip = qty_needed - used_from_wip

				to_transfer = min(rem_after_wip, pending_bom_transfer[m.item_code])
				pending_bom_transfer[m.item_code] -= to_transfer
				direct_excess = max(rem_after_wip - to_transfer, 0.0)

				if to_transfer > 1e-6:
					item_stock_uom = frappe.get_cached_value("Item", m.item_code, "stock_uom")
					transfer_rows.append(
						{
							"item_code": m.item_code,
							"qty": to_transfer,
							"s_warehouse": src_wh,
							"t_warehouse": wip_wh,
							"uom": m.get("uom") or item_stock_uom,
							"stock_uom": item_stock_uom,
							"conversion_factor": flt(m.get("conversion_factor") or 1),
						}
					)
				wip_consume_alloc.append((m, wip_wh, used_from_wip + to_transfer, direct_excess, src_wh))

			if transfer_rows:
				te = frappe.new_doc("Stock Entry")
				te.purpose = "Material Transfer for Manufacture"
				te.set_stock_entry_type()
				te.company = wo.company
				te.work_order = wo.name
				te.from_bom = 1
				te.bom_no = wo.bom_no
				te.fg_completed_qty = produced_qty
				te.posting_date = getdate(finished_at)
				te.posting_time = get_time(finished_at)
				te.set_posting_time = 1
				for tr in transfer_rows:
					te.append("items", tr)
				te.set_missing_values()
				te.insert()
				te.submit()
				transfer_entry_name = te.name
				wo.reload()

		# 3. Fill & submit open Job Cards (for partial batches, split remaining qty into a follow-up Job Card so ERPNext doesn't book unproduced qty as Process Loss)
		jc_submitted = 0
		open_cards = qjc._open_cards(wo.name)
		remaining_before = max(flt(wo.qty) - flt(wo.produced_qty), 0.0)
		is_final_batch = produced_qty >= (remaining_before - 1e-6)
		if open_cards:
			ws_payload = []
			input_ws = { (w.get("workstation") or ""): w for w in (data.get("workstations") or []) }
			by_ws = defaultdict(list)
			for c in open_cards:
				by_ws[c.workstation or ""].append(c)

			for ws_name, cards in by_ws.items():
				inp = input_ws.get(ws_name) or {}
				mins = flt(inp.get("total_minutes"))
				if mins <= 0 and not all(c.has_time for c in cards):
					# Fall back to planned minutes scaled for produced_qty if user entered zero/omitted
					ratio = (produced_qty / flt(wo.qty)) if flt(wo.qty) > 0 else 1.0
					mins = sum(flt(c.planned_minutes) * ratio for c in cards)
					if mins <= 0:
						mins = float(len(cards))  # minimal 1 min/card fallback when BOM operation has 0 planned time
				ws_payload.append(
					{
						"workstation": ws_name,
						"total_minutes": mins,
						"employees": inp.get("employees") or [],
						"completed_qty": produced_qty,
						"overrides": inp.get("overrides") or {},
						"skip": cint(inp.get("skip")),
					}
				)

			# Split partial batch off open Job Cards before apply_quick_entry so process_loss_qty stays 0
			pending_splits = []
			cards_to_submit = [
				c["name"]
				for c in open_cards
				if not cint((input_ws.get(c.get("workstation") or "") or {}).get("skip"))
			]
			if not is_final_batch and cards_to_submit:
				for cname in cards_to_submit:
					jc_doc = frappe.get_doc("Job Card", cname)
					rem_after = flt(jc_doc.for_quantity) - produced_qty
					if rem_after > 1e-6 and flt(jc_doc.total_completed_qty) == 0:
						pending_splits.append((jc_doc.as_dict(), rem_after))
						jc_doc.for_quantity = produced_qty
						jc_doc.save(ignore_permissions=True)

			# Clear tentative scheduled windows on cards being updated so sibling operations never self-collide
			if cards_to_submit:
				frappe.db.delete("Job Card Scheduled Time", {"parent": ("in", cards_to_submit)})

			total_needed = sum(flt(w["total_minutes"]) for w in ws_payload if not w["skip"])
			jc_target_end = min(finished_at, now_datetime())
			jc_finished_at = _safe_jc_finished_at(
				[w["workstation"] for w in ws_payload if not w["skip"]],
				jc_target_end,
				total_needed,
				wo.name,
			)
			jc_res = qjc.apply_quick_entry(
				wo.name,
				{
					"finished_at": str(jc_finished_at),
					"submit": 1,
					"workstations": ws_payload,
				},
			)
			if jc_res.get("failed"):
				errors = "; ".join(
					f"{r['job_card']}: {r['message']}" for r in jc_res.get("results") or [] if r.get("status") == "Failed"
				)
				frappe.throw(_("Could not submit Job Cards: {0}").format(errors))

			for orig_dict, rem_after in pending_splits:
				rem_jc = frappe.new_doc("Job Card")
				for field in (
					"work_order",
					"bom_no",
					"company",
					"production_item",
					"operation",
					"operation_id",
					"workstation",
					"workstation_type",
					"wip_warehouse",
					"project",
					"sequence_id",
					"hour_rate",
				):
					if orig_dict.get(field) is not None:
						rem_jc.set(field, orig_dict.get(field))
				rem_jc.for_quantity = rem_after
				rem_jc.status = "Open"
				rem_jc.insert(ignore_permissions=True)

			jc_submitted = jc_res.get("submitted") or 0
			wo.reload()

		# 4. Build & submit single Manufacture Stock Entry with user's exact actual materials
		se = frappe.new_doc("Stock Entry")
		se.purpose = "Manufacture"
		se.set_stock_entry_type()
		se.company = wo.company
		se.work_order = wo.name
		se.from_bom = 1
		se.use_multi_level_bom = wo.use_multi_level_bom
		se.bom_no = wo.bom_no
		se.fg_completed_qty = produced_qty
		se.to_warehouse = fg_warehouse
		se.posting_date = getdate(finished_at)
		se.posting_time = get_time(finished_at)
		se.set_posting_time = 1
		se.get_items()

		# Preserve finished goods & scrap rows generated by ERPNext, replace raw material rows with actuals
		kept_items = []
		for d in se.items:
			if d.is_finished_item or d.is_scrap_item:
				row = d.as_dict()
				for k in (
					"name",
					"idx",
					"owner",
					"creation",
					"modified",
					"modified_by",
					"parent",
					"parenttype",
					"parentfield",
					"docstatus",
				):
					row.pop(k, None)
				kept_items.append(row)

		if not any(r.get("is_finished_item") for r in kept_items):
			fg_uom = frappe.get_cached_value("Item", wo.production_item, "stock_uom") or wo.stock_uom
			kept_items.append(
				{
					"item_code": wo.production_item,
					"qty": produced_qty,
					"t_warehouse": fg_warehouse,
					"s_warehouse": None,
					"uom": fg_uom,
					"stock_uom": fg_uom,
					"conversion_factor": 1,
					"is_finished_item": 1,
					"bom_no": wo.bom_no,
				}
			)

		se.set("items", [])

		if not cint(wo.skip_transfer) and wip_consume_alloc:
			for m, wip_wh, wip_qty, direct_excess, src_wh in wip_consume_alloc:
				stock_uom = frappe.get_cached_value("Item", m.item_code, "stock_uom")
				uom = m.get("uom") or stock_uom
				cf = flt(m.get("conversion_factor") or 1)
				if wip_qty > 1e-6:
					se.append(
						"items",
						{
							"item_code": m.item_code,
							"qty": wip_qty,
							"s_warehouse": wip_wh,
							"t_warehouse": None,
							"uom": uom,
							"stock_uom": stock_uom,
							"conversion_factor": cf,
						},
					)
				if direct_excess > 1e-6:
					se.append(
						"items",
						{
							"item_code": m.item_code,
							"qty": direct_excess,
							"s_warehouse": src_wh,
							"t_warehouse": None,
							"uom": uom,
							"stock_uom": stock_uom,
							"conversion_factor": cf,
						},
					)
		else:
			for m in materials:
				src_wh = m.get("source_warehouse") or default_stores
				if not src_wh:
					frappe.throw(_("Select a source warehouse for {0}.").format(m.item_code))
				stock_uom = frappe.get_cached_value("Item", m.item_code, "stock_uom")
				se.append(
					"items",
					{
						"item_code": m.item_code,
						"qty": flt(m.qty),
						"s_warehouse": src_wh,
						"t_warehouse": None,
						"uom": m.get("uom") or stock_uom,
						"stock_uom": stock_uom,
						"conversion_factor": flt(m.get("conversion_factor") or 1),
					},
				)

		for row in kept_items:
			if row.get("is_finished_item"):
				row["s_warehouse"] = None
				row["t_warehouse"] = fg_warehouse
				row["qty"] = produced_qty
				row["transfer_qty"] = flt(produced_qty) * flt(row.get("conversion_factor") or 1)
				row["is_finished_item"] = 1
			se.append("items", row)

		se.set_missing_values()
		se.calculate_rate_and_amount()
		se.insert()
		se.submit()

		# Clear saved in-progress draft once this batch has been posted
		if frappe.db.has_column("Work Order", "armo_production_draft"):
			frappe.db.set_value("Work Order", wo.name, "armo_production_draft", None, update_modified=False)

		wo.reload()
		return {
			"work_order": wo.name,
			"work_order_status": wo.status,
			"produced_qty": flt(wo.produced_qty),
			"qty": flt(wo.qty),
			"stock_entry": se.name,
			"transfer_entry": transfer_entry_name,
			"job_cards_submitted": jc_submitted,
			"adjusted_finished_at": adjusted_finished_at,
		}
	except Exception:
		frappe.db.rollback(save_point=sp)
		raise
