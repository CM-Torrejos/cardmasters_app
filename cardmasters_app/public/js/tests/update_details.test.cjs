const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

function load(script, frappe) {
	const context = vm.createContext({ frappe, __: text => text, console, setTimeout });
	vm.runInContext(fs.readFileSync(path.join(__dirname, '..', script), 'utf8'), context);
	return context;
}

function workOrderForm(docstatus = 0) {
	return {
		doc: { docstatus, material_request: 'MR-1', material_request_item: 'MRI-1',
			production_item: 'ITEM-1', custom_particulars: 'Saved Work Order particulars' },
		changes: [],
		set_value(field, value) { this.changes.push(field); this.doc[field] = value; }
	};
}

const source = { custom_for_branch: 'Branch', items: [{ name: 'MRI-1',
	item_code: 'ITEM-1', custom_particulars: 'Material Request particulars' }] };

test('Material Request defaults never dirty submitted or cancelled Work Orders', async () => {
	let fetches = 0;
	const context = load('work_order.js', {
		ui: { form: { on() {} } },
		db: { get_doc: async () => { fetches++; return source; } }
	});
	for (const status of [1, 2]) {
		const frm = workOrderForm(status);
		await context.pull_material_request_details(frm);
		assert.equal(frm.doc.custom_particulars, 'Saved Work Order particulars');
		assert.deepEqual(frm.changes, []);
	}
	assert.equal(fetches, 0);
});

test('draft Work Orders still inherit Material Request particulars and branch', async () => {
	const context = load('work_order.js', {
		ui: { form: { on() {} } }, db: { get_doc: async () => source }
	});
	const frm = workOrderForm();
	await context.pull_material_request_details(frm);
	assert.equal(frm.doc.custom_particulars, source.items[0].custom_particulars);
	assert.equal(frm.doc.custom_for_branch, 'Branch');
});

test('pending default lookup cannot overwrite a submitted, reloaded, or relinked form', async () => {
	for (const change of [
		frm => { frm.doc.docstatus = 1; },
		frm => { frm.doc = { ...frm.doc }; },
		frm => { frm.doc.material_request = 'MR-2'; }
	]) {
		let resolve;
		const context = load('work_order.js', {
			ui: { form: { on() {} } }, db: { get_doc: () => new Promise(done => { resolve = done; }) }
		});
		const frm = workOrderForm();
		const pending = context.pull_material_request_details(frm);
		change(frm);
		resolve(source);
		await pending;
		assert.deepEqual(frm.changes, []);
	}
});

test('confirming Material Request discrepancy sends one confirmed retry and reloads', async () => {
	let dialog, confirmation, reloads = 0;
	const requests = [];
	const context = load('material_request.js', {
		ui: { form: { on() {} }, Dialog: class {
			constructor(options) { Object.assign(this, options); dialog = this; }
			show() {} hide() { this.hidden = true; }
			disable_primary_action() {} enable_primary_action() {}
		} },
		model: { can_create: () => true }, get_meta: () => ({ fields: [] }),
		call: async ({ args }) => {
			// Frappe's form-encoded request arrives as strings, including booleans.
			const flag = String(args.confirm_work_orders);
			requests.push(flag);
			return { message: flag === '1' ? { updated: true } : { confirmation_required: true, message: 'Confirm' } };
		},
		confirm: (_, yes) => { confirmation = yes; }, show_alert() {}
	});
	const frm = { is_dirty: () => false, doc: { name: 'MR-1', modified: 'original', items: [] },
		reload_doc: async () => { reloads++; } };
	context.show_material_request_update_details(frm);
	dialog.primary_action({ items: [{ docname: 'MRI-1', custom_particulars: 'Changed' }] });
	await new Promise(setImmediate);
	assert.equal(reloads, 0);
	await confirmation();
	assert.deepEqual(requests, ['0', '1']);
	assert.equal(reloads, 1);
	assert.equal(dialog.hidden, true);
});

test('Quotation replaces only its own editor and restricts it to writable open submissions', () => {
	let events;
	load('quotation.js', { ui: { form: { on(doctype, handlers) {
		if (doctype === 'Quotation') events = handlers;
	} } } });
	for (const [docstatus, status, write, expected] of [
		[1, 'Open', true, 1], [1, 'Partially Ordered', true, 1],
		[0, 'Draft', true, 0], [2, 'Cancelled', true, 0],
		[1, 'Ordered', true, 0], [1, 'Lost', true, 0], [1, 'Open', false, 0]
	]) {
		const added = [], removed = [];
		events.refresh({ doc: { docstatus, status }, has_perm: () => write,
			add_custom_button: label => added.push(label), remove_custom_button: label => removed.push(label) });
		assert.equal(added.length, expected);
		assert.ok(removed.includes('Update Items'));
	}
});

test('Quotation sends particulars and reloads only after success', async () => {
	let dialog, request, reloads = 0, failure = true;
	const context = load('quotation.js', {
		ui: { form: { on() {} }, Dialog: class {
			constructor(options) { Object.assign(this, options); dialog = this; }
			show() {} hide() { this.hidden = true; }
			disable_primary_action() {} enable_primary_action() {}
		} },
		model: { can_create: () => true }, get_meta: () => ({ fields: [] }),
		call: async options => { request = options; return failure ? { exc: 'failed' } : { message: { updated: true } }; },
		show_alert() {}
	});
	const frm = { is_dirty: () => false, has_perm: () => true, doc: { name: 'QTN-1', modified: 'original',
		items: [{ name: 'ROW-1', item_code: 'ITEM-1', custom_particulars: 'Old particulars' }] },
		reload_doc: async () => { reloads++; } };
	context.show_quotation_update_details(frm);
	assert.equal(dialog.fields[0].data[0].custom_particulars, 'Old particulars');
	const values = { items: [{ docname: 'ROW-1', custom_particulars: ' New particulars ' }] };
	dialog.primary_action(values);
	await new Promise(setImmediate);
	assert.equal(reloads, 0);
	assert.ok(!dialog.hidden);
	failure = false;
	dialog.primary_action(values);
	await new Promise(setImmediate);
	assert.equal(request.method, 'cardmasters_app.cardmasters_app.api.quotation.update_details');
	assert.equal(request.args.modified, 'original');
	assert.equal(request.args.items[0].custom_particulars, 'New particulars');
	assert.equal(reloads, 1);
	assert.equal(dialog.hidden, true);
});

test('Quotation writers can remove rows without Cancel or Delete permission', () => {
	let dialog;
	const context = load('quotation.js', {
		ui: { form: { on() {} }, Dialog: class {
			constructor(options) { Object.assign(this, options); dialog = this; }
			show() {}
		} },
		model: { can_create: () => true }, get_meta: () => ({ fields: [] })
	});
	for (const [write, cancel, remove] of [[true, false, false], [true, false, true],
		[true, true, false], [true, true, true], [false, true, true]]) {
		const permissions = { write, cancel, delete: remove };
		context.show_quotation_update_details({
			is_dirty: () => false, has_perm: permission => permissions[permission],
			doc: { name: 'QTN-1', modified: 'original', items: [] }
		});
		assert.equal(dialog.fields[0].cannot_delete_rows, !write);
	}
});


test('Quotation removes Update Items after the legacy controller and preserves custom refresh', async () => {
	let events, previousCalls = 0;
	load('quotation.js', { ui: { form: { on(doctype, handlers) { if (doctype === 'Quotation') events = handlers; } } } });
	const buttons = new Set(['Update Details']);
	const frm = {
		cscript: { async custom_refresh() { previousCalls++; buttons.add('Update Items'); } },
		remove_custom_button(label) { buttons.delete(label); }
	};
	events.setup(frm);
	for (let refresh = 0; refresh < 2; refresh++) {
		buttons.add('Update Items');
		await frm.cscript.custom_refresh();
		assert.deepEqual([...buttons], ['Update Details']);
	}
	assert.equal(previousCalls, 2);
});

test('an image-only Quotation particular survives the item template lookup', () => {
    let itemEvents;
    const context = load('quotation.js', {
        ui: { form: { on(doctype, handlers) {
            if (doctype === 'Quotation Item') itemEvents = handlers;
        } } },
        db: { get_value() { assert.fail('Existing screenshot must be preserved'); } }
    });
    context.locals = { items: { row: { item_code: 'A', custom_particulars: '<p><img src="/files/proof.png"></p>' } } };
    itemEvents.item_code({}, 'items', 'row');
});

test('Delegate starts a Manufacture request for the immediate producing branch', () => {
	let open;
	const context = load('work_order.js', {
		ui: { form: { on() {} } }, model: { can_create: dt => dt === 'Material Request' },
		new_doc(dt, defaults) { open = { dt, ...defaults }; }
	});
	context.add_sourcing_buttons({
		doc: { name: 'WO-2', company: 'C', custom_for_branch: 'Cebu', custom_production_branch: 'Makati' },
		is_new: () => false,
		add_custom_button(label, click) { if (label === 'Delegate') click(); }
	});
	assert.deepEqual(open, { dt: 'Material Request', company: 'C', work_order: 'WO-2',
		material_request_type: 'Manufacture', custom_for_branch: 'Makati' });
});

test('only empty delegated rows default the configured generic item', () => {
	const changes = [];
	const context = load('material_request.js', {
		ui: { form: { on() {} } }, boot: { cardmasters_settings: { delegated_finished_good_item: 'DFG' } },
		model: { set_value(...args) { changes.push(args); } }
	});
	const doc = { material_request_type: 'Manufacture' };
	const row = { doctype: 'Material Request Item', name: 'A' };
	context.default_delegated_item({ doc }, row);
	doc.work_order = 'WO';
	context.default_delegated_item({ doc }, row);
	context.default_delegated_item({ doc }, { ...row, item_code: 'Existing' });
	doc.material_request_type = 'Purchase';
	context.default_delegated_item({ doc }, row);
	assert.deepEqual(changes, [['Material Request Item', 'A', 'item_code', 'DFG']]);
});

test('draft Work Order never takes particulars from the first of two generic rows', async () => {
	const items = ['Blue', 'Red'].map((custom_particulars, i) => ({
		name: 'ROW-' + i, item_code: 'ITEM-1', custom_particulars
	}));
	const context = load('work_order.js', {
		ui: { form: { on() {} } }, db: { get_doc: async () => ({ items }) }, msgprint() {}
	});
	const frm = workOrderForm();
	for (const id of [null, 'STALE']) {
		frm.doc.material_request_item = id;
		await context.pull_material_request_details(frm);
		assert.deepEqual(frm.changes, []);
	}
	frm.doc.material_request_item = 'ROW-1';
	await context.pull_material_request_details(frm);
	assert.equal(frm.doc.custom_particulars, 'Red');
});

test('repeated MR item codes show particulars and select the exact child row', async () => {
	let dialog, picked;
	const context = load('material_request.js', {
		ui: { form: { on() {} }, Dialog: class {
			constructor(options) { dialog = options; }
			show() {}
			hide() {}
		} },
		utils: { escape_html: String }
	});
	context.flt = value => Number(value || 0);
	context.strip_html = String;
	context.open_work_order_from_material_request_row = (frm, row) => { picked = row; };
	const items = ['Blue', 'Red'].map((custom_particulars, idx) => ({
		idx: idx + 1, name: 'MR-' + idx, item_code: 'DFG', qty: 10, custom_particulars
	}));
	await context.make_work_order_from_material_request({ doc: { items } });
	assert.match(dialog.fields[0].options[1].label, /Red/);
	await dialog.primary_action({ material_request_item: dialog.fields[0].options[1].value });
	assert.equal(picked, items[1]);
});

test('Sync Particulars follows the current Work Order review and reloads after confirmation', async () => {
	const comparison = {work_order: 'WO', issue: 'Check item link or stock unit'};
	const calls = [];
	const context = vm.createContext({
		cardmasters: {production: {}}, __: text => text,
		frappe: {
			provide() {}, xcall: async () => ({comparisons: [comparison]}),
			confirm: (_, accept) => { context.accept = accept; },
			call: async request => { calls.push(request); return {message: true}; },
			show_alert() {},
		},
		$: () => wrapper,
	});
	const wrapper = {
		find() { return this; }, remove() {}, prepend() {}, append() {},
		addClass() { return this; }, text() { return this; }, appendTo() { return this; }, on() {},
	};
	vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'production_review.js'), 'utf8'), context);
	let action, reloads = 0;
	const frm = {
		doctype: 'Work Order', doc: {name: 'WO', modified: 'now', docstatus: 1, sales_order: 'SO'},
		layout: {wrapper}, is_new: () => false, is_dirty: () => false, has_perm: () => true,
		remove_custom_button() { action = undefined; },
		add_custom_button(label, handler, group) {
			assert.equal(label, 'Sync Particulars');
			assert.equal(group, 'Options');
			action = handler;
		},
		reload_doc() { reloads++; },
	};
	const refresh = () => context.cardmasters.production.refresh(frm);
	await refresh();
	assert.equal(action, undefined);
	comparison.issue = 'Particulars';
	comparison.particulars_conflict = true;
	await refresh();
	action();
	assert.equal(calls.length, 0);
	await context.accept();
	assert.equal(calls[0].method, 'cardmasters_app.cardmasters_app.api.production_review.sync_particulars');
	assert.deepEqual({...calls[0].args}, {work_order: 'WO', modified: 'now'});
	assert.equal(reloads, 1);
	comparison.issue = '';
	delete comparison.particulars_conflict;
	await refresh();
	assert.equal(action, undefined);
});
