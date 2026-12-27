"""SQLite para desarrollo, PostgreSQL para el servicio compartido."""
import asyncio
import os
import sqlite3
from pathlib import Path
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

class DatosNoDisponibles(Exception):
    pass

def neon_url():
    """En producción nunca se abre una base local de sustitución."""
    value = os.getenv("DATABASE_URL", "").strip()
    try:
        uri = urlsplit(value)
        hostname = uri.hostname or ""
        if uri.scheme not in ("postgresql", "postgres") or not hostname.endswith(".neon.tech"):
            raise ValueError
        if not uri.username or not uri.password or not uri.path.strip("/"):
            raise ValueError
    except ValueError:
        raise DatosNoDisponibles("Falta una conexión válida con Neon.") from None
    return value

class Almacen:
    def __init__(self, path=None, *, dsn=None, test=False):
        self.path = path
        self.dsn = dsn
        self.test = test
        self.pg = dsn is not None
        self.conn = None
        self.lock = asyncio.Lock()
        self.transacting = False

    async def _connect(self):
        if self.conn is not None and (not self.pg or not self.conn.closed):
            return
        if not self.pg:
            self.conn = sqlite3.connect(self.path, isolation_level=None)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute('PRAGMA foreign_keys=ON')
            self.conn.execute('PRAGMA journal_mode=WAL')
            return
        import psycopg
        from psycopg.rows import dict_row
        opts = dict(autocommit=True, row_factory=dict_row, prepare_threshold=None,
                    connect_timeout=12, application_name="gun_sandbox")
        if not self.test:
            bundle = Path('/etc/ssl/certs/ca-certificates.crt')
            opts.update(sslmode="verify-full", sslrootcert=str(bundle) if bundle.is_file() else "system")
        try:
            self.conn = await psycopg.AsyncConnection.connect(self.dsn, **opts)
        except (psycopg.Error, ValueError, OSError) as exc:
            # Solo categorías fijas: no revelar la cadena ni el mensaje del controlador.
            message = str(exc).lower()
            reason = "conexión"
            for category, fragments in (
                ("certificado TLS", ("certificate", "sslrootcert", "ssl error", "sslmode", "tls")),
                ("autenticación", ("password", "authentication", "sasl", "scram", "channel binding")),
                ("nombre del servidor", ("resolve", "translate host", "name or service", "dns")),
                ("red o espera", ("timed out", "timeout", "network", "refused", "unreachable")),
                ("configuración", ("invalid", "missing", "not found", "does not exist")),
            ):
                if any(fragment in message for fragment in fragments):
                    reason = category
                    break
            raise DatosNoDisponibles("Acceso a PostgreSQL: "+reason+".") from None

    async def close(self):
        if self.conn is not None:
            if self.pg: await self.conn.close()
            else: self.conn.close()
            self.conn = None

    async def _query(self, sql, params=(), fetch=False):
        if not self.pg:
            cur = self.conn.execute(sql, params)
            return cur.fetchall() if fetch else cur.rowcount
        import psycopg
        try:
            cur = await self.conn.execute(sql.replace("?", "%s"), params)
            return await cur.fetchall() if fetch else cur.rowcount
        except (psycopg.OperationalError, psycopg.InterfaceError, OSError):
            if not self.transacting: await self.close()
            raise DatosNoDisponibles("Conexión con la base de datos interrumpida.") from None

    async def all(self, sql, *params):
        async with self.lock:
            await self._connect()
            return await self._query(sql, params, True)

    async def one(self, sql, *params):
        rows = await self.all(sql, *params)
        return rows[0] if rows else None

    async def write(self, sql, *params):
        async with self.lock:
            await self._connect()
            return await self._query(sql, params)

    @asynccontextmanager
    async def transaction(self):
        async with self.lock:
            await self._connect()
            self.transacting = True
            try:
                if self.pg:
                    import psycopg
                    try:
                        async with self.conn.transaction():
                            yield self._query
                    except (psycopg.OperationalError, psycopg.InterfaceError, OSError, DatosNoDisponibles):
                        await self.close()
                        raise DatosNoDisponibles("La base de datos no está disponible.") from None
                else:
                    self.conn.execute("BEGIN")
                    try:
                        yield self._query
                        self.conn.commit()
                    except BaseException:
                        self.conn.rollback()
                        raise
            finally:
                self.transacting = False

    async def setup(self):
        pk = "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY" if self.pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
        binary = "BYTEA" if self.pg else "BLOB"
        statements = [
            f"""CREATE TABLE IF NOT EXISTS users(id {pk},
                name TEXT NOT NULL, salt {binary} NOT NULL, digest {binary} NOT NULL,
                wins INTEGER NOT NULL DEFAULT 0, losses INTEGER NOT NULL DEFAULT 0)""",
            "CREATE UNIQUE INDEX IF NOT EXISTS users_name_ci ON users(lower(name))",
            f"""CREATE TABLE IF NOT EXISTS invitations(id {pk},
                src BIGINT NOT NULL REFERENCES users ON DELETE CASCADE,
                dst BIGINT NOT NULL REFERENCES users ON DELETE CASCADE,
                kind TEXT NOT NULL, created BIGINT NOT NULL, arena INTEGER NOT NULL,
                UNIQUE(src,dst,kind))""",
            """CREATE TABLE IF NOT EXISTS friends(a BIGINT REFERENCES users ON DELETE CASCADE,
                b BIGINT REFERENCES users ON DELETE CASCADE, PRIMARY KEY(a,b))""",
            """CREATE TABLE IF NOT EXISTS blocks(a BIGINT REFERENCES users ON DELETE CASCADE,
                b BIGINT REFERENCES users ON DELETE CASCADE, PRIMARY KEY(a,b))""",
            f"""CREATE TABLE IF NOT EXISTS reports(id {pk}, author BIGINT REFERENCES users ON DELETE CASCADE,
                target BIGINT REFERENCES users ON DELETE CASCADE, created BIGINT NOT NULL, UNIQUE(author,target))""",
            "CREATE INDEX IF NOT EXISTS inbox_dst ON invitations(dst, id)",
        ]
        async with self.transaction() as run:
            for sql in statements: await run(sql)

    async def register(self, name, salt, digest):
        return await self.one("""INSERT INTO users(name,salt,digest) VALUES(?,?,?)
                              ON CONFLICT DO NOTHING RETURNING id""", name, salt, digest)

    async def score(self, winner, loser):
        # Los dos cambios se confirman en una sola operación.
        await self.write("""UPDATE users SET wins=wins+CASE WHEN id=? THEN 1 ELSE 0 END,
                         losses=losses+CASE WHEN id=? THEN 1 ELSE 0 END WHERE id IN (?,?)""",
                         winner, loser, winner, loser)
