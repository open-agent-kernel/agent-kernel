"""The Pydantic AI realtime runner (#998), over the SDK's real session and a scripted provider connection. No network."""

import asyncio
import base64
import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from pydantic_ai import Agent as PydanticAgent
from pydantic_ai import ApprovalRequired, FunctionToolset, ModelRetry
from pydantic_ai.models.test import TestModel
from pydantic_ai.realtime import RealtimeInputSpeechStartEvent, RealtimeModel, RealtimeResponseInterruptedEvent, RealtimeSessionErrorEvent
from pydantic_ai.realtime.codec import (
    AudioDelta,
    InputTranscript,
    OutputTranscript,
    RealtimeConnection,
    ResponseDone,
    ToolCall,
    ToolResult,
)

from agentkernel.core import Session, ToolContext
from agentkernel.core.runtime import Runtime
from agentkernel.core.session.in_memory import InMemorySessionStore
from agentkernel.core.tool import SystemToolFactory
from agentkernel.framework.pydanticai.pydanticai import PydanticAIModule, PydanticAIRealtimeRunner, PydanticAIToolBuilder
from agentkernel.realtime.base import RealtimeRunner
from agentkernel.realtime.testing import RealtimeRunnerContract, RecordedEvents

Event = RealtimeRunner.Event
PCM = b"\x01\x00" * 8


class ScriptedConnection(RealtimeConnection):
    """The provider connection: each text or tool result sent to it plays the model's next scripted step."""

    def __init__(self, model: "ScriptedRealtimeModel"):
        self._model = model
        self.events: asyncio.Queue = asyncio.Queue()

    async def send(self, content):
        self._model.sent.append(content)
        if isinstance(content, (str, ToolResult)) and self._model.steps:
            for event in self._model.steps.pop(0):
                self.events.put_nowait(event)

    async def __aiter__(self):
        while (event := await self.events.get()) is not None:
            if isinstance(event, Exception):
                raise event
            yield event


class ScriptedRealtimeModel(RealtimeModel):
    """
    A realtime model with no network behind it.

    ``steps`` are the codec events of each answer; ``error`` fails the connect; ``hang`` never finishes it.
    """

    def __init__(self, *steps, error: Exception | None = None, hang: bool = False, rate: int = 24000):
        self.steps = list(steps)
        self.sent: list = []
        self.opened = 0
        self.is_open = False
        self.tools: list[str] = []
        self.connection: ScriptedConnection | None = None
        self._error = error
        self._hang = hang
        self._profile = {"audio_input_sample_rate": rate, "audio_output_sample_rate": rate, "emits_input_speech_events": True}

    @property
    def model_name(self):
        return "scripted"

    @property
    def system(self):
        return "scripted"

    @asynccontextmanager
    async def connect(self, *, messages, model_settings, model_request_parameters):
        self.opened += 1
        self.is_open = True
        try:
            if self._error is not None:
                raise self._error
            if self._hang:
                await asyncio.Event().wait()
            self.tools = [tool.name for tool in model_request_parameters.function_tools]
            self.connection = ScriptedConnection(self)
            yield self.connection
        finally:
            self.is_open = False

    def tool_results(self) -> list[str]:
        return [content.output for content in self.sent if isinstance(content, ToolResult)]


def say(text: str) -> list:
    return [AudioDelta(data=PCM), OutputTranscript(text=text), OutputTranscript(text=text, is_final=True), ResponseDone()]


def call_tool(name: str, args: str = "{}", call_id: str = "c1") -> list:
    return [ToolCall(tool_call_id=call_id, tool_name=name, args=args), ResponseDone()]


def make_agent(model, tools=(), **options):
    module = PydanticAIModule([PydanticAgent(name="voice", instructions="Talk.", tools=PydanticAIToolBuilder.bind(list(tools)))])
    agent = module.get_agent("voice")
    if model is not None:
        options["model"] = model
    module.run_options(agent.agent, **options)
    return agent


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setattr(SystemToolFactory, "get_all", staticmethod(lambda agent_name=None: []))
    monkeypatch.setattr(SystemToolFactory, "get_system_prompt_suffix", staticmethod(lambda agent_name=None: ""))
    with Runtime(InMemorySessionStore()) as runtime:
        yield runtime


@asynccontextmanager
async def calling(model, tools=(), **options):
    """A connected call; it is hung up on the way out."""
    runner, events = PydanticAIRealtimeRunner(), RecordedEvents()
    await runner.connect(Session("s1"), make_agent(model, tools, **options), events)
    try:
        yield runner, events
    finally:
        await runner.disconnect()


async def until(predicate, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


class TestPydanticAIRealtimeRunnerContract(RealtimeRunnerContract):
    @pytest.fixture(autouse=True)
    def _model(self):
        self.model = ScriptedRealtimeModel(say("Hello"))

    def make_runner(self):
        return PydanticAIRealtimeRunner()

    async def start_call(self, runner, callback):
        await runner.connect(Session("s1"), make_agent(self.model), callback)

    async def speak(self, runner):
        await runner.send_text("hi")

    async def start_invalid_call(self, runner, callback):
        await runner.connect(Session("s1"), make_agent(self.model, output_type=int), callback)

    async def start_failing_call(self, runner, callback):
        self.model = ScriptedRealtimeModel(error=ConnectionError("no route"))
        await runner.connect(Session("s1"), make_agent(self.model), callback)

    async def fail_native_session(self, runner):
        self.model.connection.events.put_nowait(RuntimeError("dropped"))

    def nothing_opened(self, runner):
        return not self.model.is_open and runner._listen_task is None and runner._session is None


class TestEvents:
    @pytest.mark.asyncio
    async def test_a_turn_with_a_tool_call_reports_one_done(self):
        def lookup(city: str) -> str:
            """Look a city up."""
            return f"sunny in {city}"

        model = ScriptedRealtimeModel(call_tool("lookup", '{"city": "Galle"}'), say("It is sunny"))
        async with calling(model, [lookup]) as (runner, events):
            await runner.send_text("weather?")
            await events.until(Event.DONE)
            await asyncio.sleep(0.05)

        assert model.tool_results() == ["sunny in Galle"]
        assert events.of(Event.DONE) == [{"status": "completed"}]
        assert events.kinds()[-1] == Event.DONE
        assert "".join(data["delta"] for data in events.of(Event.TRANSCRIPT_DELTA)) == "It is sunny"

    @pytest.mark.asyncio
    async def test_text_output_is_reported_as_transcript(self):
        model = ScriptedRealtimeModel([OutputTranscript(text="Hel", output_text=True), OutputTranscript(text="lo", output_text=True), ResponseDone()])
        async with calling(model) as (runner, events):
            await runner.send_text("hi")
            await events.until(Event.DONE)

        assert "".join(data["delta"] for data in events.of(Event.TRANSCRIPT_DELTA)) == "Hello"
        assert events.of(Event.AUDIO_DELTA) == []

    @pytest.mark.asyncio
    async def test_a_finished_caller_utterance_is_reported_once(self):
        model = ScriptedRealtimeModel([InputTranscript(text="book "), InputTranscript(text="book a table", is_final=True), *say("ok")])
        async with calling(model) as (runner, events):
            await runner.send_text("go")
            await events.until(Event.DONE)

        assert [data["text"] for data in events.of(Event.INPUT_TRANSCRIPT)] == ["book a table"]
        assert "book" not in "".join(data["delta"] for data in events.of(Event.TRANSCRIPT_DELTA))

    @pytest.mark.asyncio
    async def test_an_empty_caller_utterance_is_not_reported(self):
        model = ScriptedRealtimeModel([InputTranscript(text="  ", is_final=True), *say("ok")])
        async with calling(model) as (runner, events):
            await runner.send_text("go")
            await events.until(Event.DONE)

        assert events.of(Event.INPUT_TRANSCRIPT) == []

    @pytest.mark.asyncio
    async def test_speech_during_a_response_interrupts_and_afterwards_only_starts_speech(self):
        model = ScriptedRealtimeModel(
            [AudioDelta(data=PCM), RealtimeInputSpeechStartEvent(), RealtimeInputSpeechStartEvent()],
        )
        async with calling(model) as (runner, events):
            await runner.send_text("hi")
            await events.until(Event.SPEECH_STARTED)

        assert [kind for kind in events.kinds() if kind in (Event.INTERRUPT, Event.SPEECH_STARTED)] == [Event.INTERRUPT, Event.SPEECH_STARTED]

    @pytest.mark.asyncio
    async def test_an_interrupted_response_event_is_an_interrupt(self):
        model = ScriptedRealtimeModel([AudioDelta(data=PCM), RealtimeResponseInterruptedEvent(), ResponseDone(interrupted=True)])
        async with calling(model) as (runner, events):
            await runner.send_text("hi")
            await events.until(Event.DONE)

        assert events.kinds() == [Event.AUDIO_DELTA, Event.INTERRUPT, Event.DONE]

    @pytest.mark.asyncio
    async def test_a_recoverable_error_is_logged_and_the_call_goes_on(self, caplog):
        model = ScriptedRealtimeModel([RealtimeSessionErrorEvent(message="slow down", recoverable=True), *say("ok")])
        with caplog.at_level(logging.WARNING, logger="ak.pydanticai.realtime"):
            async with calling(model) as (runner, events):
                await runner.send_text("hi")
                await events.until(Event.DONE)

        assert "slow down" in caplog.text
        assert events.of(Event.ERROR) == []

    @pytest.mark.asyncio
    async def test_messages_of_two_turns_have_different_ids(self):
        model = ScriptedRealtimeModel(say("one"), say("two"))
        async with calling(model) as (runner, events):
            await runner.send_text("first")
            await until(lambda: len(events.of(Event.DONE)) == 1)
            await runner.send_text("second")
            await until(lambda: len(events.of(Event.DONE)) == 2)

        ids = [data["message_id"] for kind, data in events.events if kind in (Event.AUDIO_DELTA, Event.TRANSCRIPT_DELTA)]
        assert len(ids) == 4 and ids[0] == ids[1] and ids[2] == ids[3] and ids[0] != ids[2]


class TestSampleRates:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("rate", [16000, 24000])
    async def test_the_models_rates_are_used(self, rate):
        async with calling(ScriptedRealtimeModel(rate=rate)) as (runner, _):
            assert (runner.input_sample_rate, runner.output_sample_rate) == (rate, rate)


class TestTools:
    @pytest.mark.asyncio
    async def test_a_tool_sees_the_tool_context(self, runtime):
        seen = []

        def whoami() -> str:
            """Name the session."""
            seen.append(ToolContext.get().session.id)
            return "ok"

        model = ScriptedRealtimeModel(call_tool("whoami"), say("done"))
        runner, events, session = PydanticAIRealtimeRunner(), RecordedEvents(), Session("s1")
        agent = make_agent(model, [whoami])
        context = ToolContext(runtime, agent, session, []).set()
        try:
            await runner.connect(session, agent, events)
        finally:
            context.reset()
        try:
            await runner.send_text("hi")  # from a task that has no ToolContext, as the pool's consumer has none
            await events.until(Event.DONE)
        finally:
            await runner.disconnect()

        assert seen == ["s1"]

    @pytest.mark.asyncio
    async def test_a_tool_that_raises_ends_the_call(self):
        def broken() -> str:
            """Fail."""
            raise RuntimeError("database is down")

        model = ScriptedRealtimeModel(call_tool("broken"), say("never"))
        async with calling(model, [broken]) as (runner, events):
            await runner.send_text("hi")
            await events.until(Event.ERROR)
            await until(lambda: not model.is_open)

        assert events.of(Event.ERROR) == [{"message": "Pydantic AI realtime session error: database is down"}]
        assert model.tool_results() == []

    @pytest.mark.asyncio
    async def test_a_model_retry_keeps_the_call_open(self):
        def picky() -> str:
            """Ask again."""
            raise ModelRetry("give me a city")

        model = ScriptedRealtimeModel(call_tool("picky"), say("which city?"))
        async with calling(model, [picky]) as (runner, events):
            await runner.send_text("hi")
            await events.until(Event.DONE)

        assert "give me a city" in model.tool_results()[0]
        assert events.of(Event.ERROR) == []

    @pytest.mark.asyncio
    async def test_an_approval_raised_while_running_is_answered_and_the_call_goes_on(self):
        def pay() -> str:
            """Pay."""
            raise ApprovalRequired()

        model = ScriptedRealtimeModel(call_tool("pay"), say("I cannot do that"))
        async with calling(model, [pay]) as (runner, events):
            await runner.send_text("hi")
            await events.until(Event.DONE)

        assert len(model.tool_results()) == 1
        assert events.of(Event.ERROR) == []


class TestRejected:
    @staticmethod
    async def _refused(agent) -> str:
        with pytest.raises(ValueError) as refused:
            await PydanticAIRealtimeRunner().connect(Session("s1"), agent, RecordedEvents())
        return str(refused.value)

    @pytest.mark.asyncio
    async def test_a_missing_model(self):
        assert "Agent 'voice' has no realtime model" in await self._refused(make_agent(None))

    @pytest.mark.asyncio
    async def test_a_text_model_is_not_a_realtime_model(self):
        assert "Agent 'voice' has no realtime model" in await self._refused(make_agent(TestModel()))

    @pytest.mark.asyncio
    async def test_an_unsupported_run_option(self):
        model = ScriptedRealtimeModel()
        message = await self._refused(make_agent(model, output_type=int, retries=2))
        assert "'output_type'" in message and "'retries'" in message and "usage_limits" in message
        assert model.opened == 0

    @pytest.mark.asyncio
    async def test_a_tool_that_needs_approval(self):
        model = ScriptedRealtimeModel()
        agent = make_agent(model)

        @agent.agent.tool_plain(requires_approval=True)
        def refund() -> str:
            """Refund."""
            return "paid"

        assert "Tool 'refund' of agent 'voice' needs approval" in await self._refused(agent)
        assert model.opened == 0

    @pytest.mark.asyncio
    async def test_an_approval_tool_in_the_toolsets_option(self):
        toolset = FunctionToolset()

        @toolset.tool_plain(requires_approval=True)
        def refund() -> str:
            """Refund."""
            return "paid"

        model = ScriptedRealtimeModel()
        assert "Tool 'refund' of agent 'voice' needs approval" in await self._refused(make_agent(model, toolsets=[toolset]))
        assert model.opened == 0


class TestNativeSession:
    def test_realtime_agent_gets_the_ak_system_tools_and_prompt_like_any_other_mode(self, monkeypatch):
        def system_note(text: str) -> str:
            """A system tool."""
            return text

        monkeypatch.setattr(
            SystemToolFactory, "get_all", staticmethod(lambda agent_name=None: [SimpleNamespace(name="system_note", func=system_note)])
        )
        model = ScriptedRealtimeModel()

        async def connect():
            async with calling(model):
                pass

        asyncio.run(connect())

        assert model.tools == ["system_note"]

    @pytest.mark.asyncio
    async def test_the_users_text_and_audio_reach_the_native_session(self):
        model = ScriptedRealtimeModel()
        async with calling(model) as (runner, _):
            await runner.send_text("hello")
            await runner.append_audio(base64.b64encode(PCM).decode())

        assert model.sent[0] == "hello"
        assert model.sent[1].data == PCM

    @pytest.mark.asyncio
    async def test_a_session_that_ends_on_its_own_is_a_failure(self):
        model = ScriptedRealtimeModel()
        async with calling(model) as (_, events):
            model.connection.events.put_nowait(None)
            await events.until(Event.ERROR)

        assert events.of(Event.ERROR) == [{"message": "Pydantic AI realtime session ended"}]


class TestLifecycle:
    @pytest.mark.asyncio
    async def test_a_cancelled_connect_closes_the_native_session(self):
        model, runner = ScriptedRealtimeModel(hang=True), PydanticAIRealtimeRunner()
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(runner.connect(Session("s1"), make_agent(model), RecordedEvents()), 0.1)

        assert model.opened == 1 and not model.is_open
        assert runner._listen_task is None

    @pytest.mark.asyncio
    async def test_a_disconnect_from_inside_the_callback_closes_the_native_session(self):
        model, runner, kinds = ScriptedRealtimeModel(say("bye")), PydanticAIRealtimeRunner(), []

        async def hang_up(kind, data):
            kinds.append(kind)
            if kind == Event.DONE:
                await runner.disconnect()

        await runner.connect(Session("s1"), make_agent(model), hang_up)
        await runner.send_text("hi")
        await until(lambda: not model.is_open)

        assert kinds[-1] == Event.DONE


class TestModule:
    def test_the_default_realtime_runner_is_attached(self):
        assert make_agent(None).realtime_runner_cls is PydanticAIRealtimeRunner

    def test_a_custom_realtime_runner_wins(self):
        class Mine(PydanticAIRealtimeRunner):
            pass

        module = PydanticAIModule([PydanticAgent(name="voice")], realtime_runner_cls=Mine)
        assert module.get_agent("voice").realtime_runner_cls is Mine

    def test_the_team_is_the_one_agent(self):
        runner, agent = PydanticAIRealtimeRunner(), make_agent(None)
        assert runner.team(agent) == ["voice"]
        assert runner.initial_speaker(agent) == "voice"
