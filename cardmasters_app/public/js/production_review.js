frappe.provide("cardmasters.production");

if (frappe.realtime && !cardmasters.production.listening) {
    cardmasters.production.listening = true;
    frappe.realtime.on("cm_sales_order_request", ({doctype, name}) => {
        const frm = window.cur_frm;
        if (!frm || frm.doctype !== doctype || frm.doc.name !== name) return;
        if (doctype === "Work Order") cardmasters.production.refresh(frm);
        else frm.__refresh_update_request?.();
    });
}

cardmasters.production.refresh = async function (frm) {
    const token = (frm.__production_review_token || 0) + 1;
    frm.__production_review_token = token;
    const wrapper = frm.layout.wrapper;
    wrapper.find(".cm-production-review").remove();
    const wo = frm.doctype === "Work Order";
    const doc = frm.doc;
    if (wo) frm.remove_custom_button(__("Sync Particulars"), __("Options"));
    if (frm.is_new() || doc.docstatus === 2 || (!wo && doc.docstatus !== 1)) return;
    if (wo && (!doc.sales_order || doc.custom_production_type === "Backjob" ||
        ["Closed", "Stopped"].includes(doc.status))) return;

    const args = { sales_order: wo ? doc.sales_order : doc.name };
    if (wo) args.work_order = doc.name;
    const banner = $('<div class="cm-production-review alert mb-2"></div>');
    let result;
    try {
        result = await frappe.xcall("cardmasters_app.cardmasters_app.api.production_review.get_review", args);
    } catch (error) {
        if (token === frm.__production_review_token) {
            wrapper.prepend(banner.addClass("alert-warning").text(__("Production comparison unavailable. Reload to retry.")));
        }
        return;
    }
    if (token !== frm.__production_review_token || frm.doc.name !== doc.name) return;
    if (wo && frm.has_perm("write") && !frm.is_dirty() &&
        result.comparisons?.some(row => row.work_order === doc.name && row.particulars_conflict)) {
        const modified = doc.modified;
        frm.add_custom_button(__("Sync Particulars"), () => {
            frappe.confirm(__("Replace Work Order particulars with the current particulars from the linked Sales Order item?"), async () => {
                if (frm.doc !== doc || token !== frm.__production_review_token) return;
                if (frm.is_dirty()) return frappe.msgprint(__("Save your changes before syncing particulars."));
                const {message: changed} = await frappe.call({
                    method: "cardmasters_app.cardmasters_app.api.production_review.sync_particulars",
                    args: {work_order: doc.name, modified},
                    freeze: true,
                });
                await frm.reload_doc();
                frappe.show_alert(changed ? __("Particulars synced.") : __("Particulars already match."));
            });
        }, __("Options"));
    }
    if (result.pending) {
        const notice = $('<div class="cm-production-review alert alert-warning mb-2"></div>');
        const names = {removed: __("Remove item"), custom_particulars: __("Particulars"),
            custom_delivery_time: __("Delivery Time"), qty: __("Quantity"), uom: __("UOM")};
        notice.append($("<strong>").text(__("Pending Sales Order changes by {0}", [result.pending.user])));
        notice.append($("<p>").text(__("Production may continue with the current approved instructions.")));
        const details = $("<details>").appendTo(notice);
        details.append($("<summary>").text(__("View proposed changes")));
        for (const c of result.pending.changes) {
            const label = names[c.field] || __(frappe.model.unscrub(c.field));
            const display = value => {
                if (c.field !== "custom_particulars" || !value) return value ?? "—";
                const t = document.createElement("template");
                t.innerHTML = value;
                t.content.querySelectorAll("p,div,li,br").forEach(el => el.after("\n"));
                t.content.querySelectorAll("img").forEach(el => el.replaceWith(__("[Image]")));
                return t.content.textContent.trim();
            };
            const change = c.field === "removed" ? label : `${label}: ${display(c.before)} → ${display(c.after)}`;
            details.append($("<div>").css({whiteSpace: "pre-wrap", overflowWrap: "anywhere"}).text(change));
        }
        wrapper.prepend(notice);
    }
    const conflicts = (result.comparisons || []).filter(row => row.issue);
    const unfinished = conflicts.filter(row => row.status !== "Completed");
    const balances = Object.values(result.balances || {});
    const messages = [];
    if (unfinished.length) {
        messages.push(wo ? __("Production details need review. Verify the instructions with Sales.") :
            __("{0} unfinished Work Order(s) need review.", [unfinished.length]));
    } else if (conflicts.length) {
        messages.push(__("Completed Work Orders with different details or links to review ({0})", [conflicts.length]));
    }
    if (balances.some(b => b.minimum > b.ordered)) messages.push(__("Production exceeds an ordered quantity."));
    if (balances.some(b => b.ambiguous)) messages.push(__("Check inconsistent Work Order links before changing quantities."));
    if (balances.some(b => b.archived_output)) messages.push(__("Manufactured totals include output from archived Work Orders."));
    if (messages.length) {
        banner.addClass(unfinished.length ? "alert-danger" : conflicts.length && messages.length === 1 ? "alert-secondary" : "alert-warning");
        banner.append($("<span>").text(messages.join(" ")));
        if (conflicts.length) {
            $('<button type="button" class="btn btn-xs btn-default ml-2"></button>')
                .text(__("Compare Details")).appendTo(banner)
                .on("click", () => cardmasters.production.compare(args.sales_order, [...unfinished,
                    ...conflicts.filter(row => row.status === "Completed")]));
        }
        wrapper.prepend(banner);
    }
    return result;
};

cardmasters.production.compare = function (order, rows) {
    const dialog = new frappe.ui.Dialog({
        title: __("Compare production details"), size: "large",
        fields: [{fieldtype: "HTML", fieldname: "comparison"}]
    });
    const body = dialog.fields_dict.comparison.$wrapper;
    const link = (type, name) => $("<a>").attr({
        href: frappe.utils.get_form_link(type, name), target: "_blank", rel: "noopener"
    }).text(name);
    for (const row of rows) {
        const section = $('<section class="mb-4"></section>').appendTo(body);
        section.append(link("Sales Order", order), document.createTextNode(" · " + __("Row {0}", [row.row_number || "?"]) + " / "),
            link("Work Order", row.work_order), $("<span>").text(" · " + __(row.status)));
        if (!row.changes.length) section.append($("<p>").text(row.issue));
        for (const change of row.changes) {
            section.append($('<h6 class="mt-3"></h6>').text(change.label));
            const grid = $('<div class="row"></div>').appendTo(section);
            for (const [title, value] of [[__("Sales Order"), change.sales], [__("Work Order"), change.production]]) {
                const col = $('<div class="col-sm-6"></div>').appendTo(grid);
                col.append($('<small class="text-muted"></small>').text(title));
                // Never insert user-provided rich text as executable markup.
                const block = $('<div class="border rounded p-2"></div>').css({
                    whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxHeight: "40vh", overflow: "auto"
                }).appendTo(col);
                if (/<[a-z][^>]*>/i.test(value)) {
                    const template = document.createElement("template");
                    template.innerHTML = value;
                    template.content.querySelectorAll("br,p,div,li").forEach(el => el.after("\n"));
                    template.content.querySelectorAll("img").forEach(el => el.replaceWith(__("[Image]")));
                    block.text(template.content.textContent.trim());
                    const source = $("<details>").append($("<summary>").text(__("Show stored text")));
                    source.append($("<div>").text(value)).appendTo(block);
                } else block.text(value || __("Empty"));
            }
        }
    }
    dialog.show();
};
