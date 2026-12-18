"""Set the standard target margin on existing sites without changing saved estimations."""

import frappe

from armoplast.estimation.settings import DEFAULT_TARGET_MARGIN, SETTINGS


def execute():
	# Fresh installs receive their defaults from ensure_settings_defaults; don't create a partial Single.
	if not frappe.db.sql("select 1 from `tabSingles` where doctype=%s limit 1", (SETTINGS,)):
		return
	# A migration runs only once; managers can configure a different default afterward.
	frappe.db.set_single_value(SETTINGS, "default_target_margin", DEFAULT_TARGET_MARGIN)
	frappe.clear_document_cache(SETTINGS, SETTINGS)
