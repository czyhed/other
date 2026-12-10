const {randomBytes, createHash} = require('node:crypto');
const {createServer} = require('node:http');
const {once} = require('node:events');

class UserError extends Error {}
const invalid = () => new UserError('工作台服务返回的数据无效。请联系管理员。');
function trustedOrigin(value) {
  const url = new URL(value);
  if (url.origin === 'null' || ![url.origin, url.origin+'/'].includes(value) ||
      !(url.protocol === 'https:' || (url.protocol === 'http:' && ['localhost','127.0.0.1','[::1]'].includes(url.hostname)))) {
    throw new UserError('请配置可信的 HTTPS 服务地址；HTTP 仅限本机开发。');
  }
  return url.origin;
}

function readProfile(data) {
  const {workspace_id, display_name, skills} = data ?? {};
  if (typeof workspace_id !== 'string' || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(workspace_id) ||
      typeof display_name !== 'string' || !display_name.trim() || !Array.isArray(skills)) throw invalid();
  const names = new Set();
  return {workspace_id, display_name, skills: skills.map(item => {
    const {name, content} = item ?? {};
    if (typeof name !== 'string' || !/^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$/.test(name) || names.has(name) ||
        typeof content !== 'string' || !content.trim()) throw invalid();
    names.add(name);
    return {name, content};
  })};
}

// All outbound URLs are derived from the configured origin, never API or renderer input.
async function request(origin, route, {token, body, method='GET'}={}) {
  const url = new URL(route, origin);
  const maxBytes = 4 * 1024 * 1024;
  const options = {method, redirect:'error', signal:AbortSignal.timeout(15000),
    headers:{...(token ? {Authorization:`Bearer ${token}`} : {}), ...(body ? {'Content-Type':'application/json'} : {})},
    body:body && JSON.stringify(body)};
  const res = process.platform === 'win32'
    ? await require('./windows-request.cjs').windowsFetch(url, options, maxBytes)
    : await fetch(url, options);
  if (!res.ok || res.status === 204) {
    await res.body?.cancel();
    if (!res.ok) throw Object.assign(new UserError([401,403].includes(res.status) ? '登录已失效或无权访问，请退出后重新登录。' : '服务暂不可用，请稍后重试。'), {status:res.status});
    return;
  }
  const chunks = []; let size=0;
  for await (const chunk of res.body) {
    size += chunk.length;
    if (size > maxBytes) throw invalid();
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

async function browserCode(origin, openBrowser, timeout=120000, deployment=false, signal) {
  signal?.throwIfAborted();
  const verifier=randomBytes(32).toString('base64url'), state=randomBytes(32).toString('base64url');
  const server=createServer({requestTimeout:10000});
  server.listen(0, '127.0.0.1');
  await once(server,'listening');
  const host='127.0.0.1:'+server.address().port;
  let timer, onAbort, consumed=false;
  const browser = new AbortController();
  try {
    const code=await new Promise((resolve,reject) => {
      onAbort = () => reject(signal.reason);
      signal?.throwIfAborted();
      signal?.addEventListener('abort', onAbort, {once:true});
      timer=setTimeout(() => reject(new UserError('登录等待超时，请重新登录。')),timeout);
      server.on('error',reject);
      server.on('request',(req,res) => {
        res.setHeader('Cache-Control','no-store');
        res.setHeader('Content-Type','text/plain; charset=utf-8');
        res.setHeader('Referrer-Policy','no-referrer');
        let u; try {u=new URL(req.url, 'http://'+host);} catch {return res.writeHead(400).end();}
        const params=u.searchParams, codes=params.getAll('code'), states=params.getAll('state');
        if (!consumed && req.method === 'GET' && req.headers.host === host && u.host === host && u.pathname === '/callback' && states.length === 1 && states[0] === state && params.has('error')) {
          consumed=true; res.end('本次登录未获授权。'); reject(new UserError('本次登录未获授权。')); return;
        }
        if (consumed || req.method !== 'GET' || req.headers.host !== host || u.host !== host || u.pathname !== '/callback' ||
            states.length !== 1 || states[0] !== state || codes.length !== 1 || !codes[0] || codes[0].length>4096) {
          return res.writeHead(400).end('无效的登录回调。');
        }
        consumed=true;
        res.end('登录结果已收到。请返回企业工作台。',() => resolve(codes[0]));
      });
      const start=new URL(deployment ? '/api/workbench/auth/authorize' : '/auth/start',origin);
      const binding = deployment ? {redirect_uri:'http://'+host+'/callback',code_challenge_method:'S256'} : {port:String(server.address().port)};
      start.search=new URLSearchParams({...binding,code_challenge:createHash('sha256').update(verifier).digest('base64url'),state}).toString();
      Promise.resolve(openBrowser(start.href, browser.signal)).catch(reject);
    });
    return {code,code_verifier:verifier,...(deployment ? {state,redirect_uri:'http://'+host+'/callback'} : {})};
  } finally {
    browser.abort();
    signal?.removeEventListener('abort', onAbort);
    clearTimeout(timer); server.close(); server.closeAllConnections();
  }
}

module.exports={UserError, trustedOrigin, readProfile, request, browserCode};
