"""macOS native first-answer test. All remote identity/model traffic is simulated."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

import httpx
import uvicorn
from desktop_api import ROOT, LocalSQLite, Settings, Store, DingTalk, fixture, create_app
from workbench.model_api import ModelTarget


def main():
    repo = ROOT.parent
    with TemporaryDirectory(prefix='employee-model-') as temp, socket.socket() as sock, httpx.Client(transport=httpx.MockTransport(fixture)) as identity:
        root=Path(temp).resolve()
        store=Store(LocalSQLite(root/'db')); settings=Settings('https://example.invalid','test-app','unused','fixture-corp')
        store.check_realm(settings,initialize=True); wid=store.enroll('test-member','GUI employee')
        proof='proof-'+secrets.token_hex(8); calls=[]
        def event(delta,reason=None):
            return ('data: '+json.dumps({'id':'chat-fixture','object':'chat.completion.chunk','created':1,'model':'upstream-test','choices':[{'index':0,'delta':delta,'finish_reason':reason}]})+'\n\n').encode()
        class Pieces(httpx.AsyncByteStream):
            def __init__(self,turn): self.turn=turn
            async def __aiter__(self):
                if self.turn==1:
                    yield event({'role':'assistant','tool_calls':[{'index':0,'id':'file01','type':'function','function':{'name':'read_file','arguments':'{"path":'}}]})
                    yield event({'tool_calls':[{'index':0,'function':{'arguments':'"check.txt"}'}}]},'tool_calls')
                else:
                    yield event({'role':'assistant','content':'VisibleFirstPiece'})
                    for _ in range(300):
                        if (root/'release').exists():break
                        await asyncio.sleep(.1)
                    yield event({'content':' '+proof},'stop')
                yield b'data: [DONE]\n\n'
        async def model(request):
            data=json.loads(request.content); assert data['model']=='upstream-test' and request.headers['authorization']=='Bearer fixture-upstream'
            if not data.get('stream'): return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'Fixture'},'finish_reason':'stop'}]})
            calls.append(data)
            return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=Pieces(len(calls)))
        offline='--unconfigured' in sys.argv
        app=create_app(store,DingTalk(settings,identity),models={} if offline else {'employee-model':ModelTarget('https://fixture.invalid/chat/completions','upstream-test','fixture-upstream')},model_transport=httpx.MockTransport(model))
        sock.bind(('127.0.0.1',0));sock.listen();server=uvicorn.Server(uvicorn.Config(app,access_log=False,log_level='error'))
        thread=Thread(target=server.run,kwargs={'sockets':[sock]});thread.start()
        try:
            args=['node',str(ROOT/'checks/employee-gui.cjs'),str(root),f'http://127.0.0.1:{sock.getsockname()[1]}',sys.executable,wid,proof]
            subprocess.run(args+(['offline'] if offline else []),cwd=repo,check=True,timeout=160)
            if offline:
                assert not calls
                print('PASS: employee desktop remains accessible with no model; no personal-key prompt or upstream call')
                return
            assert len(calls)>=2 and any(m.get('tool_call_id')=='file01' and proof in str(m.get('content')) for m in calls[1]['messages'])
            print('PASS: native v2 rendered gated stream and returned real read_file output through enterprise FastAPI')
        finally:
            server.should_exit=True;thread.join(10)

if __name__=='__main__':main()
