"""Overrides for standard Sales Order -> Work Order creation flow.

1. `get_work_order_items`: prefills each estimated line's quoted BOM (`armo_bom_no`) and exposes
   the Sales Order line/header `delivery_date` for schedule prefilling.
2. `make_work_orders`: accepts Planned Start Date, Planned End Date, Expected Delivery Date,
   `skip_transfer` (default Direct `Stores -> Finished Goods`), `source_warehouse`, and optional
   auto-submit (`submit_work_order`).
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate
from erpnext.selling.doctype.sales_order.sales_order import get_work_order_items as _standard_items


@frappe.whitelist()
def get_work_order_items(sales_order, for_raw_material_request=0):
	items = _standard_items(sales_order, for_raw_material_request)
	if not items:
		return items

	so_delivery_date = frappe.db.get_value("Sales Order", sales_order, "delivery_date")
	so_rows = {
		r.name: r
		for r in frappe.get_all(
			"Sales Order Item",
			filters={"parent": sales_order},
			fields=["name", "armo_bom_no", "delivery_date"],
		)
	}
	for i in items:
		row = so_rows.get(i.get("sales_order_item")) or {}
		if row.get("armo_bom_no"):
			i["bom"] = row["armo_bom_no"]
		del_date = row.get("delivery_date") or so_delivery_date
		if del_date:
			i["sales_order_delivery_date"] = str(del_date)
			i["expected_delivery_date"] = str(del_date)
	return items


def _default_warehouse(company, warehouse_name):
	return (
		frappe.db.get_value(
			"Warehouse",
			{"company": company, "warehouse_name": warehouse_name, "is_group": 0, "disabled": 0},
			"name",
		)
		or frappe.db.get_value("Warehouse", {"company": company, "is_group": 0, "disabled": 0}, "name")
	)


@frappe.whitelist()
def make_work_orders(
	items,
	sales_order,
	company,
	project=None,
	planned_start_date=None,
	planned_end_date=None,
	expected_delivery_date=None,
	skip_transfer=1,
	source_warehouse=None,
	wip_warehouse=None,
	submit_work_order=0,
):
	"""Create Work Orders from a Sales Order with planned schedule dates and direct-manufacture support."""
	frappe.has_permission("Sales Order", "read", sales_order, throw=True)
	frappe.has_permission("Work Order", "create", throw=True)
	if cint(submit_work_order):
		frappe.has_permission("Work Order", "submit", throw=True)

	parsed = json.loads(items) if isinstance(items, str) else items
	rows = parsed.get("items") if isinstance(parsed, dict) else parsed
	if not rows:
		frappe.throw(_("Select at least one item to create a Work Order."))

	so = frappe.db.get_value("Sales Order", sales_order, ["delivery_date", "project"], as_dict=True) or {}
	so_item_dates = dict(
		frappe.get_all("Sales Order Item", filters={"parent": sales_order}, fields=["name", "delivery_date"], as_list=True)
	)
	default_fg = frappe.db.get_single_value("Manufacturing Settings", "default_fg_warehouse")
	default_wip = wip_warehouse or frappe.db.get_single_value("Manufacturing Settings", "default_wip_warehouse") or _default_warehouse(company, "Work In Progress")
	default_stores = source_warehouse or _default_warehouse(company, "Stores")

	out = []
	for i in rows:
		if not i.get("bom"):
			frappe.throw(_("Please select BOM against item {0}").format(i.get("item_code")))
		if not flt(i.get("pending_qty")):
			frappe.throw(_("Please select Qty against item {0}").format(i.get("item_code")))

		start_dt = i.get("planned_start_date") or planned_start_date
		end_dt = i.get("planned_end_date") or planned_end_date
		if start_dt and end_dt and get_datetime(end_dt) < get_datetime(start_dt):
			frappe.throw(_("{0}: Planned End Date cannot be before Planned Start Date.").format(i.get("item_code")))

		so_item = i.get("sales_order_item")
		exp_dt = i.get("expected_delivery_date") or expected_delivery_date or so_item_dates.get(so_item) or so.get("delivery_date")
		wo_skip = cint(i.get("skip_transfer", skip_transfer))
		wo_source = i.get("source_warehouse") or default_stores
		wo_fg = i.get("warehouse") or default_fg
		wo_wip = None if wo_skip else (i.get("wip_warehouse") or default_wip)

		wo = frappe.get_doc(
			{
				"doctype": "Work Order",
				"production_item": i["item_code"],
				"bom_no": i.get("bom"),
				"qty": flt(i["pending_qty"]),
				"company": company,
				"sales_order": sales_order,
				"sales_order_item": so_item,
				"project": project or so.get("project"),
				"fg_warehouse": wo_fg,
				"source_warehouse": wo_source,
				"wip_warehouse": wo_wip,
				"skip_transfer": wo_skip,
				"description": i.get("description"),
				"planned_start_date": start_dt,
				"planned_end_date": end_dt,
				"expected_delivery_date": getdate(exp_dt) if exp_dt else None,
			}
		)
		wo.insert()
		wo.set_work_order_operations()
		if end_dt:
			wo.planned_end_date = end_dt
		if exp_dt:
			wo.expected_delivery_date = getdate(exp_dt)
		wo.flags.ignore_mandatory = True
		wo.save()

		if cint(submit_work_order) or cint(i.get("submit_work_order")):
			wo.submit()
			if end_dt:
				wo.db_set("planned_end_date", end_dt, update_modified=False)

		out.append(wo.name)

	return out


def compute_sales_order_wo_status(sales_order, exclude_wo=None):
	"""Return 'Work Order Not Created', 'Partially Created', or 'Work Order Created' for a Sales Order."""
	so_docstatus = frappe.db.get_value("Sales Order", sales_order, "docstatus")
	if so_docstatus == 2:
		return ""

	items = frappe.get_all(
		"Sales Order Item",
		filters={"parent": sales_order},
		fields=["name", "item_code", "qty", "armo_bom_no", "bom_no"],
		page_length=0,
	)
	if not items:
		return "Work Order Not Created"

	wo_filters = {"sales_order": sales_order, "docstatus": ("<", 2)}
	if exclude_wo:
		wo_filters["name"] = ("!=", exclude_wo)
	wos = frappe.get_all(
		"Work Order",
		filters=wo_filters,
		fields=["name", "sales_order_item", "production_item", "qty"],
		page_length=0,
	)
	if not wos:
		return "Work Order Not Created"

	by_so_item = {}
	by_item_code = {}
	for w in wos:
		if w.sales_order_item:
			by_so_item[w.sales_order_item] = by_so_item.get(w.sales_order_item, 0.0) + flt(w.qty)
		else:
			by_item_code[w.production_item] = by_item_code.get(w.production_item, 0.0) + flt(w.qty)

	# Determine manufacturable rows (pinned BOM, BOM on line, active default BOM, or existing WO)
	item_codes = list({i.item_code for i in items if i.item_code})
	default_boms = set()
	if item_codes:
		for b in frappe.get_all(
			"BOM",
			filters={"item": ("in", item_codes), "is_active": 1, "docstatus": 1},
			pluck="item",
		):
			default_boms.add(b)

	mfg_rows = [
		i
		for i in items
		if i.get("armo_bom_no")
		or i.get("bom_no")
		or i.item_code in default_boms
		or i.name in by_so_item
		or i.item_code in by_item_code
	]
	if not mfg_rows:
		return "Work Order Created" if wos else "Work Order Not Created"

	all_covered = True
	any_covered = False
	for row in mfg_rows:
		covered = by_so_item.get(row.name, 0.0) + by_item_code.get(row.item_code, 0.0)
		if by_item_code.get(row.item_code, 0.0) > 0:
			# Consume unlinked fallback pool once per matching item row
			by_item_code[row.item_code] = max(by_item_code[row.item_code] - flt(row.qty), 0.0)
		if covered > 1e-6:
			any_covered = True
		if covered + 1e-6 < flt(row.qty):
			all_covered = False

	if all_covered and any_covered:
		return "Work Order Created"
	if any_covered:
		return "Partially Created"
	return "Work Order Not Created"


def sync_sales_order_wo_status(doc, method=None):
	"""Keep Sales Order.armo_wo_status synced when Sales Orders or Work Orders change."""
	if not frappe.db.has_column("Sales Order", "armo_wo_status"):
		return
	if doc.doctype == "Sales Order":
		if doc.docstatus == 2:
			doc.armo_wo_status = ""
			return
		status = "Work Order Not Created" if doc.is_new() else compute_sales_order_wo_status(doc.name)
		if method == "before_validate":
			doc.armo_wo_status = status
		else:
			frappe.db.set_value("Sales Order", doc.name, "armo_wo_status", status, update_modified=False)
	elif doc.doctype == "Work Order" and doc.get("sales_order"):
		exclude = doc.name if method == "on_trash" else None
		status = compute_sales_order_wo_status(doc.sales_order, exclude_wo=exclude)
		frappe.db.set_value("Sales Order", doc.sales_order, "armo_wo_status", status, update_modified=False)


def backfill_sales_order_wo_status():
	"""Populate armo_wo_status for existing Sales Orders during migrate."""
	if not frappe.db.has_column("Sales Order", "armo_wo_status"):
		return
	for so_name in frappe.get_all("Sales Order", filters={"docstatus": ("<", 2)}, pluck="name", page_length=0):
		status = compute_sales_order_wo_status(so_name)
		frappe.db.set_value("Sales Order", so_name, "armo_wo_status", status, update_modified=False)
