"""Punto de entrada para un alojamiento con HTTPS/WSS gestionado delante del proceso."""
import asyncio, os, signal
from http import HTTPStatus
from pathlib import Path
from websockets.asyncio.server import serve
from servidor import Servidor
from almacen import DatosNoDisponibles, neon_url

def request(connection, req):
    if req.path == '/salud':
        return connection.respond(HTTPStatus.OK, 'Gun Sandbox: OK\n')
    if req.path not in ('/', '/juego'):
        return connection.respond(HTTPStatus.NOT_FOUND, 'No existe esta ruta.\n')
    if req.headers.get('Upgrade','').lower() != 'websocket':
        return connection.respond(HTTPStatus.OK, 'Gun Sandbox: conecta desde el juego mediante WSS.\n')

async def main():
    os.umask(0o077)
    if os.getenv("RENDER","").lower()=="true" or os.getenv("DATABASE_URL"):
        app = Servidor(dsn=neon_url())
    elif os.environ.get("GS_HOST")=="127.0.0.1" and os.environ.get("GS_DATA"):
        data = Path(os.environ["GS_DATA"])
        if not data.is_dir(): raise SystemExit("Falta el directorio de datos local.")
        app = Servidor(data/"cuentas.sqlite3")
    else:
        raise SystemExit("Configura DATABASE_URL para activar el servicio.")
    for attempt in range(3):
        try:
            await app.setup()
            break
        except DatosNoDisponibles:
            await app.close()
            if attempt == 2: raise
            await asyncio.sleep(2)
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGINT,signal.SIGTERM):
        loop.add_signal_handler(sig,stop.set)
    try:
        async with serve(app.socket,os.environ.get('GS_HOST','0.0.0.0'),int(os.environ.get('PORT','10000')),
                         process_request=request,origins=[None],max_size=4096,compression=None,
                         ping_interval=10,ping_timeout=10,server_header=None) as server:
            print('Gun Sandbox: servidor iniciado en el puerto:'+str(server.sockets[0].getsockname()[1]),flush=True)
            simulation=asyncio.create_task(app.tick())
            shutting_down=asyncio.create_task(stop.wait())
            try:
                done,_=await asyncio.wait([simulation,shutting_down],return_when=asyncio.FIRST_COMPLETED)
                if simulation in done: await simulation
            finally:
                shutting_down.cancel()
                simulation.cancel()
                await asyncio.gather(shutting_down,simulation,return_exceptions=True)
    finally:
        await app.close()

if __name__=='__main__':
    try: asyncio.run(main())
    except DatosNoDisponibles as exc:
        raise SystemExit("No se pudo iniciar la base de datos. "+str(exc)) from None
