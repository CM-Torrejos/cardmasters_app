function uses_subcontracted_services(frm) {
	return frm.is_new() && frm.doc.is_subcontracted && !frm.doc.is_old_subcontracting_flow;
}

function apply_subcontracted_finished_good(frm) {
	const managed = Boolean(uses_subcontracted_services(frm));
	frm.fields_dict.items.grid.toggle_enable("fg_item", !managed);
	if (managed) {
		for (const row of frm.doc.items || []) {
			// ERPNext's fg_item change handler can replace the selected service with the BOM's service.
			row.fg_item = frm.subcontracting_settings?.finished_good || null;
		}
		frm.refresh_field("items");
	}
}

async function sync_subcontract_work_order_source(frm) {
	if (frm.doc.docstatus !== 0) return;
	const doc = frm.doc;
	const work_order = doc.is_subcontracted && doc.custom_work_order;
	if (work_order && frm.source_lookup?.work_order !== work_order) {
		frm.source_lookup = {
			work_order,
			result: frappe.xcall("cardmasters_app.cardmasters_app.event_handlers.purchase_order.get_work_order_source",
				{ work_order }),
		};
	}
	let source;
	try {
		source = work_order ? await frm.source_lookup.result : {};
	} catch (error) {
		if (frm.source_lookup?.work_order === work_order) frm.source_lookup = null;
		throw error;
	}
	if (frm.doc !== doc || (doc.is_subcontracted && doc.custom_work_order) !== work_order) return;
	const previous = frm.subcontract_source_doc === doc ? frm.subcontract_source : {};
	frm.subcontract_source_doc = doc;
	frm.subcontract_source = source;
	const changes = [];
	for (const row of doc.items || []) {
		const values = {};
		for (const [field, name] of Object.entries(previous)) {
			if (row[field] === name && !row[field + "_item"] && source[field] !== name) values[field] = null;
		}
		for (const [field, name] of Object.entries(source)) {
			if ((!row[field] || field in values) && !row[field + "_item"]) values[field] = name;
		}
		if (Object.keys(values).length) changes.push(frappe.model.set_value(row.doctype, row.name, values));
	}
	await Promise.all(changes);
}

register_procurement_items("Purchase Order", {
	method: "cardmasters_app.cardmasters_app.event_handlers.purchase_order.get_procurement_service_rows",
	argument: "purchase_order",
	after_append(frm) {
		apply_subcontracted_finished_good(frm);
		return sync_subcontract_work_order_source(frm);
	},
});

frappe.ui.form.on("Purchase Order", {
	setup(frm) {
		// The legacy controller adds Tools after modern refresh handlers run.
		frm.cscript.custom_refresh = () => frm.remove_custom_button(__("Link to Material Request"), __("Tools"));
		$(document).off("shown.bs.modal.purchaseParticulars").on("shown.bs.modal.purchaseParticulars", () => show_order_particulars(frm));
	},
	async onload(frm) {
		if (frm.is_new()) {
			frm.subcontracting_settings = await frappe.xcall(
				"cardmasters_app.cardmasters_app.event_handlers.purchase_order.get_subcontracting_settings"
			);
		}
	},

	onload_post_render(frm) {
		const standard_query = frm.fields_dict.items.grid.get_field("item_code").get_query;
		frm.set_query("item_code", "items", function (...args) {
			const query = standard_query.apply(this, args);
			if (uses_subcontracted_services(frm)) {
				const allowed = frm.subcontracting_settings.service_items;
				query.filters.item_code = ["in", allowed.length ? allowed : [""]];
			}
			return query;
		});
	},

	refresh(frm) {
		apply_subcontracted_finished_good(frm);
		return sync_subcontract_work_order_source(frm);
	},
	custom_work_order: sync_subcontract_work_order_source,
	is_subcontracted(frm) {
		apply_subcontracted_finished_good(frm);
		return sync_subcontract_work_order_source(frm);
	},
	is_old_subcontracting_flow: apply_subcontracted_finished_good,
});

frappe.ui.form.on("Purchase Order Item", {
	items_add(frm, cdt, cdn) {
		if (uses_subcontracted_services(frm)) {
			locals[cdt][cdn].fg_item = frm.subcontracting_settings?.finished_good || null;
		}
		return sync_subcontract_work_order_source(frm);
	},
});

// Keep ERPNext's Update Items controls and submission intact. Annotate the native item cell
// by child ID so two purchases using the same generic code are distinguishable.
function show_order_particulars(frm) {
	const dialog = window.cur_dialog;
	const grid = dialog?.fields_dict?.trans_items?.grid;
	if (cur_frm !== frm || !grid || dialog.title !== __("Update Items")) return;
	const by_name = new Map(frm.doc.items.map(row => [row.name, row.custom_particulars]));
	const item = grid.docfields.find(df => df.fieldname === "item_code");
	if (!item || ![...by_name.values()].some(Boolean)) return;
	item.formatter = (code, df, options, row) => {
		const text = by_name.get(row?.docname);
		const label = frappe.utils.escape_html(code || "");
		if (!text) return label;
		const details = frappe.utils.escape_html(strip_html(text));
		return `<span title="${details}">${label} · ${details}</span>`;
	};
	grid.refresh();
}
