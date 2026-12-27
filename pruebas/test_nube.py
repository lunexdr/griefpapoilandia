"""Prueba del proceso de alojamiento, sin cuentas ni redes externas."""
import secrets
import asyncio, os, sys, tempfile, unittest
from pathlib import Path
from urllib.request import urlopen
from websockets.asyncio.client import connect
from test_red import send,receive

class TestNube(unittest.IsolatedAsyncioTestCase):
    async def test_reinicio(self):
        with tempfile.TemporaryDirectory() as data:
            proc=None
            async def start():
                nonlocal proc
                env=dict(os.environ,GS_HOST='127.0.0.1',PORT='0',GS_DATA=data)
                env.pop('RENDER',None)
                env.pop('DATABASE_URL',None)
                proc=await asyncio.create_subprocess_exec(sys.executable,'nube.py',
                    env=env,cwd=Path(__file__).resolve().parents[1],stdout=asyncio.subprocess.PIPE)
                line=await asyncio.wait_for(proc.stdout.readline(),5)
                port=int(line.decode().strip().split(':')[-1])
                def health():
                    with urlopen('http://127.0.0.1:%d/salud'%port,timeout=2) as reply:
                        return reply.status
                self.assertEqual(await asyncio.to_thread(health),200)
                return 'ws://127.0.0.1:%d/juego'%port
            async def stop():
                if proc and proc.returncode is None:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(),6)
            try:
                url=await start()
                names=['CuentaUno','CuentaDos']
                pw=secrets.token_urlsafe(16)
                async with connect(url) as a,connect(url) as b:
                    for ws,name in zip((a,b),names):
                        await send(ws,'register',name=name,password=pw,version=3)
                        account=await receive(ws,'account')
                    other=account['me']['id']
                    await send(a,'friend',id=other)
                    req=await receive(b,'account',lambda m:bool(m['inbox']))
                    await send(b,'accept',id=req['inbox'][0]['id'])
                    await receive(b,'account')
                    await send(a,'queue')
                    await send(b,'queue')
                    await receive(a,'start')
                    await receive(b,'start')
                    active=await receive(a,'state',lambda m:m['phase']=='play')
                    self.assertEqual(active['score'],[0,0])
                    await send(a,'leave')
                    await receive(b,'ended')
                await stop()
                url=await start()
                async with connect(url) as a,connect(url) as b:
                    for ws,name in zip((a,b),names):
                        await send(ws,'login',name=name,password=pw,version=3)
                        await receive(ws,'account')
                        await send(ws,'friends')
                        f=await receive(ws,'friends')
                        self.assertTrue(f['items'][0]['friend'])
                    await send(a,'profile',id=other)
                    self.assertEqual((await receive(a,'profile'))['profile']['name'],'CuentaDos')
            finally:
                await stop()
