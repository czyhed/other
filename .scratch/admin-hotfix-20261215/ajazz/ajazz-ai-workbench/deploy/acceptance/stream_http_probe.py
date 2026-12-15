"""Wire-only QA client for stream_chain.py. Does not stand in for desktop acceptance."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
import httpx


def require(condition, why):
    if not condition: raise ValueError(why)


def main():
    origin = os.environ['FIXTURE_API_ORIGIN']
    u = urlsplit(origin); require(u.scheme == 'http' and u.hostname == '127.0.0.1' and u.port > 1024, 'requires fixture')
    verifier = secrets.token_urlsafe(44); state = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    redirect = 'http://127.0.0.1:54321/callback'  # checked as Location only; never connected
    with httpx.Client(base_url=origin+'/api/workbench/', follow_redirects=False,trust_env=False,timeout=30) as client:
        auth = client.get('auth/authorize',params={'state':state,'code_challenge':challenge,'code_challenge_method':'S256','redirect_uri':redirect}); require(auth.is_redirect,'consent failed')
        callback = auth.headers['location']; require(callback.startswith(origin+'/api/workbench/auth/callback?'),'unexpected provider')
        done=client.get(callback,headers={'Cookie':auth.headers['set-cookie'].split(';',1)[0]}); require(done.is_redirect,'callback failed')
        target=done.headers['location']; require(target.split('?',1)[0]==redirect,'bad desktop redirect')
        p=parse_qs(urlsplit(target).query); require(p.get('state')==[state] and len(p.get('code',[]))==1,'bad auth state')
        token=client.post('auth/exchange',json={'code':p['code'][0],'state':state,'code_verifier':verifier,'redirect_uri':redirect}); token.raise_for_status()
        headers={'Authorization':'Bearer '+token.json()['access_token']}; me=client.get('me',headers=headers); me.raise_for_status()
        policy=me.json()['model_policy']; require(policy['models'][0]['id']=='fixture/employee-chat','bad model')
        expected_status = 'ready' if os.environ.get('FIXTURE_SERVER_GATEWAY') == '1' else 'test-only'
        require(policy['gateway_status'] == expected_status, 'wrong gateway configuration path')
        task,call=str(uuid4()),str(uuid4()); request={'task_id':task,'call_id':call,'session_ref':'isolated-wire-test','model_id':policy['models'][0]['id'],'model_policy_version':policy['version'],'source':'text','capability':{'text':True,'image':False,'streaming':True},'payload':{'prompt':os.environ['FIXTURE_PROMPT']}}
        frames=[]; text=''; terminal=None
        with client.stream('POST','gateway/calls',json=request,headers={**headers,'Accept':'text/event-stream'}) as r:
            require(r.status_code==200 and r.headers.get('content-type','').startswith('text/event-stream'),'not a stream')
            for line in r.iter_lines():
                if not line.startswith('data:'):continue
                frame=json.loads(line[5:]); require(frame['task_id']==task and frame['call_id']==call,'call mismatch'); require(terminal is None,'frame after terminal')
                frames.append(frame['state'])
                if frame['state']=='streaming':
                    text+=frame['output_chunk']
                    if text==os.environ['FIXTURE_FIRST_TEXT']:
                        Path(os.environ['FIXTURE_STREAM_RELEASE']).touch(exist_ok=False)
                else: terminal=frame['state']
        if os.environ.get('FIXTURE_UPSTREAM_FAILURE') == '1':
            require(not text and terminal == 'fee-or-result-pending-verification', 'unconfirmed provider failure')
        elif os.environ.get('FIXTURE_TRUNCATE') == '1':
            require(text == os.environ['FIXTURE_FIRST_TEXT'] and terminal == 'fee-or-result-pending-verification', 'incorrect interrupted reply')
        else:
            require(text == os.environ['FIXTURE_FIRST_TEXT'] + os.environ['FIXTURE_LAST_TEXT'] and terminal == 'completed', 'not a completed incremental reply')
        signout=client.post('auth/logout',headers=headers); require(signout.status_code==204,'logout failed')
        replay=client.post('gateway/calls',json=request,headers={**headers,'Accept':'text/event-stream'}); require(replay.status_code==401,'logged-out replay was not rejected')
        Path(os.environ['FIXTURE_EVIDENCE'],'wire.json').write_text(json.dumps({'states':frames,'logged_out':401,'scope':'real HTTP, no Electron or Hermes'}))

if __name__=='__main__': main()
