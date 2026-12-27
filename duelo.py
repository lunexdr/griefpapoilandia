"""Simulación del duelo. El cliente solo indica teclas y dirección de la cámara."""
from dataclasses import dataclass
import math, json, random, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAPAS = json.loads((ROOT/'arenas.json').read_text())
ARMAS = json.loads((ROOT/'armas.json').read_text())
DT = 1/30
RONDAS = 5
RADIO = .36
POWERS = ('fly','shield','ammo','speed','rapid','damage','steady','auto')
GROUPS = ((0,1,3,4,5,6,7,8,9,10,11,12),(2,13,14,15,16,17,18),(19,20,21),(22,))
def equipment(values):
    if type(values) is list and len(values)==4 and all(type(a) is int and a in grp for a,grp in zip(values,GROUPS)):
        return list(values)
    return [0,2,19,22]

def cajas(n):
    for x,z,w,d,h,kind in MAPAS[n]['cover']:
        if kind == 'gate':
            for a in [-1,1]:
                yield (x+a*(w/2-.48),z,.96,d,0,h)
            yield x,z,w,d,h-.95,h
        else:
            yield x,z,w,d,0,h

def rayo(o,d,box):
    """Intersección a lo largo de los tres ejes. Devuelve la distancia inicial."""
    x,z,w,b,floor,top = box
    lo,hi = 0.,110.
    for p,v,a,b in zip(o,d,(x-w/2,floor,z-b/2),(x+w/2,top,z+b/2)):
        if abs(v)<1e-7:
            if not a<=p<=b: return math.inf
        else:
            u,t = (a-p)/v,(b-p)/v
            lo,hi=max(lo,min(u,t)),min(hi,max(u,t))
            if lo>hi: return math.inf
    return lo

@dataclass
class Jugador:
    x:float
    z:float
    yaw:float
    y:float=.02
    pitch:float=0.
    vx:float=0.
    vz:float=0.
    vy:float=0.
    hp:int=100
    gun:int=0
    reload:float=0.
    cool:float=0.
    slide:float=0.
    flash:int=0
    hit:int=0
    damage:int=0
    head:bool=False
    aim:bool=False
    fire:bool=False
    jump:bool=False
    dash:bool=False
    swapping:bool=False
    loading:bool=False
    move_x:float=0.
    move_z:float=0.
    def __post_init__(self):
        self.ammo=[s['mag'] for s in ARMAS]
        self.kit=equipment(None)
        self.slot=0
        self.used_jump=False
        self.flight=0.
        self.burst=0
        self.recargando=False
        self.projectile=None
        self.explosions=0
        self.blast=None
        self.last=time.monotonic()
        self.powers=set()
        self.assist=0
        self.vertical=0.

    def select(self,n):
        if type(n) is int and n in range(4) and n!=self.slot:
            self.slot=n
            self.gun=self.kit[n]
            self.reload=0.
            self.recargando=False
            self.burst=0
            self.cool=max(self.cool,.12)
            self.aim=False
    def input(self,m):
        def num(key,lim):
            v=m.get(key,0)
            if type(v) not in (int,float) or not -lim <=v<=lim: return 0.
            return float(v)
        self.yaw=num('yaw',7.)
        self.pitch=num('pitch',1.4)
        self.vertical=num('vertical',1.) if 'fly' in self.powers else 0.
        self.move_x,self.move_z=num('x',1.),num('z',1.)
        self.select(m.get('select'))
        self.aim=m.get('aim') is True and self.gun<19
        self.fire=m.get('fire') is True
        for k in ('jump','dash','swapping','loading'):
            if m.get(k) is True: setattr(self,k,True)
        self.last=time.monotonic()
    def snapshot(self):
        return dict(x=round(self.x,3),z=round(self.z,3),y=round(self.y,3),yaw=round(self.yaw,4),
            pitch=round(self.pitch,4),hp=self.hp,gun=self.gun,ammo=self.ammo,aim=self.aim,slide=self.slide,
            kit=self.kit,slot=self.slot,flight=self.flight,projectile=self.projectile[0] if self.projectile else None,
            explosions=self.explosions,blast=self.blast,reload=self.reload,flash=self.flash,hit=self.hit,damage=self.damage,head=self.head)

    def mover(self,boxes,extent):
        x,z=self.move_x,self.move_z
        norm=max(1.,math.hypot(x,z))
        x,z=x/norm,z/norm
        if time.monotonic()-self.last>.4:
            self.fire=False
            x=z=0.
            self.vertical=0.
        if 'fly' in self.powers:
            self.slide=self.flight=0.
            self.vy=self.vertical*6.
            self.jump=self.dash=False
        ground=self.y<=.021
        if self.dash and ground and not self.slide:
            self.slide=.49
            if math.hypot(x,z)<.1: x,z=-math.sin(self.yaw),-math.cos(self.yaw)
            self.vx,self.vz=x*12,z*12
        if ground: self.used_jump=False
        if self.jump and not self.slide and not self.flight:
            if ground: self.vy=6.
            elif self.gun==20 and not self.used_jump:
                self.vy=6.
                self.used_jump=True
        if 'fly' not in self.powers and self.gun==19 and self.fire and ground and not self.slide and not self.flight:
            self.vy=9.075
            self.flight=4.
            self.flash+=1
        self.jump=self.dash=False
        speed=(4.35 if self.aim else 8.)*(2 if 'speed' in self.powers else 1)
        if self.slide:
            self.slide=max(0.,self.slide-DT)
        else:
            self.vx,self.vz=x*speed,z*speed
        if 'fly' not in self.powers: self.vy-=(4.5 if self.flight else 17)*DT
        self.flight=max(0.,self.flight-DT)
        old_y=self.y
        self.y=max(.02,min(11.,self.y+self.vy*DT))
        if 'fly' in self.powers:
            for a,b,w,h,low,high in boxes:
                if abs(a-self.x)<w*.5+RADIO and abs(b-self.z)<h*.5+RADIO:
                    if self.y<high and self.y+1.78>low:
                        self.y=old_y
                        break
        if self.y<=.02: self.vy=0.
        for axis,vel,limit in [('x',self.vx,extent[0]),('z',self.vz,extent[1])]:
            prev=getattr(self,axis)
            pos=max(-limit/2+RADIO,min(limit/2-RADIO,prev+vel*DT))
            setattr(self,axis,pos)
            for a,b,w,h,low,high in boxes:
                if self.y<high and self.y+(1.14 if self.slide else 1.78)>low and abs(a-self.x)<w*.5+RADIO and abs(b-self.z)<h*.5+RADIO:
                    setattr(self,axis,prev)
                    break
        self.cool=max(0.,self.cool-DT)
        self.reload=max(0.,self.reload-DT)
        if self.swapping: self.select((self.slot+1)%4)
        self.swapping=False
        if 'ammo' in self.powers and self.gun<19:
            self.ammo[self.gun]=ARMAS[self.gun]['mag']
            self.reload=0.
        if self.gun<19 and (self.loading or (self.fire and not self.ammo[self.gun])) and not self.reload and self.ammo[self.gun]!=ARMAS[self.gun]['mag']:
            self.reload=ARMAS[self.gun]['reload']
        elif not self.reload and getattr(self,'recargando',False):
            self.ammo[self.gun]=ARMAS[self.gun]['mag']
        self.recargando=bool(self.reload)
        self.loading=False

    def eye(self):
        return (self.x,self.y+(1 if self.slide else 1.57),self.z)

    def bounds(self):
        lower=self.y+(.78 if self.slide else 1.35)
        upper=self.y+(1.14 if self.slide else 1.8)
        return ((self.x,self.z,.48,.48,lower,upper),(self.x,self.z,.77,.66,self.y,lower))

    def impact(self,enemy,amount,head=False):
        self.head=head
        self.damage=0 if 'shield' in enemy.powers else min(enemy.hp,amount*(3 if 'damage' in self.powers else 1))
        self.hit+=1
        return self.damage

    def disparo(self,enemy,boxes):
        if self.cool or self.reload or self.gun==19: return 0
        automatic=False
        if self.assist and self.gun<19 and time.monotonic()-self.last<=.4:
            ox,oy,oz=self.eye()
            dx,dy,dz=enemy.x-ox,enemy.eye()[1]-oy,enemy.z-oz
            dist=math.hypot(dx,dz)
            if dist>.02:
                yaw=math.atan2(-dx,-dz)
                pitch=math.atan2(dy,dist)
                dist3=math.hypot(dist,dy)
                direction=(dx/dist3,dy/dist3,dz/dist3)
                if not any(rayo((ox,oy,oz),direction,b)<dist3 for b in boxes):
                    weight=self.assist*.01
                    self.yaw+=math.remainder(yaw-self.yaw,math.tau)*weight
                    self.pitch+= (pitch-self.pitch)*weight
                    automatic='auto' in self.powers
        if not self.fire and not self.burst and not automatic: return 0
        spec=ARMAS[self.gun]
        if self.gun not in (20,21):
            if not self.ammo[self.gun]: return 0
            if 'ammo' not in self.powers: self.ammo[self.gun]-=1
        self.cool=spec['rate']*(.35 if 'rapid' in self.powers else 1.)
        if self.gun in (6,16):
            if not self.burst: self.burst=min(3,self.ammo[self.gun]+1)
            self.burst-=1
            if self.burst: self.cool=.064*(.35 if 'rapid' in self.powers else 1.)
        self.flash+=1
        o=self.eye()
        pitch,yaw=self.pitch,self.yaw
        d=(-math.sin(yaw)*math.cos(pitch),math.sin(pitch),-math.cos(yaw)*math.cos(pitch))
        if self.gun==22:
            self.projectile=(o,(14*d[0],14*d[1]+2.5,14*d[2]),60)
            return 0
        limit=min((rayo(o,d,b) for b in boxes),default=100.)
        if self.gun in (20,21): limit=min(limit,2. if self.gun==21 else 1.45)
        head,body=(rayo(o,d,b) for b in enemy.bounds())
        if min(head,body)>=limit: return 0
        critical=head<body and self.gun<19
        damage=spec['damage']*(1.65 if critical else 1)
        if spec['pellets']>1:
            damage*=spec['pellets']*max(.38,min(1.,1.4-min(head,body)*.055))
        return self.impact(enemy,round(damage),critical)

    def explode(self,enemy,boxes,extent):
        if not self.projectile: return (0,0)
        o,v,t=self.projectile
        v=(v[0],v[1]-15*DT,v[2])
        delta=tuple(x*DT for x in v)
        along=min((rayo(o,delta,b) for b in (*boxes,*enemy.bounds())),default=math.inf)
        if delta[1]<0: along=min(along,-o[1]/delta[1])
        for i,lim in ((0,extent[0]),(2,extent[1])):
            if delta[i]: along=min(along,(math.copysign(lim*.5,delta[i])-o[i])/delta[i])
        center=tuple(x+min(1.,along)*d for x,d in zip(o,delta))
        if along>1 and t>1:
            self.projectile=(center,v,t-1)
            return (0,0)
        self.projectile=None
        self.explosions+=1
        self.blast=tuple(x-.02*d for x,d in zip(center,delta))
        def hits(actor):
            target=(actor.x,actor.y+(.64 if actor.slide else .96),actor.z)
            direction=tuple(x-y for x,y in zip(target,self.blast))
            return math.dist(self.blast,target)<=3 and not any(rayo(self.blast,direction,b)<=1 for b in boxes)
        return (50 if hits(self) and 'shield' not in self.powers else 0,self.impact(enemy,50) if hits(enemy) else 0)

class Duelo:
    def __init__(self,ids,level,admin_side=None):
        self.ids=ids
        self.admin_side=admin_side
        self.options=set()
        self.assist=0
        self.level=level
        self.extent=MAPAS[level]['size']
        self.boxes=list(cajas(level))
        self.score=[0,0]
        self.round=0
        self.reset()

    def reset(self):
        kits=[p.kit for p in self.players] if self.round else [None,None]
        self.round+=1
        z=self.extent[1]/2-3.5
        self.players=[Jugador(0,z,0),Jugador(0,-z,math.pi)]
        self.left=60.
        self.phase='play' if self.round>1 else 'count'
        self.wait=0. if self.round>1 else 2.
        self.winner=-1
        for p,kit in zip(self.players,kits):
            p.kit=equipment(kit)
            p.gun=p.kit[0]

        if self.admin_side is not None:
            self.players[self.admin_side].powers=self.options.copy()
            self.players[self.admin_side].assist=self.assist

    def set_admin(self,m):
        if self.admin_side is None: return
        self.options={k for k in POWERS if m.get(k) is True}
        value=m.get('assist')
        self.assist=value if type(value) is int and 0<=value<=100 else 0
        p=self.players[self.admin_side]
        p.powers=self.options.copy()
        p.assist=self.assist
        p.vertical=0.
        if 'ammo' in p.powers: p.reload=0.

    def equip(self,side,values):
        if self.phase not in ('count','round'): return
        kit=equipment(values)
        if values!=kit: return
        p=self.players[side]
        p.kit=kit
        if self.phase=='count': p.gun=kit[0]

    def step(self):
        if self.phase!='play':
            self.wait-=DT
            if self.wait<=.00001:
                self.wait=0.
                if self.phase=='count': self.phase='play'
                elif self.phase=='round':
                    if max(self.score)>=RONDAS: self.phase='end'
                    else: self.reset()
            return
        self.left=max(0., self.left-DT)
        a,b=self.players
        for p in self.players: p.mover(self.boxes,self.extent)
        da,db=a.disparo(b,self.boxes),b.disparo(a,self.boxes)
        own_a,extra_a=a.explode(b,self.boxes,self.extent)
        own_b,extra_b=b.explode(a,self.boxes,self.extent)
        a.hp=max(0,a.hp-db-extra_b-own_a)
        b.hp=max(0,b.hp-da-extra_a-own_b)
        if a.hp and b.hp and self.left>0: return
        self.phase='round'
        self.wait=5.
        if a.hp!=b.hp:
            i=int(b.hp>a.hp)
            self.winner=i
            self.score[i]+=1
            return i

    def snap(self):
        return dict(op='state',phase=self.phase,players=[p.snapshot() for p in self.players],
                    score=self.score,round=self.round,left=self.left,wait=self.wait,winner=self.winner)
