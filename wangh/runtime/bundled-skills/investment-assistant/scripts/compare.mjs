// Adapted from personal-investment-assistant v0.3.1, domain/evidence.js.
// Compare dated facts across workspace reports independently of citation order and publisher.
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';

function fingerprint({ entity, period, field, value, unit = '' }) {
  const stable = [entity, period, field, String(value), unit].map(text => text.replace(/\s+/g, ' ').trim());
  return createHash('sha256').update(JSON.stringify(stable)).digest('hex');
}

async function readEvidence(path) {
  const rows = JSON.parse(await readFile(path, 'utf8'));
  if (!Array.isArray(rows)) throw new Error('Expected an evidence array');
  const ids = new Set();
  for (const row of rows) {
    if (!row || ![row.id, row.entity, row.period, row.field, row.source].every(text => typeof text === 'string' && text.trim())
        || !(typeof row.value === 'string' && row.value.trim() || Number.isFinite(row.value))
        || (row.unit !== undefined && typeof row.unit !== 'string') || ids.has(row.id)) {
      throw new Error('Each fact needs a unique ID, entity identifier, period, field, value and source');
    }
    ids.add(row.id);
  }
  return rows;
}

try {
  const [previous, current] = process.argv.slice(2);
  if (process.argv.length !== 4) throw new Error('Usage: compare.mjs <previous.json or -> <current.json>');
  const baseline = previous === '-' ? [] : await readEvidence(previous);
  const observed = new Set(baseline.map(fingerprint));
  const evidence = await readEvidence(current);
  const changed = [];
  for (const fact of evidence) {
    const key = fingerprint(fact);
    if (!observed.has(key)) changed.push(fact.id);
    observed.add(key);
  }
  let status = 'no_material_change';
  if (!evidence.length) status = 'insufficient';
  else if (!baseline.length) status = 'initial';
  else if (changed.length) status = 'new_evidence';
  console.log(JSON.stringify({ status, changed }));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
