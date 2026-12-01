import aiosqlite
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from components.crypto import Crypto as crypto

class database:
  BASE_DIR = Path(__file__).resolve().parent
  DB_PATH = BASE_DIR / "../servers.db"
  fernet: Fernet | None = None 

  @staticmethod
  def enc(value) -> bytes:
    return database.fernet.encrypt(str(value).encode())

  @staticmethod
  def dec(value) -> str:
    return database.fernet.decrypt(value).decode()

  @staticmethod
  async def unlock(master: str):
    database.fernet = Fernet(crypto.derive_key(master, await database.get_salt()))

    async with aiosqlite.connect(database.DB_PATH) as db:
      async with db.execute("SELECT id, name, host, port, username, auth_type FROM servers") as cur:
        rows = await cur.fetchall()
      for id, *values in rows:
        try:
          database.dec(values[1])
        except InvalidToken:
          await db.execute(
            "UPDATE servers SET name = ?, host = ?, port = ?, username = ?, auth_type = ? WHERE id = ?",
            (*map(database.enc, values), id)
          )
      await db.commit()

  @staticmethod
  async def init():
    async with aiosqlite.connect(database.DB_PATH) as db:
      await db.execute('''
        CREATE TABLE IF NOT EXISTS servers (
          id INTEGER PRIMARY KEY,
          name TEXT,
          host TEXT NOT NULL,
          port TEXT,
          username TEXT NOT NULL,
          auth_type TEXT NOT NULL,
          salt BLOB NOT NULL,
          secret BLOB NOT NULL
        )
      ''')

      await db.execute('''
        CREATE TABLE IF NOT EXISTS client (
          salt TEXT NOT NULL,
          passphrase TEXT NOT NULL
        )
      ''')

      # старым базам докидываем vpn 
      async with db.execute("PRAGMA table_info(servers)") as cur:
        cols = [row[1] for row in await cur.fetchall()]
      if "vpn" not in cols:
        await db.execute("ALTER TABLE servers ADD COLUMN vpn_salt BLOB")
        await db.execute("ALTER TABLE servers ADD COLUMN vpn BLOB")
      if "host_key" not in cols:
        await db.execute("ALTER TABLE servers ADD COLUMN host_key BLOB")

      await db.commit()

  @staticmethod
  async def add_passphrase(salt: bytes, passphrase: bytes) -> bool:
    async with aiosqlite.connect(database.DB_PATH) as db:
        await db.execute(
          """
            INSERT INTO client (salt, passphrase)
            VALUES (?, ?)
          """,
          (salt, passphrase),
        )
        await db.commit()

    return True

  @staticmethod
  async def get_salt():
    async with aiosqlite.connect(database.DB_PATH) as db:
      async with db.execute(
        "SELECT salt FROM client LIMIT 1"
      ) as cursor:
        row = await cursor.fetchone()

    return row[0] if row else None


  @staticmethod
  async def get_passphrase():
    async with aiosqlite.connect(database.DB_PATH) as db:
      async with db.execute(
        "SELECT passphrase FROM client LIMIT 1"
      ) as cursor:
        row = await cursor.fetchone()

    return row[0] if row else False

  @staticmethod
  async def add_server(name: str, host: str, port: str, username: str, auth_type: str, salt: str, secret: str, host_key: str):
    async with aiosqlite.connect(database.DB_PATH) as db:
      async with db.execute("SELECT host FROM servers") as cur:
        if host in [database.dec(row[0]) for row in await cur.fetchall()]:
          return False

      await db.execute(
        """INSERT INTO servers
          (name, host, port, username, auth_type, salt, secret, host_key)
          VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (*map(database.enc, (name, host, port, username, auth_type)), salt, secret, database.enc(host_key))
      )

      await db.commit()
      return True

  @staticmethod
  async def get_servers():
    async with aiosqlite.connect(database.DB_PATH) as db:
      async with db.execute('SELECT id, name, host, port, username, auth_type, vpn IS NOT NULL FROM servers') as cur:
        return [(row[0], *map(database.dec, row[1:6]), row[6]) for row in await cur.fetchall()]

  @staticmethod
  async def get_server(id: int):
    async with aiosqlite.connect(database.DB_PATH) as db:
      async with db.execute('SELECT name, host, port, username, auth_type, salt, secret, host_key FROM servers WHERE id = ?', (id,)) as cur:
        row = await cur.fetchone()
    if not row:
      return None
    return (*map(database.dec, row[:5]), row[5], row[6], database.dec(row[7]) if row[7] else None)

  @staticmethod
  async def set_host_key(id: int, host_key: str):
    async with aiosqlite.connect(database.DB_PATH) as db:
      await db.execute('UPDATE servers SET host_key = ? WHERE id = ?', (database.enc(host_key), id))
      await db.commit()

  @staticmethod
  async def get_vpn(id: int):
    async with aiosqlite.connect(database.DB_PATH) as db:
      async with db.execute('SELECT vpn_salt, vpn FROM servers WHERE id = ? AND vpn IS NOT NULL', (id,)) as cur:
        return await cur.fetchone()

  @staticmethod
  async def set_vpn(id: int, salt: bytes | None, vpn: bytes | None):
    async with aiosqlite.connect(database.DB_PATH) as db:
      await db.execute('UPDATE servers SET vpn_salt = ?, vpn = ? WHERE id = ?', (salt, vpn, id))
      await db.commit()

  @staticmethod
  async def set_auth(id: int, auth_type: str, salt: bytes, secret: bytes):
    async with aiosqlite.connect(database.DB_PATH) as db:
      await db.execute('UPDATE servers SET auth_type = ?, salt = ?, secret = ? WHERE id = ?', (database.enc(auth_type), salt, secret, id))
      await db.commit()

  @staticmethod
  async def rename_server(id: int, name: str):
    async with aiosqlite.connect(database.DB_PATH) as db:
      await db.execute('UPDATE servers SET name = ? WHERE id = ?', (database.enc(name), id))
      await db.commit()

  @staticmethod
  async def delete_server(id: int):
    async with aiosqlite.connect(database.DB_PATH) as db:
      await db.execute('DELETE FROM servers WHERE id = ?', (id,))
      await db.commit()