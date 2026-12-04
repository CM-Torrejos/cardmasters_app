// Observe the natural height of the active row. Animate its wrapper so the
// animation never feeds its own intermediate heights back into the observer.
(() => {
    const fields = ':is([data-fieldname="custom_particulars"], [data-fieldname="particulars"], [data-fieldname="custom_item_specifics"])';
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let row;
    let previousHeight;
    let animation;

    const observer = new ResizeObserver(() => {
        if (!row || !row.isConnected) return;

        const height = row.offsetHeight;
        if (!height || height === previousHeight) return;

        const wrapper = row.closest('.grid-row');
        const start = animation ? wrapper.getBoundingClientRect().height : previousHeight;
        animation?.cancel();
        animation = null;

        if (height < previousHeight && start > height && !reducedMotion.matches) {
            animation = wrapper.animate(
                [{ minHeight: start + 'px' }, { minHeight: height + 'px' }],
                { duration: 200, easing: 'ease-out' }
            );
            animation.onfinish = () => { animation = null; };
        }
        previousHeight = height;
    });

    document.addEventListener('focusin', event => {
        const next = event.target.closest('.form-grid .grid-row .editable-row');
        if (next === row) return;

        observer.disconnect();
        animation?.cancel();
        animation = null;
        row = next?.querySelector(fields) ? next : null;
        if (row) {
            previousHeight = row.offsetHeight;
            observer.observe(row);
        }
    });
})();
