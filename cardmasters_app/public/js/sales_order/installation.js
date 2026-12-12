(() => {
	const NO = "No Installation";
	const YES = "For Installation";

	function candidates() {
		const settings = frappe.boot.cardmasters_settings || {};
		return new Set(cint(settings.enable_installation_smart_prompt)
			? (settings.installation_candidate_items || []).map(row => row.item_code)
			: []);
	}

	function reset_installation(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		const value = !row.item_code || candidates().has(row.item_code) ? "" : NO;
		return frappe.model.set_value(cdt, cdn, "custom_installation", value);
	}

	frappe.ui.form.on("Sales Order Item", {
		item_code: reset_installation,
		// Grid duplication copies even fields marked no_copy.
		items_add: reset_installation,
	});

	function confirm_installation(frm, workflow = false) {
		if (frm.doc.docstatus !== 0 || (!workflow && !frappe.validated)) return;
		const codes = candidates();
		const rows = frm.doc.items.filter(row => codes.has(row.item_code) && !row.custom_installation);
		if (!rows.length) return;

		// Frappe freezes the page before running workflow handlers.
		if (workflow) frappe.dom.unfreeze();
		return new Promise((resolve, reject) => {
			let confirmed = false;
			// Layout.render inserts section breaks into dialog.fields. Keep row bindings separate.
			const bindings = rows.map(row => ({ row, fieldname: "installation_" + row.idx }));
			const fields = bindings.map(({ row, fieldname }) => ({
				fieldname,
				fieldtype: "Select",
				label: frappe.utils.escape_html(
					`#${row.idx} · ${row.item_code} · ${row.item_name || ""} × ${row.qty}`
				),
				options: ["", NO, YES],
				reqd: 1,
			}));
			const dialog = new frappe.ui.Dialog({
				title: __("Confirm Installation Requirements"),
				fields,
				secondary_action_label: __("Set Unanswered to No Installation"),
				secondary_action() {
					for (const { fieldname } of bindings) {
						if (!dialog.get_value(fieldname)) dialog.set_value(fieldname, NO);
					}
				},
				primary_action_label: __("Confirm and Continue"),
				primary_action(values) {
					for (const { row, fieldname } of bindings) {
						row.custom_installation = values[fieldname];
					}
					frm.dirty();
					frm.refresh_field("items");
					confirmed = true;
					dialog.hide();
				},
				onhide() {
					if (confirmed) {
						if (workflow) frappe.dom.freeze();
						resolve();
					} else if (workflow) {
						frm.selected_workflow_action = null;
						reject(new Error(__("Installation confirmation cancelled")));
					} else {
						frappe.validated = false;
						resolve();
					}
				},
			});
			dialog.show();
		});
	}

	frappe.ui.form.on("Sales Order", {
		before_save: frm => confirm_installation(frm),
		before_workflow_action: frm => confirm_installation(frm, true),
	});
})();
