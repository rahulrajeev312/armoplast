"""Override of the standard SO -> "Work Order" dialog data source.

ERPNext's `get_work_order_items` prefills `get_default_bom(item)` and ignores the row's BOM.
For rows that came from an Armoplast estimation we return the quoted BOM instead; every
other row is returned unchanged.  Registered via `override_whitelisted_methods`.
"""

import frappe
from erpnext.selling.doctype.sales_order.sales_order import get_work_order_items as _standard


@frappe.whitelist()
def get_work_order_items(sales_order, for_raw_material_request=0):
	items = _standard(sales_order, for_raw_material_request)
	if not items:
		return items
	pinned = dict(
		frappe.get_all(
			"Sales Order Item",
			filters={"parent": sales_order, "armo_bom_no": ["is", "set"]},
			fields=["name", "armo_bom_no"],
			as_list=True,
		)
	)
	for i in items:
		bom = pinned.get(i.get("sales_order_item"))
		if bom:
			i["bom"] = bom
	return items
