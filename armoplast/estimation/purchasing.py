"""Draft supplier Purchase Orders for the external services of a won estimation.

A Sales Order raised from an Armoplast Quotation knows its estimation (``armo_source_estimation``)
and each line's ``armo_line_id``.  For every such line, each External Service of that estimate line
becomes a Purchase Order Item for the named supplier; one draft PO per supplier.

* Draft only – a buyer reviews and submits.
* Idempotent – a service already ordered for a Sales Order line (non-cancelled PO item) is skipped.
* Quantity = service batch qty x ordered stock qty / BOM output qty, in the service UOM.
"""

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate, nowdate

from armoplast.estimation import service as estimation_service
from armoplast.estimation.settings import get_settings


def _service_key(estimation, line_id, sv):
	return f"{estimation}:{line_id}:{sv.item_code}:{sv.supplier}"


def plan(sales_order):
	"""Pending supplier lines for a Sales Order: [{supplier, items:[...]}] (no DB writes)."""
	so = frappe.get_doc("Sales Order", sales_order) if isinstance(sales_order, str) else sales_order
	estimation = so.get("armo_source_estimation")
	if not estimation or not frappe.db.exists("Armoplast Estimation", estimation):
		return []
	est = frappe.get_doc("Armoplast Estimation", estimation)
	bom_qty = {p.line_id: flt(p.bom_qty) or 1 for p in est.products}
	groups = {}
	for row in so.items:
		if not row.get("armo_line_id"):
			continue
		for sv in estimation_service.rows_for(est, "services", row.armo_line_id):
			if not sv.supplier or flt(sv.batch_qty) <= 0:
				continue
			key = _service_key(estimation, row.armo_line_id, sv)
			if frappe.db.exists("Purchase Order Item", {"sales_order_item": row.name, "armo_service_row": key, "docstatus": ["<", 2]}):
				continue
			stock_qty = flt(row.stock_qty) or flt(row.qty)
			qty_stock = flt(sv.batch_qty) * stock_qty / bom_qty.get(row.armo_line_id, 1)
			cf = flt(sv.conversion_factor) or 1
			lead = int(sv.lead_time_days or 0)
			delivery = getdate(row.delivery_date or so.delivery_date or nowdate())
			groups.setdefault(sv.supplier, []).append({
				"item_code": sv.item_code,
				"qty": qty_stock / cf if cf else qty_stock,
				"uom": sv.uom,
				"conversion_factor": cf,
				"rate": flt(sv.rate),
				"description": sv.description,
				"schedule_date": max(getdate(add_days(delivery, -lead)), getdate(nowdate())),
				"sales_order": so.name,
				"sales_order_item": row.name,
				"armo_source_estimation": estimation,
				"armo_line_id": row.armo_line_id,
				"armo_service_row": key,
			})
	return [{"supplier": s, "items": items} for s, items in groups.items()]


@frappe.whitelist()
def create_supplier_pos(sales_order):
	"""Create one draft Purchase Order per supplier for the not-yet-ordered services. Returns the PO names."""
	frappe.has_permission("Sales Order", "read", sales_order, throw=True)
	frappe.has_permission("Purchase Order", "create", throw=True)
	so = frappe.get_doc("Sales Order", sales_order)
	if so.docstatus == 2:
		frappe.throw(_("Sales Order {0} is cancelled").format(so.name))
	created = []
	for group in plan(so):
		po = frappe.new_doc("Purchase Order")
		po.update({"supplier": group["supplier"], "company": so.company,
			"schedule_date": min(i["schedule_date"] for i in group["items"])})
		for item in group["items"]:
			po.append("items", item)
		po.set_missing_values()
		po.insert()
		created.append(po.name)
	if created:
		from armoplast.estimation.audit import log_event

		log_event("Supplier POs Created", so.get("armo_source_estimation"), {"sales_order": so.name, "purchase_orders": created},
			reference_doctype="Sales Order", reference_name=so.name)
	return created


def on_sales_order_submit(doc, method=None):
	"""Optional automation (settings.auto_create_supplier_po): draft POs the moment the Sales Order is submitted."""
	if not doc.get("armo_source_estimation") or not get_settings().auto_create_supplier_po:
		return
	try:
		names = create_supplier_pos(doc.name)
		if names:
			frappe.msgprint(_("Draft supplier Purchase Orders created: {0}").format(", ".join(names)), alert=True)
	except Exception:
		frappe.log_error(title="Armoplast supplier PO auto-create failed")
		frappe.msgprint(_("Could not auto-create supplier Purchase Orders – use Create ▸ Supplier POs"), indicator="orange", alert=True)


@frappe.whitelist()
def pending_supplier_po_count(sales_order):
	frappe.has_permission("Sales Order", "read", sales_order, throw=True)
	return sum(len(g["items"]) for g in plan(sales_order))
