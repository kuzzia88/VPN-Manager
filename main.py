import asyncio
from components.db import database as db
from components.console import SSH_console

async def main():
  await db.init()
  await SSH_console.Start()

if __name__ == "__main__":
  try:
    asyncio.run(main())
  except KeyboardInterrupt:
    pass