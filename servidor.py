"""Gun Sandbox: un único proceso, SQLite y WebSockets. No confía en el marcador del cliente."""
import argparse, asyncio, hashlib, hmac, json, os, re, secrets, sqlite3, time
from collections import defaultdict, deque
from pathlib import Path
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from duelo import DT, MAPAS, Duelo

class Rechazo(Exception): pass
def require(value, msg):
    if not value: raise Rechazo(msg)

def hash_pass(p,salt):
    return hashlib.scrypt(p.encode('utf8'),salt=salt,n=32768,r=8,p=1,maxmem=64*1024*1024)

class Servidor:
    def __init__(self,path):
        self.db=sqlite3.connect(path)
        self.db.row_factory=sqlite3.Row
        self.db.executescript('''
        PRAGMA foreign_keys=ON;
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY AUTOINCREMENT,
          name TEXT COLLATE NOCASE UNIQUE, salt BLOB, digest BLOB, wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS invitations(id INTEGER PRIMARY KEY AUTOINCREMENT,
          src INTEGER REFERENCES users ON DELETE CASCADE, dst INTEGER REFERENCES users ON DELETE CASCADE,
          kind TEXT, created INTEGER, arena INTEGER, UNIQUE(src,dst,kind));
        CREATE TABLE IF NOT EXISTS friends(a INTEGER REFERENCES users ON DELETE CASCADE,
          b INTEGER REFERENCES users ON DELETE CASCADE, PRIMARY KEY(a,b));
        CREATE TABLE IF NOT EXISTS blocks(a INTEGER REFERENCES users ON DELETE CASCADE,
          b INTEGER REFERENCES users ON DELETE CASCADE, PRIMARY KEY(a,b));
        CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, author INTEGER REFERENCES users ON DELETE CASCADE,
          target INTEGER REFERENCES users ON DELETE CASCADE, created INTEGER, UNIQUE(author,target));
        ''')
        self.online={}
        self.games={}
        self.queue={}
        self.limits=defaultdict(deque)
        self.hashes=asyncio.Semaphore(3)
        self.ver=3

    def one(self,sql,*args): return self.db.execute(sql,args).fetchone()
    def all(self,sql,*args): return self.db.execute(sql,args).fetchall()
    def write(self,sql,*args):
        with self.db: return self.db.execute(sql,args).lastrowid
    def to(self,u,op,**data):
        ws=self.online.get(u)
        if ws: ws.push(dict(op=op,**data))

    def profile(self,u,who):
        p=self.one("SELECT id,name,wins,losses FROM users WHERE id=?",who)
        require(p,"Esa cuenta no existe.")
        return dict(p,online=who in self.online,friend=bool(self.one('SELECT 1 FROM friends WHERE a=? AND b=?',u,who)),
                    blocked=bool(self.one('SELECT 1 FROM blocks WHERE a=? AND b=?',u,who)),
                    pending=[i[0] for i in self.all('SELECT kind FROM invitations WHERE src=? AND dst=?',u,who)])

    def inbox(self,u):
        self.write("DELETE FROM invitations WHERE dst=? AND kind='duel' AND created<?",u,int(time.time())-120)
        return [dict(i) for i in self.all('''SELECT i.id,i.kind,i.src,u.name,i.arena FROM invitations i
                          JOIN users u ON u.id=i.src WHERE i.dst=? ORDER BY i.id DESC LIMIT 40''',u)]

    def refresh(self,u):
        if u in self.online:
            self.to(u,'account',me=self.profile(u,u),inbox=self.inbox(u),queue=u in self.queue)

    def blocked(self,a,b):
        return self.one('SELECT 1 FROM blocks WHERE (a=? AND b=?) OR (a=? AND b=?)',a,b,b,a)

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
        row=self.one('SELECT * FROM users WHERE name=?',name)
        salt=row['salt'] if row else secrets.token_bytes(16)
        async with self.hashes:
            digest=await asyncio.to_thread(hash_pass,password,salt)
        if op=='register':
            try:
                uid=self.write('INSERT INTO users(name,salt,digest) VALUES(?,?,?)',name,salt,digest)
            except sqlite3.IntegrityError: raise Rechazo('Ese nombre ya está en uso.')
        else:
            require(row and hmac.compare_digest(row['digest'],digest),'Nombre o contraseña incorrectos.')
            uid=row['id']
        require(uid not in self.online,'Esa cuenta ya tiene una sesión activa.')
        ws.uid=uid
        self.online[uid]=ws
        self.refresh(uid)

    def leave(self,u):
        self.queue.pop(u,None)
        g=self.games.pop(u,None)
        if g:
            other=g.ids[1-g.ids.index(u)]
            self.games.pop(other,None)
            self.to(other,'ended',reason='El rival ha salido. Duelo interrumpido.')
            self.to(u,'ended',reason='Has abandonado el duelo.')
        self.write("DELETE FROM invitations WHERE src=? AND kind='duel'",u)
        self.refresh(u)

    def start(self,a,b,arena):
        require(a in self.online and b in self.online,'El rival no está conectado.')
        require(a not in self.games and b not in self.games,'Hay un duelo en curso.')
        require(not self.blocked(a,b),'El reto no está disponible.')
        g=Duelo([a,b],arena)
        for i,u in enumerate(g.ids):
            self.queue.pop(u,None)
            self.games[u]=g
            self.write("DELETE FROM invitations WHERE (src=? OR dst=?) AND kind='duel'",u,u)
            self.to(u,'start',side=i,arena=arena,rival=self.profile(u,g.ids[1-i])['name'])
            self.refresh(u)
        self.broadcast(g)

    def broadcast(self,g):
        msg=g.snap()
        for u in g.ids: self.online[u].push(msg)

    def social(self,u,op,m):
        v=m.get('id')
        require(type(v) in (int,float) and 1<=v<=2**53 and int(v)==v,'Solicitud no válida.')
        v=int(v)
        if op in ('accept','decline'):
            self.inbox(u)
            pending=self.one('SELECT * FROM invitations WHERE id=? AND dst=?',v,u)
            require(pending,'Esta solicitud ya no está disponible.')
            other=pending['src']
            if op=='accept':
                if pending['kind']=='duel':
                    self.start(other,u,pending['arena'])
                else:
                    require(not self.blocked(u,other),'Solicitud no disponible.')
                    with self.db:
                        self.db.executemany('INSERT OR IGNORE INTO friends VALUES(?,?)',[(u,other),(other,u)])
                    self.to(other,'notice',message=self.profile(u,u)['name']+' ha aceptado tu solicitud de amistad.')
            self.write('DELETE FROM invitations WHERE id=?',v)
            self.refresh(u)
            self.refresh(other)
            return
        profile=self.profile(u,v)
        if op=='profile':
            self.to(u,'profile',profile=profile)
            return
        require(v!=u,'No puedes enviarte una solicitud.')
        if op in ('friend','duel'):
            require(not self.blocked(u,v),'Solicitud no disponible.')
            require(op not in profile['pending'],'Ya se ha enviado la solicitud.')
            require(len(self.inbox(v))<40,'El buzón de este jugador está lleno.')
            if op=='friend':
                require(not profile['friend'],'Ya sois amigos.')
                require(not self.one("SELECT 1 FROM invitations WHERE src=? AND dst=? AND kind='friend'",v,u),
                        'Revisa tus notificaciones: ya te ha enviado una solicitud.')
            else:
                require(profile['online'] and v not in self.games,'El rival no está disponible.')
            arena=m.get('arena',0)
            require(type(arena) in (float,int) and 0<=arena<len(MAPAS) and int(arena)==arena,'Mapa no válido.')
            arena=int(arena)
            self.write("INSERT INTO invitations(src,dst,kind,created,arena) VALUES(?,?,?,?,?)",u,v,op,int(time.time()),arena)
            self.to(u,'notice',message='Solicitud enviada a '+profile['name']+'.')
            self.refresh(v)
        elif op in ('block','report','unfriend'):
            with self.db:
                if op=='report':
                    self.db.execute('INSERT OR IGNORE INTO reports VALUES(NULL,?,?,?)',(u,v,int(time.time())))
                if op!='unfriend':
                    self.db.execute('INSERT OR IGNORE INTO blocks VALUES(?,?)',(u,v))
                    self.db.execute('DELETE FROM invitations WHERE (src=? AND dst=?) OR (src=? AND dst=?)',(u,v,v,u))
                self.db.execute('DELETE FROM friends WHERE (a=? AND b=?) OR (a=? AND b=?)',(u,v,v,u))
            self.refresh(u)
            self.refresh(v)
            self.to(u,'notice',message={'block':'Jugador bloqueado.','report':'Informe enviado. Jugador bloqueado.','unfriend':'Amistad eliminada.'}[op])
        elif op=='unblock':
            self.write('DELETE FROM blocks WHERE a=? AND b=?',u,v)
            self.to(u,'notice',message='Jugador desbloqueado.')
        self.to(u,'profile',profile=self.profile(u,v))

    async def handle(self,ws,m):
        op=m.get('op')
        require(isinstance(op,str),'Acción no válida.')
        u=ws.uid
        if op=='input':
            g=self.games.get(u)
            if g and g.phase=='play': g.players[g.ids.index(u)].input(m)
            return
        self.limit(('action',ws),80,10)
        if not u:
            require(op in ('login','register') and m.get('version')==self.ver,'Inicia sesión con la última versión del juego.')
            await self.login(ws,m,op)
            return
        if op=='equip':
            g=self.games.get(u)
            if g: g.equip(g.ids.index(u),m.get('kit'))
            return
        if op=='leave': self.leave(u); return
        require(u not in self.games,'Termina primero el duelo.')
        if op=='logout':
            self.detach(ws)
            ws.push(dict(op='signed_out'))
        elif op=='delete':
            pw=m.get('password','')
            require(isinstance(pw,str) and 8<=len(pw)<=72,'Escribe tu contraseña.')
            self.limit(('delete',u),5,60)
            row=self.one('SELECT * FROM users WHERE id=?',u)
            digest=await asyncio.to_thread(hash_pass,pw,row['salt'])
            require(hmac.compare_digest(row['digest'],digest),'Contraseña incorrecta.')
            self.detach(ws)
            self.write('DELETE FROM users WHERE id=?',u)
            ws.push(dict(op='signed_out',deleted=True))
        elif op=='search':
            name=m.get('name','')
            require(isinstance(name,str) and re.fullmatch('[a-zA-Z0-9_]{1,16}',name),'Escribe el nombre de un jugador.')
            res=self.all('SELECT id FROM users WHERE instr(lower(name),lower(?))>0 ORDER BY name=? DESC,name LIMIT 40',name,name)
            self.to(u,'results',items=[self.profile(u,p[0]) for p in res])
        elif op=='friends':
            self.to(u,'friends',items=[self.profile(u,p[0]) for p in self.all('SELECT b FROM friends WHERE a=? ORDER BY b',u)])
        elif op=='sync':
            self.refresh(u)
        elif op=='queue':
            if u in self.queue:
                del self.queue[u]
            else:
                for v in list(self.queue):
                    if not self.blocked(u,v):
                        self.start(v,u,random_arena())
                        return
                self.queue[u]=True
            self.refresh(u)
        elif op in ('block','unblock','report','unfriend','friend','duel','profile','accept','decline'):
            self.social(u,op,m)
        else: raise Rechazo('Acción no válida.')

    def detach(self,ws):
        if ws.uid:
            u=ws.uid
            self.online.pop(u,None)
            self.leave(u)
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
                except Rechazo as err: ws.push(dict(op='error',message=str(err)))
                except (ValueError, RecursionError): await ws.close(1007); break
        except ConnectionClosed: pass
        finally:
            self.detach(ws)
            self.limits.pop(('action',ws),None)
            self.limits.pop(('input',ws),None)
            writer.cancel()
            await asyncio.gather(writer,return_exceptions=True)

    async def tick(self):
        t=0
        while True:
            start=time.monotonic()
            t+=1
            for g in set(self.games.values()):
                win=g.step()
                if win is not None:
                    with self.db:
                        self.db.execute('UPDATE users SET wins=wins+1 WHERE id=?',(g.ids[win],))
                        self.db.execute('UPDATE users SET losses=losses+1 WHERE id=?',(g.ids[1-win],))
                if t%2==0 or win is not None: self.broadcast(g)
                if g.phase=='end':
                    for u in g.ids:
                        self.games.pop(u,None)
                        self.refresh(u)
            if t%900==0:
                for k,q in list(self.limits.items()):
                    if not q or q[-1]<start-65: self.limits.pop(k,None)
            await asyncio.sleep(max(0, DT-(time.monotonic()-start)))

def random_arena(): return secrets.randbelow(len(MAPAS))

async def run(port,path):
    server=Servidor(path)
    async with serve(server.socket,'127.0.0.1',port,max_size=4096,compression=None,
                     origins=[None],ping_interval=10,ping_timeout=10):
        print('Gun Sandbox escuchando en 127.0.0.1:'+str(port),flush=True)
        await server.tick()

if __name__=='__main__':
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument('--port',type=int,default=8787)
    p.add_argument('--db',type=Path,default=Path.home()/'.gun_sandbox'/'cuentas.sqlite3')
    opts=p.parse_args()
    opts.db.parent.mkdir(parents=True,exist_ok=True)
    try: asyncio.run(run(opts.port,opts.db))
    except KeyboardInterrupt: pass
