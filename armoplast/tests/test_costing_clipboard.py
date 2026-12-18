"""Costing clipboard regression tests.

Run in a Frappe bench: bench --site <test-site> run-tests --module armoplast.tests.test_costing_clipboard
The tests exercise server payload mapping, the real costing engine and the manual-rate audit without creating live records.
"""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import frappe

from armoplast.estimation import costing, service


class FakeDocument(frappe._dict):
	def __init__(self, *, before=None, products=(), materials=(), operations=(), services=()):
		super().__init__()
		object.__setattr__(self, "_before", before)
		self.flags = frappe._dict()
		for field, rows in (("products", products), ("materials", materials), ("operations", operations), ("services", services)):
			self.set(field, rows)

	def set(self, field, value):
		if field in ("products", "materials", "operations", "services"):
			value = [frappe._dict(row, idx=i) for i, row in enumerate(value, 1)]
		self[field] = value

	def is_new(self):
		return self._before is None

	def get_doc_before_save(self):
		return self._before


def material(lid, **kwargs):
	return dict({"line_id": lid, "item_code": "MDF", "uom": "Sheet", "qty": 3, "qty_basis": "Per Batch",
		"rate": 12, "is_manual_rate": 1, "waste_percent": 4}, **kwargs)


def operation(lid, **kwargs):
	return dict({"line_id": lid, "operation": "Cut", "workstation": "CNC", "time_value": 6, "time_uom": "Minutes",
		"time_basis": "Per Unit", "hour_rate": 60, "is_manual_rate": 1}, **kwargs)


def external_service(lid, **kwargs):
	return dict({"line_id": lid, "item_code": "PAINT", "supplier": "Vendor", "uom": "Nos", "qty": 2,
		"qty_basis": "Per Batch", "rate": 7, "is_manual_rate": 1}, **kwargs)


class TestCostingClipboard(TestCase):
	def setUp(self):
		settings = frappe._dict(rate_override_role="Override Manager", name_override_role="Override Manager")
		settings_patch = patch.object(service, "get_settings", return_value=settings)
		role_patch = patch.object(service, "user_has_role", return_value=False)
		settings_patch.start()
		self.role = role_patch.start()
		self.addCleanup(role_patch.stop)
		self.addCleanup(settings_patch.stop)

	def test_unrelated_manual_rates_survive_global_child_index_changes(self):
		before = FakeDocument(
			materials=[material("target", is_manual_rate=0), material("other")],
			operations=[operation("target", is_manual_rate=0), operation("other")],
			services=[external_service("target", is_manual_rate=0), external_service("other")],
		)
		# The product editor removes target rows and appends the edited target, moving the untouched rows.
		doc = FakeDocument(before=before,
			materials=[material("other"), material("target", is_manual_rate=0), material("target", is_manual_rate=0)],
			operations=[operation("other"), operation("target", is_manual_rate=0)],
			services=[external_service("other"), external_service("target", is_manual_rate=0)],
		)
		service.check_overrides(doc)
		self.assertEqual(doc.flags.armo_audit_events, [])
		self.role.assert_not_called()

	def test_new_manual_rate_on_another_product_is_not_inherited(self):
		before = FakeDocument(materials=[material("source")])
		doc = FakeDocument(before=before, materials=[material("source"), material("target")])
		with self.assertRaises(frappe.PermissionError):
			service.check_overrides(doc)

	def test_duplicate_manual_row_requires_role_even_with_same_values(self):
		before = FakeDocument(materials=[material("source")])
		doc = FakeDocument(before=before, materials=[material("source"), material("source")])
		with self.assertRaises(frappe.PermissionError):
			service.check_overrides(doc)

	def test_authorized_copied_rates_are_audited_once_each(self):
		self.role.return_value = True
		before = FakeDocument(materials=[material("source")], operations=[operation("source")])
		doc = FakeDocument(before=before,
			materials=[material("target"), material("source")],
			operations=[operation("target"), operation("source")],
		)
		service.check_overrides(doc)
		self.assertEqual([(event, lid, detail["table"]) for event, lid, detail in doc.flags.armo_audit_events],
			[("Rate Override", "target", "materials"), ("Rate Override", "target", "operations")])

	def test_new_rate_or_changed_rate_context_requires_permission(self):
		for table, old, changed in (
			("materials", material("source"), material("source", rate=13)),
			("materials", material("source"), material("source", uom="Piece")),
			("operations", operation("source"), operation("source", workstation="Other CNC")),
			("services", external_service("source"), external_service("source", supplier="Other Vendor")),
		):
			with self.subTest(table=table, changed=changed):
				before = FakeDocument(**{table: [old]})
				doc = FakeDocument(before=before, **{table: [changed]})
				with self.assertRaises(frappe.PermissionError):
					service.check_overrides(doc)

	def test_reordered_manual_rates_and_quantity_edits_are_not_new_rate_overrides(self):
		before = FakeDocument(materials=[material("source", rate=12), material("source", rate=14)])
		doc = FakeDocument(before=before, materials=[material("source", rate=14, qty=5), material("source", rate=12)])
		service.check_overrides(doc)
		self.assertEqual(doc.flags.armo_audit_events, [])

	def test_destination_auto_rate_does_not_require_a_manual_override(self):
		before = FakeDocument(materials=[material("source")], operations=[operation("source")])
		doc = FakeDocument(before=before,
			materials=[material("source"), material("target", is_manual_rate=0, rate=19)],
			operations=[operation("source"), operation("target", is_manual_rate=0, hour_rate=100)],
		)
		service.check_overrides(doc)
		self.assertEqual(doc.flags.armo_audit_events, [])

	def test_payload_mapping_and_costing_for_different_batch_quantities(self):
		# Same copied rows, different per-batch and per-unit scaling; target's scope and identity remain its own.
		source = dict(line_id="source", description="Source scope", bom_qty=10, quote_qty=30,
			stock_uom="Nos", sales_uom="Nos", uom_conversion_factor=1, pricing_mode="Target Margin", target_margin=20)
		target = dict(line_id="target", description="Target scope", bom_qty=25, quote_qty=7,
			stock_uom="Nos", sales_uom="Nos", uom_conversion_factor=1, pricing_mode="Selling Rate", selling_rate=99)
		doc = FakeDocument(products=[dict(source, item_code="SOURCE-ITEM"), dict(target, item_code="TARGET-ITEM", bom_no="TARGET-BOM")])
		mats = [material("source"), material("source", item_code="HANDLE", qty=2, qty_basis="Per Unit", uom="Nos", rate=10, waste_percent=0)]
		ops = [operation("source"), operation("source", operation="Assembly", workstation="Bench", time_value=1,
			time_uom="Hours", time_basis="Per Batch", hour_rate=20)]
		payload = {"products":[source, dict(target, item_code="SOURCE-ITEM", bom_no="SOURCE-BOM")],
			"materials": mats + [dict(deepcopy(r), line_id="target", amount=99999) for r in mats],
			"operations": ops + [dict(deepcopy(r), line_id="target", cost=99999) for r in ops],
			"services": [external_service("target")]}
		service.apply_payload(doc, payload)
		self.assertEqual([p.line_id for p in doc.products], ["source", "target"])
		self.assertEqual(doc.products[1].item_code, "TARGET-ITEM")
		self.assertEqual(doc.products[1].bom_no, "TARGET-BOM")
		self.assertEqual(doc.products[1].description, "Target scope")
		self.assertEqual(doc.products[1].quote_qty, 7)
		self.assertIsNone(doc.materials[2].get("amount"))
		self.assertIsNone(doc.operations[2].get("cost"))
		settings = frappe._dict(enable_wastage=1, enable_overhead=0, overhead_on_services=0, overhead_percent=0,
			default_pricing_mode="Target Margin", rounding_increment=0, rounding_method="Nearest", block_below_cost=0, min_margin_warning=0)
		for product in doc.products:
			lid = product.line_id
			costing.compute_product(product, service.rows_for(doc, "materials", lid),
				service.rows_for(doc, "operations", lid), settings, 2, service.rows_for(doc, "services", lid))
		self.assertEqual([r.batch_qty for r in doc.materials], [3, 20, 3, 50])
		self.assertEqual([r.batch_minutes for r in doc.operations], [60, 60, 150, 60])
		self.assertEqual(doc.products[0].batch_cost, 317.44)
		self.assertEqual(doc.products[1].batch_cost, 721.44)
		self.assertEqual(doc.products[1].unit_cost, 28.86)
		self.assertEqual(doc.products[1].selling_rate, 99)
		self.assertEqual(doc.products[1].line_amount, 693)
		self.assertEqual(doc.products[1].service_cost, 14)


class TestDefaultTargetMargin(TestCase):
	def test_blank_settings_use_25_but_explicit_defaults_are_preserved(self):
		from armoplast.estimation import settings

		for configured, expected in ((None, 25), ("", 25), (25, 25), (35, 35), (0, 0)):
			with self.subTest(configured=configured):
				doc = frappe._dict(allowed_item_groups=[], as_dict=lambda: {"default_target_margin": configured})
				with patch.object(frappe, "get_cached_doc", return_value=doc):
					self.assertEqual(settings.get_settings().default_target_margin, expected)

	def test_migration_updates_only_default_margin_setting(self):
		from armoplast.patches.v1 import set_default_target_margin_25
		from armoplast.estimation.settings import SETTINGS

		with patch.object(frappe.db, "sql", return_value=[(1,)]), \
			patch.object(frappe.db, "set_single_value") as set_value, patch.object(frappe, "clear_document_cache") as clear_cache:
			set_default_target_margin_25.execute()
			set_value.assert_called_once_with(SETTINGS, "default_target_margin", 25)
			clear_cache.assert_called_once_with(SETTINGS, SETTINGS)

	def test_migration_does_not_create_partial_settings_on_a_fresh_install(self):
		from armoplast.patches.v1 import set_default_target_margin_25

		with patch.object(frappe.db, "sql", return_value=[]), patch.object(frappe.db, "set_single_value") as set_value:
			set_default_target_margin_25.execute()
			set_value.assert_not_called()

	def test_25_percent_margin_and_explicitly_changed_margin_calculate_correctly(self):
		self.assertEqual(costing.suggested_rate(100, "Target Margin", 25), 133.33)
		self.assertEqual(costing.suggested_rate(100, "Target Margin", 35), 153.85)
		self.assertEqual(costing.suggested_rate(100, "Target Margin", 0), 100)
