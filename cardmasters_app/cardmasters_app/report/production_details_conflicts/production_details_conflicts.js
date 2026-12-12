frappe.query_reports["Production Details Conflicts"] = {
    filters: [
        { fieldname: "sales_order", label: __("Sales Order"), fieldtype: "Link", options: "Sales Order" },
        { fieldname: "include_completed", label: __("Include Completed"), fieldtype: "Check", default: 0 }
    ]
};
