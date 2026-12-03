import frappe


def execute():
	"""External Services: new custom fields (BOM Item / Purchase Order Item) and settings defaults."""
	frappe.reload_doc("armoplast", "doctype", "armoplast_estimate_service")
	from armoplast.setup.install import after_migrate

	after_migrate()
