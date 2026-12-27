import os, secrets, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from servidor import Servidor
from test_red import receive, send

class Admin(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        with patch.dict(os.environ,{"GS_ADMIN_ID":"1"}):
            self.app=Servidor(Path(temp.name)/"test.sqlite3")
        await self.app.setup()
        self.addAsyncCleanup(self.app.close)
        self.server=await serve(self.app.socket,"127.0.0.1",0)
        self.addAsyncCleanup(self.server.wait_closed)
        self.addCleanup(self.server.close)
        self.url="ws://127.0.0.1:"+str(self.server.sockets[0].getsockname()[1])
        self.password=secrets.token_urlsafe(16)

    async def test_admin_no_se_hereda(self):
        async with connect(self.url) as a, connect(self.url) as b:
            await send(a,'register',name="Titular",password=self.password,version=3)
            self.assertTrue((await receive(a,'account'))['admin'])
            await send(b,'register',name="Jugador",password=self.password,version=3,admin=True)
            self.assertFalse((await receive(b,'account'))['admin'])
            await send(b,'sync',admin=True)
            self.assertFalse((await receive(b,'account'))['admin'])
            await send(a,'delete',password=self.password)
            await receive(a,'signed_out')
            await send(a,'register',name="Titular",password=self.password,version=3,admin=True)
            self.assertFalse((await receive(a,'account'))['admin'])

    async def pair(self,a,b):
        for ws,name in ((a,'Titular'),(b,'Rival')):
            await send(ws,'register',name=name,password=self.password,version=3,practice_enabled=True)
            await receive(ws,'account')
        await send(b,'queue')
        await receive(b,'account')
        await send(a,'queue')
        one=await receive(a,'start')
        two=await receive(b,'start')
        self.assertEqual(one['practice'],two['practice'])
        return one,two

    async def test_administrador_sin_estadisticas(self):
        import asyncio
        async with connect(self.url) as a, connect(self.url) as b:
            one,two=await self.pair(a,b)
            self.assertTrue(one['practice'])
            self.assertEqual(one['admin_side'],one['side'])
            self.assertNotEqual(one['admin_side'],two['side'])
            self.assertIn("Sin estadísticas",(await receive(b,'notice'))['message'])
            game=self.app.games[1]
            game.phase="play"
            await send(b,'admin_options',fly=True,shield=True,damage=True)
            await receive(b,'error')
            self.assertFalse(game.players[0].powers)
            await send(a,'admin_options',fly=True,shield=True,damage=True,ammo=True,rapid=True,speed=True,steady=True,auto=True,assist=100)
            await send(a,'input',vertical=1.0)
            await send(b,'input',vertical=1.0,admin=True)
            await send(a,'input',vertical=1.0)
            await asyncio.sleep(.08)
            admin=game.players[one['side']]
            rival=game.players[two['side']]
            self.assertEqual(admin.assist,100)
            self.assertFalse(rival.powers)
            self.assertEqual(rival.vertical,0)
            self.assertEqual(rival.impact(admin,10),0)
            self.assertEqual(admin.impact(rival,10),30)
            admin.mover([],game.extent)
            self.assertGreater(admin.y,.02)
            game.boxes=[]
            game.players[one['side']].x=0.
            game.players[two['side']].x=0.
            admin.gun=0
            admin.cool=0.
            admin.ammo[0]=1
            admin.input(dict(vertical=0.))
            self.assertGreater(admin.disparo(rival,[]),0)
            self.assertEqual(admin.ammo[0],1)
            rival.hp=0
            task=asyncio.create_task(self.app.tick())
            try:
                await receive(a,'state',lambda p:p['phase']=='round')
                await send(b,'leave')
                self.assertIn("Sin estadísticas",(await receive(a,'ended'))['reason'])
                self.assertFalse(self.app.scores)
                for uid in (1,2):
                    p=await self.app.profile(uid,uid)
                    self.assertEqual((p['wins'],p['losses']),(0,0))
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)

    async def test_prohibido_en_duelo_ordinario(self):
        self.app.admin_id=None
        async with connect(self.url) as a, connect(self.url) as b:
            one,two=await self.pair(a,b)
            self.assertFalse(one['practice'])
            await send(a,'admin_options',fly=True,shield=True)
            await receive(a,'error')
            await send(b,'input',fly=True,vertical=1,shield=True)
            await send(b,'admin_options',power=True)
            await receive(b,'error')
            self.assertFalse(self.app.games[1].players[0].powers)
            self.assertEqual(self.app.games[1].players[0].vertical,0)

    async def test_reto_normal_sin_confirmacion_adicional(self):
        async with connect(self.url) as a, connect(self.url) as b:
            for ws,name in ((a,'Titular'),(b,'Rival')):
                await send(ws,'register',name=name,password=self.password,version=3,practice_enabled=True)
                await receive(ws,'account')
            await send(a,'duel',id=2,arena=0)
            inbox=(await receive(b,'account',lambda p:bool(p['inbox'])))['inbox']
            self.assertTrue(inbox[0]['practice'])
            await send(b,'accept',id=inbox[0]['id'])
            self.assertTrue((await receive(b,'start'))['practice'])
            await send(b,'leave')
            await receive(a,'ended')
