import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from armoplast.setup.install import custom_field_definitions


def execute():
	"""Quotations submitted before the 'Submitted On' stamp existed: use their last-modified time as the best estimate.

	Patches run before after_migrate creates custom fields, so make sure the field exists first."""
	create_custom_fields({"Quotation": custom_field_definitions()["Quotation"]}, update=True)
	frappe.db.sql(
		"update `tabQuotation` set armo_submitted_on = modified where docstatus in (1, 2) and armo_submitted_on is null"
	)
