"""Local TLS pass-through. No routing, DNS, logs, credentials or upstream TCP dial."""

import asyncio
import errno


async def relay(reader, writer):
    async def copy(src, dst):
        while data := await src.read(65536):
            dst.write(data)
            await dst.drain()
        try:
            dst.write_eof()
        except OSError as exc:
            # The peer disconnected first; there is no write side left to shut down.
            if exc.errno != errno.ENOTCONN:
                raise

    try:
        upstream, sock = await asyncio.open_unix_connection("/run/web/api.sock")
        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(copy(reader, sock))
                tasks.create_task(copy(upstream, writer))
        except* (ConnectionResetError, BrokenPipeError):
            # Either peer can abandon a completed TLS response. TaskGroup has already
            # cancelled/joined the other pump. A clean FIN still follows write_eof()
            # above and does not truncate a response flowing in the opposite direction.
            pass
        finally:
            sock.close()
    finally:
        writer.close()


async def main():
    # Only the edge container joins this bridge, published by Docker on host 127.0.0.1.
    async with await asyncio.start_server(relay, "0.0.0.0", 8000) as server:
        await server.serve_forever()


asyncio.run(main())
