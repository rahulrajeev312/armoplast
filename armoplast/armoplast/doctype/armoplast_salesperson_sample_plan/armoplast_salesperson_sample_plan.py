import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate


class ArmoplastSalespersonSamplePlan(Document):
	def validate(self):
		if self.from_date and self.to_date and getdate(self.to_date) < getdate(self.from_date):
			frappe.throw(_("To Date cannot be before From Date."))
		if self.enabled and self.sales_person and self.company and self.from_date and self.to_date:
			overlap = frappe.db.sql(
				"""
				SELECT name FROM `tabArmoplast Salesperson Sample Plan`
				WHERE name != %s AND enabled = 1
				  AND sales_person = %s AND company = %s
				  AND from_date <= %s AND to_date >= %s
				LIMIT 1
				""",
				(self.name or "", self.sales_person, self.company, self.to_date, self.from_date),
			)
			if overlap:
				frappe.throw(
					_("Overlapping active Sample Plan {0} already exists for {1} ({2}).").format(
						overlap[0][0], self.sales_person, self.company
					)
				)
