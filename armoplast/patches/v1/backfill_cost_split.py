import frappe

from armoplast.estimation import costing, service


def execute():
	"""Fill the cost split (materials / operations / other) and markup on estimations saved before they existed.

	Uses each line's stored cost snapshot only – no rates are refreshed and locked estimations are not edited
	through the document API (values are written with db_set)."""
	precision = service.currency_precision()
	fields = ("total_material_cost", "total_operation_cost", "total_other_cost", "total_estimated_cost", "markup_percent")
	for name in frappe.get_all("Armoplast Estimation", pluck="name"):
		doc = frappe.get_doc("Armoplast Estimation", name)
		costing.compute_totals(doc, precision)
		for f in fields:
			doc.db_set(f, doc.get(f), update_modified=False)
