"""Standard-form integrations: Opportunity connections + source banners on Quotation/Item/BOM."""

import frappe
from frappe import _


def opportunity_dashboard(data):
	data = data or {}
	data.setdefault("transactions", []).append({"label": _("Armoplast"), "items": ["Armoplast Estimation"]})
	return data


@frappe.whitelist()
def get_source_info(doctype, name):
	"""Small, permission-checked payload for the 'created from estimation' banner."""
	if doctype not in ("Quotation", "Item", "BOM"):
		return None
	frappe.has_permission(doctype, "read", name, throw=True)
	est = frappe.db.get_value(doctype, name, "armo_source_estimation")
	if not est or not frappe.has_permission("Armoplast Estimation", "read", est):
		return None
	row = frappe.db.get_value("Armoplast Estimation", est, ["name", "revision", "status", "opportunity", "customer_name"], as_dict=True)
	latest = row.name
	guard = 0
	while guard < 50:
		nxt = frappe.db.get_value("Armoplast Estimation", {"previous_revision": latest}, "name")
		if not nxt:
			break
		latest, guard = nxt, guard + 1
	row.latest = latest if latest != row.name else None
	return row
