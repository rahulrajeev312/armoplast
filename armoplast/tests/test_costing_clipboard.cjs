// Run from the app repository: node --test armoplast/tests/test_costing_clipboard.cjs
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../armoplast/page/smart_estimation/smart_estimation.js"), "utf8");
const plain = (v) => JSON.parse(JSON.stringify(v));

class MockElement {
	constructor() {
		this.parts = new Map();
		this.handlers = new Map();
		this.props = {};
		this.length = 1;
		this.attributes = {};
		this[0] = { addEventListener() {} };
	}
	find(selector) {
		if (!this.parts.has(selector)) this.parts.set(selector, new MockElement());
		return this.parts.get(selector);
	}
	on(events, selector, handler) {
		if (typeof selector === "function") { handler = selector; selector = ""; }
		for (const event of events.split(" ")) this.handlers.set(event + (selector ? " " + selector : ""), handler);
		return this;
	}
	trigger(event, ...args) { return this.handlers.get(event)?.(...args); }
	triggerDelegated(event, selector, ...args) { return this.handlers.get(event + " " + selector)?.(...args); }
	each(fn) { (this.items || []).forEach((item,i) => fn(i,item)); return this; }
	prop(name, value) { this.props[name] = value; return this; }
	html(value) { this.markup = value; return this; }
	text(value) { this.textContent = value; return this; }
	attr(name, value) { this.attributes[name] = value; return this; }
	val(value) {
		if (arguments.length === 0) return this.inputValue ?? "";
		this.inputValue = value;
		return this;
	}
	toggle(value) { this.visible = value; return this; }
	toggleClass(name, value) { this[name] = value; return this; }
	addClass() { return this; }
	removeClass() { return this; }
}

function fixture() {
	const calls = [], notices = [], confirms = [], timers = new Map();
	let timerId = 0, lineId = 0;
	class Dialog {
		constructor() {
			this.$wrapper = new MockElement();
			this.fields_dict = { body: { $wrapper: new MockElement() } };
		}
		add_custom_action() {}
		show() {}
		hide() {
			const e = { prevented: false, preventDefault() { this.prevented = true; }, stopImmediatePropagation() {} };
			this.$wrapper.trigger("hide.bs.modal", e);
			if (!e.prevented) this.$wrapper.trigger("hidden.bs.modal");
		}
	}
	const context = {
		frappe: {
			pages: { "smart-estimation": {} },
			session: { user: "test@example.com" },
			utils: { escape_html: String, get_random: () => "new-line-" + ++lineId },
			datetime: { str_to_user: String },
			ui: { Dialog, form: {
				make_control: ({parent, df}) => {
					const c = {value:"", $input: new MockElement(), set_value(v) { this.value=v; }, get_value() { return this.value; }, change: df.change};
					parent.control=c;
					return c;
				},
			} },
			call: (request) => calls.push(request),
			confirm: (message, apply) => confirms.push({ message, apply }),
		},
		$: (value) => value instanceof MockElement ? value : new MockElement(),
		__: (s, args = []) => s.replace(/\{(\d+)\}/g, (_, i) => String(args[i])),
		window: { addEventListener() {}, removeEventListener() {} },
		setTimeout: (fn) => { const id = ++timerId; timers.set(id, fn); return id; },
		clearTimeout: (id) => timers.delete(id),
		notify: (...args) => notices.push(args),
	};
	vm.createContext(context);
	vm.runInContext(source + "\nArmoNotify.show = globalThis.notify; globalThis.Page = ArmoEstimationPage; globalThis.Editor = ArmoProductEditor;", context);
	const page = Object.create(context.Page.prototype);
	page.doc = Object.assign(page.blank_doc(), {
		opportunity: "OPP-TEST", company: "Test Co", currency: "AED",
		products: [
			{ line_id: "source", product_family: "Source", description: "Source scope", bom_qty: 10, quote_qty: 100, pricing_mode: "Target Margin", target_margin: 35 },
			{ line_id: "dest", product_family: "Destination", description: "Destination scope", bom_qty: 10, quote_qty: 7, pricing_mode: "Selling Rate", selling_rate: 99, attachments: "[]", item_code: "OWN-ITEM", bom_no: "OWN-BOM" },
			{ line_id: "third", product_family: "Third", bom_qty: 10 },
		],
		materials: [
			{ line_id: "source", name: "saved-material", item_code: "MDF", item_name: "MDF Sheet", qty: 3, qty_basis: "Per Batch", uom: "Sheet", _uoms: ["Sheet", "Piece"], rate: 12, is_manual_rate: 1, waste_percent: 4, notes: "cutting note", amount: 36, batch_qty: 3 },
			{ line_id: "source", item_code: "HANDLE", qty: 2, qty_basis: "Per Unit", uom: "Nos", rate: 10, is_manual_rate: 0 },
			{ line_id: "source", qty: 1 },
			{ line_id: "dest", item_code: "OLD", qty: 2 },
		],
		operations: [
			{ line_id: "source", name: "saved-op", operation: "Cut", workstation: "CNC", time_value: 6, time_basis: "Per Unit", time_uom: "Minutes", hour_rate: 60, is_manual_rate: 1, notes: "operation note", cost: 60, batch_minutes: 60 },
			{ line_id: "source", operation: "Assembly", workstation: "Bench", time_value: 1, time_basis: "Per Batch", time_uom: "Hours", hour_rate: 20, is_manual_rate: 0 },
			{ line_id: "source" },
			{ line_id: "dest", operation: "OLD-OP" },
		],
		services: [{ line_id: "dest", item_code: "PAINT", supplier: "Vendor" }],
	});
	page.settings = { can_override_rates: true, default_stock_uom: "Nos" };
	page.costing_clipboard = null;
	page.render = page.render_status = page.render_skeleton = page.set_header_values = () => {};
	page.selected = new Set();
	page.expanded = new Set();
	function editor(idx) {
		const e = new context.Editor(page, idx);
		e.$w = new MockElement();
		for (const key of ["make_fields", "render_req_source", "render_files", "render_recent", "render_services", "bind_drop", "sync_pricing_mode", "refresh_outputs", "load_hints", "observe_sections"]) e[key] = () => {};
		e.render_materials = () => { e.renderedM = true; };
		e.render_operations = () => { e.renderedO = true; };
		e.ctl = Object.fromEntries(["selling_rate", "target_margin", "markup"].map((key) => [key, { get_value: () => e.p[key], set_value: () => Promise.resolve() }]));
		return e;
	}
	return { page, editor, calls, confirms, notices, timers };
}

test("copy buttons are wired in the editable product dialog, and paste enables on a different product", () => {
	const f = fixture(), e = f.editor(0);
	e.build(e.$w);
	assert.match(e.$w.markup, /Copy Materials & Operations/);
	assert.match(e.$w.markup, /Paste Materials & Operations/);
	assert.equal(e.$w.find(".armo-paste-costing").props.disabled, true);
	e.$w.find(".armo-copy-costing").trigger("click");
	assert.equal(e.changed, false, "copy does not modify the source");
	assert.equal(e.$w.find(".armo-paste-costing").props.disabled, true, "no self-paste");
	const d = f.editor(1);
	d.build(d.$w);
	assert.equal(d.$w.find(".armo-paste-costing").props.disabled, false);
	d.$w.find(".armo-paste-costing").trigger("click");
	assert.match(f.confirms[0].message, /Replace/);
});

test("copy retains all populated input fields, deep-copies values and excludes child IDs and calculated amounts", () => {
	const f = fixture(), e = f.editor(0);
	e.copy_costing();
	const c = f.page.costing_clipboard;
	assert.equal(c.materials.length, 2);
	assert.equal(c.operations.length, 2);
	assert.equal(c.materials[0].waste_percent, 4);
	assert.equal(c.materials[0].notes, "cutting note");
	assert.equal(c.materials[0].name, undefined);
	assert.equal(c.materials[0].line_id, undefined);
	assert.equal(c.materials[0].amount, undefined);
	assert.equal(c.materials[0].batch_qty, undefined);
	assert.equal(c.operations[0].batch_minutes, undefined);
	assert.equal(c.operations[0].cost, undefined);
	assert.equal(c.operations[0].workstation, "CNC");
	assert.equal(c.operations[1].time_uom, "Hours");
	e.materials[0]._uoms.push("Unexpected");
	e.materials[0].qty = 999;
	assert.equal(c.materials[0]._uoms.length, 2);
	assert.equal(c.materials[0].qty, 3);
});

test("replacement is cancel-safe and preserves target product identity, pricing and services", () => {
	const f = fixture(); f.editor(0).copy_costing();
	const d = f.editor(1), before = plain(d.p), services = plain(d.services);
	d.paste_costing();
	assert.equal(d.materials[0].item_code, "OLD");
	assert.equal(d.operations[0].operation, "OLD-OP");
	assert.equal(d.changed, false);
	f.confirms.shift().apply();
	assert.deepEqual(plain(d.p), before);
	assert.deepEqual(plain(d.services), services);
	assert.deepEqual(plain(d.materials.map((m) => [m.line_id,m.item_code,m.qty,m.qty_basis,m.rate])), [["dest","MDF",3,"Per Batch",12],["dest","HANDLE",2,"Per Unit",10]]);
	assert.deepEqual(plain(d.operations.map((o) => [o.line_id,o.operation,o.time_value,o.time_basis])), [["dest","Cut",6,"Per Unit"],["dest","Assembly",1,"Per Batch"]]);
	assert.equal(d.changed && d.renderedM && d.renderedO, true);
});

test("different batch size warns but does not silently scale per-batch inputs", () => {
	const f = fixture(); f.editor(0).copy_costing();
	const d = f.editor(1);
	d.p.bom_qty = 25;
	d.paste_costing();
	assert.match(f.confirms[0].message, /Source BOM quantity: 10; destination: 25/);
	f.confirms.shift().apply();
	assert.equal(d.materials[0].qty, 3);
	assert.equal(d.operations[1].time_value, 1);
	assert.equal(d.p.bom_qty, 25);
});

test("per-unit-only clipboard does not issue a misleading batch warning", () => {
	const f = fixture(), src = f.editor(0);
	src.materials = [src.materials[1]];
	src.operations = [src.operations[0]];
	src.copy_costing();
	const dest = f.editor(2);
	dest.p.bom_qty = 25;
	dest.paste_costing();
	assert.equal(f.confirms.length, 0);
	assert.equal(dest.materials[0].qty, 2);
});

test("manual rates are preserved only for an authorized estimator", () => {
	const f = fixture(); f.editor(0).copy_costing();
	const d = f.editor(2);
	d.settings = { can_override_rates: false };
	d.paste_costing();
	assert.match(f.confirms[0].message, /automatic rates/);
	f.confirms.shift().apply();
	assert.equal(d.materials[0].is_manual_rate, 0);
	assert.equal(d.materials[0].rate, undefined);
	assert.equal(d.operations[0].is_manual_rate, 0);
	assert.equal(d.operations[0].hour_rate, undefined);
	assert.equal(d.materials[1].rate, 10);
	assert.equal(f.page.costing_clipboard.materials[0].rate, 12);
	const authorized = f.editor(2);
	authorized.paste_costing();
	assert.equal(authorized.materials[0].rate, 12);
	assert.equal(authorized.operations[0].hour_rate, 60);
});

test("repeated pastes, including into a new unsaved product, are independent", () => {
	const f = fixture(); f.editor(0).copy_costing();
	const a = f.editor(2), b = f.editor(null);
	a.paste_costing();
	a.materials[0]._uoms.push("Changed");
	a.materials[0].qty = 100;
	b.p.bom_qty = 10;
	b.paste_costing();
	assert.equal(b.materials[0].qty, 3);
	assert.equal(b.materials[0]._uoms.length, 2);
	assert.match(b.p.line_id, /^new-line-/);
	assert.equal(b.materials[0].line_id, b.p.line_id);
});

test("empty copy, absent clipboard, same-line paste and locked estimation are safe no-ops", () => {
	const f = fixture(), source = f.editor(0), empty = f.editor(2);
	empty.paste_costing();
	assert.equal(empty.materials.length, 0);
	source.copy_costing();
	const c = f.page.costing_clipboard;
	empty.copy_costing();
	assert.equal(f.page.costing_clipboard, c);
	source.paste_costing();
	assert.equal(source.changed, false);
	f.page.doc.status = "Generated";
	const locked = f.editor(1);
	locked.build(locked.$w);
	assert.doesNotMatch(locked.$w.markup, /armo-copy-costing|armo-paste-costing/);
	locked.paste_costing();
	locked.copy_costing();
	assert.equal(locked.materials[0].item_code, "OLD");
	assert.equal(f.page.costing_clipboard, c);
});

test("loading or resetting another estimation clears the clipboard", async () => {
	const f = fixture(); f.editor(0).copy_costing();
	f.page.reset();
	assert.equal(f.page.costing_clipboard, null);
	f.page.costing_clipboard = { line_id: "source" };
	const load = f.page.load("EST-NEW");
	assert.equal(f.page.costing_clipboard, null);
	f.calls.shift().callback({message:{name:"EST-NEW",products:[]}});
	await load;
	assert.equal(f.page.doc.name, "EST-NEW");
});

test("a stale pending paste confirmation cannot apply after clipboard changes", () => {
	const f = fixture(); f.editor(0).copy_costing();
	const d = f.editor(1); d.paste_costing();
	f.page.costing_clipboard = null;
	f.confirms.shift().apply();
	assert.equal(d.materials[0].item_code, "OLD");
});

test("actual editor save and page commit update only target rows and make correct API payload", async () => {
	const f = fixture(), initial = plain(f.page.doc); f.editor(0).copy_costing();
	const d = f.editor(1); d.paste_costing(); f.confirms.shift().apply();
	d.close = () => { d._closed = true; };
	d.save(false);
	d.save(false); // duplicate click must not commit twice
	assert.equal(f.calls.length, 1);
	const request = f.calls[0];
	assert.match(request.method, /calculate_estimate$/);
	const payload = JSON.parse(request.args.payload);
	assert.equal(payload.products.length, 3);
	assert.deepEqual(payload.products[0], initial.products[0]);
	assert.equal(payload.products[1].quote_qty, 7);
	assert.equal(payload.products[1].selling_rate, 99);
	assert.equal(payload.products[1].item_code, "OWN-ITEM");
	assert.equal(payload.products[1].bom_no, "OWN-BOM");
	assert.deepEqual(payload.materials.filter(m => m.line_id==="source"), initial.materials.filter(m=>m.line_id==="source"));
	assert.equal(payload.materials.filter(m=>m.line_id==="dest").length, 2);
	assert.equal(payload.operations.filter(o=>o.line_id==="dest").length, 2);
	assert.deepEqual(payload.services, initial.services);
	request.callback({message:{...payload, is_new:true}});
	await Promise.resolve();
	assert.equal(f.page.doc.products.length, 3);
});

test("stale preview is ignored after paste, and new preview updates destination automatic rates", async () => {
	const f = fixture(); f.editor(0).copy_costing();
	const d = f.editor(1);
	const old = d.recalc();
	const oldRequest = f.calls.shift();
	d.paste_costing(); f.confirms.shift().apply();
	oldRequest.callback({message:{products:[{proposed_item_name:"STALE"}],materials:[],operations:[]}});
	await old;
	assert.notEqual(d.p.proposed_item_name, "STALE");
	const next = d.recalc();
	const request = f.calls.shift();
	const sent = JSON.parse(request.args.payload);
	assert.equal(sent.products[0].line_id, "dest");
	assert.equal(sent.materials.length, 2);
	assert.equal(sent.operations.length, 2);
	request.callback({message:{
		products:[{...sent.products[0],proposed_item_name:"NEW",selling_rate:99,unit_cost:24,gp_percent:75,markup_percent_actual:300}],
		materials:sent.materials.map(m=>({...m,rate:50,amount:90,batch_qty:3,rate_source:"Price List"})),
		operations:sent.operations.map(o=>({...o,hour_rate:80,cost:30,batch_minutes:60})),
		services:sent.services,messages:{dest:[]},
	}});
	await next;
	assert.equal(d.p.proposed_item_name, "NEW");
	assert.equal(d.p.unit_cost, 24);
	assert.equal(d.p.selling_rate, 99);
	assert.equal(d.materials[0].rate, 12, "manual rate retained");
	assert.equal(d.materials[1].rate, 50, "automatic rate refreshed");
	assert.equal(d.operations[0].hour_rate, 60);
	assert.equal(d.operations[1].hour_rate, 80);
});

test("confirmed dialog close cancels debounced work and invalidates an outstanding preview", async () => {
	const f = fixture(), d = f.editor(1);
	d.show();
	const request = f.calls.shift();
	d.touch();
	assert.ok(f.timers.has(d._t));
	d.close(); // cancelled until user confirms discard
	assert.equal(d._closed, undefined);
	assert.equal(f.confirms.length, 1);
	f.confirms.shift().apply();
	assert.equal(d._closed, true);
	assert.equal(f.timers.has(d._t), false);
	request.callback({message:{products:[{proposed_item_name:"STALE"}],materials:[],operations:[]}});
	await Promise.resolve();
	await Promise.resolve();
	assert.notEqual(d.p.proposed_item_name, "STALE");
	await d.recalc();
	assert.equal(f.calls.length, 0);
});

test("late material and operation defaults for removed rows cannot interfere with pasted rows", async () => {
	const f = fixture(); f.editor(0).copy_costing();
	const d = f.editor(1), removedMaterial = d.materials[0], removedOperation = d.operations[0];
	d.fetch_material(removedMaterial);
	d.fetch_operation(removedOperation);
	assert.equal(f.calls.length, 2);
	d.paste_costing(); f.confirms.shift().apply();
	const before = plain([d.materials, d.operations]);
	d.renderedM = d.renderedO = false;
	f.calls.shift().callback({message:{item_name:"OLD ITEM",stock_uom:"Nos",uom:"Nos",rate:999,uoms:["Nos"]}});
	f.calls.shift().callback({message:{workstation:"OLD WORKSTATION",hour_rate:999}});
	await Promise.resolve();
	await Promise.resolve();
	assert.deepEqual(plain([d.materials,d.operations]), before);
	assert.equal(d.renderedM || d.renderedO, false);
	assert.equal(removedMaterial.rate, undefined);
	assert.equal(removedOperation.hour_rate, undefined);
});

test("new product defaults to 25% target margin; saved and configurable margins are not overwritten", () => {
	const f = fixture();
	assert.equal(f.editor(null).p.target_margin, 25);
	assert.equal(f.editor(null).p.pricing_mode, "Target Margin");
	assert.equal(f.editor(0).p.target_margin, 35);
	f.page.settings.default_target_margin = 18;
	assert.equal(f.editor(null).p.target_margin, 18);
	f.page.settings.default_target_margin = 0;
	assert.equal(f.editor(null).p.target_margin, 0);
});

test("automatic material rate renders as an enabled number input without a pen click", () => {
	const f = fixture(), e = f.editor(0), m = e.materials[1];
	const markup = e.mat_row_html(m, 1);
	assert.match(markup, /data-k="rate" value="10" placeholder="Rate" aria-label="Material rate" >/);
	assert.doesNotMatch(markup, /✎|data-act="manual"/);
	assert.match(markup, /data-act="rate-auto"[^>]*style="display:none"/);
	assert.equal(e.edit_material_rate(m, "10.00"), false);
	assert.equal(m.is_manual_rate, 0);
	assert.equal(e.changed, false);
});

test("direct decimal rate edit turns on manual mode, schedules costing and leaves the user's input intact", () => {
	const f = fixture(), e = f.editor(0), m = e.materials[1], row = new MockElement();
	const field = row.find('input[data-k="rate"]');
	field.val("0.035");
	assert.equal(e.edit_material_rate(m, "0.035"), true);
	e.refresh_material_rate_controls(row, m);
	assert.equal(m.rate, 0.035);
	assert.equal(m.is_manual_rate, 1);
	assert.equal(m.rate_source, "Manual");
	assert.equal(m.rate_as_of, null);
	assert.equal(field.val(), "0.035");
	assert.equal(row.find('[data-o="badge"]').textContent, "MANUAL");
	assert.equal(row.find('[data-act="rate-auto"]').visible, true);
	assert.ok(e.changed && f.timers.has(e._t));
	assert.equal(e.edit_material_rate(m, "0.035"), false);
});

test("automatic-rate restore clears the override and repopulates the input from server costing", async () => {
	const f = fixture(), e = f.editor(0), m = e.materials[0], row = new MockElement();
	const input = row.find('input[data-k="rate"]');
	input.val("12");
	assert.equal(e.restore_material_rate(m), true);
	e.refresh_material_rate_controls(row, m);
	assert.equal(m.is_manual_rate, 0);
	assert.equal(m.rate, null);
	assert.equal(input.val(), "");
	assert.equal(row.find('[data-act="rate-auto"]').visible, false);
	const calc = e.recalc(), request = f.calls.shift();
	const payload = JSON.parse(request.args.payload);
	assert.equal(payload.materials[0].is_manual_rate, 0);
	request.callback({message:{
		products:[{...payload.products[0],selling_rate:100,gp_percent:25,markup_percent_actual:33.33}],
		materials:payload.materials.map(r=>({...r,rate:20,rate_source:"Price List"})),
		operations:payload.operations, services:[], messages:{source:[]},
	}});
	await calc;
	e.refresh_material_rate_controls(row, m);
	assert.equal(m.rate, 20);
	assert.equal(input.val(), "20");
	assert.equal(row.find('[data-o="badge"]').textContent, "PL");
	assert.equal(m.is_manual_rate, 0);
});

test("blank/missing automatic rates can be entered and zero or cleared manual rates are flagged", () => {
	const f = fixture(), e = f.editor(0), m = e.materials[1], row = new MockElement();
	Object.assign(m, {rate:0, rate_source:"Missing"});
	assert.equal(e.material_rate_input_value(m), "");
	assert.equal(e.edit_material_rate(m, ""), false);
	assert.equal(e.edit_material_rate(m, "not a number"), false);
	assert.equal(e.edit_material_rate(m, "0"), true);
	assert.equal(e.refresh_material_rate_controls(row, m), true);
	assert.equal(e.edit_material_rate(m, "25.75"), true);
	assert.equal(e.refresh_material_rate_controls(row, m), false);
	assert.equal(e.edit_material_rate(m, ""), true);
	assert.equal(m.rate, null);
	assert.equal(m.is_manual_rate, 1);
	assert.equal(e.refresh_material_rate_controls(row, m), true);
	assert.equal(e.edit_material_rate(e.materials[2], "20"), false, "no material selected");
});

test("restricted users and locked/closed products cannot apply or clear a manual rate", () => {
	const f = fixture(), e = f.editor(0);
	e.settings = {can_override_rates:false};
	assert.match(e.mat_row_html(e.materials[1],1), /<span class="armo-out" data-o="rate">/);
	assert.doesNotMatch(e.mat_row_html(e.materials[1],1), /data-k="rate"/);
	assert.match(e.mat_row_html(e.materials[0],0), /data-k="rate"[^>]*disabled/);
	assert.equal(e.edit_material_rate(e.materials[1], "3"), false);
	assert.equal(e.restore_material_rate(e.materials[0]), false);
	e.settings.can_override_rates = true;
	e._closed = true;
	assert.equal(e.edit_material_rate(e.materials[1], "3"), false);
	e._closed = false;
	f.page.doc.status = "Generated";
	assert.equal(e.edit_material_rate(e.materials[1], "3"), false);
	assert.equal(e.restore_material_rate(e.materials[0]), false);
});

test("a late calculation from before typing cannot overwrite the typed material rate or price preview", async () => {
	const f = fixture(), e = f.editor(0), m = e.materials[1];
	const calc = e.recalc(), request = f.calls.shift();
	e.edit_material_rate(m, "45.5");
	request.callback({message:{products:[{proposed_item_name:"STALE"}],materials:[{line_id:"source",rate:1}],operations:[]}});
	await calc;
	assert.notEqual(e.p.proposed_item_name, "STALE");
	assert.equal(m.rate, 45.5);
	assert.equal(m.is_manual_rate, 1);
	assert.equal(m.rate_source, "Manual");
});

test("out-of-order automatic lookups cannot replace the manually typed rate or newer item defaults", async () => {
	const f = fixture(), e = f.editor(0), m = e.materials[1];
	e.fetch_material(m, null);
	e.fetch_material(m, "Nos");
	assert.equal(f.calls.length, 2);
	e.edit_material_rate(m, "25");
	const earlier = f.calls.shift(), newer = f.calls.shift();
	newer.callback({message:{item_name:"New Name",stock_uom:"Nos",uom:"Nos",rate:50,uoms:["Nos"],rate_source:"Price List"}});
	earlier.callback({message:{item_name:"Old Name",stock_uom:"Nos",uom:"Nos",rate:12,uoms:["Nos"],rate_source:"Price List"}});
	await Promise.resolve();
	await Promise.resolve();
	assert.equal(m.rate, 25);
	assert.equal(m.rate_source, "Manual");
	assert.equal(m.item_name, "New Name");
});

test("material rate input values refresh automatically without converting an unedited field to manual", () => {
	const f = fixture(), e = f.editor(0), m = e.materials[1], row = new MockElement();
	const input = row.find('input[data-k="rate"]');
	input.val("10");
	m.rate = 21.45;
	m.rate_source = "Price List";
	e.refresh_material_rate_controls(row, m);
	assert.equal(input.val(), "21.45");
	assert.equal(e.edit_material_rate(m, "21.45"), false);
	assert.equal(m.is_manual_rate, 0);
	assert.equal(row.find('[data-act="rate-auto"]').visible, false);
});

test("the actual material-grid input and reset event handlers edit the rate without clicking a pen", () => {
	const f = fixture(), e = f.editor(0), m = e.materials[1], tr = new MockElement();
	tr.dataset = {i:"1"};
	e.$w.find(".armo-mat tbody").find("tr[data-i]").items = [tr];
	Object.getPrototypeOf(e).render_materials.call(e);
	assert.ok(e.$w.find(".armo-mat tbody").markup.includes('data-k="rate" value="10"'));
	tr.find('input[data-k="rate"]').val("19.75");
	tr.triggerDelegated("input", "[data-k]", {currentTarget:{dataset:{k:"rate"},value:"19.75"},type:"input"});
	assert.equal(m.rate,19.75);
	assert.equal(m.is_manual_rate,1);
	assert.equal(tr.find('[data-o="badge"]').textContent,"MANUAL");
	assert.equal(tr.find('[data-act="rate-auto"]').visible,true);
	tr.triggerDelegated("click","[data-act]",{currentTarget:{dataset:{act:"rate-auto"}}});
	assert.equal(m.is_manual_rate,0);
	assert.equal(m.rate,null);
	assert.equal(tr.find('input[data-k="rate"]').val(),"");
});

test("choosing a different item clears a prior manual override instead of applying its price to the new item", () => {
	const f = fixture(), e = f.editor(0), m = e.materials[0], tr = new MockElement();
	tr.dataset = {i:"0"};
	e.$w.find(".armo-mat tbody").find("tr[data-i]").items = [tr];
	Object.getPrototypeOf(e).render_materials.call(e);
	const ctrl=tr.find('[data-c="item_code"]').control;
	ctrl.set_value("OTHER-MATERIAL");
	ctrl.change();
	assert.equal(m.item_code,"OTHER-MATERIAL");
	assert.equal(m.is_manual_rate,0);
	assert.equal(m.rate,null);
	assert.equal(f.calls.length,1);
	assert.match(f.calls[0].method,/get_material_defaults$/);
	assert.equal(f.calls[0].args.item_code,"OTHER-MATERIAL");
});
