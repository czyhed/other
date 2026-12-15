// Exercise the built UI in isolated Chromium sessions against an ephemeral loopback origin.
const { app, BrowserWindow, session } = require('electron');
const { createServer } = require('node:http');
const { existsSync, mkdtempSync, rmSync } = require('node:fs');
const { readFile } = require('node:fs/promises');
const { join } = require('node:path');
const { tmpdir } = require('node:os');
const { once } = require('node:events');

const profile = mkdtempSync(join(tmpdir(), 'admin-web-test-'));
app.setPath('userData', profile);
app.commandLine.appendSwitch('disable-background-networking');
const dist = join(__dirname, '../dist');
const json = (status, data) => Response.json(data, { status });
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const mime = { js:'text/javascript', css:'text/css', png:'image/png', jpg:'image/jpeg' };

async function fixture(name, run) {
  const isolated = session.fromPartition(`admin-${name}`);
  let origin, route, providerReturn;
  const requests = [], errors = [], blocked = [];
  const server = createServer(async (incoming, outgoing) => {
    try {
      const url = new URL(incoming.url, origin);
      const path = url.pathname;
      let response;
      if (path.startsWith('/api/')) {
        requests.push(`${incoming.method} ${path}`);
        const chunks = [];
        for await (const chunk of incoming) chunks.push(chunk);
        const body = chunks.length > 0 ? Buffer.concat(chunks) : undefined;
        response = await route(new Request(url, {method: incoming.method, headers: incoming.headers, body}));
      } else if (path === '/' || path === '/admin/' || /^\/assets\/[\w.-]+\.(js|css)$/.test(path) ||
          /^\/assets\/(?:ajazz-mark-[\w-]+\.png|login-waves-[\w-]+\.jpg)$/.test(path)) {
        const isApp = path === '/' || path === '/admin/';
        const file = isApp ? 'index.html' : path.slice(1);
        const data = await readFile(join(dist, file));
        response = new Response(data, {headers:{'Content-Type': isApp ? 'text/html' : mime[file.split('.').pop()]}});
      } else {
        response = new Response(null, {status:404});
      }
      outgoing.writeHead(response.status, Object.fromEntries(response.headers));
      outgoing.end(Buffer.from(await response.arrayBuffer()));
    } catch (error) {
      errors.push(error.message);
      outgoing.writeHead(500).end();
    }
  });
  server.listen(Number(process.env.ADMIN_TEST_PORT || 0), '127.0.0.1');
  await once(server, 'listening');
  origin = `http://127.0.0.1:${server.address().port}`;
  isolated.webRequest.onBeforeRequest((details, cb) => {
    const outside = new URL(details.url).origin !== origin;
    if (outside && details.resourceType === 'mainFrame') {
      const redirectPath = providerReturn?.(details.url);
      if (redirectPath) {
        cb({redirectURL: new URL(redirectPath, origin).href});
        return;
      }
    }
    if (outside) blocked.push('Unexpected external request');
    cb({cancel: outside});
  });
  const win = new BrowserWindow({show:false, useContentSize:true, width:1930, height:815,
    webPreferences:{session:isolated, sandbox:true, backgroundThrottling:false}});
  const js = source => win.webContents.executeJavaScript(source);
  const wait = async (source, description) => {
    for (let i = 0; i < 100; i++) { if (await js(source)) return; await delay(30); }
    throw Error(description + (errors.length ? ': ' + errors.join('; ') : ''));
  };
  const text = s => wait(`document.querySelector('main')?.innerText.includes(${JSON.stringify(s)})`, 'Missing UI state: ' + s);
  const click = async s => {
    const target = `Array.from(document.querySelectorAll('button, a[href]')).find(b => !b.disabled && b.textContent.trim() === ${JSON.stringify(s)})`;
    await wait(target + ' !== undefined', 'Missing action: ' + s);
    await js(target + '.click()');
  };
  const fill = (name,value) => js(`document.querySelector('[name="${name}"]').value = ${JSON.stringify(value)}`);
  try {
    await run({win, js, wait, text, click, fill, requests, origin, errors, blocked,
      load: path => win.loadURL(new URL(path ?? '/', origin).href),
      serve: handler => { route = handler; },
      returnFromProvider: handler => { providerReturn = handler; }});
    if (errors.length || blocked.length) throw Error([...errors, ...blocked].join('; '));
  } finally {
    win.destroy();
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
}

const scenarios = ['login', 'roster', 'departments', 'shell', 'telemetry', 'audit',
  ...['skills', 'usage', 'models', 'required-models', 'admin-accounts', 'admin-qr'].filter(name => existsSync(join(__dirname, `${name}.cjs`))),
];
app.on('window-all-closed', () => { /* Each scenario owns its window; the runner exits after the last one. */ });
app.whenReady().then(async () => {
  const requested = process.argv.slice(2);
  if (requested.some(name => !scenarios.includes(name))) throw Error(`Expected scenario: ${scenarios.join(', ')}`);
  for (const name of requested.length ? requested : scenarios) await fixture(name, require(`./${name}.cjs`));
}).then(() => app.exit(0), error => { console.error(error); app.exit(1); });
process.on('exit', () => rmSync(profile, {recursive:true,force:true}));

module.exports = {json, delay};
