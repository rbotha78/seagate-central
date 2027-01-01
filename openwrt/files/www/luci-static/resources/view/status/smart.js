'use strict';
'require view';
'require fs';
'require poll';

/* Realtime disk temperature graph.
 *
 * Data comes from /tmp/seagate-smart.json, published every 20 s by
 * /usr/bin/seagate-smart-sampler (procd service seagate-smart).  The
 * sampler keeps the last 120 samples of temperature history, so the graph
 * shows up to 40 minutes at 20 s resolution and fills in from an empty
 * history when the box has just booted.
 */

var STATE_FILE = '/tmp/seagate-smart.json';
var MAX_POINTS = 120;
var POLL_INTERVAL = 5;

function readState() {
	return L.resolveDefault(fs.read(STATE_FILE), '').then(function(text) {
		if (!text)
			return null;

		try {
			return JSON.parse(text);
		}
		catch (e) {
			return null;
		}
	});
}

function niceStep(span) {
	if (span <= 10)
		return 2;
	if (span <= 25)
		return 5;
	if (span <= 50)
		return 10;
	return 20;
}

return view.extend({
	load: function() {
		return readState();
	},

	render: function(state) {
		var self = this;

		// The root must be in the SVG namespace: LuCI's E('svg') would
		// create an HTMLUnknownElement via document.createElement(), whose
		// SVG child elements never render.
		var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
		svg.setAttribute('id', 'smart-graph');
		svg.setAttribute('style', 'display:block;width:100%;height:300px;border:1px solid var(--border-color-medium, rgba(128,128,128,0.4));background:transparent');

		var legend = E('table', { 'class': 'table', 'style': 'width:100%' }, [
			E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td left' }, [ _('Current:'), ' ', E('strong', { 'id': 'smart-cur' }, [ '-' ]), ' °C' ]),
				E('td', { 'class': 'td left' }, [ _('Minimum:'), ' ', E('strong', { 'id': 'smart-min' }, [ '-' ]), ' °C' ]),
				E('td', { 'class': 'td left' }, [ _('Maximum:'), ' ', E('strong', { 'id': 'smart-max' }, [ '-' ]), ' °C' ]),
				E('td', { 'class': 'td left' }, [ _('Average:'), ' ', E('strong', { 'id': 'smart-avg' }, [ '-' ]), ' °C' ])
			]),
			E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td left' }, [ _('Health:'), ' ', E('strong', { 'id': 'smart-health' }, [ '-' ]) ]),
				E('td', { 'class': 'td left' }, [ _('Power on hours:'), ' ', E('strong', { 'id': 'smart-poh' }, [ '-' ]), ' h' ]),
				E('td', { 'class': 'td left' }, [ _('Samples:'), ' ', E('strong', { 'id': 'smart-samples' }, [ '-' ]) ]),
				E('td', { 'class': 'td left' }, [ _('Window:'), ' ', E('strong', { 'id': 'smart-window' }, [ '-' ]) ])
			])
		]);

		var v = E('div', { 'class': 'cbi-map', 'id': 'map' }, [
			E('h2', _('Disk Temperature')),
			E('div', { 'class': 'cbi-map-descr' },
				_('SMART temperature of the internal SATA disk, sampled every 20 seconds with smartctl.')),
			E('div', { 'class': 'cbi-section' }, [ svg, E('br'), legend ])
		]);

		this.update(svg, legend, state);

		// The first draw happens while the node is still detached
		// (clientWidth 0); redraw once attached so the viewBox matches
		// the real width.
		if (typeof requestAnimationFrame === 'function')
			requestAnimationFrame(function() { self.update(svg, legend, state); });

		poll.add(function() {
			return self.load().then(function(next) {
				self.update(svg, legend, next);
			});
		}, POLL_INTERVAL);

		return v;
	},

	update: function(svg, legend, state) {
		while (svg.firstChild)
			svg.removeChild(svg.firstChild);

		var width = Math.max((svg.clientWidth || 600) - 2, 320),
		    height = 298,
		    padLeft = 34,
		    padTop = 10,
		    padBottom = 22;

		svg.setAttribute('viewBox', '0 0 %d %d'.format(width, height));

		var NS = 'http://www.w3.org/2000/svg';
		function el(name, attrs) {
			var node = document.createElementNS(NS, name);
			for (var k in attrs)
				node.setAttribute(k, attrs[k]);
			return node;
		}

		var history = (state && Array.isArray(state.history)) ? state.history : [];
		var temps = [];

		for (var i = 0; i < history.length; i++)
			if (history[i] && typeof history[i][1] == 'number')
				temps.push(history[i][1]);

		svg.appendChild(el('text', {
			x: padLeft, y: padTop + 10,
			style: 'fill:var(--text-color-high, currentColor);font-family:sans-serif;font-size:11px'
		})).textContent = _('Temperature (°C)');

		if (!temps.length) {
			svg.appendChild(el('text', {
				x: width / 2, y: height / 2,
				style: 'fill:var(--text-color-medium, currentColor);font-family:sans-serif;font-size:13px;text-anchor:middle'
			})).textContent = state ? _('No temperature samples yet') : _('Waiting for the first SMART sample');
		}
		else {
			var lo = Math.min.apply(null, temps),
			    hi = Math.max.apply(null, temps),
			    step = niceStep(hi - lo),
			    minY = Math.floor((lo - 1) / step) * step,
			    maxY = Math.ceil((hi + 1) / step) * step;

			if (maxY <= minY)
				maxY = minY + step;

			var plotW = width - padLeft - 8,
			    plotH = height - padTop - padBottom,
			    scaleY = function(v) {
				return padTop + plotH * (1 - (v - minY) / (maxY - minY));
			    };

			/* horizontal grid + axis labels */
			for (var t = minY; t <= maxY; t += step) {
				var y = scaleY(t);
				svg.appendChild(el('line', {
					x1: padLeft, y1: y, x2: width - 8, y2: y,
					style: 'stroke:var(--border-color-medium, rgba(128,128,128,0.4));stroke-width:0.5'
				}));
				svg.appendChild(el('text', {
					x: padLeft - 4, y: y + 3,
					style: 'fill:var(--text-color-medium, currentColor);font-family:sans-serif;font-size:10px;text-anchor:end'
				})).textContent = String(t);
			}

			/* plot area border */
			svg.appendChild(el('rect', {
				x: padLeft, y: padTop, width: plotW, height: plotH,
				style: 'fill:none;stroke:var(--border-color-high, rgba(128,128,128,0.6));stroke-width:0.5'
			}));

			/* right-aligned samples (newest at the right edge) */
			var spacing = plotW / (MAX_POINTS - 1),
			    points = [],
			    sum = 0;

			for (var j = 0; j < temps.length; j++) {
				var x = padLeft + plotW - (temps.length - 1 - j) * spacing,
				    py = scaleY(temps[j]);
				points.push('%.1f,%.1f'.format(x, py));
				sum += temps[j];
			}

			if (points.length > 1) {
				svg.appendChild(el('polyline', {
					points: points.join(' '),
					style: 'fill:none;stroke:#e60;stroke-width:1.5'
				}));
			}

			/* last point marker */
			var lastX = padLeft + plotW,
			    lastY = scaleY(temps[temps.length - 1]);
			svg.appendChild(el('circle', {
				cx: lastX, cy: lastY, r: 2.5,
				style: 'fill:#e60'
			}));

			var setText = function(id, value) {
				var node = legend.querySelector('#' + id);
				if (node)
					node.textContent = value;
			};

			setText('smart-cur', String(temps[temps.length - 1]));
			setText('smart-min', String(lo));
			setText('smart-max', String(hi));
			setText('smart-avg', '%.1f'.format(sum / temps.length));
			setText('smart-samples', String(temps.length));

			var spanMin = Math.round((history[history.length - 1][0] -
				history[0][0]) / 60);
			setText('smart-window', _('%d min').format(spanMin));
		}

		var setStatic = function(id, value) {
			var node = legend.querySelector('#' + id);
			if (node)
				node.textContent = value;
		};

		setStatic('smart-health', state ? state.health : '-');
		setStatic('smart-poh', (state && state.power_on_hours != null) ?
			String(state.power_on_hours) : '-');

		if (state && (state.temp == null))
			setStatic('smart-cur', '-');
	},

	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
