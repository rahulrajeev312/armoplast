"""Authoritative estimation cost & pricing engine.

All maths runs in Decimal; values are rounded to currency precision only when written
back to the document.  The Smart Estimation page calls the server for every recalculation,
so there is exactly one implementation of these formulas.

Quantity bases
	* BOM batch = one BOM producing ``bom_qty`` finished units (in the finished item's stock UOM).
	* Material ``qty`` and operation ``time_value`` are either *Per Unit* (multiplied by ``bom_qty``)
	  or *Per Batch* (taken as-is).  Operations therefore scale with BOM output exactly once.
	* Selling rate is per *selling UOM*; ``uom_conversion_factor`` = stock units per selling unit.
"""

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

from frappe import _
from frappe.utils import cint, flt

ZERO = Decimal("0")
HUNDRED = Decimal("100")
SIXTY = Decimal("60")


def D(value):
	try:
		return Decimal(str(flt(value)))
	except (InvalidOperation, ValueError):
		return ZERO


def money(value, precision):
	return float(Decimal(value).quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP))


def qty_out(value, precision=6):
	return float(Decimal(value).quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP))


def round_selling_rate(rate, increment, method, precision):
	rate = Decimal(rate)
	inc = D(increment)
	if inc > 0:
		steps = rate / inc
		steps = steps.to_integral_value(rounding=ROUND_CEILING if method == "Up" else ROUND_HALF_UP)
		rate = steps * inc
	return Decimal(money(rate, precision))


class Messages:
	def __init__(self):
		self.items = []

	def error(self, field, message, row=None):
		self.items.append({"level": "error", "field": field, "message": message, "row": row})

	def warning(self, field, message, row=None):
		self.items.append({"level": "warning", "field": field, "message": message, "row": row})

	@property
	def has_errors(self):
		return any(m["level"] == "error" for m in self.items)


def compute_material(m, bom_qty, wastage_enabled, precision):
	qty = D(m.qty)
	batch_qty = qty * bom_qty if (m.qty_basis or "Per Batch") == "Per Unit" else qty
	waste = (D(m.waste_percent) / HUNDRED) if wastage_enabled else ZERO
	rate = D(m.rate)
	amount = batch_qty * rate
	waste_amount = amount * waste
	m.batch_qty = qty_out(batch_qty)
	m.batch_qty_with_waste = qty_out(batch_qty * (1 + waste))
	m.amount = money(amount, precision)
	m.waste_amount = money(waste_amount, precision)
	return amount, waste_amount


def compute_operation(op, bom_qty, precision):
	minutes = D(op.time_value) * (SIXTY if op.time_uom == "Hours" else 1)
	if (op.time_basis or "Per Batch") == "Per Unit":
		minutes *= bom_qty
	cost = minutes / SIXTY * D(op.hour_rate)
	op.batch_minutes = qty_out(minutes, 4)
	op.cost = money(cost, precision)
	return cost


def compute_service(s, bom_qty, precision):
	"""External service: supplier-performed work, no wastage."""
	qty = D(s.qty)
	batch_qty = qty * bom_qty if (s.qty_basis or "Per Batch") == "Per Unit" else qty
	amount = batch_qty * D(s.rate)
	s.batch_qty = qty_out(batch_qty)
	s.amount = money(amount, precision)
	return amount


def compute_product(p, materials, operations, settings, precision, services=()):
	"""Compute one product line in place. Returns a Messages object."""
	msgs = Messages()
	bom_qty = D(p.bom_qty)
	if bom_qty <= 0:
		msgs.error("bom_qty", _("BOM output quantity must be greater than zero"))
		bom_qty = ZERO

	material_cost = waste_cost = ZERO
	for m in materials:
		a, w = compute_material(m, bom_qty, settings.enable_wastage, precision)
		material_cost += a
		waste_cost += w
	operation_cost = ZERO
	for op in operations:
		operation_cost += compute_operation(op, bom_qty, precision)

	service_cost = ZERO
	for s in services:
		service_cost += compute_service(s, bom_qty, precision)

	additional = D(p.additional_cost)
	base = material_cost + waste_cost + operation_cost + additional
	if settings.get("overhead_on_services"):
		base += service_cost
	overhead = base * D(settings.overhead_percent) / HUNDRED if settings.enable_overhead else ZERO
	if not settings.get("overhead_on_services"):
		base += service_cost
	batch_cost = base + overhead
	unit_cost = batch_cost / bom_qty if bom_qty > 0 else ZERO
	cf = D(p.uom_conversion_factor or 1)
	if cf <= 0:
		msgs.error("uom_conversion_factor", _("Stock UOM per selling UOM must be greater than zero"))
		cf = Decimal(1)
	cost_per_sales_uom = unit_cost * cf

	# ---- pricing (explicit mode; never circular)
	mode = p.pricing_mode or settings.default_pricing_mode
	p.pricing_mode = mode
	if mode == "Target Margin":
		m = D(p.target_margin) / HUNDRED
		if m >= 1:
			msgs.error("target_margin", _("Target margin must be below 100%"))
			rate = ZERO
		elif m < 0:
			msgs.error("target_margin", _("Target margin cannot be negative"))
			rate = ZERO
		else:
			rate = cost_per_sales_uom / (1 - m)
		rate = round_selling_rate(rate, settings.rounding_increment, settings.rounding_method, precision)
	elif mode == "Markup":
		u = D(p.markup) / HUNDRED
		if u < 0:
			msgs.error("markup", _("Markup cannot be negative"))
		rate = round_selling_rate(cost_per_sales_uom * (1 + u), settings.rounding_increment, settings.rounding_method, precision)
	else:
		rate = Decimal(money(D(p.selling_rate), precision))

	quote_qty = D(p.quote_qty)
	gp = rate - cost_per_sales_uom
	p.material_cost = money(material_cost, precision)
	p.wastage_cost = money(waste_cost, precision)
	p.operation_cost = money(operation_cost, precision)
	p.service_cost = money(service_cost, precision)
	p.overhead_cost = money(overhead, precision)
	p.batch_cost = money(batch_cost, precision)
	p.unit_cost = money(unit_cost, precision)
	p.unit_cost_sales_uom = money(cost_per_sales_uom, precision)
	p.selling_rate = float(rate)
	p.unit_gp = money(gp, precision)
	p.gp_percent = float((gp / rate * HUNDRED).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if rate > 0 else 0
	p.markup_percent_actual = (
		float((gp / cost_per_sales_uom * HUNDRED).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if cost_per_sales_uom > 0 else 0
	)
	p.line_amount = money(rate * quote_qty, precision)
	p.line_cost = money(cost_per_sales_uom * quote_qty, precision)
	p.line_gp = money(D(p.line_amount) - D(p.line_cost), precision)

	if rate <= 0:
		msgs.error("selling_rate", _("Selling rate must be greater than zero"))
	elif cost_per_sales_uom > 0 and rate < cost_per_sales_uom and settings.block_below_cost:
		msgs.error("selling_rate", _("Selling rate {0} is below the estimated unit cost {1}").format(p.selling_rate, p.unit_cost_sales_uom))
	elif rate > 0 and settings.min_margin_warning and D(p.gp_percent) < D(settings.min_margin_warning):
		msgs.warning("gp_percent", _("Estimated GP {0}% is below the {1}% warning threshold").format(p.gp_percent, settings.min_margin_warning))
	if batch_cost <= 0:
		msgs.error("batch_cost", _("Estimated cost is zero – add materials/operations with valid rates"))
	return msgs


def compute_totals(doc, precision):
	"""Estimate totals plus the cost split (materials / operations / overhead & additional).

	Each line's batch components are scaled to the quoted quantity:
	factor = quote qty × stock units per selling unit ÷ BOM output qty.
	The split is reconciled to the rounded total so the parts always add up exactly."""
	cost = amount = mat = ops = svc = other = ZERO
	for p in doc.products:
		cost += D(p.line_cost)
		amount += D(p.line_amount)
		bom_qty = D(p.bom_qty)
		if bom_qty > 0:
			factor = D(p.quote_qty) * D(p.uom_conversion_factor or 1) / bom_qty
			mat += (D(p.material_cost) + D(p.wastage_cost)) * factor
			ops += D(p.operation_cost) * factor
			svc += D(p.service_cost) * factor
			other += (D(p.overhead_cost) + D(p.additional_cost)) * factor
	gp = amount - cost
	total = Decimal(money(cost, precision))
	mat_r, ops_r = Decimal(money(mat, precision)), Decimal(money(ops, precision))
	svc_r = Decimal(money(svc, precision))
	other_r = total - mat_r - ops_r - svc_r
	if other <= 0 and abs(other_r) < Decimal("0.05"):  # pure rounding residue: keep it inside operations
		ops_r += other_r
		other_r = ZERO
	doc.product_count = len(doc.products)
	doc.total_material_cost = float(mat_r)
	doc.total_operation_cost = float(ops_r)
	doc.total_service_cost = float(svc_r)
	doc.total_other_cost = float(other_r)
	doc.total_estimated_cost = float(total)
	doc.total_quotation_amount = money(amount, precision)
	doc.total_estimated_gp = money(gp, precision)
	doc.gp_percent = float((gp / amount * HUNDRED).quantize(Decimal("0.01"))) if amount > 0 else 0
	doc.markup_percent = float((gp / cost * HUNDRED).quantize(Decimal("0.01"))) if cost > 0 else 0


def suggested_rate(unit_cost, mode, value, increment=0, method="Nearest", precision=2):
	"""Pure helper (used by tests and docs): selling rate for a margin or markup."""
	unit_cost = D(unit_cost)
	v = D(value) / HUNDRED
	if mode == "Target Margin":
		if v >= 1:
			raise ValueError("margin must be < 100%")
		return float(round_selling_rate(unit_cost / (1 - v), increment, method, precision))
	return float(round_selling_rate(unit_cost * (1 + v), increment, method, precision))


__all__ = ["compute_product", "compute_totals", "suggested_rate", "Messages", "cint"]
