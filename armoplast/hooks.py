app_name = "armoplast"
app_title = "Armoplast"
app_publisher = "Armoplast"
app_description = "Armoplast Smart Estimation: Opportunity -> Items, BOMs & draft Quotation"
app_email = "ihgclaudepro@gmail.com"
app_license = "mit"

# Standalone app: depends only on standard Frappe + ERPNext
required_apps = ["frappe/erpnext"]

after_install = "armoplast.setup.install.after_install"
after_migrate = "armoplast.setup.install.after_migrate"

# The standard SO "Work Order" dialog prefills get_default_bom(); estimation rows prefill the quoted BOM
override_whitelisted_methods = {
	"erpnext.selling.doctype.sales_order.sales_order.get_work_order_items": "armoplast.overrides.sales_order.get_work_order_items",
	"erpnext.selling.doctype.sales_order.sales_order.make_work_orders": "armoplast.overrides.sales_order.make_work_orders",
}

doc_events = {
	"Quotation": {
		"validate": "armoplast.samples.billing.check_order_margin_coverage",
		"before_submit": "armoplast.samples.billing.check_order_margin_coverage",
		"on_update": "armoplast.samples.source.propagate_pipeline_links",
		"on_submit": [
			"armoplast.estimation.report.stamp_submitted_on",
			"armoplast.samples.source.propagate_pipeline_links",
			"armoplast.samples.billing.check_order_margin_coverage",
		],
		"before_cancel": "armoplast.estimation.generation.block_direct_quotation_cancel",
		"on_cancel": [
			"armoplast.samples.source.propagate_pipeline_links",
			"armoplast.samples.billing.check_order_margin_coverage",
		],
	},
	"Opportunity": {
		"before_validate": "armoplast.estimation.requirements.opportunity_before_validate",
	},
	"Sales Order": {
		"before_validate": [
			"armoplast.estimation.manufacturing.pin_sales_order_boms",
			"armoplast.overrides.sales_order.sync_sales_order_wo_status",
		],
		"validate": "armoplast.samples.billing.check_order_margin_coverage",
		"before_submit": "armoplast.samples.billing.check_order_margin_coverage",
		"on_update": "armoplast.samples.source.propagate_pipeline_links",
		"on_submit": [
			"armoplast.estimation.purchasing.on_sales_order_submit",
			"armoplast.overrides.sales_order.sync_sales_order_wo_status",
			"armoplast.samples.source.propagate_pipeline_links",
			"armoplast.samples.billing.check_order_margin_coverage",
		],
		"on_cancel": [
			"armoplast.overrides.sales_order.sync_sales_order_wo_status",
			"armoplast.samples.source.propagate_pipeline_links",
			"armoplast.samples.billing.check_order_margin_coverage",
		],
	},
	"Work Order": {
		"validate": "armoplast.estimation.manufacturing.validate_work_order_bom",
		"after_insert": "armoplast.overrides.sales_order.sync_sales_order_wo_status",
		"on_submit": "armoplast.overrides.sales_order.sync_sales_order_wo_status",
		"on_cancel": "armoplast.overrides.sales_order.sync_sales_order_wo_status",
		"on_trash": "armoplast.overrides.sales_order.sync_sales_order_wo_status",
	},
	"Material Request": {
		"on_submit": "armoplast.manufacturing.procurement.notify_production_stock_update",
		"on_cancel": "armoplast.manufacturing.procurement.notify_production_stock_update",
		"on_update_after_submit": "armoplast.manufacturing.procurement.notify_production_stock_update",
	},
	"Purchase Order": {
		"on_submit": "armoplast.manufacturing.procurement.notify_production_stock_update",
		"on_cancel": "armoplast.manufacturing.procurement.notify_production_stock_update",
	},
	"Purchase Receipt": {
		"on_submit": "armoplast.manufacturing.procurement.notify_production_stock_update",
		"on_cancel": "armoplast.manufacturing.procurement.notify_production_stock_update",
	},
	"Stock Entry": {
		"on_submit": [
			"armoplast.manufacturing.procurement.notify_production_stock_update",
			"armoplast.samples.production.sync_sample_costs",
		],
		"on_cancel": [
			"armoplast.manufacturing.procurement.notify_production_stock_update",
			"armoplast.samples.production.sync_sample_costs",
		],
	},
	"Sales Invoice": {
		"on_submit": "armoplast.samples.billing.sync_sample_invoice_status",
		"on_cancel": "armoplast.samples.billing.sync_sample_invoice_status",
	},
	"Payment Entry": {
		"on_submit": "armoplast.samples.billing.sync_sample_invoice_status",
		"on_cancel": "armoplast.samples.billing.sync_sample_invoice_status",
	},
}

doctype_js = {
	"Opportunity": ["public/js/opportunity.js", "public/js/sample_request_links.js"],
	"Quotation": ["public/js/source_banner_quotation.js", "public/js/sample_request_links.js"],
	"Sales Order": ["public/js/sales_order_services.js", "public/js/sales_order_work_order.js", "public/js/sample_request_links.js"],
	"Sales Invoice": ["public/js/sample_request_links.js"],
	"Work Order": ["public/js/work_order_quick_jobcards.js", "public/js/work_order_quick_manufacture.js"],
	"Job Card": "public/js/work_order_quick_jobcards.js",
	"Item": "public/js/source_banner_item.js",
	"BOM": "public/js/source_banner_bom.js",
}

override_doctype_dashboards = {
	"Opportunity": "armoplast.estimation.dashboards.opportunity_dashboard",
}

# keep next year's naming-series counters ready (avoids first-number deadlocks under concurrency)
scheduler_events = {
	"daily": ["armoplast.setup.install.ensure_series"],
}
