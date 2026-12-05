"""Offline protocol/metadata tests. No authentication or network access."""
import asyncio, json, os, pathlib, sys, tempfile, unittest
from unittest.mock import patch
import appserver

FAKE=r'''
import sys,json
thread='thr-test'; turn='turn-test'
def send(x): print(json.dumps(x),flush=True)
for line in sys.stdin:
    x=json.loads(line); method=x.get('method'); i=x.get('id'); p=x.get('params',{})
    if i is None: continue
    if method=='initialize':
        assert p['capabilities']['experimentalApi']; send({'id':i,'result':{}})
    elif method in ('thread/start','thread/resume'):
        assert p['permissions']=='discord-research' and p['approvalPolicy']=='never' and 'sandbox' not in p
        if method=='thread/resume': assert p['threadId']==thread
        send({'id':i,'result':{'thread':{'id':thread}}})
    elif method=='turn/start':
        assert p['threadId']==thread and 'sandboxPolicy' not in p
        send({'id':i,'result':{'turn':{'id':turn}}})
        send({'id':777,'method':'item/commandExecution/requestApproval','params':{}})
        denial=json.loads(sys.stdin.readline()); assert denial['id']==777 and 'error' in denial
        send({'method':'item/completed','params':{'threadId':'other','turnId':turn,'item':{'type':'agentMessage','text':'wrong channel'}}})
        send({'method':'item/completed','params':{'threadId':thread,'turnId':'other','item':{'type':'agentMessage','text':'wrong turn'}}})
        send({'method':'item/completed','params':{'threadId':thread,'turnId':turn,'item':{'type':'commandExecution','aggregatedOutput':'V6_NATIVE_SHELL_PASS\n','exitCode':0,'status':'completed'}}})
        send({'method':'item/completed','params':{'threadId':thread,'turnId':turn,'item':{'type':'webSearch','query':'Lean docs'}}})
        send({'method':'item/completed','params':{'threadId':thread,'turnId':turn,'item':{'type':'reasoning','text':'not public'}}})
        send({'method':'item/completed','params':{'threadId':thread,'turnId':turn,'item':{'type':'agentMessage','text':'READY'}}})
        send({'method':'turn/completed','params':{'threadId':thread,'turn':{'id':turn,'status':'completed'}}})
    elif method=='turn/steer':
        assert p['expectedTurnId']==turn; send({'id':i,'result':{'turnId':turn}})
    elif method=='turn/interrupt':
        assert p['turnId']==turn; send({'id':i,'result':{}})
    else: send({'id':i,'error':{'code':-32601,'message':'not implemented'}})
'''

class Protocol(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.s=appserver.AppServer((1,2),runner=[sys.executable,'-u','-c',FAKE]); await self.s.open()
    async def asyncTearDown(self): await self.s.close()
    async def test_native_turn(self):
        self.assertEqual(await self.s.load_thread(),'thr-test'); seen=[]
        async def event(k,v): seen.append((k,v))
        result=await asyncio.wait_for(self.s.run('test','sol','medium',event),3)
        self.assertEqual(result,'completed')
        self.assertEqual(seen,[('tool',('commandExecution','completed',0,True)),('tool',('webSearch',None,None,False)),('message','READY')])
    async def test_resume(self): self.assertEqual(await self.s.load_thread('thr-test'),'thr-test')
    async def test_steer_and_interrupt(self):
        await self.s.load_thread(); self.s.turn='turn-test'
        self.assertEqual((await self.s.steer('continue'))['turnId'],'turn-test'); self.assertEqual(await self.s.interrupt(),{})
    async def test_reject_invalid_model(self):
        with self.assertRaises(ValueError): await self.s.load_thread(model='--unsafe')
    async def test_rpc_error(self):
        with self.assertRaises(appserver.RpcError): await self.s.call('not-supported')

class Metadata(unittest.TestCase):
    def test_isolated_keys(self):
        self.assertNotEqual(appserver.keyname((1,2)),appserver.keyname((2,1)))
        with self.assertRaises(ValueError): appserver.keyname((1,'../../secret'))
    def test_no_credentials_in_environment(self):
        self.assertFalse(set(appserver.ENV)&{'DISCORD_BOT_TOKEN','OPENAI_API_KEY','SSH_AUTH_SOCK'})
    def test_state_and_verification(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(appserver,'HERE',pathlib.Path(d)):
                for file in ('config.toml','run-channel','appserver.py'): (pathlib.Path(d)/file).write_text(file)
                self.assertIsNone(appserver.read_state((1,2))['thread'])
                appserver.atomic_json(appserver.state_path((1,2)),{'thread':'thr-test','model':'astra','effort':'high','last_message':42})
                self.assertEqual(appserver.read_state((1,2))['thread'],'thr-test')
                self.assertIsNone(appserver.read_state((1,3))['thread'])
                self.assertFalse(appserver.is_verified((1,2)))
                appserver.atomic_json(appserver.verified_path((1,2)),{'verified':True,'fingerprint':appserver.fingerprint()})
                self.assertTrue(appserver.is_verified((1,2)))
                (pathlib.Path(d)/'config.toml').write_text('changed')
                self.assertFalse(appserver.is_verified((1,2)))
    def test_policy(self):
        import tomllib
        c=tomllib.loads((appserver.HERE/'config.toml').read_text()); fs=c['permissions']['discord-research']['filesystem']
        self.assertEqual(c['approval_policy'],'never'); self.assertFalse(c['features']['memories']); self.assertFalse(c['features']['apps'])
        self.assertNotIn('/state',fs); self.assertNotIn(':root',fs); self.assertEqual(fs['/proc'],'deny'); self.assertEqual(fs['/workspace'],'write')

if __name__=='__main__': unittest.main()
