frappe.provide("cardmasters.updates");

(() => {
    const api = "cardmasters_app.cardmasters_app.services.sales_order_updates.";
    const call = (method, args) => frappe.xcall(api + method, args);
    const labels = {
        item_code: __("Item Code"), delivery_date: __("Delivery Date"), custom_delivery_time: __("Delivery Time"),
        qty: __("Quantity"), rate: __("Rate"), uom: __("UOM"), conversion_factor: __("Conversion Factor"),
        custom_particulars: __("Particulars"), customer: __("Customer"), contact_person: __("Contact Person"),
        customer_address: __("Billing Address"), shipping_address_name: __("Shipping Address")
    };
    const headers = ["customer", "contact_person", "customer_address", "shipping_address_name"];
    const fields = Object.keys(labels).filter(k => !headers.includes(k));
    const esc = value => frappe.utils.escape_html(String(value ?? ""));
    const stamp = value => frappe.datetime.str_to_user(value);
    const button = (label, action) => $('<button type="button" class="btn btn-default btn-xs ml-2">')
        .text(label).on("click", action);
    const pretty = (key, value) => {
        if (value == null || value === "") return "—";
        if (key !== "custom_particulars") return esc(value);
        const t = document.createElement("template");
        t.innerHTML = String(value);
        t.content.querySelectorAll("p,br,div,li").forEach(el => el.after("\n"));
        t.content.querySelectorAll("img").forEach(el => el.replaceWith(__("[Image]")));
        const plain = t.content.textContent.trim();
        return esc(plain) + (plain !== value ? `<details><summary>${__("Stored text")}</summary>${esc(value)}</details>` : "");
    };

    function summary(before, after) {
        const lines = [];
        const entry = (label, change, from, to, style) => {
            lines.push(`<tr class="${style}"><td>${esc(label)}</td><td>${esc(change)}</td><td>${from}</td><td>${to}</td></tr>`);
        };
        const changed = (label, old, row, keys) => {
            for (const k of keys) {
                if (String(old[k] ?? "") !== String(row[k] ?? "")) {
                    entry(label, labels[k], pretty(k, old[k]), pretty(k, row[k]), "table-warning");
                }
            }
        };
        changed(__("Order"), before, after, headers);
        const byName = new Map(after.rows.filter(r => r.docname).map(r => [r.docname, r]));
        const describe = row => fields.map(k => `${esc(labels[k])}: ${pretty(k, row[k])}`).join("<br>");
        before.rows.forEach((old, i) => {
            const row = byName.get(old.docname);
            const label = `#${i + 1} · ${old.item_code}`;
            if (row) changed(label, old, row, fields);
            else entry(label, __("Removed"), describe(old), "—", "table-danger");
        });
        after.rows.filter(row => !row.docname || !before.rows.some(r => r.docname === row.docname))
            .forEach(row => entry(row.item_code, __("Added"), "—", describe(row), "table-success"));
        if (!lines.length) return "";
        return `<div style="max-height:34vh;overflow:auto"><table class="cm-update-diff table table-bordered table-sm"
            style="white-space:pre-wrap;overflow-wrap:anywhere;table-layout:fixed">
            <thead><tr><th style="width:20%">${__("Item")}</th><th style="width:18%">${__("Change")}</th>
            <th>${__("Original")}</th><th>${__("New value")}</th></tr></thead><tbody>${lines.join("")}</tbody></table></div>`;
    }

    function view(records, title) {
        const d = new frappe.ui.Dialog({title, size: "large", fields: [{fieldtype: "HTML", fieldname: "log"}]});
        const body = d.fields_dict.log.$wrapper;
        for (const r of records) {
            const box = $("<section class='mb-4'>").appendTo(body);
            $("<h5>").text(`${r.name} · ${__(r.status)}`).appendTo(box);
            $("<p>").text(`${r.requested_by} · ${stamp(r.creation)} · ${r.reason}`).appendTo(box);
            box.append(summary(r.original, r.proposal));
            if (r.revisions.length > 1) {
                const revisions = $("<details>").append($("<summary>").text(__("Revision history"))).appendTo(box);
                r.revisions.forEach(v => {
                    revisions.append($("<p>").text(`${v.user} · ${stamp(v.date)} · ${v.reason || ""}`));
                    revisions.append(summary(r.original, v.proposal));
                });
            }
            if (r.reviewed_by) $("<p>").text(`${__(r.status)} · ${r.reviewed_by} · ${stamp(r.reviewed_on)} · ${r.remarks}`).appendTo(box);
            if (r.approved) box.append(summary(r.original, r.approved));
        }
        d.show();
    }

    function resolve(frm, r, action, remarks, dialog) {
        return call("resolve", {sales_order: frm.doc.name, request_name: r.name, version: r.modified, action, remarks})
            .then(() => { dialog?.hide(); return frm.reload_doc(); });
    }
    function reject(frm, r, dialog) {
        frappe.prompt([{fieldname: "remarks", fieldtype: "Small Text", label: __("Reason (optional)")}],
            values => resolve(frm, r, "Reject", values.remarks, dialog), __("Reject request"), __("Reject"));
    }

    async function setup(frm, open) {
        const name = frm.doc.name;
        frm.__refresh_update_request = () => setup(frm, open);
        const token = frm.__updates_token = (frm.__updates_token || 0) + 1;
        frm.layout.wrapper.find(".cm-update-banner").remove();
        if (frm.doc.docstatus !== 1) return;
        frm.remove_custom_button(__("Update Request History"), __("Actions"));
        frm.remove_custom_button(__("Update Items"));
        frm.remove_custom_button(__("Update Items"), __("Update"));
        const ctx = await call("context", {sales_order: name});
        if (frm.doc.name !== name || token !== frm.__updates_token) return;
        const r = ctx.pending;
        const owner = r?.requested_by === frappe.session.user;
        const canOpen = r ? (!r.stale && ctx.access.enabled &&
            (owner ? ctx.access.request : ctx.access.approve)) : ctx.access.approve || ctx.access.request;
        const launch = async () => {
            if (frm.is_dirty()) return frappe.msgprint(__("Save or reload the Sales Order before updating items."));
            const latest = await call("context", {sales_order: name});
            if (frm.doc.name !== name) return;
            if (latest.modified !== frm.doc.modified || latest.pending?.stale ||
                (latest.pending && !latest.access.approve && latest.pending.requested_by !== frappe.session.user) ||
                JSON.stringify(latest.access) !== JSON.stringify(ctx.access) || (r && !latest.pending)) {
                await frm.reload_doc();
                return frappe.msgprint(__("Order or request changed. Review the refreshed order and try again."));
            }
            return open(latest);
        };
        if (canOpen) frm.add_custom_button(__("Update Items"), launch);
        if (ctx.history) frm.add_custom_button(__("Update Request History"), async () =>
            view(await call("history", {sales_order: name}), __("Update Request History")), __("Actions"));
        if (!r) return;
        const banner = $('<div class="cm-update-banner alert alert-warning mb-2">');
        $("<strong>").text(__("Update pending approval")).appendTo(banner);
        banner.append($("<span>").text(` · ${r.requested_by} · ${stamp(r.creation)} ${r.reason}`));
        if (r.stale) banner.append($("<p>").text(__("Order details or customer eligibility changed. Withdraw or reject this request and submit a fresh proposal.")));
        if (!ctx.access.enabled) banner.append($("<p>").text(__("Requests are disabled. Pending requests can be rejected or withdrawn.")));
        banner.append(button(canOpen ? (owner ? __("Edit Request") : __("Review Changes")) : __("View Request"),
            canOpen ? launch : () => view([r], __("Proposed changes"))));
        if (owner) banner.append(button(__("Withdraw"), () => frappe.confirm(__("Withdraw this request?"),
            () => resolve(frm, r, "Withdraw"))));
        else if (ctx.access.approve) banner.append(button(__("Reject"), () => reject(frm, r)));
        frm.layout.wrapper.prepend(banner);
    }

    function decorate(dialog, frm, ctx) {
        const r = ctx.pending;
        const block = dialog.fields_dict.request_summary.$wrapper;
        if (r) {
            block.append($("<strong>").text(`${r.requested_by} · ${stamp(r.creation)}`));
            if (ctx.access.approve) {
                block.append(button(__("Reject"), () => reject(frm, r, dialog)));
                block.append($("<p>").text(r.reason));
            }
            block.append($("<h6 class='mt-2'>").text(__("Requested changes")));
            block.append(summary(r.original, r.proposal));
        }
        if (ctx.access.request) block.append($("<p class='text-muted'>").text(
            __("The Sales Order stays unchanged until approval.")));
        const table = dialog.fields_dict.trans_items;
        const validation = $('<div class="cm-update-validation">').appendTo(block);
        function highlight() {
            const issues = [];
            const current = table.df.data || [];
            const byName = new Map(current.map(row => [row.docname, row]));
            for (const item of frm.doc.items) {
                const b = ctx.balances[item.name];
                if (!b) continue;
                const row = byName.get(item.name);
                const proposed = row?.item_code === item.item_code ? flt(row.qty) * flt(row.conversion_factor) : 0;
                if (flt(proposed, 9) < Math.min(b.ordered, b.minimum)) {
                    issues.push(__("Row {0} · Proposed {1}, allocated {2}, manufactured {3} ({4})",
                        [item.idx, flt(proposed, 9), b.allocation, b.manufactured, item.stock_uom]));
                }
            }
            validation.toggleClass("alert alert-danger", !!issues.length).text(issues.join(" · "));
            if (!r) return;
            for (const gr of table.grid.grid_rows || []) {
                if (!gr?.doc || !gr.wrapper) continue;
                const old = r.original.rows.find(x => x.docname === gr.doc.docname);
                gr.wrapper.find(".grid-static-col[data-fieldname]").each(function () {
                    const key = this.dataset.fieldname;
                    const diff = old && fields.includes(key) && String(old[key] ?? "") !== String(gr.doc[key] ?? "");
                    this.classList.toggle("cm-update-added", !old);
                    this.classList.toggle("cm-update-changed", !!diff);
                });
            }
        }
        table.$wrapper.on("change input click", frappe.utils.debounce(highlight, 200));
        highlight();
    }

    async function send(dialog, frm, ctx, rows, values, name) {
        const r = ctx.pending;
        const args = {sales_order: frm.doc.name, modified: ctx.modified, request_name: r?.name,
            version: r?.modified, proposal: {rows}};
        for (const k of headers) {
            const field = k === "customer" ? "new_customer" : k;
            if (dialog.fields_dict[field]) args.proposal[k] = values[field] || null;
        }
        if (dialog.__submitting) return;
        dialog.__submitting = true;
        dialog.disable_primary_action();
        try {
            const approving = ctx.access.approve;
            if (approving) Object.assign(args, {action: "Approve", project_name: name});
            else args.reason = values.request_reason || "";
            await call(approving ? "resolve" : "submit_request", args);
            dialog.hide();
            frappe.show_alert({message: approving ? __("Sales Order updated") : __("Request saved for approval"), indicator: "green"});
            await frm.reload_doc();
        } finally {
            dialog.__submitting = false;
            dialog.enable_primary_action();
        }
    }
    Object.assign(cardmasters.updates, {setup, decorate, send});
})();
