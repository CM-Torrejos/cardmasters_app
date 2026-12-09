// Copyright (c) 2025, Shan Torrejos and contributors
// For license information, please see license.txt

frappe.ui.form.on('Artist Card', {
    onload: set_delivery_defaults,
    sales_order: set_delivery_defaults,
    material_request(frm) {
        if (!frm.doc.sales_order) return set_delivery_defaults(frm);
    },
    refresh: function(frm) {
        
        if (cardmasters.utils && cardmasters.utils.sales_order_print_preview) {
            cardmasters.utils.sales_order_print_preview(frm);
        } else {
            console.error('Cardmasters Utils not loaded. Check hooks.py');
        }
        
        // Only show action buttons in Layouting state on saved docs
        if (frm.doc.workflow_state === "Layouting" && !frm.is_new()) {
            
            // 1) Start button
            if (!frm.doc.timesheet || !frm.doc.timesheet.length) {
                frm.add_custom_button('Start', () => {
                    const now = frappe.datetime.now_datetime();
                    const row = frm.add_child('timesheet');
                    row.from_time = now;
                    
                    frm.refresh_field('timesheet');
                    frm.save(); // Single save
                }).addClass('btn-primary');
            }
            
            const last = frm.doc.timesheet ? frm.doc.timesheet.slice(-1)[0] : null;
            
            // 2) Pause button
            if (last && last.from_time && !last.to_time) {
                frm.add_custom_button('Pause', () => {
                    const now = frappe.datetime.now_datetime();
                    frappe.model.set_value(last.doctype, last.name, 'to_time', now);
                    
                    const mins = moment.duration(moment(now).diff(moment(last.from_time))).asMinutes();
                    frappe.model.set_value(last.doctype, last.name, 'time_in_minutes', mins);
                    
                    calculate_and_set_total(frm);
                    frm.save(); // Single save
                }).addClass('btn-danger');
                
            // 3) Resume button
            } else if (last && last.to_time) {
                frm.add_custom_button('Resume', () => {
                    const now = frappe.datetime.now_datetime();
                    const row = frm.add_child('timesheet');
                    row.from_time = now;
                    
                    frm.refresh_field('timesheet');
                    frm.save(); // Single save
                }).addClass('btn-success');
            }
        }
    }
});

// Sets finished_total_time on the client side before save
function calculate_and_set_total(frm) {
    const total = (frm.doc.timesheet || [])
        .reduce((sum, r) => sum + (r.time_in_minutes || 0), 0);
    
    frm.set_value('finished_total_time', total);
}
async function set_delivery_defaults(frm) {
    if (!frm.is_new()) return;
    const doc = frm.doc;
    const sales_order = doc.sales_order;
    const material_request = doc.material_request;
    const source = sales_order || material_request;
    const request = frm.__delivery_defaults_request = (frm.__delivery_defaults_request || 0) + 1;
    if (!source && request === 1) return;

    const previous_date = doc.delivery_date;
    const previous_time = doc.delivery_time;
    let date = null;
    // When the Sales Order is removed, discard the time inherited from it.
    let time = frm.__delivery_time_from_order === doc || !previous_time ? frappe.datetime.now_time() : previous_time;
    if (source) {
        const {message} = sales_order
            ? await frappe.db.get_value("Sales Order", sales_order, ["delivery_date", "custom_delivery_time"])
            : await frappe.db.get_value("Material Request", material_request, "schedule_date");
        if (!message) return;
        date = (sales_order ? message.delivery_date : message.schedule_date) || null;
        if (sales_order) time = message.custom_delivery_time || null;
    }
    if (frm.doc !== doc || !frm.is_new() || request !== frm.__delivery_defaults_request) return;
    const values = {};
    if (doc.delivery_date === previous_date) values.delivery_date = date;
    if (doc.delivery_time === previous_time) {
        values.delivery_time = time;
        frm.__delivery_time_from_order = sales_order ? doc : null;
    }
    return frm.set_value(values);
}
