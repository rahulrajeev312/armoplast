import frappe
from frappe.model.document import Document


class ArmoplastSampleRequest(Document):
	def validate(self):
		from armoplast.samples import billing, plan, production, source

		source.validate_sample_source(self)
		production.recalculate_sample_costs(self)
		billing.sync_billing_fields(self)
		plan.evaluate_for_doc(self)

	def before_submit(self):
		from armoplast.samples import plan

		plan.enforce_before_submit(self)

	def on_submit(self):
		from armoplast.samples import billing, source

		if self.production_status in (None, "", "Not Started"):
			self.db_set("production_status", "Approved / Queued", update_modified=False)
		source.sync_source_sample_totals(self)
		billing.recheck_linked_orders_for_sample(self)

	def on_update_after_submit(self):
		from armoplast.samples import billing, production, source

		production.recalculate_sample_costs(self)
		billing.sync_billing_fields(self)
		self.db_set(
			{
				"inhouse_cost": self.inhouse_cost,
				"outsource_cost": self.outsource_cost,
				"hours_spent": self.hours_spent,
				"estimated_material_cost": self.estimated_material_cost,
				"estimated_labour_cost": self.estimated_labour_cost,
				"estimated_total_cost": self.estimated_total_cost,
				"actual_labour_cost": self.actual_labour_cost,
				"actual_total_cost": self.actual_total_cost,
				"customer_charge_amount": self.customer_charge_amount,
				"credited_amount": self.credited_amount,
				"billing_status": self.billing_status,
			},
			update_modified=False,
		)
		source.sync_source_sample_totals(self)
		billing.recheck_linked_orders_for_sample(self)

	def on_cancel(self):
		from armoplast.samples import billing, source

		self.db_set("production_status", "Cancelled", update_modified=False)
		self.db_set("billing_status", "Cancelled", update_modified=False)
		source.sync_source_sample_totals(self)
		billing.recheck_linked_orders_for_sample(self)
