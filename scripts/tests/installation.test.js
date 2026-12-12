// Run with node --test scripts/tests/installation.test.js
const { test } = require("node:test");
const assert = require("node:assert/strict");

const handlers = {};
let dialog;
const settings = {
	enable_installation_smart_prompt: 1,
	installation_candidate_items: [{ item_code: "SIGN" }, { item_code: "SGS005" }],
};
global.cint = Number;
global.__ = text => text;
global.locals = { "Sales Order Item": {} };
global.frappe = {
	boot: { cardmasters_settings: settings },
	validated: true,
	dom: { freeze() {}, unfreeze() {} },
	utils: { escape_html: value => value },
	model: { set_value(dt, name, key, value) { locals[dt][name][key] = value; } },
	ui: {
		form: { on(dt, events) { handlers[dt] = events; } },
		Dialog: class {
			constructor(options) {
				Object.assign(this, options);
				this.values = {};
				// Frappe Layout.render prepends a section to the supplied array.
				this.fields.unshift({ fieldtype: "Section Break" });
			}
			show() { dialog = this; }
			hide() { this.onhide(); }
			get_value(key) { return this.values[key]; }
			set_value(key, value) { this.values[key] = value; }
		},
	},
};
require("../../cardmasters_app/public/js/sales_order/installation.js");
require("../../cardmasters_app/public/js/work_order/installation.js");

const NO = "No Installation";
const YES = "For Installation";
const sales = handlers["Sales Order"];
const row = handlers["Sales Order Item"];
const form = items => ({ doc: { docstatus: 0, items }, dirty() {}, refresh_field() {} });

test("reset on code change, grid duplication and disabled prompt", () => {
	const item = locals["Sales Order Item"].one = { item_code: "PRINT" };
	const args = [form([item]), "Sales Order Item", "one"];
	row.item_code(...args);
	assert.equal(item.custom_installation, NO);
	assert.equal(sales.before_save(args[0]), undefined);
	item.item_code = "SIGN";
	row.item_code(...args);
	assert.equal(item.custom_installation, "");
	item.custom_installation = YES;
	row.items_add(...args);
	assert.equal(item.custom_installation, "");
	settings.enable_installation_smart_prompt = 0;
	row.item_code(...args);
	assert.equal(item.custom_installation, NO);
	settings.enable_installation_smart_prompt = 1;
});

test("SGS005 keeps the first answer in the serialized Sales Order", async () => {
	const frm = form([{ idx: 1, item_code: "SGS005", item_name: "ACRYLIC SIGNAGES", qty: 23 }]);
	const pending = sales.before_save(frm);
	dialog.set_value("installation_1", YES);
	dialog.primary_action(dialog.values);
	await pending;
	const saved = JSON.parse(JSON.stringify(frm.doc));
	assert.equal(saved.items[0].custom_installation, YES);
	assert.equal(sales.before_save(frm), undefined);
});

test("mixed order, repeated item codes, bulk answers and no repeat prompt", async () => {
	const frm = form(["PRINT", "SIGN", "SIGN", "SIGN"].map((item_code, i) => ({ idx: i + 1, item_code })));
	frm.doc.items[1].custom_installation = YES;
	const pending = sales.before_save(frm);
	assert.deepEqual(dialog.fields.filter(f => f.fieldtype === "Select").map(f => f.fieldname), ["installation_3", "installation_4"]);
	dialog.set_value("installation_3", YES);
	dialog.secondary_action();
	assert.deepEqual(dialog.values, { installation_3: YES, installation_4: NO });
	dialog.primary_action(dialog.values);
	await pending;
	assert.deepEqual(frm.doc.items.map(item => item.custom_installation), [undefined, YES, YES, NO]);
	assert.equal(sales.before_save(frm), undefined);
	assert.equal(sales.before_workflow_action(frm), undefined);
});

test("dismissal stops save or workflow without applying partial answers", async () => {
	const frm = form([{ idx: 1, item_code: "SIGN" }]);
	const save = sales.before_save(frm);
	dialog.secondary_action();
	dialog.hide();
	await save;
	assert.equal(frappe.validated, false);
	frappe.validated = true;
	const workflow = sales.before_workflow_action(frm);
	dialog.hide();
	await assert.rejects(workflow, /cancelled/);
	assert.equal(frm.doc.items[0].custom_installation, undefined);
});

test("installation actions need manufacture and work independently of workflow state", async () => {
	let button;
	const frm = {
		doc: { docstatus: 1, custom_installation: YES, workflow_state: "In Production" },
		set_df_property() {}, has_perm: () => true, is_dirty: () => false,
		add_custom_button(label, action) { button = { label, action }; },
		set_value(key, value) { this.doc[key] = value; },
		save(action) { assert.equal(action, "Update"); },
	};
	const refresh = handlers["Work Order"].refresh;
	refresh(frm);
	assert.equal(button, undefined);
	frm.doc.custom_has_manufacture_entry = 1;
	refresh(frm);
	assert.equal(button.label, "Start Installation");
	await button.action();
	refresh(frm);
	assert.equal(button.label, "Complete Installation");
	await button.action();
	assert.equal(frm.doc.custom_installation, "Installed");
});
