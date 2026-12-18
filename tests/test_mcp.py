import asyncio
import json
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


@pytest.mark.parametrize("enabled", [False, True])
def test_stdio_tools(tmp_path, enabled, monkeypatch):
    monkeypatch.delenv("AIN_FEEDBACK_DIR", raising=False)
    if enabled:
        monkeypatch.setenv("AIN_FEEDBACK_DIR", str(tmp_path))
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
            names = {t.name for t in tools.tools}
            assert names == {
                "search_lessons",
                "receive_lesson",
                "trace_lesson",
                "lesson_updates",
            } | ({"submit_feedback"} if enabled else set())
            r = await session.call_tool(
                "search_lessons", {"query": extract(observations())["problem"]}
            )
            assert not r.isError and mid in str(r.content)
            if enabled:
                gain = await session.call_tool(
                    "search_lessons",
                    {"query": extract(observations())["problem"], "strategy": "gain"},
                )
                assert not gain.isError and mid in str(gain.content) and "gain" in str(gain.content)
            receipt = await session.call_tool("receive_lesson", {"lesson_id": mid})
            assert not receipt.isError and "reader" in str(receipt.content)
            if enabled:
                tool = next(t for t in tools.tools if t.name == "submit_feedback")
                assert set(tool.inputSchema["properties"]) == {"lesson_id"}

                async def submit():
                    return await session.call_tool("submit_feedback", {"lesson_id": mid})

                assert (await submit()).isError
                with Client(url, token.read_text("ascii")) as reader:
                    item = reader.inbox()[0]
                result = {k: item[k] for k in ("id", "fingerprint", "delivery")}
                for phase, rows in observations().items():
                    result[phase] = [{k: v for k, v in row.items() if k != "flag"} for row in rows]
                path = tmp_path / (item["delivery"] + ".json")
                path.write_text(json.dumps(dict(result, fingerprint=hashed("stale"))))
                assert (await submit()).isError
                path.write_text(json.dumps(result))
                assert not (await submit()).isError
                assert not (await submit()).isError

    with loopback(create_app(tmp_path)) as url, Client(url, author) as c:
        mid = c.publish(extract(observations()), hashed("example"))["id"]
        asyncio.run(asyncio.wait_for(exercise(url, mid), timeout=30))
        events = c.trace(mid)["events"]
        assert [e["kind"] for e in events] == ["publish", "receive"] + (
            ["effect"] if enabled else []
        )
        if enabled:
            assert events[-1]["detail"]["fixed"] == 1 and "before" not in events[-1]["detail"]
