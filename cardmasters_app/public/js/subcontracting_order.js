frappe.ui.form.on("Subcontracting Order Item", {
	async form_render(frm, cdt, cdn) {
		// Existing rows and rows built by the order mapper can predate the link-field fetch.
		const row = frappe.get_doc(cdt, cdn);
		const item = row.item_code;
		if (!item) return;

		const { message } = await frappe.db.get_value("Item", item, "has_batch_no");
		const grid_row = frm.fields_dict.items.grid.get_row(cdn);
		if (grid_row?.doc === row && row.item_code === item) {
			row.custom_has_batch_no = Number(message?.has_batch_no || 0);
			grid_row.grid_form?.layout.refresh_dependency();
		}
	},
});
