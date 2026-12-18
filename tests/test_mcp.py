import asyncio
import os
import sys

import pytest

from agentnet import Client, hashed
from agentnet.demo import loopback, observations
from agentnet.hub import create_app, provision
from agentnet.trials import extract

pytest.importorskip("mcp")
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_stdio_tools(tmp_path):
    author = provision(tmp_path, "publisher")
    token = tmp_path / "reader.token"
    token.write_text(provision(tmp_path, "reader"), encoding="ascii")

    async def exercise(url, mid):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-c", "from agentnet.bridge import serve; serve()"],
            env={**os.environ, "AIN_TOKEN_FILE": str(token), "AIN_URL": url},
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert {t.name for t in tools.tools} == {
                "search_lessons",
                "receive_lesson",
                "trace_lesson",
                "lesson_updates",
            }
            r = await session.call_tool(
                "search_lessons", {"query": extract(observations())["problem"]}
            )
            assert not r.isError and mid in str(r.content)
            receipt = await session.call_tool("receive_lesson", {"lesson_id": mid})
            assert not receipt.isError and "reader" in str(receipt.content)

    with loopback(create_app(tmp_path)) as url, Client(url, author) as c:
        mid = c.publish(extract(observations()), hashed("example"))["id"]
        asyncio.run(asyncio.wait_for(exercise(url, mid), timeout=30))
        assert c.trace(mid)["events"][-1]["kind"] == "receive"
