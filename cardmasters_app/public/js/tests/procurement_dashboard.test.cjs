const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function dashboard(...readable) {
	const context = {
		cardmasters: { procurement: {} },
		frappe: {
			provide() {}, model: { can_read: dt => readable.includes(dt) },
			utils: { escape_html: String },
			xcall() { assert.fail('Restricted subcontracting lookup'); }
		},
		__: text => text, format_number: String, strip_html: String
	};
	vm.runInNewContext(fs.readFileSync(path.join(__dirname, '..', 'procurement_dashboard.js'), 'utf8'), context);
	return context.cardmasters.procurement;
}

test('restricted procurement stays blank even for an order with retail rows', () => {
	const ui = dashboard();
	assert.equal(ui.render_procurement_dashboard([]), '');
	assert.equal(ui.render_procurement_dashboard([['a', { purchase_orders: null, purchase_receipts: null }]]), '');
	assert.equal(ui.render_subcontracting(ui.load_subcontracting('Sales Order', 'SO')), '');
});

test('receipt-only readers see their receipt and a redacted order', () => {
	const ui = dashboard('Purchase Receipt');
	const html = ui.render_procurement_dashboard([['a', {
		item_code: 'NRM', stock_uom: 'Nos', purchase_orders: null,
		purchase_receipts: [{ name: 'PR-1', docstatus: 1, stock_qty: 8, qty: 8, uom: 'Nos' }]
	}]]);
	assert.match(html, /Received<\/dt><dd>8 Nos/);
	assert.match(html, /Ordered<\/dt><dd>Redacted/);
	assert.match(html, /purchase-receipt\/PR-1/);
	assert.doesNotMatch(html, /purchase-order\/|No submitted purchasing activity/);
});

test('subcontract PO stays visible with or without access to its supplier', () => {
	const ui = dashboard('Purchase Order');
	const po = { name: 'PO-1', orders: [], ordered_items: [] };
	const html = ui.render_subcontracting([po]);
	assert.match(html, /purchase-order\/PO-1/);
	assert.match(html, /Redacted/);
	assert.match(ui.render_subcontracting([{ ...po, supplier: 'Supplier A' }]), /Supplier A/);
});
