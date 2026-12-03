/* QuickOPD clinical presentation. All extracted strings enter the DOM as text. */
(function (root) {
  'use strict';
  const sections = [
    ['presentation', 'Presentation'], ['symptoms', 'Symptoms'], ['examination', 'Examination'],
    ['assessment', 'Documented assessment'], ['investigations', 'Investigations'],
    ['treatment', 'Treatment and prescriptions'], ['changes', 'Changes'], ['follow_up', 'Follow-up']
  ];
  const statusLabels = {
    queued: 'Queued', processing: 'Reading source PDF', validating: 'Validating evidence',
    needs_review: 'Needs clinical review', approved: 'Clinically reviewed', failed: 'Processing failed',
    stale: 'Source document changed', identity_conflict: 'Identity conflict'
  };
  const array = value => Array.isArray(value) ? value : [];
  const text = value => value == null || value === '' ? 'Not documented' : String(value);
  function el(tag, className, value) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (value !== undefined) node.textContent = text(value);
    return node;
  }
  function add(parent, child) { parent.appendChild(child); return child; }
  function dateLabel(value) {
    if (!value) return 'Date not documented';
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
    return match ? `${match[3]} ${['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][Number(match[2])-1]} ${match[1]}` : text(value);
  }
  function evidence(parent, source, context) {
    if (!source || !source.source_file || !Number.isInteger(source.source_page)) return;
    const a = el('a', 'clinical-evidence', `${source.source_file} · p. ${source.source_page}`);
    a.href = `/api/source/files/${encodeURIComponent(source.source_file)}/pdf?registration=${encodeURIComponent(context.registration)}#page=${source.source_page}`;
    a.target = '_blank'; a.rel = 'noopener noreferrer';
    a.title = source.source_excerpt ? `Source excerpt: ${source.source_excerpt}` : 'Open original PDF page';
    add(parent, a);
  }
  function finding(parent, item, context) {
    const row = add(parent, el('div', 'clinical-finding'));
    add(row, el('span', '', item.text));
    if (item.date) add(row, el('small', 'clinical-muted', dateLabel(item.date)));
    evidence(row, item.source, context);
    return row;
  }
  function findingList(parent, items, context) {
    for (const item of array(items)) finding(parent, item, context);
  }
  function card(title) {
    const section = el('section', 'clinical-card');
    add(section, el('h3', '', title));
    return section;
  }
  function primaryDiagnosis(summary) { return array(summary.diagnoses)[0]?.text || null; }
  function latestDate(summary) {
    const dates = array(summary.events).map(e => e.event_date).filter(Boolean).sort();
    return dates.at(-1) || summary.record_period?.end || null;
  }
  function renderIdentity(container, summary, context) {
    const identity = summary.identity || {};
    const header = add(container, el('section', 'clinical-header'));
    const left = add(header, el('div'));
    add(left, el('div', 'clinical-eyebrow', 'PATIENT CLINICAL MEMORY'));
    add(left, el('h2', '', identity.name || `Registration ${context.registration}`));
    const details = [identity.name ? `Reg. ${context.registration}` : null, identity.age, identity.sex]
      .filter(Boolean).join(' · ');
    if (details) add(left, el('p', 'clinical-muted', details));
    const right = add(header, el('div', 'clinical-header-meta'));
    add(right, el('span', 'clinical-state', statusLabels[context.status] || context.status));
    if (identity.status === 'matched_in_document') add(right, el('small', 'clinical-muted', 'Identifier matched in source by extraction; confirm clinically'));
    if (identity.status === 'unverified') add(right, el('small', 'clinical-review', 'Identity not verified in source'));
    if (primaryDiagnosis(summary)) add(header, el('div', 'clinical-headline', `Primary documented diagnosis: ${primaryDiagnosis(summary)}`));
    const period = summary.record_period || {};
    const facts = add(header, el('div', 'clinical-facts'));
    if (latestDate(summary)) add(facts, el('span', '', `Last documented event: ${dateLabel(latestDate(summary))}`));
    const consultations = array(summary.events).filter(event => /consultation|follow-up|opd/i.test(event.event_type || '') && event.event_date)
      .map(event => event.event_date).sort();
    if (consultations.length) add(facts, el('span', '', `Last documented consultation: ${dateLabel(consultations.at(-1))}`));
    if (period.start || period.end) add(facts, el('span', '', `Record period: ${dateLabel(period.start)} – ${dateLabel(period.end)}`));
    if (summary.completeness?.pages_reviewed != null && summary.completeness?.total_pages != null)
      add(facts, el('span', '', `Pages reviewed: ${summary.completeness.pages_reviewed}/${summary.completeness.total_pages}`));
    if (identity.source) evidence(facts, identity.source, context);
  }
  function renderSnapshot(parent, summary, context) {
    const wrap = add(parent, card('Quick clinical snapshot'));
    wrap.classList.add('clinical-overview');
    findingList(wrap, summary.snapshot, context);
    if (array(summary.diagnoses).length) {
      add(wrap, el('h4', '', 'Documented diagnoses'));
      findingList(wrap, summary.diagnoses, context);
    }
    if (array(summary.problems).length) {
      add(wrap, el('h4', '', 'Active and historical problems'));
      findingList(wrap, summary.problems, context);
    }
    if (summary.latest_status) {
      add(wrap, el('h4', '', 'Latest documented status'));
      finding(wrap, summary.latest_status, context);
    }
  }
  function renderParameters(parent, summary, context) {
    const wrap = add(parent, card('Key clinical parameters'));
    const grid = add(wrap, el('div', 'clinical-parameters'));
    for (const p of array(summary.key_parameters)) {
      const item = add(grid, el('div', 'clinical-parameter'));
      add(item, el('small', 'clinical-muted', p.name));
      add(item, el('strong', '', `${p.value}${p.unit ? ' ' + p.unit : ''}`));
      if (p.measured_at) add(item, el('small', 'clinical-muted', dateLabel(p.measured_at)));
      evidence(item, p.source, context);
    }
  }
  function renderAlerts(parent, summary, context) {
    const wrap = add(parent, card('Doctor attention'));
    for (const alert of array(summary.alerts)) {
      const row = add(wrap, el('div', 'clinical-alert'));
      add(row, el('strong', '', alert.kind === 'source_reported' ? 'Source-reported finding' : 'AI review point'));
      add(row, el('span', '', alert.text));
      add(row, el('small', 'clinical-muted', `Review reason: ${alert.reason}${alert.date ? ' · ' + dateLabel(alert.date) : ''}`));
      evidence(row, alert.source, context);
    }
  }
  function eventSummary(event) {
    const lead = [...array(event.presentation), ...array(event.assessment), ...array(event.investigations)][0];
    return lead?.text || event.title || 'Documented clinical event';
  }
  function sortedEvents(events, latestFirst) {
    return array(events).map((event, index) => ({event, index})).sort((a, b) => {
      if (!a.event.event_date && !b.event.event_date) return a.index - b.index;
      if (!a.event.event_date) return 1;
      if (!b.event.event_date) return -1;
      return (latestFirst ? -1 : 1) * a.event.event_date.localeCompare(b.event.event_date) || a.index - b.index;
    }).map(item => item.event);
  }
  function renderTimeline(parent, summary, context) {
    const wrap = add(parent, card('Clinical timeline'));
    wrap.classList.add('clinical-wide');
    const toolbar = add(wrap, el('div', 'clinical-toolbar'));
    add(toolbar, el('span', 'clinical-muted', `${summary.events.length} documented event${summary.events.length === 1 ? '' : 's'}`));
    const order = add(toolbar, el('button', 'clinical-small-button', 'Latest first'));
    order.type = 'button'; order.setAttribute('aria-label', 'Change timeline order');
    const list = add(wrap, el('div', 'clinical-timeline'));
    let latestFirst = true;
    const draw = () => {
      list.replaceChildren();
      let undatedLabel = false;
      sortedEvents(summary.events, latestFirst).forEach((event, index) => {
        if (!event.event_date && !undatedLabel) {
          add(list, el('h4', 'clinical-undated', 'Date not documented or uncertain'));
          undatedLabel = true;
        }
        const details = add(list, el('details', 'clinical-event'));
        details.open = index === 0;
        const head = add(details, el('summary'));
        add(head, el('span', 'clinical-event-date', dateLabel(event.event_date)));
        add(head, el('strong', '', event.event_type || 'Documented event'));
        add(head, el('span', 'clinical-event-summary', eventSummary(event)));
        const body = add(details, el('div', 'clinical-event-body'));
        for (const [key, title] of sections) {
          if (!array(event[key]).length) continue;
          add(body, el('h4', '', title));
          findingList(body, event[key], context);
        }
      });
    };
    order.onclick = () => { latestFirst = !latestFirst; order.textContent = latestFirst ? 'Latest first' : 'Oldest first'; draw(); };
    draw();
  }
  const num = value => {
    const s = String(value ?? '').trim();
    return /^[-+]?(?:\d+(?:\.\d+)?|\.\d+)$/.test(s) ? Number(s) : null;
  };
  function computeTrends(investigations) {
    const groups = new Map();
    for (const item of array(investigations)) {
      const value = num(item.value);
      if (value === null || !Number.isFinite(value) || !item.measured_at) continue;
      const key = `${item.name.trim().toLowerCase()}\u0000${(item.unit || '').trim().toLowerCase()}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push({name: item.name, unit: item.unit || '', date: item.measured_at,
                            value, source: item.source});
    }
    return [...groups.values()].map(points => points.sort((a, b) => a.date.localeCompare(b.date)))
      .filter(points => points.length >= 2 && new Set(points.map(p => p.date)).size >= 2);
  }
  function renderInvestigations(parent, summary, context) {
    const wrap = add(parent, card('Investigations'));
    wrap.classList.add('clinical-wide');
    const categories = new Map();
    for (const item of array(summary.investigations)) {
      const name = item.category || 'Other investigations';
      if (!categories.has(name)) categories.set(name, []);
      categories.get(name).push(item);
    }
    for (const [category, items] of categories) {
      add(wrap, el('h4', '', category));
      const scroll = add(wrap, el('div', 'clinical-table-scroll'));
      const table = add(scroll, el('table', 'clinical-table'));
      const head = add(table, el('thead'));
      const tr = add(head, el('tr'));
      for (const label of ['Test', 'Result', 'Date', 'Reference / interpretation', 'Source']) add(tr, el('th', '', label));
      const body = add(table, el('tbody'));
      for (const item of items) {
        const row = add(body, el('tr'));
        add(row, el('td', '', item.name));
        add(row, el('td', '', `${item.value}${item.unit ? ' ' + item.unit : ''}`));
        add(row, el('td', '', dateLabel(item.measured_at)));
        const interpretation = add(row, el('td'));
        if (item.reference_range) add(interpretation, el('span', '', item.reference_range));
        if (item.interpretation) add(interpretation, el('span',
          /\b(high|low|elevated|abnormal|critical|reduced)\b/i.test(item.interpretation)
            ? 'clinical-interpretation' : 'clinical-muted',
          `Documented interpretation: ${item.interpretation}`));
        const src = add(row, el('td')); evidence(src, item.source, context);
      }
    }
  }
  function svgElement(tag, attributes) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value));
    return node;
  }
  function renderTrends(parent, summary, context) {
    const wrap = add(parent, card('Investigation trends'));
    wrap.classList.add('clinical-wide');
    for (const points of computeTrends(summary.investigations)) {
      const series = add(wrap, el('div', 'clinical-trend'));
      add(series, el('h4', '', `${points[0].name}${points[0].unit ? ' (' + points[0].unit + ')' : ''}`));
      const dates = points.map(p => Date.parse(`${p.date}T00:00:00Z`));
      const values = points.map(p => p.value);
      const minX = Math.min(...dates), maxX = Math.max(...dates);
      const minY = Math.min(...values), maxY = Math.max(...values);
      const svg = add(series, svgElement('svg', {viewBox: '0 0 640 160', role: 'img',
        'aria-label': `${points[0].name} measurements from ${dateLabel(points[0].date)} to ${dateLabel(points.at(-1).date)}`}));
      add(svg, svgElement('line', {x1: 44, y1: 125, x2: 620, y2: 125, class: 'clinical-axis'}));
      add(svg, svgElement('line', {x1: 44, y1: 15, x2: 44, y2: 125, class: 'clinical-axis'}));
      points.forEach((p, i) => {
        const x = 44 + (dates[i] - minX) / (maxX - minX) * 576;
        const y = maxY === minY ? 70 : 115 - (p.value - minY) / (maxY - minY) * 90;
        const dot = add(svg, svgElement('circle', {cx: x, cy: y, r: 5, class: 'clinical-dot'}));
        add(dot, svgElement('title', {})).textContent = `${dateLabel(p.date)}: ${p.value} ${p.unit}`;
      });
      const table = add(series, el('div', 'clinical-trend-values'));
      for (const point of points) {
        const item = add(table, el('span', '', `${dateLabel(point.date)}: ${point.value} ${point.unit}`));
        evidence(item, point.source, context);
      }
    }
  }
  function renderImaging(parent, summary, context) {
    const wrap = add(parent, card('Radiology and imaging'));
    for (const item of array(summary.imaging)) {
      const detail = add(wrap, el('details', 'clinical-detail'));
      add(detail, el('summary', '', `${item.modality} · ${dateLabel(item.date)}`));
      findingList(detail, item.findings, context);
      if (item.impression) finding(detail, item.impression, context);
      evidence(detail, item.source, context);
    }
  }
  function renderSpecialty(parent, summary, context) {
    const wrap = add(parent, card('Endoscopy, histopathology and procedures'));
    for (const item of array(summary.specialty_findings)) {
      const detail = add(wrap, el('details', 'clinical-detail'));
      add(detail, el('summary', '', `${item.title} · ${dateLabel(item.date)}`));
      if (item.anatomical_location) add(detail, el('p', 'clinical-muted', item.anatomical_location));
      findingList(detail, item.findings, context);
      if (item.impression) finding(detail, item.impression, context);
      evidence(detail, item.source, context);
    }
  }
  function renderMedications(parent, summary, context) {
    const wrap = add(parent, card('Medication history'));
    wrap.classList.add('clinical-wide');
    add(wrap, el('p', 'clinical-muted', 'Latest documented prescription does not confirm current use.'));
    const scroll = add(wrap, el('div', 'clinical-table-scroll'));
    const table = add(scroll, el('table', 'clinical-table'));
    const head = add(table, el('thead'));
    const tr = add(head, el('tr'));
    for (const label of ['Medication', 'Strength / dose', 'Frequency / route', 'Date', 'Documented status', 'Source']) add(tr, el('th', '', label));
    const body = add(table, el('tbody'));
    const status = {latest_documented: 'Latest documented prescription', historical: 'Historical prescription',
      discontinued: 'Explicitly discontinued', uncertain: 'Details uncertain'};
    for (const med of summary.medications) {
      const row = add(body, el('tr'));
      add(row, el('td', '', med.name + (med.generic_name ? ` (${med.generic_name})` : '')));
      add(row, el('td', '', [med.strength, med.dose].filter(Boolean).join(' · ') || 'Not documented'));
      add(row, el('td', '', [med.frequency, med.route, med.duration].filter(Boolean).join(' · ') || 'Not documented'));
      add(row, el('td', '', dateLabel(med.prescription_date)));
      add(row, el('td', '', status[med.status] || 'Details uncertain'));
      const src = add(row, el('td')); evidence(src, med.source, context);
    }
  }
  function renderChanges(parent, summary, context) {
    const wrap = add(parent, card('Treatment evolution'));
    for (const item of array(summary.treatment_changes).sort((a,b) => (a.date || '').localeCompare(b.date || ''))) {
      const row = add(wrap, el('div', 'clinical-finding'));
      add(row, el('strong', '', `${dateLabel(item.date)} · ${item.change_type}`));
      add(row, el('span', '', item.description)); evidence(row, item.source, context);
    }
  }
  function renderFollowUp(parent, summary, context) {
    const wrap = add(parent, card('Documented follow-up plan'));
    findingList(wrap, summary.follow_up, context);
  }
  function renderUncertainty(parent, summary, context) {
    const wrap = add(parent, card('Clinical uncertainty and completeness'));
    const completeness = summary.completeness || {};
    add(wrap, el('p', 'clinical-muted', `Extraction completeness: ${completeness.status || 'unknown'}`));
    if (completeness.pages_reviewed != null && completeness.total_pages != null)
      add(wrap, el('p', 'clinical-muted', `Pages reviewed: ${completeness.pages_reviewed} of ${completeness.total_pages}`));
    if (array(completeness.unreadable_pages).length)
      add(wrap, el('p', 'clinical-review', `Unreadable pages: ${completeness.unreadable_pages.join(', ')}`));
    for (const note of array(summary.uncertainties)) {
      const row = add(wrap, el('div', 'clinical-finding', note.text)); evidence(row, note.source, context);
    }
    for (const note of array(completeness.notes)) add(wrap, el('p', 'clinical-muted', note));
  }
  const registry = [
    {id:'snapshot', contract:'snapshot, diagnoses, problems, latest_status', priority:10,
      visible:s => array(s.snapshot).length || array(s.diagnoses).length || array(s.problems).length || s.latest_status, render:renderSnapshot},
    {id:'alerts', contract:'alerts', priority:15, visible:s => array(s.alerts).length, render:renderAlerts},
    {id:'parameters', contract:'key_parameters', priority:20, visible:s => array(s.key_parameters).length, render:renderParameters},
    {id:'timeline', contract:'events', priority:30, visible:s => array(s.events).length, render:renderTimeline},
    {id:'investigations', contract:'investigations', priority:40, visible:s => array(s.investigations).length, render:renderInvestigations},
    {id:'trends', contract:'two comparable dated numerical investigations', priority:45,
      visible:s => computeTrends(s.investigations).length, render:renderTrends},
    {id:'imaging', contract:'imaging', priority:50, visible:s => array(s.imaging).length, render:renderImaging},
    {id:'specialty', contract:'specialty_findings', priority:55,
      visible:s => array(s.specialty_findings).length, render:renderSpecialty},
    {id:'medications', contract:'medications', priority:60, visible:s => array(s.medications).length, render:renderMedications},
    {id:'treatment', contract:'treatment_changes', priority:65,
      visible:s => array(s.treatment_changes).length, render:renderChanges},
    {id:'follow_up', contract:'follow_up', priority:70, visible:s => array(s.follow_up).length, render:renderFollowUp},
    {id:'uncertainty', contract:'uncertainties, completeness', priority:80,
      visible:s => array(s.uncertainties).length || s.completeness?.status === 'partial' ||
        array(s.completeness?.unreadable_pages).length, render:renderUncertainty}
  ].map(component => ({emptyHandling:'hide', sourceReferences:true, ...component}));
  function visibleComponents(summary) {
    return registry.filter(component => Boolean(component.visible(summary))).sort((a,b) => a.priority-b.priority);
  }
  function v1Label(key) { return key.replaceAll('_', ' ').replace(/\b\w/g, char => char.toUpperCase()); }
  function renderV1Value(parent, value, context, depth = 0) {
    if (value == null || value === '') return;
    if (Array.isArray(value)) {
      for (const item of value) renderV1Value(add(parent, el('div', 'clinical-detail')), item, context, depth + 1);
      return;
    }
    if (typeof value !== 'object') { add(parent, el('p', '', value)); return; }
    for (const [key, item] of Object.entries(value)) {
      if (['source', 'source_file', 'source_page', 'source_excerpt'].includes(key) || item == null || item === '') continue;
      const row = add(parent, el('div', 'clinical-detail'));
      add(row, el('strong', '', v1Label(key) + ': '));
      renderV1Value(row, item, context, depth + 1);
    }
    if (value.source && typeof value.source === 'object') evidence(parent, value.source, context);
    else if (Number.isInteger(value.source_page)) evidence(parent, value, context);
  }
  function renderV1(container, summary, context) {
    const patient = summary.patient || {};
    const header = add(container, el('section', 'clinical-header'));
    add(header, el('h2', '', patient.name || `Registration ${context.registration}`));
    add(header, el('span', 'clinical-state', statusLabels[context.status] || context.status));
    add(container, el('p', 'clinical-review', 'Check the generated history against the original PDF before approval.'));
    const body = add(container, el('div', 'clinical-dashboard'));
    const headings = {
      patient:'Patient', clinical_snapshot:'Clinical snapshot', diagnoses:'Diagnoses',
      latest_status:'Latest documented status', clinical_timeline:'Clinical timeline',
      clinical_sections:'Clinical sections', doctor_attention:'Doctor attention',
      follow_up:'Follow-up', uncertainties:'Uncertainties', extraction_status:'Extraction status'
    };
    for (const [key, heading] of Object.entries(headings)) {
      const value = summary[key];
      if (value == null || value === '' || (Array.isArray(value) && !value.length) ||
          (typeof value === 'object' && !Array.isArray(value) && !Object.keys(value).length)) continue;
      const section = add(body, card(heading));
      renderV1Value(section, value, context);
    }
  }
  function render(container, summary, context) {
    container.replaceChildren();
    if (!summary || typeof summary !== 'object') return;
    if (summary.schema_version === 'invalid') {
      add(container, el('p', 'clinical-review', summary.warning || 'This history cannot be displayed safely. Regenerate it.'));
      return;
    }
    if (summary.schema_version === 'legacy-markdown') {
      add(container, el('p', 'clinical-review', summary.warning));
      const detail = add(container, el('details', 'clinical-card clinical-legacy'));
      add(detail, el('summary', '', 'View older text history'));
      add(detail, el('pre', '', summary.legacy_text || 'No text available'));
      return;
    }
    if (!['1.0','2.0','legacy-json'].includes(summary.schema_version)) {
      add(container, el('p', 'clinical-review', 'Unknown clinical history format. Regenerate it.'));
      return;
    }
    if (summary.identity?.status === 'conflict') {
      add(container, el('p', 'clinical-review', 'Patient identity conflict. Do not use this as a consolidated history.'));
      if (summary.identity.conflict_details) add(container, el('p', '', summary.identity.conflict_details));
      return;
    }
    if (summary.schema_version === '1.0') { renderV1(container, summary, context); return; }
    if (summary.warning) add(container, el('p', 'clinical-review', summary.warning));
    renderIdentity(container, summary, context);
    const body = add(container, el('div', 'clinical-dashboard'));
    for (const component of visibleComponents(summary)) {
      try { component.render(body, summary, context); }
      catch (error) { add(body, el('p', 'clinical-review', `${component.id} could not be displayed. Review the source PDF.`)); }
    }
    if (!body.childElementCount) add(body, el('p', 'clinical-review', 'No source-backed clinical sections were available. Review the PDF.'));
  }
  const api = {render, visibleComponents, computeTrends, sortedEvents};
  root.ClinicalUI = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
