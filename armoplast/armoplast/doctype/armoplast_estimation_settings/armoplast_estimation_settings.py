# Copyright (c) 2026, Armoplast and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import flt


class ArmoplastEstimationSettings(Document):
	def validate(self):
		if self.inhouse_workstation and flt(self.inhouse_hour_rate) == 0 and self.has_value_changed("inhouse_workstation"):
			existing = flt(frappe.db.get_value("Workstation", self.inhouse_workstation, "hour_rate"))
			if existing > 0:
				self.inhouse_hour_rate = existing
		if self.outsource_workstation and flt(self.outsource_hour_rate) == 0 and self.has_value_changed("outsource_workstation"):
			existing = flt(frappe.db.get_value("Workstation", self.outsource_workstation, "hour_rate"))
			if existing > 0:
				self.outsource_hour_rate = existing

	def on_update(self):
		if getattr(self.flags, "skip_ws_sync", False):
			return
		_sync_workstation_rate(self.inhouse_workstation, self.inhouse_hour_rate)
		_sync_workstation_rate(self.outsource_workstation, self.outsource_hour_rate)
		frappe.clear_document_cache("Armoplast Estimation Settings", "Armoplast Estimation Settings")


def _sync_workstation_rate(ws_name, hour_rate):
	if not ws_name or not frappe.db.exists("Workstation", ws_name):
		return
	rate = max(flt(hour_rate), 0.0)
	ws = frappe.get_doc("Workstation", ws_name)
	if (
		abs(flt(ws.hour_rate) - rate) < 1e-6
		and abs(flt(ws.hour_rate_labour) - rate) < 1e-6
		and flt(ws.hour_rate_electricity) == 0
		and flt(ws.hour_rate_consumable) == 0
		and flt(ws.hour_rate_rent) == 0
	):
		return
	ws.hour_rate_labour = rate
	ws.hour_rate_electricity = 0.0
	ws.hour_rate_consumable = 0.0
	ws.hour_rate_rent = 0.0
	ws.flags.ignore_permissions = True
	ws.save()
