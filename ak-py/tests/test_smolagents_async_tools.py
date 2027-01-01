"""Async tools (including OAK's own `run_code` system tool) run on the smolagents adapter."""

import asyncio
import inspect
import threading

import pytest
from smolagents import CodeAgent, ToolCallingAgent
from smolagents.models import ChatMessage, ChatMessageToolCall, ChatMessageToolCallFunction, MessageRole, Model

from agentkernel.core.base import Session
from agentkernel.core.model import AgentRequestText
from agentkernel.core.runtime import Runtime
from agentkernel.core.session.in_memory import InMemorySessionStore
from agentkernel.framework.smolagents.smolagents import SmolagentsAgent, SmolagentsRunner, SmolagentsToolBuilder
from agentkernel.sandbox.tools import get_sandbox_tools

OrderId = str
"""A name only this module has, for a tool whose annotations are strings."""


class Scripted(Model):
    """Calls `name` once with `arguments`, then answers; keeps what it was shown."""

    def __init__(self, name: str, arguments: dict):
        super().__init__(model_id="scripted")
        self._calls = [(name, arguments)]
        self.shown: list[str] = []

    def generate(self, messages, stop_sequences=None, response_format=None, tools_to_call_from=None, **kwargs):
        self.shown.append(" ".join(str(getattr(message, "content", message)) for message in messages))
        name, arguments = self._calls.pop(0) if self._calls else ("final_answer", {"answer": "done"})
        call = ChatMessageToolCall(id=f"c{len(self.shown)}", type="function", function=ChatMessageToolCallFunction(name=name, arguments=arguments))
        return ChatMessage(role=MessageRole.ASSISTANT, content="", tool_calls=[call])


class ScriptedCode(Scripted):
    """The same call, written as the code a `CodeAgent` runs."""

    def generate(self, messages, stop_sequences=None, response_format=None, tools_to_call_from=None, **kwargs):
        self.shown.append(" ".join(str(getattr(message, "content", message)) for message in messages))
        name, arguments = self._calls.pop(0) if self._calls else ("final_answer", {"answer": "done"})
        call = ", ".join(f"{key}={value!r}" for key, value in arguments.items())
        return ChatMessage(role=MessageRole.ASSISTANT, content=f"Thought: call it\n<code>\nprint({name}({call}))\n</code>")


def _agent(func, arguments):
    [tool] = SmolagentsToolBuilder.bind([func])
    model = Scripted(func.__name__, arguments)
    native = ToolCallingAgent(tools=[tool], model=model, name="billing", max_steps=3)
    return SmolagentsAgent("billing", SmolagentsRunner(), native), model


def _session() -> Session:
    return Session("s1")


@pytest.fixture(autouse=True)
def _runtime():
    Runtime(InMemorySessionStore())


def test_the_wrapped_async_tool_returns_its_result_not_a_coroutine():
    async def lookup(order_id: str) -> str:
        """Look an order up."""
        return f"order {order_id}"

    [tool] = SmolagentsToolBuilder.bind([lookup])
    assert tool(order_id="7") == "order 7"


@pytest.mark.asyncio
async def test_an_async_tool_runs_and_the_model_is_shown_its_result():
    ran: list[str] = []

    async def lookup(order_id: str) -> str:
        """Look an order up."""
        await asyncio.sleep(0)
        ran.append(order_id)
        return f"order {order_id} found"

    agent, model = _agent(lookup, {"order_id": "7"})
    reply = await agent.runner.run(agent, _session(), [AgentRequestText(prompt="find order 7")])

    assert str(reply) == "done"
    assert ran == ["7"]
    assert "order 7 found" in model.shown[-1]


@pytest.mark.asyncio
async def test_a_run_awaits_the_async_tool_on_the_loop_it_was_started_on():
    seen: list[asyncio.AbstractEventLoop] = []
    threads: list[int] = []

    async def lookup(order_id: str) -> str:
        """Look an order up."""
        seen.append(asyncio.get_running_loop())
        threads.append(threading.get_ident())
        return order_id

    agent, _ = _agent(lookup, {"order_id": "7"})
    await agent.runner.run(agent, _session(), [AgentRequestText(prompt="x")])

    assert seen == [asyncio.get_running_loop()]
    assert threads == [threading.get_ident()]


@pytest.mark.asyncio
async def test_an_async_tool_runs_on_a_streamed_run():
    async def lookup(order_id: str) -> str:
        """Look an order up."""
        await asyncio.sleep(0)
        return f"order {order_id} found"

    agent, model = _agent(lookup, {"order_id": "7"})
    events = [event async for event in agent.runner.stream(agent, _session(), [AgentRequestText(prompt="x")])]

    assert events[-1].type == "message_end"
    assert "order 7 found" in model.shown[-1]


@pytest.mark.asyncio
async def test_the_code_of_a_code_agent_can_call_an_async_tool():
    async def lookup(order_id: str) -> str:
        """Look an order up."""
        await asyncio.sleep(0)
        return f"order {order_id} found"

    model = ScriptedCode("lookup", {"order_id": "7"})
    native = CodeAgent(tools=SmolagentsToolBuilder.bind([lookup]), model=model, name="billing", max_steps=3)
    agent = SmolagentsAgent("billing", SmolagentsRunner(), native)

    reply = await agent.runner.run(agent, _session(), [AgentRequestText(prompt="x")])

    assert str(reply) == "done"
    assert "order 7 found" in model.shown[-1]


def test_annotations_kept_as_strings_are_resolved_in_the_module_of_the_tool():
    async def lookup(order_id: "OrderId") -> "OrderId":
        """Look an order up."""
        return order_id

    [tool] = SmolagentsToolBuilder.bind([lookup])

    assert tool.inputs["order_id"]["type"] == "string"
    assert tool(order_id="9") == "9"


def test_the_sandbox_system_tools_bind():
    funcs = [tool.func for tool in get_sandbox_tools()]

    assert any(inspect.iscoroutinefunction(func) for func in funcs)
    assert [tool.name for tool in SmolagentsToolBuilder.bind(funcs)] == [func.__name__ for func in funcs]


def test_outside_a_run_the_async_tool_runs_on_a_loop_of_its_own():
    async def lookup(order_id: str) -> str:
        """Look an order up."""
        return order_id

    [tool] = SmolagentsToolBuilder.bind([lookup])
    assert tool(order_id="9") == "9"


def test_a_sync_tool_is_unchanged():
    def lookup(order_id: str) -> str:
        """Look an order up."""
        return order_id

    [tool] = SmolagentsToolBuilder.bind([lookup])
    assert tool(order_id="9") == "9"
