import frappe
from frappe.utils import cint, flt

SETTINGS = "Armoplast Estimation Settings"
MANAGER_ROLE = "Armoplast Estimation Manager"
ESTIMATOR_ROLE = "Armoplast Estimator"

DEFAULT_ITEM_CODE_SERIES = "ARM-FG-.YYYY.-.#####"
DEFAULT_TARGET_MARGIN = 25


def get_settings():
	"""Settings as a plain dict with safe fallbacks, so an unconfigured site still behaves predictably."""
	doc = frappe.get_cached_doc(SETTINGS)
	s = frappe._dict(doc.as_dict())
	s.material_rate_source = s.material_rate_source or "Price List"
	s.fallback_rate_source = s.fallback_rate_source or ""
	s.rate_stale_days = cint(s.rate_stale_days)
	s.rate_override_role = s.rate_override_role or MANAGER_ROLE
	s.name_override_role = s.name_override_role or MANAGER_ROLE
	s.default_pricing_mode = s.default_pricing_mode or "Target Margin"
	s.default_target_margin = DEFAULT_TARGET_MARGIN if s.default_target_margin in (None, "") else flt(s.default_target_margin)
	s.default_markup = flt(s.default_markup)
	s.min_margin_warning = flt(s.min_margin_warning)
	s.block_below_cost = cint(s.block_below_cost)
	s.enable_wastage = cint(s.enable_wastage)
	s.enable_overhead = cint(s.enable_overhead)
	s.overhead_percent = flt(s.overhead_percent) if s.enable_overhead else 0
	s.rounding_increment = flt(s.rounding_increment)
	s.rounding_method = s.rounding_method or "Nearest"
	s.allowed_item_groups = [r.item_group for r in (doc.allowed_item_groups or [])]
	s.item_code_series = (s.item_code_series or DEFAULT_ITEM_CODE_SERIES).strip()
	s.item_name_max_length = min(cint(s.item_name_max_length) or 140, 140)
	s.default_stock_uom = s.default_stock_uom or "Nos"
	s.show_currency_code = cint(s.show_currency_code)
	s.raw_material_item_group = s.raw_material_item_group or ""
	s.bom_submit_policy = s.bom_submit_policy or "Submit if Permitted"
	s.reuse_identical_scopes = cint(s.reuse_identical_scopes)
	s.scope_change_policy = s.scope_change_policy or "Auto"
	s.require_operations = cint(s.require_operations)
	s.auto_import_requirements = cint(s.get("auto_import_requirements", 1))
	s.service_item_group = s.service_item_group or ""
	s.service_rate_source = s.service_rate_source or "Supplier Last PO"
	s.service_rate_stale_days = cint(s.service_rate_stale_days)
	s.overhead_on_services = cint(s.overhead_on_services)
	s.auto_create_supplier_po = cint(s.auto_create_supplier_po)
	s.inhouse_workstation = s.get("inhouse_workstation") or ""
	s.inhouse_hour_rate = flt(s.get("inhouse_hour_rate"))
	s.outsource_workstation = s.get("outsource_workstation") or ""
	s.outsource_hour_rate = flt(s.get("outsource_hour_rate"))
	s.quotation_validity_days = cint(s.quotation_validity_days)
	s.include_specs_in_quote = cint(s.include_specs_in_quote)
	s.include_internal_notes_in_quote = cint(s.include_internal_notes_in_quote)
	s.default_sample_service_item = s.get("default_sample_service_item") or ""
	s.enable_salesperson_sample_plan = cint(s.get("enable_salesperson_sample_plan", 0))
	s.enable_sample_margin_guard = cint(s.get("enable_sample_margin_guard", 0))
	s.default_min_net_margin_after_sample = (
		15.0
		if s.get("default_min_net_margin_after_sample") in (None, "")
		else flt(s.get("default_min_net_margin_after_sample"))
	)
	s.enforce_so_margin_coverage = cint(s.get("enforce_so_margin_coverage", 0))
	return s


def user_has_role(role, user=None):
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	roles = frappe.get_roles(user)
	return role in roles or "System Manager" in roles


def public_settings():
	"""Subset of settings the page needs (no sensitive data lives in settings, but keep it explicit)."""
	s = get_settings()
	keys = [
		"material_rate_source", "fallback_rate_source", "rate_price_list", "rate_stale_days", "default_pricing_mode",
		"default_target_margin", "default_markup", "min_margin_warning", "block_below_cost", "enable_wastage",
		"enable_overhead", "overhead_percent", "rounding_increment", "rounding_method", "allowed_item_groups",
		"item_code_series", "default_stock_uom", "bom_submit_policy", "require_operations", "scope_change_policy",
		"quotation_validity_days", "show_currency_code", "raw_material_item_group", "service_item_group",
		"service_rate_source", "service_rate_stale_days",
		"inhouse_workstation", "inhouse_hour_rate", "outsource_workstation", "outsource_hour_rate",
		"default_sample_service_item", "enable_salesperson_sample_plan", "enable_sample_margin_guard",
		"default_min_net_margin_after_sample", "enforce_so_margin_coverage",
	]
	out = {k: s.get(k) for k in keys}
	out["can_override_rates"] = user_has_role(s.rate_override_role)
	out["can_override_name"] = user_has_role(s.name_override_role)
	return out
