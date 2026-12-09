const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { test } = require("node:test");
const { join } = require("node:path");

const script = fs.readFileSync(join(__dirname, "../comment_image_preview.js"), "utf8");
const origin = "https://desk.example";

test("a timeline redraw checks even cached images without changing the editor or comment", async () => {
	let refresh, redraw;
	const images = [];
	const requests = [];
	const items = { querySelectorAll(selector) {
		assert.equal(selector, '.timeline-item[data-doctype="Comment"] .timeline-message-box > .content img[src]');
		return images;
	} };
	vm.runInNewContext(script, {
		URL, location: { origin }, __: (value) => value,
		document: { createElement: () => ({}) },
		$: () => ({ on(event, handler) {
			assert.equal(event, "form-refresh");
			refresh = handler;
		} }),
		MutationObserver: class {
			constructor(callback) { redraw = callback; }
			observe(target) { assert.equal(target, items); }
		},
		async fetch(url, options) {
			requests.push(url.href);
			assert.equal(options.method, "HEAD");
			assert.equal(options.cache, "no-store");
			if (url.pathname.endsWith("offline")) throw Error("offline");
			const status = Number(url.pathname.split("/").pop());
			return { ok: status === 200, status, headers: { get: () => "image/png" } };
		}
	});
	function add(path) {
		const image = {
			src: new URL(path, origin).href, style: { visibility: "" },
			complete: true, naturalWidth: 1024, closest: () => null,
			addEventListener() {}, replaceWith(note) { this.note = note.textContent; },
		};
		images.push(image);
		return image;
	}
	const available = add("/private/files/200?fid=original");
	const cached = add("/files/404");
	const denied = add("/private/files/403");
	const offline = add("/files/offline");
	add("https://external.example/files/404");
	refresh(null, { timeline: { timeline_items_wrapper: [items] } });
	assert.equal(cached.style.visibility, "hidden");
	await new Promise(setImmediate);
	assert.equal(available.style.visibility, "");
	assert.match(cached.note, /not found/);
	assert.equal(denied.note, "Thumbnail preview is unavailable.");
	assert.equal(offline.note, denied.note);
	const gone = add("/files/410");
	redraw();
	await new Promise(setImmediate);
	assert.match(gone.note, /not found/);
	assert.equal(requests.length, 5);
	assert.equal(requests[0], available.src);
});
