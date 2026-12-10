const assert = require('node:assert/strict');
const {once} = require('node:events');
const http = require('node:http');
const {test} = require('node:test');
const {request} = require('../auth.cjs');

test('Windows enterprise transport preserves UTF-8 JSON, bearer and bodyless replies',
  {skip: process.platform !== 'win32'}, async t => {
    const observations = [];
    const server = http.createServer(async (req, res) => {
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      observations.push([req.method, req.headers.authorization, Buffer.concat(chunks).toString('utf8')]);
      if (req.url === '/me') res.end(JSON.stringify({name:'测试员工'}));
      else if (req.url === '/logout') res.writeHead(204).end();
      else res.writeHead(403).end();
    });
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    t.after(() => server.close());
    const origin = `http://127.0.0.1:${server.address().port}`;
    assert.deepEqual(await request(origin, '/me', {token:'fixture'}), {name:'测试员工'});
    const body = {label:'已退出'};
    assert.equal(await request(origin, '/logout', {method:'POST', token:'fixture', body}), undefined);
    await assert.rejects(request(origin, '/denied', {method:'POST'}), {status:403});
    assert.deepEqual(observations, [
      ['GET','Bearer fixture',''], ['POST','Bearer fixture',JSON.stringify(body)], ['POST',undefined,''],
    ]);
  });
