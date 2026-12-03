# Copyright (c) 2026, Armoplast and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from armoplast.estimation import service


class ArmoplastEstimation(Document):
	def validate(self):
		if not self.is_new() and not self.flags.armo_generating:
			stored = frappe.db.get_value(self.doctype, self.name, "status")
			if stored in service.LOCKED_STATUSES:
				frappe.throw(_("Estimation {0} is {1} and locked. Use New Revision to change it.").format(self.name, stored))
		if self.flags.armo_generating:
			return  # generation already prepared and validated this document
		service.apply_opportunity_context(self)
		self.flags.armo_messages = service.prepare(self)
		service.check_overrides(self)
		if self.status not in service.LOCKED_STATUSES:
			self.status = "Ready" if self.products and all(p.line_status == "Ready" for p in self.products) else "Draft"
		self.issues_count = sum(1 for p in self.products if p.line_status in ("Incomplete", "Needs Revision"))

	def on_update(self):
		from armoplast.estimation.audit import log_event

		for event, line_id, details in self.flags.pop("armo_audit_events", None) or []:
			log_event(event, self.name, details, line_id=line_id)
		service.link_uploaded_files(self)
		from armoplast.estimation.requirements import sync_status

		sync_status(self)

	def on_trash(self):
		if self.quotation or self.status in service.LOCKED_STATUSES:
			frappe.throw(_("Generated estimations cannot be deleted – they are the source of Items, BOMs and a Quotation"))
