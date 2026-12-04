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

register_procurement_items("Purchase Order", {
	method: "cardmasters_app.cardmasters_app.event_handlers.purchase_order.get_procurement_service_rows",
	argument: "purchase_order",
	after_append: apply_subcontracted_finished_good,
});

frappe.ui.form.on("Purchase Order", {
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

	refresh: apply_subcontracted_finished_good,
	is_subcontracted: apply_subcontracted_finished_good,
	is_old_subcontracting_flow: apply_subcontracted_finished_good,
});

frappe.ui.form.on("Purchase Order Item", {
	items_add(frm, cdt, cdn) {
		if (frm.doc.__manufacture_request) locals[cdt][cdn].material_request = frm.doc.__manufacture_request;
		if (uses_subcontracted_services(frm)) {
			locals[cdt][cdn].fg_item = frm.subcontracting_settings?.finished_good || null;
		}
	},
});
