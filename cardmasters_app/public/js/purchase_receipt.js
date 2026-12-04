register_procurement_items("Purchase Receipt", {
	method: "cardmasters_app.cardmasters_app.api.purchase_receipt.get_procurement_service_rows",
	argument: "purchase_receipt",
});

frappe.ui.form.on("Purchase Receipt", {
	setup(frm) {
		frm.set_query("sales_order", "items", () => ({
			filters: { company: frm.doc.company, docstatus: 1 },
		}));
	},
});
