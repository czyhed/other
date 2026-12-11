// node bundle-host.mjs <freshly compiled desktop dist> <new package dist>
import { build } from 'esbuild';
import { mkdir, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';

const [src, dest] = process.argv.slice(2);
if (!src || !dest) throw new Error('Expected compiled desktop dist and new output directory');
const files = [];
for (const entry of ['main.js', 'preload.cjs', 'employee-preload.cjs']) {
  const { outputFiles } = await build({
    entryPoints: [resolve(src, entry)], outfile: resolve(dest, entry), bundle: true,
    format: entry.endsWith('.cjs') ? 'cjs' : 'esm', platform: 'node', target: 'node22',
    external: ['electron', './mock-auth.js'], write: false, legalComments: 'inline',
  });
  files.push([entry, outputFiles[0].contents]);
}
await mkdir(dest); // never update an existing release or combine two builds
for (const [name, bytes] of files) await writeFile(join(dest, name), bytes, { flag: 'wx' });
