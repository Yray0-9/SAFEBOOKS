/* Execute the shared notification helper without making application requests. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '../../..');
const read = name => fs.readFileSync(path.join(root, name), 'utf8').replace(/\r\n/g, '\n');
const shared = read('static/js/app_shared.js');
const flow = shared.slice(shared.indexOf('    const escapeHtml ='), shared.indexOf('    const confirmLogout ='));
const make = bootstrap => {
    let now = 0;
    let nextTimer = 0;
    const timers = new Map();
    const listeners = {};
    const context = {document: {hidden: false, addEventListener(key, handler) {listeners[key] = handler;}, createElement() {
        return {attributes: {}, classes: new Set(), height: 64,
            style: {setProperty(key, value) {this[key] = value;}},
            setAttribute(key, value) {this.attributes[key] = value;},
            remove() {
                if (this.parent) this.parent.children.splice(this.parent.children.indexOf(this), 1);
                this.parent = null;
            },
            get classList() {return {add: value => this.classes.add(value)};},
        };
    }}};
    context.performance = {now: () => now};
    context.window = {
        innerHeight: 720,
        addEventListener(key, handler) {listeners[key] = handler;},
        setTimeout(handler, delay) {
            const id = ++nextTimer;
            timers.set(id, {handler, due: now + delay});
            return id;
        },
        clearTimeout(id) {timers.delete(id);},
    };
    if (bootstrap) context.window.bootstrap = {Toast: class {}};
    context.container = {
        children: [],
        appendChild(element) {this.children.push(element); element.parent = this;},
        getBoundingClientRect() {
            return {bottom: 42 + this.children.reduce((height, child) => height + child.height + 16, 0)};
        },
    };
    context.advance = duration => {
        const target = now + duration;
        while (true) {
            const upcoming = [...timers].sort((a, b) => a[1].due - b[1].due)[0];
            if (!upcoming || upcoming[1].due > target) break;
            const [id, timer] = upcoming;
            now = timer.due;
            timers.delete(id);
            timer.handler();
        }
        now = target;
    };
    context.resize = height => {context.window.innerHeight = height; listeners.resize();};
    context.visibility = hidden => {context.document.hidden = hidden; listeners.visibilitychange?.();};
    vm.runInNewContext(flow + '\nthis.notify = showToast; this.enqueue = queueToast;', context);
    return context;
};
for (const bootstrap of [true, false]) {
    const page = make(bootstrap);
    page.notify(null, 'No target');
    assert.equal(page.container.children.length, 0);
    for (const level of ['', 'success', 'warning', 'danger', 'info', 'safebooks-toast-welcome']) {
        page.notify(page.container, 'Synthetic <img src=x onerror=bad()> notice', level, {delay: 2400});
        const toast = page.container.children.at(-1);
        assert(toast.className.includes('safebooks-toast'));
        assert(toast.className.includes(level));
        assert(!toast.innerHTML.includes('<img'));
        assert(toast.innerHTML.includes('&lt;img'));
        assert.equal(toast.attributes.role, 'status');
        assert.equal(toast.attributes['aria-live'], 'polite');
        assert.equal(toast.attributes['aria-atomic'], 'true');
        assert(toast.classes.has('show'), 'Toast must be visible with or without Bootstrap JS');
        page.advance(2399);
        assert.equal(toast.parent, page.container);
        page.advance(1);
        assert.equal(toast.parent, null);
    }
    page.notify(page.container, '');
    assert(page.container.children.at(-1).innerHTML.includes('Action completed.'));
    page.advance(2800);
    assert.equal(page.container.children.length, 0);
    page.notify(page.container, 'Repeated validation warning');
    const repeated = page.container.children.at(-1);
    page.advance(2000);
    for (let i = 0; i < 20; i++) page.notify(page.container, 'Repeated validation warning');
    assert.equal(page.container.children.length, 1, 'Identical active notices must not stack');
    page.notify(page.container, 'Another warning');
    page.notify(page.container, 'Repeated validation warning', 'danger');
    assert.equal(page.container.children.length, 3, 'Different messages or severity remain independent');
    page.advance(800);
    assert.equal(repeated.parent, null, 'Repeated notices cannot extend the original timer');
    page.notify(page.container, 'Repeated validation warning');
    assert.equal(page.container.children.length, 3, 'A later notice can show again after cleanup');
}

// Distinct Undo cards share the same queue as normal feedback.
const page = make(true);
const expired = [];
const cards = Array.from({length: 7}, (_, id) => {
    const element = page.document.createElement();
    element.id = id;
    const cancel = page.enqueue(page.container, element, {delay: 8000, onExpire: () => expired.push(id)});
    return {element, cancel};
});
const ids = () => page.container.children.map(card => card.id);
assert.deepEqual(ids(), [0, 1, 2, 3]);
page.advance(1000);
cards[1].cancel();
assert.deepEqual(ids(), [0, 2, 3, 4]);
assert.deepEqual(expired, [], 'Cancelling one Undo must not commit any deletion');
page.advance(7000);
assert.deepEqual(expired, [0, 2, 3]);
assert.deepEqual(ids(), [4, 5, 6], 'Queued notices appear in FIFO order as slots become free');
page.advance(1000);
assert.deepEqual(expired, [0, 2, 3, 4], 'The fifth notice gets eight seconds from promotion');
cards[5].cancel();
page.advance(6999);
assert.deepEqual(expired, [0, 2, 3, 4]);
page.advance(1);
assert.deepEqual(expired, [0, 2, 3, 4, 6]);
assert.deepEqual(ids(), []);

const resized = make(false);
const resizeExpired = [];
for (let id = 0; id < 5; id++) {
    const element = resized.document.createElement();
    element.id = id;
    resized.enqueue(resized.container, element, {delay: 8000, onExpire: () => resizeExpired.push(id)});
}
const resizedIds = () => resized.container.children.map(card => card.id);
resized.advance(2000);
resized.resize(220); // only two complete cards fit
assert.deepEqual(resizedIds(), [0, 1]);
resized.advance(6000);
assert.deepEqual(resizeExpired, [0, 1]);
assert.deepEqual(resizedIds(), [2, 3]);
assert.equal(resized.container.children[0].style['--safebooks-toast-progress-delay'], '-2000ms');
resized.advance(5999);
assert.deepEqual(resizeExpired, [0, 1]);
resized.resize(720);
assert.deepEqual(resizedIds(), [2, 3, 4], 'Extra room can promote waiting cards');
resized.advance(1);
assert.deepEqual(resizeExpired, [0, 1, 2, 3]);

const hidden = make(true);
hidden.visibility(true);
hidden.notify(hidden.container, 'Waiting for the tab');
hidden.advance(30000);
assert.equal(hidden.container.children.length, 0);
hidden.visibility(false);
assert.equal(hidden.container.children.length, 1);
hidden.advance(2800);
assert.equal(hidden.container.children.length, 0);

const mixed = make(true);
for (let id = 0; id < 4; id++) mixed.notify(mixed.container, `Visible notice ${id}`);
const action = mixed.document.createElement();
let actionExpired = false;
const cancelWaiting = mixed.enqueue(mixed.container, action, {delay: 8000, onExpire: () => {actionExpired = true;}});
mixed.notify(mixed.container, 'Waiting notice');
mixed.notify(mixed.container, 'Waiting notice');
cancelWaiting();
mixed.advance(2800);
assert.equal(mixed.container.children.length, 1, 'Duplicate queued feedback should appear once');
mixed.advance(9000);
assert.equal(actionExpired, false, 'Cancelling a waiting action must never expire it');
assert.equal(mixed.container.children.length, 0);
for (const base of ['templates/base/bookkeeper_base.html', 'templates/admin_panel/admin_base.html']) {
    const source = read(base);
    assert(source.includes('toast-container position-fixed top-0 end-0'));
    assert.equal((source.match(/id="uiToastContainer"/g) || []).length, 1);
}
for (const page of ['clients', 'financial_records', 'financial_records_client']) {
    assert(!read(`templates/base/${page}.html`).includes('{% block toast_container %}'));
}
const fallback = read('static/js/admin_settings_page.js');
assert(fallback.includes('position-fixed top-0 end-0'));
assert(!fallback.includes('position-fixed bottom-0 end-0'));
const css = read('static/css/style.css');
assert(css.includes('@media (prefers-reduced-motion: reduce) {\n    .safebooks-toast'));
assert(css.includes('animation: safebooks-toast-enter 180ms ease-out'));
const toastContainerCss = css.match(/\.safebooks-toast-container\s*\{([^}]+)\}/)[1];
assert(toastContainerCss.includes('pointer-events: none'));
assert(!/max-height|overflow-y/.test(toastContainerCss));
assert(!css.includes('.safebooks-toast-container:not(:empty)'));
console.log('Toast tests passed: FIFO order, counts, independent Undo, viewport changes, queued deduplication, visibility, timing, and cleanup.');
