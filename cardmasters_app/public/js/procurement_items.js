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

async function update_sales_order_access(frm, grid_row) {
	if (!grid_row) return;
	const row = grid_row.doc;
	const code = row.item_code;
	const is_procurement = code && await procurement_service_flag(frm, code);
	if (row !== grid_row.doc || row.item_code !== code) return;

	const field = grid_row.docfields.find(df => df.fieldname === "sales_order");
	const direct_receipt_item = frm.doctype === "Purchase Receipt" && frm.doc.docstatus === 0
		&& !frm.doc.is_return && code && !row.purchase_order && !row.purchase_order_item
		&& !row.sales_order_item;
	const default_read_only = grid_row.grid.docfields.find(df => df.fieldname === "sales_order").read_only;
	const read_only = is_procurement || (!direct_receipt_item && default_read_only);
	field.read_only = read_only ? 1 : 0;
	grid_row.toggle_editable("sales_order", !read_only);
}

function register_procurement_items(doctype, options) {
	frappe.ui.form.on(doctype, {
		setup(frm) {
			frm.procurement_service_flags = new Map();
			$(frm.wrapper).on("grid-row-render", (event, grid_row) => {
				if (grid_row.doc.parentfield === "items") update_sales_order_access(frm, grid_row);
			});
		},

		onload(frm) {
			frm.procurement_service_flags.clear();
		},
		refresh(frm) {
			if (frm.doc.docstatus === 0 && !frm.doc.is_return) {
				frm.add_custom_button(__("Sales Order"), () => {
					frappe.prompt({
						fieldname: "sales_order",
						fieldtype: "Link",
						options: "Sales Order",
						label: __("Sales Order"),
						reqd: 1,
						get_query: () => ({ filters: { company: frm.doc.company, docstatus: 1 } }),
					}, async ({ sales_order }) => {
						const { message: rows } = await frappe.call({
							method: options.method,
							args: { sales_order, [options.argument]: frm.doc },
							freeze: true,
						});
						if (!rows.length) {
							frappe.msgprint(__("This Sales Order has no remaining procurement service rows to append."));
							return;
						}
						for (const values of rows) {
							frm.add_child("items", values);
						}
						options.after_append?.(frm);
						frm.refresh_field("items");
						frm.dirty();
						await frm.trigger("calculate_taxes_and_totals");
					}, __("Get Items From Sales Order"), __("Append Items"));
				}, __("Get Items From"));
			}
		},
	});

	frappe.ui.form.on(doctype + " Item", {
		form_render(frm, cdt, cdn) {
			return update_sales_order_access(frm, frm.fields_dict.items.grid.grid_rows_by_docname[cdn]);
		},

		async item_code(frm, cdt, cdn) {
			const row = locals[cdt][cdn];
			const code = row.item_code;
			await update_sales_order_access(frm, frm.fields_dict.items.grid.grid_rows_by_docname[cdn]);
			if (frm.doc.is_return || !code || (row.sales_order && row.sales_order_item)) return;

			const is_procurement = await procurement_service_flag(frm, code);
			if (is_procurement && frm.doc.items.includes(row)
				&& row.item_code === code && !(row.sales_order && row.sales_order_item)) {
				frappe.msgprint({
					title: __("Procurement Service Item Detected"),
					message: __("Create the {0} from the Sales Order, or use Get Items From → Sales Order to append the linked item. Remove the manually entered row if the appended row replaces it.", [__(doctype)]),
					indicator: "orange",
				});
			}
		},
	});
}
