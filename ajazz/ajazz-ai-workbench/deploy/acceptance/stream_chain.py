"""Local macOS acceptance: real Magpie/FastAPI/DB, separate gated synthetic provider.
No test services or identity hooks are shipped in the employee application.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess as sp
import tempfile
import threading
import time
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

HERE = Path(__file__).resolve().parent
local = build_opener(ProxyHandler({}))

def container(stack, image, port, args, cmd=()):
    def docker(*a):
        return sp.check_output(['docker', *a], text=True).strip()
    cid = docker('run','--pull=never','--rm','--name','ajazz-stream-'+secrets.token_hex(8),'-d','-p',f'127.0.0.1::{port}',*args,image,*cmd)
    stack.callback(docker,'stop','-t','1',cid)
    return cid, int(docker('port',cid,f'{port}/tcp').split(':')[-1])

def wait(check, timeout=35):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if check(): return
        except (OSError,sp.SubprocessError): pass
        time.sleep(.1)
    raise TimeoutError('fixture readiness timed out')

def port():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0)); return s.getsockname()[1]

def service(stack, cmd, log, env, cwd):
    output = stack.enter_context(log.open('w'))
    proc = sp.Popen(cmd, env=env, cwd=cwd, stdout=output, stderr=sp.STDOUT)
    def stop():
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(7)
            except sp.TimeoutExpired: proc.kill(); proc.wait()
    stack.callback(stop)
    return proc

def run(args):
    case = Path(tempfile.mkdtemp(prefix='ajazz-stream-accept-',dir='/private/tmp'))
    print('Evidence directory:',case,flush=True)
    for sub in ('home','state','data','cache','config/magpie','tmp','electron-data'): (case/sub).mkdir(parents=True)
    gateway_key, provider_key = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    init_prompt = '内测逐字回复 synthetic-private '+secrets.token_hex(6)
    first, last = ('首段'+secrets.token_hex(6), '末段'+secrets.token_hex(6))
    sent, release = case/'first-sent', case/'release'
    posts, served = [], threading.Event()
    class Provider(BaseHTTPRequestHandler):
        def log_message(self,*_): pass
        def do_GET(self):
            if self.path!='/v1/models': return self.send_error(404)
            self.send_response(200); self.send_header('Content-Type','application/json'); self.end_headers()
            self.wfile.write(b'{"object":"list","data":[{"id":"employee-chat","object":"model","owned_by":"fixture"}]}')
        def do_POST(self):
            if self.path!='/v1/chat/completions' or self.headers.get('Authorization')!='Bearer '+provider_key: return self.send_error(403)
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<100000: return self.send_error(400)
            data=json.loads(self.rfile.read(size))
            attempt=len(posts)+1
            expected=(init_prompt+' follow-up') if args.stop_retry and attempt==3 else init_prompt
            good=data.get('messages')==[{'role':'user','content':expected.replace('synthetic-private','[REDACTED]')}]
            posts.append({'stream':data.get('stream') is True,'model':data.get('model'),'exact_redacted_input':good})
            if args.upstream_failure:
                served.set(); return self.send_error(503, 'temporarily unavailable')
            if not good or data.get('stream') is not True or data.get('model')!=('other-chat' if args.stop_retry and args.driver and attempt==3 else 'employee-chat') or attempt>(3 if args.stop_retry else 1): return self.send_error(422)
            self.send_response(200); self.send_header('Content-Type','text/event-stream'); self.send_header('Cache-Control','no-cache'); self.end_headers()
            def emit(delta,finish=None,usage=None):
                event={'id':'chatcmpl-accept','object':'chat.completion.chunk','created':1,'model':data['model'],'choices':[{'index':0,'delta':delta,'finish_reason':finish}]}
                if usage: event.update(choices=[],usage=usage)
                self.wfile.write(('data: '+json.dumps(event,ensure_ascii=False)+'\n\n').encode()); self.wfile.flush()
            emit({'role':'assistant','content':first});
            if attempt==1: sent.touch(exist_ok=False)
            # No second fragment exists on the wire until the independent viewer releases it.
            try: wait(release.is_file, timeout=80)
            except TimeoutError: return
            if args.stop_retry and attempt==1: return
            if args.truncate:
                served.set(); return  # EOF without stop, usage or [DONE]
            emit({'content':last}); emit({},'stop'); emit({},usage={'prompt_tokens':4,'completion_tokens':2,'total_tokens':6})
            self.wfile.write(b'data: [DONE]\n\n'); self.wfile.flush(); served.set()

    with ExitStack() as stack:
        http=ThreadingHTTPServer(('127.0.0.1',0),Provider); http.daemon_threads=True
        threading.Thread(target=http.serve_forever,daemon=True).start(); stack.callback(http.server_close); stack.callback(http.shutdown)
        gwport, apiport=port(),port(); assert gwport!=apiport
        origin=f'http://127.0.0.1:{gwport}'; api_origin=f'http://127.0.0.1:{apiport}'
        isolated={'HOME':str(case/'home'),'USERPROFILE':str(case/'home'),'TMPDIR':str(case/'tmp'),'PATH':'/usr/bin:/bin',
            **{'XDG_'+k+'_HOME':str(case/k.lower()) for k in ['CONFIG','CACHE','STATE','DATA']}}
        prefs={'hideRequestText':True,'requestArchive':False,'requestArchiveLocal':False,'otel':{'enabled':False,'bodies':False,'bodiesWhole':False,'sessions':False}}
        (case/'config/magpie/settings.json').write_text(json.dumps(prefs))
        env={**isolated, **{k:'1' for k in ['DO_NOT_TRACK','MAGPIE_NO_STATS','MAGPIE_NO_INSTALL','MAGPIE_NO_SHORTCUT','MAGPIE_NO_HANDOVER','MAGPIE_NO_ACCOUNTS']},'MAGPIE_ADDR':f'127.0.0.1:{gwport}','MAGPIE_TEST_SANDBOX':str(case)}
        sb=f'(version 1)(allow default)(deny network*)(allow network-bind (local ip "localhost:{gwport}"))(allow network-inbound (local ip "localhost:{gwport}"))(allow network-outbound (remote ip "localhost:{gwport}") (remote ip "localhost:{http.server_port}"))(deny file-read* file-write* (subpath "/Users"))(deny mach-lookup (global-name "com.apple.securityd"))'
        cli=['/usr/bin/sandbox-exec','-p',sb,args.magpie]
        sp.run([*cli,'provider','add','Fixture',f'url=http://127.0.0.1:{http.server_port}/v1','key='+provider_key,'id=fixture',('models=employee-chat,other-chat' if args.stop_retry and args.driver else 'models=employee-chat'),'list=off'],env=env,cwd=case,stdout=sp.DEVNULL,check=True,timeout=25)
        sp.run([*cli,'provider','set','fixture','errors=pass'], env=env,cwd=case,stdout=sp.DEVNULL,check=True,timeout=25)
        sp.run([*cli,'gateway-key','add','Acceptance','--key','-'],input=gateway_key+'\n',text=True,env=env,cwd=case,stdout=sp.DEVNULL,check=True,timeout=25)
        gateway=service(stack,[*cli,'serve'],case/'magpie.log',env,case)
        def gw_ready():
            if gateway.poll() is not None: raise RuntimeError('Magpie exited')
            with local.open(Request(origin+'/v1/models',headers={'Authorization':'Bearer '+gateway_key}),timeout=1) as r: return r.status==200
        wait(gw_ready)
        pw=secrets.token_hex(16)
        pg, p=container(stack,'postgres:16-alpine',5432,['--tmpfs','/var/lib/postgresql/data','-e','POSTGRES_USER=fixture','-e','POSTGRES_DB=fixture','-e','POSTGRES_PASSWORD='+pw]); _, rd=container(stack,'redis:7-alpine',6379,['--tmpfs','/data'],['redis-server','--save','','--appendonly','no'])
        # The image starts a socket-only bootstrap server before the final TCP listener.
        wait(lambda: sp.run(['docker', 'exec', pg, 'pg_isready', '-h', '127.0.0.1', '-U', 'fixture', '-d', 'fixture'], capture_output=True).returncode == 0)
        api_env={**isolated,'APP_ENV':'test','DATABASE_URL':f'postgresql+asyncpg://fixture:{pw}@127.0.0.1:{p}/fixture','REDIS_URL':f'redis://127.0.0.1:{rd}/0','SYNTHETIC_GATEWAY':origin,'FIXTURE_GATEWAY_KEY':gateway_key,'FIXTURE_API_ORIGIN':api_origin}
        sp.run([args.python,'-IB','-m','alembic','-c',args.repo/'backend/alembic.ini','upgrade','head'],cwd=case,env=api_env,check=True,timeout=30)
        if args.backend_suite:
            tests_env = {
                **isolated,
                'AUTH_TEST_REDIS_URL': api_env['REDIS_URL'],
                'ROSTER_TEST_DATABASE_URL': api_env['DATABASE_URL'],
            }
            sp.run([args.python, '-IB', '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                    f'--junitxml={case / "backend-suite.xml"}'],
                   cwd=args.repo/'backend', env=tests_env, check=True, timeout=180)
        api_env['FIXTURE_SWITCH_MODEL'] = '1' if args.stop_retry and args.driver else '0'
        api_env['FIXTURE_STOP_RETRY'] = '1' if args.stop_retry else '0'
        api_env['FIXTURE_SERVER_GATEWAY'] = '1' if args.server_mode else '0'
        proc=service(stack,[args.python,'-IB',HERE/'stream_fixture_api.py',args.repo],case/'api.log',api_env,case)
        def api_ready():
            if proc.poll() is not None: raise RuntimeError('fixture FastAPI exited; see '+str(case/'api.log'))
            try: local.open(api_origin+'/api/workbench/me',timeout=.5)
            except HTTPError as e: return e.code==401
            return False
        wait(api_ready)
        scope='service preflight only'
        if args.driver or args.wire:
            fixture={**isolated,'LANG':'zh_CN.UTF-8','AJAZZ_AUTH_MODE':'server','AJAZZ_AUTH_ORIGIN':api_origin,'FIXTURE_API_ORIGIN':api_origin,'FIXTURE_PROMPT':init_prompt,'FIXTURE_FIRST_TEXT':first,'FIXTURE_LAST_TEXT':last,'FIXTURE_FIRST_CHUNK':str(sent),'FIXTURE_STREAM_RELEASE':str(release),'FIXTURE_EVIDENCE':str(case),'FIXTURE_ELECTRON_PROFILE':str(case/'electron-data')}
            fixture['FIXTURE_STOP_RETRY'] = api_env['FIXTURE_STOP_RETRY']
            fixture['FIXTURE_UPSTREAM_FAILURE'] = '1' if args.upstream_failure else '0'
            fixture['FIXTURE_TRUNCATE']='1' if args.truncate else '0'
            fixture['FIXTURE_SERVER_GATEWAY'] = '1' if args.server_mode else '0'
            if args.wire:
                command=[args.python,'-IB',HERE/'stream_http_probe.py']
            else:
                fixture['AJAZZ_SMOKE_APP']=str(args.app)
                command=[args.app/'Contents/Frameworks/Electron.app/Contents/MacOS/Electron',args.driver]
            sp.run(command,cwd=case,env=fixture,check=True,timeout=210)
            if not (len(posts)==(3 if args.stop_retry else 1) and served.is_set() and (args.upstream_failure or (sent.is_file() and release.is_file()))): raise ValueError('No single barrier-gated stream completed')
            scope='real HTTP + FastAPI/Magpie + gated synthetic upstream' if args.wire else 'packaged renderer + source Hermes + real FastAPI/Magpie + gated synthetic upstream'
        evidence={'scope':scope,'server_mode':args.server_mode,'truncated':args.truncate,'upstream_503':args.upstream_failure,'real_supplier':False,'posts':posts,'first_flushed':sent.is_file(),'release_observed':release.is_file(),'upstream_done':served.is_set(),'magpie_sha256':hashlib.file_digest(args.magpie.open('rb'),'sha256').hexdigest()}
        (case/'chain.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)); print(case/'chain.json',flush=True)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    for n in ['repo','python','magpie','app','driver']: ap.add_argument('--'+n,type=Path,required=n in ['repo','python','magpie'])
    ap.add_argument('--backend-suite', action='store_true')
    ap.add_argument('--server-mode', action='store_true', help='Use explicit server policy instead of the test adapter')
    ap.add_argument('--wire', action='store_true')
    ap.add_argument('--upstream-failure', action='store_true', help='Return 503 and count all upstream requests')
    ap.add_argument('--stop-retry', action='store_true', help='Drive a stopped turn, its explicit retry and a follow-up through the employee composer')
    ap.add_argument('--truncate', action='store_true')
    a=ap.parse_args(); assert bool(a.app)==bool(a.driver) and not (a.driver and a.wire)
    if a.driver: a.driver = a.driver.resolve(strict=True)
    if a.app: a.app = a.app.resolve(strict=True)
    if a.stop_retry and (a.truncate or not a.driver): ap.error('--stop-retry requires the desktop driver without --truncate')
    run(a)
