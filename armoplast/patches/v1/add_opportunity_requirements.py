import frappe


def execute():
	"""Opportunity Product Requirements: new child doctype, Opportunity tab and settings default."""
	frappe.reload_doc("armoplast", "doctype", "armoplast_opportunity_requirement")
	frappe.reload_doc("armoplast", "doctype", "armoplast_estimate_product")
	from armoplast.setup.install import after_migrate

	after_migrate()
