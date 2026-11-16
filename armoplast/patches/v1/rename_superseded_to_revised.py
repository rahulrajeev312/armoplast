import frappe


def execute():
	"""Estimation status 'Superseded' was renamed to 'Revised'."""
	frappe.db.sql("update `tabArmoplast Estimation` set status='Revised' where status='Superseded'")
