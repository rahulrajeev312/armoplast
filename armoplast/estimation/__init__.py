"""Armoplast Smart Estimation services.

Layout:
	settings     – typed access to Armoplast Estimation Settings with safe fallbacks
	rates        – material estimation-rate lookup (price list / valuation / last purchase) and UOM conversion
	costing      – authoritative Decimal cost + pricing engine (the UI never re-implements it)
	identity     – item-name proposal, item-code allocation/preview and the production scope fingerprint
	context      – permission-checked Opportunity context
	service      – payload <-> document mapping, preparation (rates + costing + statuses), revisions
	generation   – transactional, idempotent Item/BOM/Quotation generation
	manufacturing – Sales Order / Work Order guards that keep the exact BOM per order line
	audit        – Armoplast Estimation Log writer
	api          – whitelisted endpoints used by the Smart Estimation page
"""
