"""Keep the exact estimated BOM through Quotation -> Sales Order -> Work Order.

* Quotation Item.armo_bom_no / armo_line_id map to Sales Order Item by identical fieldname
  (standard get_mapped_doc behaviour).
* Sales Order Item.bom_no (a standard field, also used by Production Plan) is pinned to that BOM.
* A Work Order raised against such a Sales Order line must use that BOM – otherwise it is blocked.
"""

import frappe
from frappe import _


def pin_sales_order_boms(doc, method=None):
	if doc.docstatus != 0:
		return
	changed = []
	for row in doc.get("items") or []:
		intended = row.get("armo_bom_no")
		if not intended and row.get("quotation_item"):
			intended = frappe.db.get_value("Quotation Item", row.quotation_item, "armo_bom_no")
			if intended:
				row.armo_bom_no = intended
				row.armo_line_id = row.armo_line_id or frappe.db.get_value("Quotation Item", row.quotation_item, "armo_line_id")
		if intended and row.bom_no != intended:
			row.bom_no = intended
			changed.append(row.idx)
	if changed and not doc.is_new():
		frappe.msgprint(
			_("Rows {0}: BOM reset to the BOM from the source estimation").format(", ".join(map(str, changed))),
			indicator="orange",
			alert=True,
		)


def intended_bom_for_so_item(sales_order_item):
	if not sales_order_item:
		return None
	return frappe.db.get_value("Sales Order Item", sales_order_item, "armo_bom_no")


def validate_work_order_bom(doc, method=None):
	intended = intended_bom_for_so_item(doc.get("sales_order_item"))
	if intended and doc.bom_no != intended:
		frappe.throw(
			_("Work Order for Sales Order line {0} must use BOM {1} (the BOM quoted for this exact product). Selected: {2}.").format(
				doc.sales_order_item, frappe.bold(intended), doc.bom_no or "-"
			),
			title=_("Wrong BOM for estimated product"),
		)
	if not intended and doc.production_item and frappe.db.get_value("Item", doc.production_item, "armo_source_estimation"):
		active = frappe.db.count("BOM", {"item": doc.production_item, "is_active": 1, "docstatus": 1})
		if active > 1 and not doc.get("sales_order"):
			frappe.msgprint(
				_("{0} has {1} active BOMs from estimation revisions. Raise the Work Order from its Sales Order line so the quoted BOM is used.").format(
					doc.production_item, active
				),
				indicator="orange",
				title=_("Check BOM"),
			)
