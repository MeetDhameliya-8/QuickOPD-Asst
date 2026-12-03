const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ui = require('../frontend/clinical.js');
const cases = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'clinical_cases.json'), 'utf8'));

const ids = patient => ui.visibleComponents(patient).map(component => component.id);
assert(ids(cases.ibd).includes('timeline'));
assert(ids(cases.ibd).includes('trends'));
assert(ids(cases.ibd).includes('medications'));
assert(ids(cases.liver).includes('imaging'));
assert(!ids(cases.general).includes('trends'));
assert(!ids(cases.general).includes('medications'));
assert(!ids(cases.viral).includes('trends'));
assert.equal(ui.computeTrends(cases.ibd.investigations).length, 1);

const mixed = [
  {name:'CRP',value:'12',unit:'mg/L',measured_at:'2026-01-01'},
  {name:'CRP',value:'8',unit:'mg/dL',measured_at:'2026-02-01'},
  {name:'CRP',value:'Detected',unit:'mg/L',measured_at:'2026-03-01'},
];
assert.equal(ui.computeTrends(mixed).length, 0);
mixed.push({name:'CRP',value:'7',unit:'mg/L',measured_at:'2026-04-01'});
assert.equal(ui.computeTrends(mixed).length, 1);
assert.deepEqual(ui.computeTrends(mixed)[0].map(p=>p.date),['2026-01-01','2026-04-01']);

const events = [{event_date:null},{event_date:'2026-01-01'},{event_date:'2026-03-01'}];
assert.deepEqual(ui.sortedEvents(events,true).map(e=>e.event_date),['2026-03-01','2026-01-01',null]);
assert.deepEqual(ui.sortedEvents(events,false).map(e=>e.event_date),['2026-01-01','2026-03-01',null]);
console.log('Clinical UI registry, trend and timeline checks passed');
