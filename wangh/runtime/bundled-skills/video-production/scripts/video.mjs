#!/usr/bin/env node
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';

const bundle = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const [mode, sourceArg, outputArg, ...options] = process.argv.slice(2);
const option = (name, fallback) => {
  const index = options.indexOf(name);
  return index < 0 ? fallback : options[index + 1];
};
function run(command, args) {
  const result = spawnSync(command, args, { encoding: 'utf8', maxBuffer: 128 * 1024 * 1024, timeout: 120000 });
  if (result.error || result.status !== 0) throw new Error(result.error?.message || result.stderr || result.stdout || `${command} failed`);
  return result.stdout;
}
function freshDirectory(directory) {
  fs.mkdirSync(directory, { recursive: false });
}
function savePng(data, filename) {
  if (typeof data !== 'string' || !data.startsWith('data:image/png;base64,')) throw new Error('The page did not return a PNG frame');
  fs.writeFileSync(filename, Buffer.from(data.split(',')[1], 'base64'), { flag: 'wx' });
}

async function main() {
  if (mode === 'init' && sourceArg) {
    const project = path.resolve(sourceArg);
    freshDirectory(project);
    for (const [source, target] of [['skeleton.html', 'index.html'], ['storyboard.md', 'storyboard.md'], ['audio-template.mjs', 'audio.mjs']]) {
      fs.copyFileSync(path.join(bundle, 'assets', source), path.join(project, target), fs.constants.COPYFILE_EXCL);
    }
    console.log(JSON.stringify({ project, source: path.join(project, 'index.html'), instruction: 'Replace the demo scene and complete storyboard.md before delivery.' }));
    return;
  }
  if (!['inspect', 'render'].includes(mode) || !sourceArg || !outputArg) {
    throw new Error('Usage: video.mjs init NEW_PROJECT | inspect|render HTML NEW_OUTPUT_DIR [--width 1280] [--seed 7] [--aspect 16:9] [--audio WAV]');
  }
  const width = Number(option('--width', mode === 'inspect' ? '640' : '1280'));
  const seed = Number(option('--seed', '7'));
  const aspect = option('--aspect', '16:9');
  if (!Number.isInteger(width) || width < 160 || width > 3840 || width % 2 || !Number.isInteger(seed) || !['16:9', '9:16', '1:1', '4:5'].includes(aspect)) {
    throw new Error('Use an even width from 160 to 3840, an integer seed, and a supported aspect ratio.');
  }
  const source = fs.realpathSync(sourceArg);
  const output = path.resolve(outputArg);
  const audioArg = option('--audio', '');
  const audio = audioArg ? fs.realpathSync(audioArg) : null;
  const session = `video-${randomUUID()}`;
  const browser = (...args) => {
    const response = JSON.parse(run('agent-browser', ['--session', session, '--json', '--allow-file-access', ...args]));
    if (!response.success) throw new Error(response.error || 'Browser command failed');
    return response.data;
  };
  const evaluate = (expression) => browser('eval', expression).result;
  const url = pathToFileURL(source);
  url.search = new URLSearchParams({ f: '0', w: '320', s: String(seed), ar: aspect }).toString();
  try {
    browser('open', 'about:blank');
    browser('network', 'route', 'http://**', '--abort');
    browser('network', 'route', 'https://**', '--abort');
    browser('open', url.href);
    browser('wait', '--fn', 'window.__ready === true');
    const info = evaluate('({total:window.RISO.total,fps:window.RISO.fps,plates:window.RISO.plates})');
    if (!Number.isInteger(info.total) || info.total < 1 || info.total > 18000 || info.fps !== 30 || !Array.isArray(info.plates) || !info.plates.length || info.plates.reduce((n, p) => n + p.len, 0) !== info.total) {
      throw new Error('Expected a Framewright timeline of 1–18000 frames at 30 fps with consistent scene lengths');
    }
    const errors = browser('errors').errors;
    if (errors?.length) throw new Error(`Page errors: ${JSON.stringify(errors)}`);
    freshDirectory(output);
    const frame = (n) => evaluate(`window.RISO.frame(${n},${width},${seed})`);
    const samples = new Set();
    let start = 0;
    for (const plate of info.plates) {
      for (const progress of [0, 0.25, 0.5, 0.75, 1]) samples.add(start + Math.round((plate.len - 1) * progress));
      start += plate.len;
    }
    const expected = new Map([...samples].map((n) => [n, frame(n)]));
    for (const n of [...samples].reverse()) {
      if (frame(n) !== expected.get(n)) throw new Error(`Frame ${n} changes when rendered in reverse order`);
    }
    const coverFrame = Math.floor(info.plates[0].len / 2);
    savePng(frame(coverFrame), path.join(output, 'cover.png'));
    savePng(evaluate('window.RISO.contact(18,320)'), path.join(output, 'contact-sheet.png'));
    fs.writeFileSync(path.join(output, 'curves.json'), JSON.stringify(evaluate('window.RISO.curves()'), null, 2) + '\n', { flag: 'wx' });
    const report = { ...info, width, seed, aspect, coverFrame, seconds: info.total / info.fps, determinism: { sampledFrames: samples.size, orders: ['forward', 'reverse'], passed: true }, audio: audio ? path.basename(audio) : null };
    if (mode === 'render') {
      const frames = path.join(output, 'frames');
      fs.mkdirSync(frames);
      for (let n = 0; n < info.total; n++) {
        savePng(frame(n), path.join(frames, `f${String(n).padStart(5, '0')}.png`));
        if (n % 90 === 0) console.error(`Rendered ${n + 1}/${info.total} frames`);
      }
      const video = path.join(output, 'video.mp4');
      const args = ['-n', '-v', 'error', '-framerate', String(info.fps), '-i', path.join(frames, 'f%05d.png')];
      if (audio) args.push('-i', audio);
      args.push('-map', '0:v:0', '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'iec61966-2-1', '-color_range', 'tv', '-movflags', '+faststart');
      if (audio) args.push('-map', '1:a:0', '-af', 'apad', '-t', String(report.seconds), '-c:a', 'aac', '-b:a', '192k');
      args.push(video);
      run('ffmpeg', args);
      report.measured = JSON.parse(run('ffprobe', ['-v', 'error', '-count_frames', '-show_streams', '-show_format', '-of', 'json', video]));
      const stream = report.measured.streams.find((s) => s.codec_type === 'video');
      if (Number(stream?.nb_read_frames) !== info.total || Math.abs(Number(report.measured.format.duration) - report.seconds) > 1 / info.fps) throw new Error('Encoded duration or frame count differs from the timeline');
      run('ffmpeg', ['-n', '-v', 'error', '-ss', String(Math.min(report.seconds / 2, report.seconds - 1 / info.fps)), '-i', video, '-frames:v', '1', path.join(output, 'encoded-frame.png')]);
    }
    fs.writeFileSync(path.join(output, 'report.json'), JSON.stringify(report, null, 2) + '\n', { flag: 'wx' });
    console.log(JSON.stringify({ output, source, report: path.join(output, 'report.json'), ...(mode === 'render' ? { video: path.join(output, 'video.mp4') } : {}), seconds: report.seconds, audio: Boolean(audio) }));
  } finally {
    try { browser('close'); } catch { /* Preserve the original rendering error. */ }
  }
}
main().catch((error) => { console.error(error.message); process.exitCode = 1; });
