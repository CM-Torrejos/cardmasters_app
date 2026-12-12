const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function setup(role, pending) {
    const calls = [];
    const buttons = {};
    const original = {docname: "ROW", item_code: "PVC", qty: 5, rate: 10, conversion_factor: 1};
    const request = pending ? {name: "REQ", requested_by: "rep", creation: "today", modified: "v2",
        original: {rows: [original]}, proposal: {rows: [{...original, qty: 9}]}, reason: "More"} : null;
    const ctx = {modified: "v1", access: {approve: role === "head", request: role !== "head", enabled: true},
        balances: {}, pending: request};
    const el = {find() {return this;}, remove() {}, append() {return this;}, prepend() {}, appendTo() {return this;},
        text() {return this;}, on() {return this;}, toggleClass() {return this;}};
    const frm = {doc: {name: "SO", docstatus: 1, modified: "v1", customer: "C", items: [{...original, name: "ROW"}]},
        layout: {wrapper: el}, is_dirty: () => false, reload_doc() {},
        add_custom_button(label, action) {buttons[label] = action;}, remove_custom_button(label) {delete buttons[label];}};
    let dialog;
    const frappe = {
        session: {user: role}, datetime: {str_to_user: s => s}, provide() {}, show_alert() {},
        utils: {escape_html: s => s, debounce: fn => fn}, get_meta: () => ({fields: []}),
        ui: {form: {on() {}}, Dialog: class {
            constructor(options) {
                dialog = this;
                Object.assign(this, options);
                this.fields_dict = Object.fromEntries(options.fields.map(df => [df.fieldname, {df, $wrapper: el, grid: {grid_rows: []}}]));
            }
            show() {} hide() {} disable_primary_action() {} enable_primary_action() {}
            get_values() {return {trans_items: this.fields_dict.trans_items.df.data};}
        }},
        xcall: async (method, args) => {
            if (method.endsWith(".context")) return ctx;
            if (method.endsWith(".customer_edit_status")) return {customer: "C", locked: true, modified: "v1"};
            calls.push({method, args});
        }
    };
    const context = vm.createContext({frappe, cardmasters: {updates: {}, procurement: {}}, $: () => el,
        __: s => s, flt: Number, console});
    for (const file of ["sales_order/updates.js", "sales_order_refactored.js"]) {
        const source = fs.readFileSync(path.join(__dirname, "..", file), "utf8");
        vm.runInContext(source.replace("function set_update_items_button(frm)", "globalThis.setupButton = function(frm)"), context);
    }
    return {calls, buttons, frm, setupButton: context.setupButton, dialog: () => dialog};
}

test("requesting sends only a proposal, even with stock reservations", async () => {
    const app = setup("rep", false);
    app.frm.doc.items[0].stock_reserved_qty = 2;
    await app.setupButton(app.frm);
    await app.buttons["Update Items"]();
    assert.equal(app.dialog().primary_action_label, "Request Update");
    app.dialog().fields_dict.trans_items.df.data[0].qty = 8;
    await app.dialog().update_items();
    assert.equal(app.calls.length, 1);
    assert.match(app.calls[0].method, /\.submit_request$/);
    assert.equal(app.calls[0].args.proposal.rows[0].qty, 8);
    assert.equal(app.frm.doc.items[0].qty, 5);
});

test("approver sees the proposed row and can correct it before applying", async () => {
    const app = setup("head", true);
    await app.setupButton(app.frm);
    await app.buttons["Update Items"]();
    assert.equal(app.dialog().primary_action_label, "Approve & Update");
    assert.equal(app.dialog().fields_dict.trans_items.df.data[0].qty, 9);
    app.dialog().fields_dict.trans_items.df.data[0].qty = 7;
    app.dialog().primary_action();
    assert.equal(app.calls[0].args.action, "Approve");
    assert.equal(app.calls[0].args.version, "v2");
    assert.equal(app.calls[0].args.proposal.rows[0].qty, 7);
});

test("other representatives cannot open the pending editor", async () => {
    const app = setup("other", true);
    await app.setupButton(app.frm);
    assert.equal(app.buttons["Update Items"], undefined);
});

test("direct updates remain available for approvers without a pending proposal", async () => {
    const app = setup("head", false);
    await app.setupButton(app.frm);
    await app.buttons["Update Items"]();
    assert.equal(app.dialog().primary_action_label, "Update");
});
