const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function setup() {
	const row = { item_code: 'NRM', sales_order: 'SO', rate: 10, conversion_factor: 5 };
	const frm = {
		doc: { docstatus: 0, items: [row] }, doctype: 'Purchase Receipt',
		fields_dict: { items: { grid: {} } }, purchase_lookups: new WeakMap(),
		procurement_service_flags: new Map([['NRM', true], ['RM', false]]),
		dirty() {}, trigger() {}, refresh_field() {}
	};
	const prompts = [];
	const frappe = {
		meta: { get_docfield: () => ({}) }, utils: { escape_html: String },
		show_alert: msg => prompts.push(msg), msgprint: msg => prompts.push(msg),
		db: { get_value: async () => ({ message: { material_request_type: 'Purchase' } }) },
		ui: { Dialog: class {
			constructor(opts) { Object.assign(this, opts); }
			show() { prompts.push(this); }
			hide() { this.onhide(); }
		} }
	};
	const context = vm.createContext({ frappe, __: s => s, strip_html: String, format_number: String });
	vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'procurement_items.js'), 'utf8'), context);
	return { frm, row, frappe, prompts, resolve: (field = 'sales_order') => context.resolve_purchase_line(frm, row, field) };
}

const coffee = { name: 'B', sales_order: 'SO', sales_order_item: 'B', stock_qty: 75, qty: 15, custom_particulars: 'Coffee' };
const tea = { ...coffee, name: 'A', sales_order_item: 'A', stock_qty: 0, qty: 0, custom_particulars: 'Tea' };

test('multiple matches always prompt, even with one outstanding', async () => {
	const { row, resolve, frappe, prompts } = setup();
	frappe.xcall = async () => [tea, coffee];
	const pending = resolve();
	await new Promise(setImmediate);
	prompts[0].primary_action({ detail: 'B' });
	await pending;
	assert.deepEqual([row.sales_order_item, row.custom_particulars, row.qty, row.received_qty], ['B', 'Coffee', 15, 15]);
});

test('switching to a covered request clears dependent values and inherits the SO', async () => {
	const { row, resolve, frappe, prompts } = setup();
	Object.assign(row, { sales_order_item: 'B', material_request: 'MR', qty: 15, batch_no: 'old' });
	frappe.xcall = async () => [{ ...tea, name: 'MR-line' }];
	await resolve('material_request');
	assert.deepEqual([row.sales_order_item, row.material_request_item, row.qty, row.rate, row.batch_no],
		['A', 'MR-line', null, 0, null]);
	assert.equal(prompts[0].indicator, 'orange');
});

test('out of order responses cannot change a later selection', async () => {
	const { row, resolve, frappe } = setup();
	let release;
	frappe.xcall = () => new Promise(done => { release = done; });
	const pending = resolve();
	await new Promise(setImmediate);
	row.sales_order = 'NEW';
	frappe.xcall = async () => [{ ...coffee, sales_order: 'NEW' }];
	await resolve();
	release([tea]);
	await pending;
	assert.equal(row.sales_order, 'NEW');
	assert.equal(row.sales_order_item, 'B');
});

test('supporting RM and replenishment keep quantity and rate, PO receipt stays linked', async () => {
	const { row, resolve, frappe } = setup();
	frappe.xcall = () => assert.fail('Unexpected candidate lookup');
	Object.assign(row, { item_code: 'RM', qty: 250 });
	await resolve();
	row.sales_order = null;
	await resolve();
	assert.deepEqual([row.qty, row.rate], [250, 10]);
	Object.assign(row, { item_code: 'NRM', purchase_order_item: 'POI', sales_order_item: 'A' });
	await resolve();
	assert.equal(row.sales_order_item, 'A');
});

test('the Work Order source wins over unrelated native links and ambiguous legacy links are omitted', () => {
	const context = vm.createContext({ frappe: { ui: { form: { on() {} } } } });
	vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'work_order.js'), 'utf8'), context);
	const links = { sales_order: 'SO', material_request: 'MR' };
	const source = context.procurement_source({ ...links, custom_document: 'Material Request', custom_document_id: 'MR' });
	assert.equal(source.material_request, 'MR');
	assert.equal(source.sales_order, undefined);
	assert.equal(Object.keys(context.procurement_source(links)).length, 0);
	assert.equal(context.procurement_source({ sales_order: 'SO' }).sales_order, 'SO');
});
