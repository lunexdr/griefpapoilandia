"""Gun Sandbox: WebSockets, SQLite local o PostgreSQL. No confía en el marcador del cliente."""
import argparse, asyncio, hashlib, hmac, json, os, re, secrets, time
from collections import defaultdict, deque
from pathlib import Path
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from duelo import DT, MAPAS, Duelo
from almacen import Almacen, DatosNoDisponibles

class Rechazo(Exception): pass
def require(value, msg):
    if not value: raise Rechazo(msg)

def hash_pass(p,salt):
    return hashlib.scrypt(p.encode('utf8'),salt=salt,n=32768,r=8,p=1,maxmem=64*1024*1024)

class Servidor:
    def __init__(self,path=None, *, dsn=None, test=False):
        self.db=Almacen(path,dsn=dsn,test=test)
        # El ID procede del alojamiento, no de un nombre o de un mensaje de red.
        raw=os.getenv("GS_ADMIN_ID","")
        self.admin_id=int(raw) if re.fullmatch(r'[1-9][0-9]{0,15}',raw) else None
        self.actions=asyncio.Lock()
        self.scores=set()
        self.online={}
        self.games={}
        self.queue={}
        self.limits=defaultdict(deque)
        self.hashes=asyncio.Semaphore(3)
        self.ver=3

    async def setup(self):
        await self.db.setup()

    async def close(self):
        if self.scores:
            await asyncio.gather(*self.scores,return_exceptions=True)
        await self.db.close()

    def to(self,u,op,**data):
        ws=self.online.get(u)
        if ws: ws.push(dict(op=op,**data))

    async def profiles(self,u,where,*args):
        # Una consulta por lista, no cuatro viajes a Neon por cada jugador.
        sql="""SELECT p.id,p.name,p.wins,p.losses,
                EXISTS(SELECT 1 FROM friends WHERE a=? AND b=p.id) AS friend,
                EXISTS(SELECT 1 FROM blocks WHERE a=? AND b=p.id) AS blocked,
                EXISTS(SELECT 1 FROM invitations WHERE src=? AND dst=p.id AND kind='friend') AS friend_request,
                EXISTS(SELECT 1 FROM invitations WHERE src=? AND dst=p.id AND kind='duel') AS duel_request
                FROM users p WHERE """ + where
        rows=await self.db.all(sql,u,u,u,u,*args)
        return [dict(id=r['id'],name=r['name'],wins=r['wins'],losses=r['losses'],
                     admin=self.is_admin(r['id']),online=r['id'] in self.online,friend=bool(r['friend']),blocked=bool(r['blocked']),
                     pending=[kind for kind in ('friend','duel') if r[kind+'_request']]) for r in rows]

    async def profile(self,u,who):
        rows=await self.profiles(u,'p.id=?',who)
        require(rows,"Esa cuenta no existe.")
        return rows[0]

    async def inbox(self,u):
        await self.db.write("DELETE FROM invitations WHERE dst=? AND kind='duel' AND created<?",u,int(time.time())-120)
        return [dict(i) for i in await self.db.all('''SELECT i.id,i.kind,i.src,u.name,i.arena FROM invitations i
                          JOIN users u ON u.id=i.src WHERE i.dst=? ORDER BY i.id DESC LIMIT 40''',u)]

    def is_admin(self,u):
        return self.admin_id is not None and u==self.admin_id and u in self.online

    async def refresh(self,u):
        if u in self.online:
            inbox=await self.inbox(u)
            for m in inbox:
                if m['kind']=='duel':
                    m['practice']=self.is_admin(u) or self.is_admin(m['src'])
            self.to(u,'account',me=await self.profile(u,u),inbox=inbox,
                    queue=u in self.queue,admin=self.is_admin(u))

    async def blocked(self,a,b):
        return await self.db.one('SELECT 1 FROM blocks WHERE (a=? AND b=?) OR (a=? AND b=?)',a,b,b,a)

    def limit(self,key,cap,period):
        now=time.monotonic()
        q=self.limits[key]
        while q and q[0]<now-period: q.popleft()
        require(len(q)<cap,'Demasiados intentos. Espera un momento.')
        q.append(now)

    async def login(self,ws,m,op):
        name,password=m.get('name'),m.get('password')
        require(isinstance(name,str) and re.fullmatch('[a-zA-Z0-9_]{3,16}',name),'Usa de 3 a 16 letras, números o guiones bajos.')
        require(isinstance(password,str) and 8<=len(password)<=72,'La contraseña debe tener entre 8 y 72 caracteres.')
        self.limit(('auth',ws.ip),40,60)
        self.limit(('name',name.lower()),8,60)
        row=await self.db.one('SELECT * FROM users WHERE lower(name)=lower(?)',name)
        salt=row['salt'] if row else secrets.token_bytes(16)
        async with self.hashes:
            digest=await asyncio.to_thread(hash_pass,password,salt)
        if op=='register':
            account=await self.db.register(name,salt,digest)
            require(account,"Ese nombre ya está en uso.")
            uid=account['id']
        else:
            require(row and hmac.compare_digest(row['digest'],digest),'Nombre o contraseña incorrectos.')
            uid=row['id']
        require(uid not in self.online,'Esa cuenta ya tiene una sesión activa.')
        ws.uid=uid
        ws.practice_enabled=m.get("practice_enabled") is True
        self.online[uid]=ws
        await self.refresh(uid)

    async def leave(self,u):
        self.queue.pop(u,None)
        g=self.games.pop(u,None)
        if g:
            other=g.ids[1-g.ids.index(u)]
            self.games.pop(other,None)
            suffix=' Sin estadísticas.' if g.admin_side is not None else ''
            self.to(other,'ended',reason='El rival ha salido. Duelo interrumpido.'+suffix)
            self.to(u,'ended',reason='Has abandonado el duelo.'+suffix)
        await self.db.write("DELETE FROM invitations WHERE src=? AND kind='duel'",u)
        await self.refresh(u)

    async def start(self,a,b,arena):
        require(a in self.online and b in self.online,'El rival no está conectado.')
        require(a not in self.games and b not in self.games,'Hay un duelo en curso.')
        require(not await self.blocked(a,b),'El reto no está disponible.')
        # La clasificación depende solo de los dos IDs autenticados, nunca del cliente.
        admin_side=0 if self.is_admin(a) else 1 if self.is_admin(b) else None
        practice=admin_side is not None
        g=Duelo([a,b],arena,admin_side=admin_side)
        for i,u in enumerate(g.ids):
            self.queue.pop(u,None)
            self.games[u]=g
            await self.db.write("DELETE FROM invitations WHERE (src=? OR dst=?) AND kind='duel'",u,u)
            rival=(await self.profile(u,g.ids[1-i]))['name']
            if practice and not self.online[u].practice_enabled:
                rival='ADMIN - SIN PUNTOS'
            self.to(u,'start',side=i,arena=arena,rival=rival,practice=practice,admin_side=admin_side)
            if practice:
                self.to(u,'notice',message='Trucos de administrador permitidos. Sin estadísticas. Puedes salir cuando quieras.')
            await self.refresh(u)
        self.broadcast(g)

    def broadcast(self,g):
        msg=g.snap()
        for u in g.ids: self.online[u].push(msg)

    async def social(self,u,op,m):
        v=m.get('id')
        require(type(v) in (int,float) and 1<=v<=2**53 and int(v)==v,'Solicitud no válida.')
        v=int(v)
        if op in ('accept','decline'):
            await self.inbox(u)
            pending=await self.db.one('SELECT * FROM invitations WHERE id=? AND dst=?',v,u)
            require(pending,'Esta solicitud ya no está disponible.')
            other=pending['src']
            if op=='accept':
                if pending['kind']=='duel':
                    await self.start(other,u,pending['arena'])
                else:
                    require(not await self.blocked(u,other),'Solicitud no disponible.')
                    async with self.db.transaction() as run:
                        await run('INSERT INTO friends VALUES(?,?),(?,?) ON CONFLICT DO NOTHING',(u,other,other,u))
                        await run('DELETE FROM invitations WHERE id=?',(v,))
                    self.to(other,'notice',message=(await self.profile(u,u))['name']+' ha aceptado tu solicitud de amistad.')
            await self.db.write('DELETE FROM invitations WHERE id=?',v)
            await self.refresh(u)
            await self.refresh(other)
            return
        profile=await self.profile(u,v)
        if op=='profile':
            self.to(u,'profile',profile=profile)
            return
        require(v!=u,'No puedes enviarte una solicitud.')
        if op in ('friend','duel'):
            require(not await self.blocked(u,v),'Solicitud no disponible.')
            require(op not in profile['pending'],'Ya se ha enviado la solicitud.')
            require(len(await self.inbox(v))<40,'El buzón de este jugador está lleno.')
            if op=='friend':
                require(not profile['friend'],'Ya sois amigos.')
                require(not await self.db.one("SELECT 1 FROM invitations WHERE src=? AND dst=? AND kind='friend'",v,u),
                        'Revisa tus notificaciones: ya te ha enviado una solicitud.')
            else:
                require(profile['online'] and v not in self.games,'El rival no está disponible.')
            arena=m.get('arena',0)
            require(type(arena) in (float,int) and 0<=arena<len(MAPAS) and int(arena)==arena,'Mapa no válido.')
            arena=int(arena)
            await self.db.write("INSERT INTO invitations(src,dst,kind,created,arena) VALUES(?,?,?,?,?)",u,v,op,int(time.time()),arena)
            self.to(u,'notice',message='Solicitud enviada a '+profile['name']+'.')
            await self.refresh(v)
        elif op in ('block','report','unfriend'):
            async with self.db.transaction() as run:
                if op=='report':
                    await run('INSERT INTO reports(author,target,created) VALUES(?,?,?) ON CONFLICT DO NOTHING',(u,v,int(time.time())))
                if op!='unfriend':
                    await run('INSERT INTO blocks VALUES(?,?) ON CONFLICT DO NOTHING',(u,v))
                    await run('DELETE FROM invitations WHERE (src=? AND dst=?) OR (src=? AND dst=?)',(u,v,v,u))
                await run('DELETE FROM friends WHERE (a=? AND b=?) OR (a=? AND b=?)',(u,v,v,u))
            await self.refresh(u)
            await self.refresh(v)
            self.to(u,'notice',message={'block':'Jugador bloqueado.','report':'Informe enviado. Jugador bloqueado.','unfriend':'Amistad eliminada.'}[op])
        elif op=='unblock':
            await self.db.write('DELETE FROM blocks WHERE a=? AND b=?',u,v)
            self.to(u,'notice',message='Jugador desbloqueado.')
        self.to(u,'profile',profile=await self.profile(u,v))

    async def handle(self,ws,m):
        op=m.get('op')
        require(isinstance(op,str),'Acción no válida.')
        u=ws.uid
        if op=='input':
            g=self.games.get(u)
            if g and g.phase=='play': g.players[g.ids.index(u)].input(m)
            return
        async with self.actions:
            await self._request(ws,m,op,u)

    async def _request(self,ws,m,op,u):
        self.limit(('action',ws),80,10)
        if not u:
            require(op in ('login','register') and m.get('version')==self.ver,'Inicia sesión con la última versión del juego.')
            await self.login(ws,m,op)
            return
        if op=='admin_options':
            g=self.games.get(u)
            require(self.is_admin(u) and g and g.admin_side==g.ids.index(u),'Trucos no permitidos en este duelo.')
            g.set_admin(m)
            return
        if op=='equip':
            g=self.games.get(u)
            if g: g.equip(g.ids.index(u),m.get('kit'))
            return
        if op=='leave': await self.leave(u); return
        require(u not in self.games,'Termina primero el duelo.')
        if op=='logout':
            await self.detach(ws)
            ws.push(dict(op='signed_out'))
        elif op=='delete':
            pw=m.get('password','')
            require(isinstance(pw,str) and 8<=len(pw)<=72,'Escribe tu contraseña.')
            self.limit(('delete',u),5,60)
            row=await self.db.one('SELECT * FROM users WHERE id=?',u)
            digest=await asyncio.to_thread(hash_pass,pw,row['salt'])
            require(hmac.compare_digest(row['digest'],digest),'Contraseña incorrecta.')
            await self.detach(ws)
            await self.db.write('DELETE FROM users WHERE id=?',u)
            ws.push(dict(op='signed_out',deleted=True))
        elif op=='search':
            name=m.get('name','')
            require(isinstance(name,str) and re.fullmatch('[a-zA-Z0-9_]{1,16}',name),'Escribe el nombre de un jugador.')
            # Sólo se aceptan nombres ASCII; '_' debe buscarse como un carácter literal.
            match='strpos(lower(name),lower(?))' if self.db.pg else 'instr(lower(name),lower(?))'
            res=await self.profiles(u,match+'>0 ORDER BY lower(name)=lower(?) DESC,name LIMIT 40',name,name)
            self.to(u,'results',items=res)
        elif op=='friends':
            self.to(u,'friends',items=await self.profiles(u,'p.id IN (SELECT b FROM friends WHERE a=?) ORDER BY p.id',u))
        elif op=='sync':
            await self.refresh(u)
        elif op=='queue':
            if u in self.queue:
                del self.queue[u]
            else:
                for v in list(self.queue):
                    if not await self.blocked(u,v):
                        await self.start(v,u,random_arena())
                        return
                self.queue[u]=True
            await self.refresh(u)
        elif op in ('block','unblock','report','unfriend','friend','duel','profile','accept','decline'):
            await self.social(u,op,m)
        else: raise Rechazo('Acción no válida.')

    async def detach(self,ws):
        if ws.uid:
            u=ws.uid
            self.online.pop(u,None)
            await self.leave(u)
            ws.uid=None

    async def socket(self,ws):
        ws.uid=None
        ws.ip=ws.remote_address[0]
        out=asyncio.Queue(48)
        def push(data):
            if out.full():
                asyncio.create_task(ws.close(1013))
            else: out.put_nowait(json.dumps(data,ensure_ascii=False,separators=(',',':')))
        ws.push=push
        async def send():
            while True: await ws.send(await out.get())
        writer=asyncio.create_task(send())
        try:
            async for raw in ws:
                try:
                    require(isinstance(raw,str),'Formato no válido.')
                    m=json.loads(raw)
                    require(type(m)==dict,'Formato no válido.')
                    if m.get('op')=='input': self.limit(('input',ws),120,1)
                    await self.handle(ws,m)
                except DatosNoDisponibles:
                    ws.push(dict(op='error',message='El servidor está recuperando la conexión. Inténtalo de nuevo.'))
                except Rechazo as err: ws.push(dict(op='error',message=str(err)))
                except (ValueError, RecursionError): await ws.close(1007); break
        except ConnectionClosed: pass
        finally:
            try:
                async with self.actions: await self.detach(ws)
            except DatosNoDisponibles: pass
            self.limits.pop(('action',ws),None)
            self.limits.pop(('input',ws),None)
            writer.cancel()
            await asyncio.gather(writer,return_exceptions=True)

    async def _record_score(self,winner,loser):
        # La red de la base de datos no debe parar la simulación de los duelos.
        try:
            async with self.actions:
                await self.db.score(winner,loser)
        except DatosNoDisponibles:
            for u in (winner,loser):
                self.to(u,'notice',message='No se pudo confirmar el guardado del resultado.')

    async def tick(self):
        t=0
        while True:
            start=time.monotonic()
            t+=1
            for g in set(self.games.values()):
                win=g.step()
                if win is not None and g.admin_side is None:
                    job=asyncio.create_task(self._record_score(g.ids[win],g.ids[1-win]))
                    self.scores.add(job)
                    job.add_done_callback(self.scores.discard)
                if t%2==0 or win is not None: self.broadcast(g)
                if g.phase=='end':
                    for u in g.ids:
                        self.games.pop(u,None)
                        try:
                            async with self.actions: await self.refresh(u)
                        except DatosNoDisponibles:
                            self.to(u,'notice',message='No se pudo actualizar el perfil.')
            if t%900==0:
                for k,q in list(self.limits.items()):
                    if not q or q[-1]<start-65: self.limits.pop(k,None)
            await asyncio.sleep(max(0, DT-(time.monotonic()-start)))

def random_arena(): return secrets.randbelow(len(MAPAS))

async def run(port,path):
    server=Servidor(path)
    await server.setup()
    async with serve(server.socket,'127.0.0.1',port,max_size=4096,compression=None,
                     origins=[None],ping_interval=10,ping_timeout=10):
        print('Gun Sandbox escuchando en 127.0.0.1:'+str(port),flush=True)
        try: await server.tick()
        finally: await server.close()

if __name__=='__main__':
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument('--port',type=int,default=8787)
    p.add_argument('--db',type=Path,default=Path.home()/'.gun_sandbox'/'cuentas.sqlite3')
    opts=p.parse_args()
    opts.db.parent.mkdir(parents=True,exist_ok=True)
    try: asyncio.run(run(opts.port,opts.db))
    except KeyboardInterrupt: pass
