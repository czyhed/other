import asyncio
import json
import platform
import sys
from pathlib import Path
from importlib.metadata import version

from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.server import MCPServer


async def probe():
    params = StdioServerParameters(command=sys.executable, args=['-I', '-B', str(Path(__file__).resolve()), 'serve'])
    async with asyncio.timeout(60):
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                listed = await client.list_tools()
                assert [t.name for t in listed.tools] == ['carton_count']
                result = await client.call_tool('carton_count', {'cartons': 3, 'per_carton': 7})
                assert not result.is_error and result.content[0].text == '21', result
    print(json.dumps(dict(mcp=version('mcp'), runtime=platform.python_version(), machine=platform.machine(), discovered=1, result=21)))


if __name__ == '__main__':
    if sys.argv[1:] == ['serve']:
        server = MCPServer('fixture')
        @server.tool()
        def carton_count(cartons: int, per_carton: int) -> str:
            return str(cartons * per_carton)
        server.run(transport='stdio')
    else:
        asyncio.run(probe())
