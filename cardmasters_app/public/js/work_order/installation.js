frappe.ui.form.on("Work Order", {
	refresh(frm) {
		const status = frm.doc.custom_installation;
		const active = status === "Ongoing Installation";
		frm.set_df_property("custom_installation", "read_only", active || status === "Installed");
		if (frm.doc.docstatus !== 1 || !frm.has_perm("write") || !frm.doc.custom_has_manufacture_entry) return;
		if (!active && status !== "For Installation") return;

		const label = active ? __("Complete Installation") : __("Start Installation");
		frm.add_custom_button(label, async () => {
			if (frm.is_dirty()) {
				frappe.msgprint(__("Save your changes before updating installation."));
				return;
			}
			await frm.set_value("custom_installation", active ? "Installed" : "Ongoing Installation");
			await frm.save("Update");
		});
	},
});
