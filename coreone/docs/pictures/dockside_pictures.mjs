// The Dockside pictures of the quick start (coreone/docs/QUICKSTART.md), from
// Dockside's simulated printer: no printer is needed.
//
//   git -C ~/dockside checkout <DOCKSIDE_COMMIT of coreone/host/dockside-web.sh>
//   node ~/dockside/serve.mjs 8127                         (in another window)
//   DOCKSIDE_DIR=~/dockside node --experimental-websocket \
//       coreone/docs/pictures/dockside_pictures.mjs [name ...]
//
// It uses Dockside's own test driver (test/drive.mjs), which needs a Chrome:
// CHROME names it and DOCKSIDE the address of the page (see that file).  Each
// picture is taken after pressing the screen as a finger does, so a picture
// that no longer fits the app ends the run with the words it did not find.
// With names, only the scenes whose name contains one of them.
//
// Copyright (C) 2026  coreone-firmware contributors
//
// This file may be distributed under the terms of the GNU GPLv3 license.
import { renameSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const dockside = resolve(process.env.DOCKSIDE_DIR || join(process.env.HOME, 'dockside'));
const { open, sleep } = await import(pathToFileURL(join(dockside, 'test', 'drive.mjs')));
const only = process.argv.slice(2);
let bad = 0;

async function scene(name, query, fn) {
  if (only.length && !only.some((o) => name.includes(o))) return;
  const p = await open(query);
  p.take = async (file) => {
    await sleep(350);
    await p.shot(`qs-${file}`);
    renameSync(join(dockside, 'shots', `qs-${file}.png`), join(here, `qs-${file}.png`));
  };
  try { await fn(p); console.log('ok    ', name); } catch (e) { bad++; console.log('FAILED', name, '\n', e.message); }
  await p.close();
}

await scene('home', 'tools=8', async (p) => {
  await p.see('Galaxy Black'); await p.take('home');
});
await scene('setup', 'speed=8&scene=fresh', async (p) => {
  await p.see('Setup starts with a self-test', 20000); await p.take('setup');
  await p.tap('Start'); await p.see('Self-test: no problems found', 30000);
  await p.tap('Continue'); await p.see('Calibrate the printer'); await p.tap('Start');
  await p.see('1 of 9: Homing'); await p.take('calibrate');
});
await scene('load', 'tools=8&speed=3', async (p) => {
  await p.see('Galaxy Black');
  await p.tap('6 Empty'); await p.see('Tool 6'); await p.take('tool');
  await p.tap('Load'); await p.see('Which filament should go in tool 6?'); await p.tap('PLA');
  await p.tap('Azure Blue'); await p.see('Hold to start'); await p.take('load');
  await p.tap('Load tool 6'); await p.see('Filament detected at the inlet'); await p.take('push');
  await p.tap('Continue'); await p.see('Did filament come out'); await p.tap('Yes');
  await p.see('Tool 6 is loaded'); await p.tap('Done');
});
await scene('print', 'tools=8&speed=3', async (p) => {
  await p.tap('Files'); await p.see('cable_clip_4x'); await sleep(300);
  await p.tap('cable_clip_4x'); await p.see('Start print'); await p.take('file');
  await p.tap('Start print'); await p.see('Printing', 20000);
  await p.sim('skip'); await p.see(/[1-9]\d*\s*%/); await sleep(1500); await p.take('print');
  for (let i = 0; i < 3; i++) { await p.sim('skip'); await sleep(250); }
  await p.see('Remove the print from the plate'); await p.take('plate');
});

process.exit(bad ? 1 : 0);
