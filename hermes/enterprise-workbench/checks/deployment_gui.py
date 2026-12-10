"""Native v2 against the delivery FastAPI, disposable DB/Redis and a loopback Magpie fixture."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('delivery', type=Path, help='ajazz-ai-workbench checkout')
    parser.add_argument('hermes_python', type=Path)
    parser.add_argument('--offline', action='store_true', help='verify an unpublished model policy')
    args = parser.parse_args()
    for var in ('DATABASE_URL', 'REDIS_URL'):
        assert urlsplit(os.environ[var]).hostname == '127.0.0.1', 'use disposable loopback services'
    proof = 'proof-' + secrets.token_hex(12)
    calls = []
    key = secrets.token_urlsafe(32)
    with TemporaryDirectory(prefix='hermes-delivery-') as tmp:
        root = Path(tmp).resolve()

        class Supplier(BaseHTTPRequestHandler):
            def log_message(self, *_): pass

            def do_GET(self):
                if self.path != '/v1/models' or self.headers.get('Authorization') != 'Bearer ' + key:
                    return self.send_error(403)
                self.send_response(200); self.send_header('Content-Type','application/json'); self.end_headers()
                self.wfile.write(b'{"object":"list","data":[{"id":"fixture/employee-chat"}]}')

            def do_POST(self):
                if self.path != '/v1/chat/completions' or self.headers.get('Authorization') != 'Bearer ' + key:
                    return self.send_error(403)
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if body.get('model') != 'fixture/employee-chat': return self.send_error(400)
                if not body.get('stream'):
                    self.send_response(200); self.send_header('Content-Type','application/json'); self.end_headers()
                    self.wfile.write(b'{"object":"chat.completion","choices":[{"index":0,"message":{"role":"assistant","content":"fixture"},"finish_reason":"stop"}]}'); return
                calls.append(body)
                self.send_response(200); self.send_header('Content-Type','text/event-stream'); self.end_headers()
                def send(delta, reason=None):
                    row={'id':'fixture','created':1,'object':'chat.completion.chunk','model':body['model'],'choices':[{'index':0,'delta':delta,'finish_reason':reason}]}
                    self.wfile.write(('data: '+json.dumps(row)+'\n\n').encode()); self.wfile.flush()
                if len(calls)==1:
                    send({'role':'assistant','tool_calls':[{'index':0,'id':'file01','type':'function','function':{'name':'read_file','arguments':'{"path":'}}]})
                    send({'tool_calls':[{'index':0,'function':{'arguments':'"check.txt"}'}}]}, 'tool_calls')
                else:
                    send({'role':'assistant','content':'VisibleFirstPiece'})
                    for _ in range(500):
                        if (root/'release').is_file(): break
                        time.sleep(.1)
                    send({'content':' '+proof},'stop')
                self.wfile.write(b'data: [DONE]\n\n'); self.wfile.flush()

        with ThreadingHTTPServer(('127.0.0.1',0),Supplier) as model, socket.socket() as pick:
            threading.Thread(target=model.serve_forever,daemon=True).start()
            pick.bind(('127.0.0.1',0)); origin='http://127.0.0.1:'+str(pick.getsockname()[1]); pick.close()
            env={**os.environ,'HOME':tmp,'APP_ENV':'test','FIXTURE_SERVER_GATEWAY':'0' if args.offline else '1','FIXTURE_STOP_RETRY':'1',
                 'SYNTHETIC_GATEWAY':f'http://127.0.0.1:{model.server_port}','FIXTURE_GATEWAY_KEY':key,'FIXTURE_API_ORIGIN':origin}
            api=subprocess.Popen([sys.executable,'-IB',str(args.delivery/'deploy/acceptance/stream_fixture_api.py'),str(args.delivery)],env=env)
            try:
                for _ in range(120):
                    if api.poll() is not None: raise RuntimeError('FastAPI exited during startup')
                    try:
                        with urlopen(origin+'/api/v1/health/live',timeout=.5): break
                    except OSError: time.sleep(.1)
                else: raise RuntimeError('FastAPI did not become ready')
                subprocess.run(['node',str(Path(__file__).with_name('employee-gui.cjs')),str(root),origin,str(args.hermes_python),'',proof,'deployment-offline' if args.offline else 'deployment'],check=True,timeout=170)
                if args.offline:
                    assert not calls
                    print('PASS: authenticated native desktop remained usable without a published model grant')
                    return
                assert (root/'release').exists() and len(calls)>=2
                assert any(t['function']['name']=='read_file' for t in calls[0]['tools'])
                assert any(m.get('tool_call_id')=='file01' and proof in str(m['content']) for m in calls[1]['messages'])
                print('PASS: native v2 login, published FastAPI policy, gated SSE and local file tool round trip')
            finally:
                api.terminate(); api.wait(timeout=10); model.shutdown()


if __name__=='__main__': main()
