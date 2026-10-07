/** First acquisition must not generate a process-wide diagnostic report. */
import assert from 'node:assert/strict';
import { open, unlink } from 'node:fs/promises';
import { tryLockExclusive } from '../../packages/entry/lib/flock.js';

let reports = 0;
process.report.getReport = () => { reports += 1; throw new Error('unexpected full diagnostic report'); };
const file = process.argv[2];
const owner = await open(file, 'a+', 0o600);
const contender = await open(file, 'a+', 0o600);
try {
  await tryLockExclusive(owner.fd);
  await assert.rejects(tryLockExclusive(contender.fd), { code: 'EAGAIN' });
  await owner.close();
  await tryLockExclusive(contender.fd);
  assert.equal(reports, 0);
} finally {
  await owner.close();
  await contender.close();
  await unlink(file);
}
await new Promise((resolve, reject) => {
  process.send({ type: 'ready' }, (error) => error ? reject(error) : resolve());
});
process.disconnect();
