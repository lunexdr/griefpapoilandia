"""Pruebas adicionales con un PostgreSQL local desechable; no se usan datos de producción."""
import asyncio
import os
import secrets
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch
from urllib.parse import urlsplit
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from servidor import Servidor
from almacen import neon_url, DatosNoDisponibles
from test_red import send, receive

class TestConfig(unittest.TestCase):
    def test_neon_exige_url(self):
        for value in ('','http://host.invalid','postgresql://local.invalid/db','postgresql://host.neon.tech/db'):
            with patch.dict(os.environ,{'DATABASE_URL':value}):
                with self.assertRaises(DatosNoDisponibles): neon_url()

    def test_falta_neon_no_crea_archivos(self):
        from nube import main
        with patch.dict(os.environ,{'RENDER':'true','DATABASE_URL':''}):
            with self.assertRaises(DatosNoDisponibles): asyncio.run(main())

@unittest.skipUnless(os.getenv("GS_TEST_PG"),"Necesita un PostgreSQL local de pruebas.")
class TestPostgres(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import psycopg
        from psycopg import sql
        conn = os.environ['GS_TEST_PG']
        if urlsplit(conn).hostname not in ('127.0.0.1','localhost'):
            self.fail('Solo se permiten pruebas contra un servicio local.')
        admin = await psycopg.AsyncConnection.connect(conn,autocommit=True)
        self.addAsyncCleanup(admin.close)
        schema = "gs_prueba_"+secrets.token_hex(10)
        await admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addAsyncCleanup(admin.execute,sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        self.dsn = psycopg.conninfo.make_conninfo(conn,options='-csearch_path='+schema)
        self.pw = secrets.token_urlsafe(16)

    @asynccontextmanager
    async def host(self):
        app = Servidor(dsn=self.dsn,test=True)
        await app.setup()
        try:
            async with serve(app.socket,'127.0.0.1',0) as outer:
                tick = asyncio.create_task(app.tick())
                try:
                    url='ws://127.0.0.1:'+str(outer.sockets[0].getsockname()[1])
                    async with connect(url) as a, connect(url) as b:
                        yield app,a,b
                finally:
                    tick.cancel()
                    await asyncio.gather(tick,return_exceptions=True)
        finally: await app.close()

    async def test_cuentas_amistad_resultados_y_reinicio(self):
        async with self.host() as (app,a,b):
            await send(a,'register',name='Lince_1',password=self.pw,version=3)
            user=(await receive(a,'account'))['me']
            await send(b,'register',name='LINCE_1',password=self.pw,version=3)
            self.assertIn('en uso',(await receive(b,'error'))['message'])
            await send(b,'register',name='Bosque',password=self.pw,version=3)
            other=(await receive(b,'account'))['me']
            await send(a,'search',name='que')
            self.assertEqual((await receive(a,'results'))['items'][0]['id'],other['id'])
            await send(a,'friend',id=other['id'])
            invitation=(await receive(b,'account',lambda d:bool(d['inbox'])))['inbox'][0]
            await send(b,'accept',id=invitation['id'])
            await receive(b,'account')
            await send(a,'duel',id=other['id'],arena=0)
            challenge=(await receive(b,'account',lambda d:bool(d['inbox'])))['inbox'][0]
            await send(b,'accept',id=challenge['id'])
            await receive(a,'start')
            await receive(b,'start')
            await receive(a,'state',lambda d:d['phase']=='play')
            g=app.games[user['id']]
            g.players[g.ids.index(other['id'])].hp=0
            await receive(a,'state',lambda d:d['phase']=='round')
            await send(a,'leave')
            await receive(b,'ended')
        async with self.host() as (app,a,b):
            for ws,name in [(a,'lince_1'),(b,'BOSQUE')]:
                await send(ws,'login',name=name,password=self.pw,version=3)
                profile=(await receive(ws,'account'))['me']
                self.assertEqual(profile['wins'] if ws is a else profile['losses'],1)
                await send(ws,'friends')
                self.assertTrue((await receive(ws,'friends'))['items'][0]['friend'])
            await send(a,'delete',password=self.pw)
            await receive(a,'signed_out')
            await send(b,'friends')
            self.assertEqual((await receive(b,'friends'))['items'],[])

    async def test_reconexion_y_bloqueo(self):
        async with self.host() as (app,a,b):
            for client,name in ((a,'PruebaA'),(b,'PruebaB')):
                await send(client,'register',name=name,password=self.pw,version=3)
                other=(await receive(client,'account'))['me']
            await app.db.close()
            await send(a,'block',id=other['id'])
            self.assertTrue((await receive(a,'profile'))['profile']['blocked'])
            await send(a,'unblock',id=other['id'])
            self.assertFalse((await receive(a,'profile'))['profile']['blocked'])
            await send(a,'report',id=other['id'])
            self.assertTrue((await receive(a,'profile'))['profile']['blocked'])
