function procurement_service_flag(frm, code) {
	if (!frm.procurement_service_flags.has(code)) {
		const request = frappe.db.get_value("Item", code, "custom_procurement_service_item")
			.then(result => Boolean(cint(result.message?.custom_procurement_service_item)))
			.catch(error => {
				frm.procurement_service_flags.delete(code);
				throw error;
			});
		frm.procurement_service_flags.set(code, request);
	}
	return frm.procurement_service_flags.get(code);
}

function manual_purchase_row(frm, row) {
	return frm.doc.docstatus === 0 && !frm.doc.is_return && !frm.doc.is_subcontracted
		&& !row.purchase_order && !row.purchase_order_item && !row.purchase_invoice_item;
}

function purchase_source_access(frm, row, retail) {
	const grid = frm.fields_dict.items.grid.grid_rows_by_docname?.[row.name];
	const manual = manual_purchase_row(frm, row);
	// A Purchase MR supplies the upstream SO. A supporting Manufacture MR has no item link.
	const editable = manual && !row.material_request_item && (retail || !row.sales_order_item);
	for (const [field, allowed] of [
		["sales_order", editable],
		["material_request", manual && (!row.sales_order_item || !!row.material_request_item)],
	]) {
		frappe.meta.get_docfield(row.doctype, field, row.name).read_only = allowed ? 0 : 1;
		grid?.toggle_editable(field, Boolean(allowed));
	}
	if (frm.doctype === "Purchase Order") {
		const id = frappe.meta.get_docfield(row.doctype, "material_request_item", row.name);
		// The server enforces exact rows for Purchase requests. Supporting inputs use only the header.
		id.mandatory_depends_on = null;
		id.reqd = 0;
	}
}

async function refresh_purchase_access(frm, row) {
	const code = row.item_code;
	const retail = code && await procurement_service_flag(frm, code);
	if (row.item_code === code && frm.doc.items.includes(row)) purchase_source_access(frm, row, retail);
}

function purchase_candidates(company, source_type, source_name, item_code) {
	return frappe.xcall("cardmasters_app.cardmasters_app.services.procurement_items.get_candidates",
		{ company, source_type, source_name, item_code });
}

function choose_purchase_line(lines) {
	const options = lines.map(line => ({
		value: line.name,
		label: __("Row {0} · {1} · {2}", [line.idx, frappe.utils.escape_html(strip_html(line.custom_particulars || line.item_code)),
			line.qty ? format_number(line.qty) + " " + line.uom : __("Fully covered")]),
	}));
	return new Promise(resolve => {
		const dialog = new frappe.ui.Dialog({
			title: __("Which item are you buying?"),
			fields: [{ fieldtype: "Select", fieldname: "detail", label: __("Order item"),
				options: [{ value: "", label: "" }, ...options], reqd: 1 }],
			primary_action_label: __("Select"),
			primary_action({ detail }) {
				resolve(lines.find(line => line.name === detail));
				dialog.hide();
			},
			onhide() { resolve(null); },
		});
		dialog.show();
	});
}

async function resolve_purchase_line(frm, row, changed) {
	if (!manual_purchase_row(frm, row)) return;
	const doc = frm.doc;
	const token = {};
	frm.purchase_lookups.set(row, token);
	const current = () => frm.doc === doc && doc.items.includes(row) && manual_purchase_row(frm, row)
		&& frm.purchase_lookups.get(row) === token;
	const retail = row.item_code && await procurement_service_flag(frm, row.item_code);
	if (!current()) return;

	const had_request = !!row.material_request_item;
	const had_detail = row.sales_order_item || had_request;
	if (had_detail) {
		if (had_request && changed !== "sales_order") row.sales_order = null;
		row.sales_order_item = row.material_request_item = null;
		Object.assign(row, { custom_particulars: null, qty: null, stock_qty: null, rate: 0,
			price_list_rate: 0, discount_percentage: 0, discount_amount: 0, amount: 0,
			batch_no: null, serial_and_batch_bundle: null, rejected_serial_and_batch_bundle: null,
			received_qty: null, received_stock_qty: null, rejected_qty: 0 });
		frm.refresh_field("items");
		await frm.trigger("calculate_taxes_and_totals");
		if (!current()) return;
	}
	purchase_source_access(frm, row, retail);
	if (!row.item_code) return;
	const request = row.material_request;
	if (request) {
		const type = await frappe.db.get_value("Material Request", request, "material_request_type");
		if (!current() || type.message?.material_request_type === "Manufacture") {
			if (current() && retail) frappe.msgprint(__("Choose a Purchase request for this item."));
			return;
		}
	} else if (!retail || !row.sales_order) return;

	const { sales_order, item_code } = row;
	const matches = () => current() && row.sales_order === sales_order && row.item_code === item_code
		&& row.material_request === request;
	const lines = await purchase_candidates(doc.company, request ? "Material Request" : "Sales Order",
		request || sales_order, item_code);
	if (!matches()) return;
	if (!lines.length) {
		frappe.msgprint(__("This document has no matching line. Choose another source or item."));
		return;
	}
	const line = lines.length === 1 ? lines[0] : await choose_purchase_line(lines);
	if (!matches() || !line) return;
	if (request) row.material_request_item = line.name;
	row.sales_order = line.sales_order || null;
	row.sales_order_item = line.sales_order_item || null;
	row.custom_particulars = line.custom_particulars;
	const qty = line.stock_qty / (row.conversion_factor || 1);
	// Populate the suggestion like a mapped row. A synthetic qty event fetches the
	// price list again and can restore a rate just cleared on a source change.
	row.qty = qty;
	row.stock_qty = line.stock_qty;
	if (frm.doctype === "Purchase Receipt") {
		row.received_qty = qty;
		row.received_stock_qty = line.stock_qty;
	}
	frm.dirty();
	await frm.trigger("calculate_taxes_and_totals");
	if (!current()) return;
	if (!qty) {
		// ERPNext normalizes empty quantities to zero while calculating totals.
		row.qty = row.stock_qty = row.received_qty = row.received_stock_qty = null;
		frappe.show_alert({ indicator: "orange", message: __("Already covered. Enter a quantity for an additional purchase.") });
	}
	purchase_source_access(frm, row, retail);
	frm.refresh_field("items");
}

function append_purchase_items(frm, options) {
	const doc = frm.doc;
	frappe.prompt([
		{ fieldname: "sales_order", fieldtype: "Link", options: "Sales Order", label: __("Sales Order"),
			reqd: 1, get_query: () => ({ filters: { company: doc.company, docstatus: 1 } }) },
		{ fieldname: "covered", fieldtype: "Check", label: __("Include fully covered items") },
	], async ({ sales_order, covered }) => {
		async function append(selected_rows) {
			if (frm.doc !== doc) return;
			const { message: rows } = await frappe.call({ method: options.method,
				args: { sales_order, [options.argument]: doc, ...(selected_rows && { selected_rows }) }, freeze: true });
			if (frm.doc !== doc) return;
			if (!rows.length) return frappe.msgprint(__("No more matching items to append."));
			const extras = [];
			for (const values of rows) {
				const row = frm.add_child("items", values);
				if (!values.qty) extras.push(row);
			}
			await options.after_append?.(frm);
			frm.dirty();
			await frm.trigger("calculate_taxes_and_totals");
			for (const row of extras) row.qty = row.received_qty = row.stock_qty = row.received_stock_qty = null;
			if (extras.length) frappe.show_alert({ indicator: "orange", message: __("Enter quantities for fully covered items.") });
			frm.refresh_field("items");
		}
		if (!covered) return append();
		const linked = new Set(doc.items.map(row => row.sales_order_item));
		const lines = (await purchase_candidates(doc.company, "Sales Order", sales_order))
			.filter(line => !linked.has(line.name));
		if (frm.doc !== doc) return;
		if (!lines.length) return frappe.msgprint(__("No more matching items to append."));
		const dialog = new frappe.ui.Dialog({
			title: __("Select purchases"),
			fields: [{ fieldtype: "MultiCheck", fieldname: "rows", columns: 1, sort_options: false,
				options: lines.map(line => ({ value: line.name, checked: !!line.qty,
					label: frappe.utils.escape_html([line.idx, strip_html(line.custom_particulars || line.item_code),
						line.qty ? line.qty + " " + line.uom : __("Fully covered")].join(" · ")) })) }],
			primary_action_label: __("Append Items"),
			primary_action({ rows }) {
				if (!rows?.length) return frappe.msgprint(__("Select at least one item."));
				dialog.hide();
				return append(rows);
			},
		});
		dialog.show();
	}, __("Get Items From Sales Order"), __("Append Items"));
}

function register_procurement_items(doctype, options) {
	frappe.ui.form.on(doctype, {
		setup(frm) {
			frm.purchase_lookups = new WeakMap();
			// Wait for the native item lookup to supply UOM and conversion factor first.
			frm.cscript.custom_item_code = (doc, cdt, cdn) => {
				const row = locals[cdt][cdn];
				if (row?.parentfield === "items") return resolve_purchase_line(frm, row, "item_code");
			};
			frm.procurement_service_flags = new Map();
			frm.set_query("material_request", "items", () => ({
				filters: { company: frm.doc.company, docstatus: 1, material_request_type: ["in", ["Purchase", "Manufacture"]] },
			}));
			$(frm.wrapper).on("grid-row-render", (event, grid_row) => {
				if (grid_row.doc.parentfield === "items") refresh_purchase_access(frm, grid_row.doc);
			});
		},
		onload(frm) {
			frm.procurement_service_flags.clear();
		},
		validate(frm) {
			return Promise.all(frm.doc.items.map(row => refresh_purchase_access(frm, row)));
		},
		refresh(frm) {
			if (frm.doc.docstatus === 0 && !frm.doc.is_return && frappe.model.can_read("Sales Order")) {
				frm.add_custom_button(__("Sales Order"), () => append_purchase_items(frm, options), __("Get Items From"));
			}
		},
	});
	const resolve = field => (frm, cdt, cdn) => resolve_purchase_line(frm, locals[cdt][cdn], field);
	frappe.ui.form.on(doctype + " Item", {
		items_add(frm, cdt, cdn) {
			if (frm.doc.__procurement_source) Object.assign(locals[cdt][cdn], frm.doc.__procurement_source);
		},
		form_render: (frm, cdt, cdn) => refresh_purchase_access(frm, locals[cdt][cdn]),
		material_request: resolve("material_request"),
		sales_order: resolve("sales_order"),
	});
}
