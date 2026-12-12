frappe.ui.form.on("Cardmasters Settings", {
	after_save(frm) {
		Object.assign(frappe.boot.cardmasters_settings ||= {}, {
			enable_installation_smart_prompt: frm.doc.enable_installation_smart_prompt,
			installation_candidate_items: (frm.doc.installation_candidate_items || []).map(({ item_code }) => ({ item_code })),
		});
	},
	setup(frm) {
		frm.set_query("subcontracted_service_items", () => ({
			filters: { disabled: 0, has_variants: 0, is_stock_item: 0 },
		}));
		frm.set_query("subcontracted_finished_good_item", () => ({
			filters: { disabled: 0, has_variants: 0, is_stock_item: 1, is_sub_contracted_item: 1, default_bom: ["!=", ""] },
		}));
		frm.set_query("default_bom_company", () => ({
			filters: { is_group: 0 },
		}));
	},
});
