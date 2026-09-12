const fs = require('node:fs');
const path = require('node:path');
const { createHash } = require('node:crypto');
const { execFileSync } = require('node:child_process');

if (process.getuid() !== 0) throw new Error('Run this script with sudo');
process.umask(0o077);
const base = '/home/SATA/WanglabAI';
const backup = `${base}/backups/production-0.6.1-20260911`;
const run = (command, args) => execFileSync(command, args, { stdio: 'inherit' });
const mounts = () => fs.readFileSync('/proc/mounts', 'utf8').trim().split('\n').map(line => line.split(' ')[1]);

const nginxFile = '/etc/nginx/sites-available/wanglab-services.conf';
const original = fs.readFileSync(nginxFile);
const replacement = fs.readFileSync(path.join(__dirname, 'wanglab-services.conf'));
if (!original.equals(replacement)) {
  const digest = createHash('sha256').update(original).digest('hex');
  if (digest !== 'aab586879c2dedcff467382f0862b2e031959cad84002d246a86a345a3e865eb') throw new Error('Nginx file changed since preparation');
  fs.writeFileSync(nginxFile, replacement);
  try {
    run('/usr/sbin/nginx', ['-t']);
    run('systemctl', ['reload', 'nginx']);
  } catch (error) {
    fs.writeFileSync(nginxFile, original);
    throw error;
  }
  console.log('Removed Nginx port 55667');
}

const oldMount = `${base}/wanglab-harness-rc13`;
const workspace = `${base}/wanglab-harness`;
const oldImage = `${oldMount}.img`;
const image = `${workspace}.img`;
if (fs.existsSync(oldImage)) {
  if (fs.existsSync(image)) throw new Error('Canonical image already exists');
  if (!mounts().includes(workspace) || !mounts().includes(oldMount) || fs.statSync(workspace).dev !== fs.statSync(oldMount).dev) throw new Error('Workspace mounts do not match');
  fs.renameSync(oldImage, image);
}
if (!fs.existsSync(image)) throw new Error('Workspace image is missing');
const fstab = fs.readFileSync('/etc/fstab', 'utf8');
const lines = fstab.trimEnd().split('\n').filter(line => {
  const fields = line.trim().split(/\s+/);
  return !fields[0].startsWith(`${base}/wanglab-harness`);
});
lines.push(`${image} ${workspace} xfs loop,pquota,nofail 0 0`);
fs.writeFileSync('/etc/fstab', lines.join('\n') + '\n');
run('systemctl', ['daemon-reload']);
if (mounts().includes(oldMount)) run('umount', [oldMount]);
if (fs.existsSync(oldMount)) fs.rmdirSync(oldMount);
fs.copyFileSync('/etc/fstab', `${backup}/fstab`);
console.log('Workspace disk renamed; production mount remains active');

const disposable = [
  '/home/wanglab/member/WanglabAI/.candidate-data',
  '/home/wanglab/member/WanglabAI/backend/.pytest_cache',
  `${base}/backups/release-0.6.1-20260911`,
];
if (fs.existsSync(`${backup}/COMPLETE.json`)) disposable.push(
  `${base}/openwebui-data`,
  `${base}/postgres-data`,
);
for (const target of disposable) {
  if (!fs.existsSync(target)) continue;
  if (mounts().some(mount => mount === target || mount.startsWith(target + '/'))) throw new Error(`Refusing mounted directory: ${target}`);
  run('rm', ['-r', '--', target]);
  console.log(`Deleted ${target}`);
}
for (const name of fs.readdirSync('/var/log/nginx').filter(name => /^wanglabai_rc13_(access|error)\.log(?:\.|$)/.test(name))) fs.unlinkSync(`/var/log/nginx/${name}`);
if (!fs.existsSync(`${backup}/COMPLETE.json`)) console.log('File backup still running. Run this command again when it completes to remove old source data.');
else {
  fs.writeFileSync(`${backup}/HOST_CLEANUP_COMPLETE.json`, JSON.stringify({ completedAt: new Date().toISOString() }) + '\n');
  console.log('HOST_CLEANUP_COMPLETE');
}
