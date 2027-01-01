'use strict';
'require baseclass';
'require fs';

/* Disk SMART summary for the LuCI overview page.
 *
 * Reads the snapshot published by /usr/bin/seagate-smart-sampler (through
 * /etc/init.d/seagate-smart).  The sampler refreshes the file every 20 s;
 * the overview poll simply re-reads the small JSON file.
 */

var STATE_FILE = '/tmp/seagate-smart.json';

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

function healthLabel(state) {
	if (state.health == 'PASSED')
		return E('span', { 'style': 'color:#0a0;font-weight:bold' }, [ 'PASSED' ]);

	if (state.health == 'FAILED')
		return E('span', { 'style': 'color:#c00;font-weight:bold' }, [ 'FAILED' ]);

	return state.health || _('Unknown');
}

function fmtTemp(state) {
	if (state.temp == null)
		return state.standby ? _('Disk in standby') : _('unavailable');

	return '%d °C'.format(state.temp);
}

function fmtCount(value) {
	return (value == null) ? _('unavailable') : String(value);
}

return baseclass.extend({
	title: _('Disk (SMART)'),

	load: function() {
		return readState();
	},

	render: function(state) {
		var rows = [];

		if (!state) {
			rows.push(E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td left' }, [ _('Disk status') ]),
				E('td', { 'class': 'td left' }, [ _('waiting for the first SMART sample') ])
			]));
		}
		else {
			rows.push(E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td left' }, [ _('Disk'), ' (', state.device, ')' ]),
				E('td', { 'class': 'td left' }, [ healthLabel(state) ])
			]));
			rows.push(E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td left' }, [ _('Temperature') ]),
				E('td', { 'class': 'td left' }, [ fmtTemp(state) ])
			]));
			rows.push(E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td left' }, [ _('Power on hours') ]),
				E('td', { 'class': 'td left' }, [
					(state.power_on_hours == null) ? _('unavailable')
						: '%d h'.format(state.power_on_hours)
				])
			]));
			rows.push(E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td left' }, [ _('Reallocated / pending / uncorrectable sectors') ]),
				E('td', { 'class': 'td left' }, [
					'%s / %s / %s'.format(fmtCount(state.reallocated),
						fmtCount(state.pending), fmtCount(state.uncorrectable))
				])
			]));
			rows.push(E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td left' }, [ _('UDMA CRC errors') ]),
				E('td', { 'class': 'td left' }, [ fmtCount(state.crc) ])
			]));
		}

		return E('table', { 'class': 'table' }, rows);
	}
});
