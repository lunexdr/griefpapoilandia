"""Pruebas sin servicios externos. Ejecutar: python -m unittest discover -s pruebas"""
import secrets
import asyncio, json, tempfile, unittest
from pathlib import Path
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from servidor import Servidor
from duelo import Duelo

async def send(ws,op,**kv):
    await ws.send(json.dumps(dict(op=op,**kv)))

async def receive(ws,op,condition=lambda p:True):
    async with asyncio.timeout(5):
        while True:
            packet=json.loads(await ws.recv())
            if packet['op']==op and condition(packet): return packet

class TestRed(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.s=Servidor(Path(self.tmp.name)/'test.db')
        await self.s.setup()
        self.addAsyncCleanup(self.s.close)
        self.host=await serve(self.s.socket,'127.0.0.1',0)
        self.addAsyncCleanup(self.host.wait_closed)
        self.addCleanup(self.host.close)
        self.tick=asyncio.create_task(self.s.tick())
        self.addCleanup(self.tick.cancel)
        port=self.host.sockets[0].getsockname()[1]
        self.url='ws://127.0.0.1:'+str(port)
        self.a=await connect(self.url)
        self.b=await connect(self.url)
        self.addAsyncCleanup(self.a.close)
        self.addAsyncCleanup(self.b.close)
        self.passwd=secrets.token_urlsafe(16)
        for ws,name in [(self.a,'Alpha'),(self.b,'Bravo')]:
            await send(ws,'register',version=3,name=name,password=self.passwd)
            await receive(ws,'account')

    async def test_social(self):
        a,b=self.a,self.b
        await send(a,'search',name='bra')
        v=(await receive(a,'results'))['items'][0]['id']
        await send(a,'friend',id=v)
        invite=(await receive(b,'account'))['inbox'][0]
        await send(a,'accept',id=invite['id'])
        await receive(a,'error')
        await send(b,'accept',id=invite['id'])
        await receive(b,'account')
        await send(a,'friends')
        self.assertEqual((await receive(a,'friends'))['items'][0]['name'],'Bravo')
        await send(a,'duel',id=v,arena=1)
        invite=(await receive(b,'account',lambda r:bool(r['inbox'])))['inbox'][0]
        await send(b,'accept',id=invite['id'])
        self.assertEqual((await receive(a,'start'))['arena'],1)
        await receive(b,'start')
        await send(a,'input',hp=909,score=[999,0],damage=999)
        msg=await receive(a,'state',lambda p:p['phase']=='play')
        self.assertEqual(msg['score'],[0,0])
        self.assertEqual(msg['players'][0]['hp'],100)
        await send(a,'leave')
        await receive(b,'ended')
        await send(a,'delete',password=self.passwd)
        await receive(a,'signed_out')
        await send(b,'friends')
        self.assertFalse((await receive(b,'friends'))['items'])

    async def test_cuentas(self):
        await send(self.b,'logout')
        await receive(self.b,'signed_out')
        await send(self.b,'register',name='ALPHA',password=self.passwd,version=3)
        self.assertIn('en uso',(await receive(self.b,'error'))['message'])
        await send(self.b,'login',name='bravo',password=secrets.token_urlsafe(16),version=3)
        await receive(self.b,'error')
        await send(self.b,'login',name='bravo',password=self.passwd,version=3)
        await receive(self.b,'account')
        await send(self.b,'queue')
        await receive(self.b,'account',lambda m:m['queue'])
        await send(self.a,'queue')
        await receive(self.a,'start')
        await receive(self.b,'start')
        await self.a.close()
        await receive(self.b,'ended')

class TestDuelo(unittest.TestCase):
    def test_pared(self):
        d=Duelo([1,2],0)
        a,b=d.players
        a.fire=True
        self.assertEqual(a.disparo(b,d.boxes),0)
        a.cool=0
        b.z=6
        self.assertGreater(a.disparo(b,d.boxes),0)

    def test_vortex(self):
        d=Duelo([1,2],0)
        a,b=d.players
        a.fire=True
        b.z=6
        a.pitch=-.15
        self.assertEqual(a.disparo(b,d.boxes),14)
        a.cool=0
        a.pitch=0
        self.assertEqual(a.disparo(b,d.boxes),23)

    def test_entre_rondas(self):
        for a_hp,b_hp,score in [(0,100,[0,1]),(100,0,[1,0]),(0,0,[0,0])]:
            d=Duelo([1,2],0)
            d.phase='play'
            a,b=d.players
            a.hp,b.hp=a_hp,b_hp
            d.step()
            self.assertEqual(d.score,score)
            self.assertEqual(d.wait,5)
            d.equip(0,[1,16,20,22])
            d.equip(0,[1,16,20,1])
            for _ in range(149): d.step()
            self.assertEqual(d.phase,'round')
            d.step()
            self.assertEqual(d.phase,'play')
            self.assertEqual(d.players[0].kit,[1,16,20,22])
            self.assertEqual(d.players[0].gun,1)
            self.assertEqual(d.players[0].ammo[22],1)
            d.equip(0,[0,2,19,22])
            self.assertEqual(d.players[0].kit,[1,16,20,22])

    def test_granada_y_cuchillo(self):
        d=Duelo([1,2],0)
        d.equip(0,[0,17,21,22])
        d.phase='play'
        a,b=d.players
        d.boxes=[]
        a.fire=True
        a.select(2)
        a.cool=0
        a.pitch=-.25
        b.z=a.z-3
        self.assertEqual(a.disparo(b,[]),0)
        a.cool=0
        b.z=a.z-1.6
        self.assertEqual(a.disparo(b,[]),57)
        a.select(3)
        a.cool=0
        d.step()
        self.assertEqual(a.ammo[22],0)
        for _ in range(10): d.step()
        self.assertEqual([a.hp,b.hp],[50,50])
        a.select(0)
        a.select(3)
        for _ in range(30): d.step()
        self.assertEqual(a.explosions,1)
        self.assertEqual(a.ammo[22],0)

    def test_doble_salto_y_final(self):
        d=Duelo([1,2],0)
        d.equip(0,[0,18,20,22])
        d.phase='play'
        a,b=d.players
        a.select(2)
        a.jump=True
        for _ in range(7): d.step()
        v=a.vy
        a.jump=True
        d.step()
        self.assertGreater(a.vy,v)
        v=a.vy
        a.jump=True
        d.step()
        self.assertLess(a.vy,v)
        d.score=[4,0]
        b.hp=0
        d.step()
        for _ in range(149): d.step()
        self.assertEqual(d.phase,'round')
        d.step()
        self.assertEqual(d.phase,'end')
