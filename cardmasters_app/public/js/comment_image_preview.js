(() => {
	const observed = new WeakSet();
	const selector = '.timeline-item[data-doctype="Comment"] .timeline-message-box > .content img[src]';

	function unavailable(image, message) {
		const note = document.createElement("span");
		note.className = "text-muted";
		note.textContent = message;
		const link = image.closest("a");
		const imageOnlyLink = link && link.childElementCount === 1
			&& link.firstElementChild === image && !link.textContent.trim();
		if (imageOnlyLink) {
			link.replaceWith(note);
		} else {
			image.replaceWith(note);
		}
	}

	async function verify(image) {
		let url;
		try {
			url = new URL(image.currentSrc || image.src);
		} catch {
			return;
		}
		if (url.origin !== location.origin || !/^\/(?:private\/)?files\//.test(url.pathname)) return;

		// An already decoded image can still be visible after its File has been deleted.
		const visibility = image.style.visibility;
		image.style.visibility = "hidden";
		let message = __("Thumbnail preview is unavailable.");
		try {
			const response = await fetch(url, { method: "HEAD", cache: "no-store", mode: "same-origin" });
			if (response.ok && !response.headers.get("Content-Type")?.startsWith("text/html")) {
				const onError = () => unavailable(image, message);
				image.addEventListener("error", onError, { once: true });
				if (image.complete && !image.naturalWidth) onError();
				else image.style.visibility = visibility;
				return;
			}
			if ([404, 410].includes(response.status)) {
				message = __("Image attachment not found. Thumbnail preview is no longer available.");
			}
		} catch {
			// Offline and permission failures cannot establish that an attachment was deleted.
		}
		unavailable(image, message);
	}

	$(document).on("form-refresh", (_event, frm) => {
		const items = frm.timeline?.timeline_items_wrapper?.[0];
		if (!items || observed.has(items)) return;
		observed.add(items);
		const checked = new WeakSet();
		function checkImages() {
			for (const image of items.querySelectorAll(selector)) {
				if (checked.has(image)) continue;
				checked.add(image);
				verify(image);
			}
		}
		// Frappe rebuilds these items on attachment removal and inserts new comments in place.
		new MutationObserver(checkImages).observe(items, { childList: true, subtree: true });
		checkImages();
	});
})();
