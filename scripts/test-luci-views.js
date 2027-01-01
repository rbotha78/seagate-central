#!/usr/bin/env node
/*
 * Headless render test for the Seagate Central LuCI "Disk Temperature" view
 * (openwrt/files/www/luci-static/resources/view/status/smart.js).
 *
 * Runs the real view script against a tiny DOM stub and fails if the graph
 * is not drawn: in particular the <svg> root must live in the SVG namespace
 * (LuCI's E('svg') would create an HTMLUnknownElement via
 * document.createElement(), whose SVG children never render — the bug this
 * test was added for).
 *
 * Usage: node scripts/test-luci-views.js
 */

'use strict';

const assert = require('assert');
const fs = require('fs');
const path = require('path');

const SVG_NS = 'http://www.w3.org/2000/svg';
const VIEW = path.join(__dirname, '..', 'openwrt', 'files', 'www',
    'luci-static', 'resources', 'view', 'status', 'smart.js');

if (!String.prototype.format) {
    String.prototype.format = function() {
        const args = Array.prototype.slice.call(arguments);
        let i = 0;
        return this.replace(/%[.\d]*[dsf]/g, function(spec) {
            const value = args[i++];
            const conv = spec[spec.length - 1];
            if (conv === 'd') return String(parseInt(value, 10));
            if (conv === 'f') return Number(value).toFixed(1);
            return String(value);
        });
    };
}

function makeNode(ns, name) {
    const node = {
        namespaceURI: ns,
        nodeName: name,
        attributes: {},
        children: [],
        textContent: '',
        clientWidth: 0,
        setAttribute: function(key, value) {
            this.attributes[key] = String(value);
            if (key === 'style')
                this.attributes.style = String(value);
        },
        getAttribute: function(key) { return this.attributes[key]; },
        appendChild: function(child) {
            this.children.push(child);
            return child;
        },
        removeChild: function(child) {
            const index = this.children.indexOf(child);
            if (index >= 0) this.children.splice(index, 1);
            return child;
        },
        get firstChild() { return this.children[0] || null; },
        querySelector: function(selector) {
            if (selector.charAt(0) !== '#') return null;
            const id = selector.slice(1);
            const stack = [this];
            while (stack.length) {
                const cur = stack.shift();
                if (cur.attributes && cur.attributes.id === id) return cur;
                if (cur.children) stack.push.apply(stack, cur.children);
            }
            return null;
        }
    };
    return node;
}

function collect(node, predicate, out) {
    out = out || [];
    if (!node || typeof node !== 'object') return out;
    if (predicate(node)) out.push(node);
    if (node.children) node.children.forEach(function(child) {
        collect(child, predicate, out);
    });
    return out;
}

function makeE() {
    return function E(name, attrs, children) {
        if (!children && (attrs === undefined || Array.isArray(attrs) || typeof attrs === 'string'))
            children = attrs, attrs = null;
        const node = makeNode('http://www.w3.org/1999/xhtml', name);
        if (attrs)
            Object.keys(attrs).forEach(function(key) { node.setAttribute(key, attrs[key]); });
        if (Array.isArray(children))
            children.forEach(function(child) {
                if (typeof child === 'string') node.textContent += child;
                else if (child) node.appendChild(child);
            });
        else if (typeof children === 'string')
            node.textContent = children;
        else if (children)
            node.appendChild(children);
        return node;
    };
}

function loadView(options) {
    const source = fs.readFileSync(VIEW, 'utf8');
    const polls = [];

    const documentStub = {
        createElementNS: function(ns, name) { return makeNode(ns, name); },
        createElement: function(name) { return makeNode('http://www.w3.org/1999/xhtml', name); }
    };

    const E = makeE();

    const viewStub = { extend: function(def) { return def; } };
    const fsStub = { read: function() { return Promise.resolve(options.text); } };
    const pollStub = { add: function(fn, interval) { polls.push({ fn: fn, interval: interval }); } };
    const LStub = {
        resolveDefault: function(promise, dflt) {
            return Promise.resolve(promise).then(function(v) {
                return (v === null || v === undefined) ? dflt : v;
            });
        }
    };
    // Run the first redraw synchronously so the attached-layout pass is exercised.
    function raf(fn) { fn(); }

    // The view script ends with `return view.extend({...});`, so evaluate it
    // as a function body that returns the view definition.
    const evaluate = new Function(
        'view', 'fs', 'poll', 'E', '_', 'L', 'requestAnimationFrame', 'document',
        source);
    const definition = evaluate(viewStub, fsStub, pollStub, E, function(s) { return s; },
        LStub, raf, documentStub);
    return { definition: definition, polls: polls };
}

function main() {
    const history = [
        [1798819000, 30], [1798819020, 31], [1798819040, 29], [1798819060, 31]
    ];
    const state = {
        time: 1798819060, device: '/dev/sda', exit: 0, standby: false,
        health: 'PASSED', temp: 31, reallocated: 0, pending: 0,
        uncorrectable: 0, crc: 4, power_on_hours: 3, history: history
    };

    const loaded = loadView({ text: JSON.stringify(state) });
    const view = loaded.definition;
    const root = view.render(state);

    const svgs = collect(root, function(n) { return n.nodeName === 'svg'; });
    assert.strictEqual(svgs.length, 1, 'expected exactly one <svg> element');
    const svg = svgs[0];
    assert.strictEqual(svg.namespaceURI, SVG_NS,
        'svg root must be created in the SVG namespace (E("svg") is an HTMLUnknownElement)');
    assert.ok(svg.children.length > 0, 'svg has no drawn children');

    const lines = collect(svg, function(n) { return n.nodeName === 'line'; });
    const polylines = collect(svg, function(n) { return n.nodeName === 'polyline'; });
    assert.ok(lines.length >= 2, 'expected grid lines, got ' + lines.length);
    assert.strictEqual(polylines.length, 1, 'expected one temperature polyline');
    assert.strictEqual(polylines[0].getAttribute('points').split(' ').length, 4,
        'polyline should have one point per temperature sample');

    const texts = collect(svg, function(n) { return n.nodeName === 'text'; })
        .map(function(n) { return n.textContent; });
    assert.ok(texts.some(function(t) { return /°C/.test(t); }),
        'missing axis label: ' + JSON.stringify(texts.slice(0, 4)));

    const legend = collect(root, function(n) { return n.attributes && n.attributes.id === 'smart-cur'; });
    assert.strictEqual(legend.length, 1, 'legend current value missing');
    assert.strictEqual(legend[0].textContent, '31');

    // Theme colours: the plot must not paint its own white background; text
    // and grid follow the LuCI theme (light/dark) via CSS variables.
    assert.ok(/background:transparent/.test(svg.getAttribute('style')),
        'graph must use a transparent background: ' + svg.getAttribute('style'));
    assert.ok(!/#fff|#000/i.test(svg.getAttribute('style') + ' ' +
        collect(svg, function(n) { return n.attributes && n.attributes.style; })
            .map(function(n) { return n.attributes.style; }).join(' ')),
        'graph styles must not hard-code light-theme colours');
    assert.ok(/var\(--text-color-/.test(
        collect(svg, function(n) { return n.nodeName === 'text'; })[0].getAttribute('style')),
        'text should follow the theme text colour');

    assert.strictEqual(loaded.polls.length, 1, 'expected one poll registration');
    assert.strictEqual(loaded.polls[0].interval, 5, 'poll interval should be 5 s');

    // Second render with more samples (as the 5 s poll would do).
    const more = Object.assign({}, state, {
        history: history.concat([[1798819080, 33], [1798819100, 32]])
    });
    view.update(svg, root, more);
    const polylines2 = collect(svg, function(n) { return n.nodeName === 'polyline'; });
    assert.strictEqual(polylines2[0].getAttribute('points').split(' ').length, 6,
        'update should redraw all sampled points');

    // Empty history: placeholder text instead of a graph.
    const empty = Object.assign({}, state, { history: [] });
    const rootEmpty = view.render(empty);
    const svgEmpty = collect(rootEmpty, function(n) { return n.nodeName === 'svg'; })[0];
    const emptyTexts = collect(svgEmpty, function(n) { return n.nodeName === 'text'; })
        .map(function(n) { return n.textContent; }).join(' ');
    assert.ok(/No temperature samples yet/.test(emptyTexts),
        'empty history should show a placeholder: ' + emptyTexts);

    // The overview include must also parse and return a table row set.
    const includeSource = fs.readFileSync(
        path.join(__dirname, '..', 'openwrt', 'files', 'www', 'luci-static',
            'resources', 'view', 'status', 'include', '26_smart.js'), 'utf8');
    const includeView = { extend: function(def) { return def; } };
    const include = new Function('baseclass', 'fs', 'L', 'E', '_', includeSource)(
        includeView, { read: function() { return Promise.resolve(''); } },
        { resolveDefault: function(p, d) { return Promise.resolve(p).then(function(v) { return v == null ? d : v; }); } },
        makeE(), function(s) { return s; });
    const table = include.render(state);
    assert.strictEqual(table.nodeName, 'table', 'overview include must return a table');
    const includeText = collect(table, function() { return true; })
        .map(function(n) { return n.textContent || ''; }).join(' ');
    assert.ok(/PASSED/.test(includeText), 'overview include should show health');
    assert.ok(/31/.test(includeText), 'overview include should show temperature');

    console.log('LuCI view render tests passed');
}

main();
