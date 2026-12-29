# #998: Realtime voice calls for Pydantic AI agents, implementation spec

- **Issues:** #998
- **Follows:** `design.md`, approved 2026-12-29
- **Readers:** the agent that implements it, then a maintainer spot-checking.

`PydanticAIRealtimeRunner` is added beside the text runner and wraps `agent.realtime(model, ...).session()`. The module, the tracers and the packaging get the same realtime seams the OpenAI and Google ADK adapters have. Paths are relative to `ak-py/src/agentkernel/` unless they start with another top-level folder.

## Design

### 1. `PydanticAIRealtimeRunner` (`framework/pydanticai/pydanticai.py`)

Placed after `PydanticAIRunner`. New imports: `asyncio`; `RealtimeRunner as BaseRealtimeRunner` from `...realtime.base`; `PartDeltaEvent`, `PartEndEvent`, `PartStartEvent`, `SpeechPart`, `SpeechPartDelta`, `TextPart`, `TextPartDelta` from `pydantic_ai.messages`; `RealtimeInputSpeechStartEvent`, `RealtimeModel`, `RealtimeResponseInterruptedEvent`, `RealtimeSession`, `RealtimeSessionErrorEvent`, `RealtimeTurnCompleteEvent` from `pydantic_ai.realtime`. The last package imports without `websockets`, so the `pydanticai` extra alone still works.

```python
class PydanticAIRealtimeRunner(BaseRealtimeRunner):
    SESSION_OPTIONS: ClassVar[frozenset[str]] = frozenset(
        {"model", "model_settings", "instructions", "toolsets", "capabilities", "usage_limits", "metadata"}
    )

    def __init__(self):
        super().__init__(FRAMEWORK)
        self._log = logging.getLogger("ak.pydanticai.realtime")
        self._session: RealtimeSession | None = None
        self._listen_task: asyncio.Task | None = None
        self._response_in_flight = False
        self._message_ids: dict[int, str] = {}  # live part index -> message id

    async def connect(self, session: Session, agent: BaseAgent, callback: Callable) -> None: ...
    async def _options(self, agent: BaseAgent, session: Session) -> dict[str, Any]: ...
    def _check_tools(self, agent: BaseAgent, options: Mapping[str, Any]) -> None: ...
    async def _listen(self, native: Any, opened: asyncio.Future) -> None: ...
    async def _handle_event(self, event: Any) -> None: ...
    async def _report_output(self, index: int, audio: bytes | None, text: str | None) -> None: ...
    async def append_audio(self, base64_audio: str) -> None: ...
    async def send_text(self, text: str) -> None: ...
    async def disconnect(self) -> None: ...
```

**`AKRealtimeToolGateCapability(AKToolGateCapability)`**, before the runner: `prepare_tools` returns the definitions unchanged, so only `wrap_tool_execute` gates. The SDK prepares tools again on each turn, and a call to a tool hidden there is answered `Unknown tool name`, which counts against the tool's retry limit: asking for a denied tool twice would end the call. The provider's tool list is fixed at connect, so hiding saves nothing after that.

`team()` and `initial_speaker()` are inherited: the base returns `[agent.name]` and `agent.name`.

**`connect`**, in order:

1. Set `_callback`, `_speaker = agent.name` and `_roster = self.team(agent)`.
2. `options = await self._options(agent, session)`, then `self._check_tools(agent, options)`. Both raise before anything opens.
3. `options["capabilities"] = [AKRealtimeToolGateCapability(session), *(options.get("capabilities") or [])]`, always. Do not call `PydanticAIRunner._gated`: no tool filter is published yet at this point (design DD3). A code comment states this reason.
4. `native = agent.agent.realtime(options.pop("model"), **options)`.
5. `opened = asyncio.get_running_loop().create_future()` and `self._listen_task = asyncio.create_task(self._listen(native, opened))`. The task inherits the context of `connect()`, which is how a tool reads `ToolContext`.
6. `await asyncio.shield(opened)`. On `(Exception, asyncio.CancelledError)`: `await self.disconnect()`, then re-raise.

**`_options`**: `options = dict(await agent.resolve_run_options(session, []))`, then two checks, each raising `ValueError`:

- Keys outside `SESSION_OPTIONS`, all named, sorted: `Run option(s) cannot apply to a realtime session of agent '<name>': '<key>': not a setting OAK passes to Pydantic AI's realtime session. A realtime session takes: <sorted list>`.
- `model` that is absent, or neither a `str` nor a `RealtimeModel`: `Agent '<name>' has no realtime model: set one with run_options(agent, model="openai:gpt-realtime") or a pydantic_ai RealtimeModel`.

**`_check_tools`**: walk `agent._function_tools()`, then `agent._served_tools(toolset)` for each entry of `options["toolsets"]`. The first tool with `requires_approval` true raises `ValueError`: `Tool '<tool>' of agent '<name>' needs approval, which a realtime session cannot get: a realtime session has no route for a human's decision`.

**`_listen`**:

```python
try:
    async with native.session() as session:
        self._session = session
        self.input_sample_rate = session.audio_input_sample_rate
        self.output_sample_rate = session.audio_output_sample_rate
        if not opened.done():
            opened.set_result(None)
        async for event in session:
            await self._handle_event(event)
            if self._closing:  # disconnect() came from inside this callback
                return
except asyncio.CancelledError:
    raise
except Exception as e:
    if not opened.done():
        opened.set_exception(e)
        return
    await self._report_listen_failed(f"Pydantic AI realtime session error: {e}")
    return
finally:
    self._session = None
await self._report_listen_ended("Pydantic AI realtime session ended")
```

Rules:

1. Nothing is awaited between `opened.set_result` and the `async for`. The SDK starts its receive task at the first iteration, and that task must inherit this task's context.
2. The sample rates are instance attributes set before `connect()` returns. The pool reads them per chunk (`realtime/connection.py:535`, `:684`).

**`_handle_event`**:

| SDK event | Reported |
|---|---|
| `PartStartEvent` with a `TextPart`, or a `SpeechPart` whose `speaker` is `assistant` | `_response_in_flight = True`; a new `uuid4().hex` in `_message_ids[index]`; then `_report_output` with the part's initial audio (`part.audio.data` when retained) and `transcript` or `content` |
| `PartDeltaEvent` with a `SpeechPartDelta` whose `speaker` is not `user` | `_report_output(index, delta.audio_chunk, delta.transcript_delta)` |
| `PartDeltaEvent` with a `TextPartDelta` | `_report_output(index, None, delta.content_delta)` |
| `PartEndEvent` with a `SpeechPart` whose `speaker` is `user` | `INPUT_TRANSCRIPT` `{"text": <stripped transcript>, "message_id": <new uuid4 hex>}`, only when the text is not empty |
| `RealtimeInputSpeechStartEvent`, `RealtimeResponseInterruptedEvent` | `INTERRUPT` `{}` when `_response_in_flight`, which is then cleared; otherwise `SPEECH_STARTED` `{}` |
| `RealtimeTurnCompleteEvent` | clear `_response_in_flight` and `_message_ids`; `DONE` `{"status": "completed"}` |
| `RealtimeSessionErrorEvent` | logged as a warning only: the SDK raises an error the session cannot survive, and `_listen` reports that |
| any other event | ignored |

**`_report_output`**: takes the message id from `_message_ids` (creating one when the index has none). Non-empty audio is `AUDIO_DELTA` `{"delta": <base64 str>, "message_id": id}`. Non-empty text is `TRANSCRIPT_DELTA` `{"delta": text, "message_id": id}`. Audio goes first.

**`append_audio`** calls `session.send_audio(base64.b64decode(base64_audio))` and **`send_text`** calls `session.send(text)`. Both do nothing when `_session` is `None`.

**`disconnect`**: set `_closing = True`; take and clear `_listen_task`; `await self._cancel_and_wait(task)`. That helper returns at once for the calling task itself; `_listen` then stops on its `_closing` check.

### 2. `PydanticAIAgent` and `PydanticAIModule` (same file)

- `PydanticAIAgent.__init__(self, name, runner, agent, realtime_runner_cls: type[BaseRealtimeRunner] | None = None)` passes the class to `super().__init__(name, runner, realtime_runner_cls)`.
- `PydanticAIModule.__init__(self, agents, runner=None, realtime_runner_cls: type[BaseRealtimeRunner] | None = None)` follows `GoogleADKModule.__init__` (`framework/adk/adk.py`) line for line, with `tracer.pydanticai()`, `tracer.pydanticai_realtime()` and `PydanticAIRealtimeRunner`:
  - `Trace.get()` is called once at most, and only when a runner is left to choose;
  - the text runner is built before the realtime class is picked;
  - a class the application passes always wins.
- `_wrap` passes `realtime_runner_cls=self.realtime_runner_cls`.
- `framework/pydanticai/__init__.py` also exports `PydanticAIRealtimeRunner`. `pydanticai.py` at the package root re-exports it through its `import *`.

### 3. Tracing (`trace/`)

- `trace/base.py`: `BaseTrace.pydanticai_realtime(self) -> type[RealtimeRunner] | None` returns `None`. It is not abstract. Docstring: `The traced realtime runner class for Pydantic AI agents. See :meth:`openai_realtime`.`
- `trace/trace.py`: `Trace.pydanticai_realtime()` delegates to `_instance`, as `adk_realtime()` does.
- Each provider's `pydanticai.py` gains one class, `TracedRealtimeRunner` first in its bases, with `SPAN_NAME = "Agent Kernel Pydantic AI realtime"` and the `_start_call_span` body of its sibling `adk.py`:

| Class | Call span |
|---|---|
| `LangFusePydanticAIRealtimeRunner` | `LangFuseRealtimeCallSpan(get_client(), self.SPAN_NAME, session.id)` |
| `OpenLLMetryPydanticAIRealtimeRunner` | `OpenLLMetryRealtimeCallSpan(self.SPAN_NAME, session.id)` |
| `LogfirePydanticAIRealtimeRunner` | `OTelRealtimeCallSpan(trace.get_tracer("agentkernel.trace.logfire"), self.SPAN_NAME, {"session_id": session.id})` |
| `CloudWatchPydanticAIRealtimeRunner` | `CloudWatchRealtimeCallSpan(self.SPAN_NAME, session.id)` |

- In these files `Agent` is already the Pydantic AI class. The OAK class is imported as `from ...core import Agent as BaseAgent`, so the name existing tests patch does not move.
- Each provider's main class gains `pydanticai_realtime()`. It installs the instrumentation, for an app that passed its own text runner, and returns the class:
  - OpenLLMetry calls `Agent.instrument_all()` and Logfire calls `logfire.instrument_pydantic_ai()`. Both can be repeated safely.
  - Langfuse and CloudWatch call a new classmethod `instrument()` on their text runner (SD2).

### 4. Packaging (`ak-py/pyproject.toml`)

```toml
pydanticai = [
    # ~=2.31.0: the last line whose OpenAI extra accepts openai 2.x, which openai-agents and litellm still need.
    "pydantic-ai-slim~=2.31.0",
    "openinference-instrumentation-pydantic-ai>=0.1.17,<0.2.0",
]
```

Then run `uv lock` in `ak-py`. No package other than `pydantic-ai-slim`, `pydantic-graph` and their own dependencies may change version.

### 5. Example (`examples/api/livekit-voice/pydanticai/in_memory/`)

Copies the file set of `examples/api/livekit-voice/google/in_memory/` (`README.md`, `build.sh`, `config.yaml`, `pyproject.toml`, `server.py`, `uv.lock`).

- `pyproject.toml` depends on `agentkernel[livekit,pydanticai,api]`, with the sibling examples' version floor, which the release workflow raises, on `pydantic-ai-slim[openai-realtime,google-realtime]>=2.31.0,<3.0.0`, and on `python-multipart>=0.0.12,<0.1.0`, as the other Pydantic AI API examples do.
- `server.py` builds `Agent(name="general", ...)` with the sibling's `get_weather` tool bound by `PydanticAIToolBuilder`, then runs the lines below, and hosts LiveKit as the sibling does.

```python
PydanticAIModule([general_agent]).run_options(
    general_agent,
    model=os.environ.get("REALTIME_MODEL", "openai:gpt-realtime"),
    model_settings={"openai_turn_detection": {"type": "semantic_vad", "interrupt_response": True}},
)
```

- The README names `OPENAI_API_KEY`, and `GOOGLE_API_KEY` with `REALTIME_MODEL=google:gemini-3.1-flash-live-preview`.

### Consumer changes

- **`realtime/connection.py`, `realtime/pool.py`, `integration/livekit/`:** verified unchanged. They use only the `RealtimeRunner` contract.
- **`PydanticAIRunner`** (text) is unchanged.

### Config changes

No config changes.

### Behavioural changes

1. Intentional: `agentkernel[pydanticai]` installs Pydantic AI 2.31.x in place of 2.13.x. An application that pins 2.13 to 2.30 itself must raise its pin.
2. Intentional: a Pydantic AI agent in `execution.mode: realtime` opens a live session. Before, every call failed with `has no realtime_runner_cls configured`.
3. Intentional: with Langfuse or CloudWatch tracing, a second `PydanticAIModule` no longer adds a second OpenInference span processor to the same tracer provider (SD2).

**Non-changes:** text runs, session data (`PydanticAISession`), `AKConfig`, existing public signatures (the new parameters are last and optional), and the `RealtimeRunner` contract.

## Implementation decisions

- **SD1: A message id is generated per spoken part.**
  - Chosen: `uuid4().hex`, kept by part index until the turn ends.
  - Rejected: the part index alone (it repeats across turns, so two messages could share an id).
- **SD2: Span processor installation is guarded per tracer provider.**
  - Chosen: `LangFusePydanticAIRunner.instrument()` and `CloudWatchPydanticAIRunner.instrument()`, classmethods holding the lines their constructors have today. A class attribute `_instrumented_provider: ClassVar[Any] = None` skips `add_span_processor` when it already is the current tracer provider. The constructors call `instrument()`.
  - Rejected: repeating the constructor lines in `pydanticai_realtime()` (the processor would be installed twice whenever both runners are built).
- **SD3: API keys come from the environment.**
  - Chosen: the SDK's own lookup, or a `RealtimeModel` that the application builds with its own provider object.
  - Rejected: `SecretManager` in the adapter (it would need a key name per provider, and the text adapter does not do it).

## Error handling

| Failure | What happens |
|---|---|
| Missing model, unsupported option, approval tool | `ValueError` from `connect()`; the pool sends the edge `Realtime session could not start: <message>` |
| Provider package not installed | The SDK's `ImportError`, which names the extra, through the same path |
| Provider refuses the connection, or the connect times out | The native error is raised after the session is closed; the pool backs off |
| Connection drops, a usage limit is passed, or a tool raises an unexpected exception | `error` event; the call ends, and the pool backs off |
| A tool raises `ModelRetry`, or `ApprovalRequired` while it runs | The SDK answers the model; the call goes on |
| A tool passes its retry limit (`ModelRetry` or invalid arguments again and again), or the model keeps calling a tool that does not exist | The SDK raises; `error` event, the call ends |

## Testing

Run from `ak-py`: `uv run pytest tests/<file>`.

**New: `tests/test_pydanticai_realtime.py`.** A scripted `RealtimeModel` and `RealtimeConnection` run under the SDK's real session. No network. It holds:

- `TestPydanticAIRealtimeRunnerContract(RealtimeRunnerContract)`, with every optional hook implemented.
- `TestEvents`:
  - `test_a_turn_with_a_tool_call_reports_one_done`
  - `test_text_output_is_reported_as_transcript`
  - `test_a_finished_caller_utterance_is_reported_once`
  - `test_an_empty_caller_utterance_is_not_reported`
  - `test_speech_during_a_response_interrupts_and_afterwards_only_starts_speech`
  - `test_an_interrupted_response_event_is_an_interrupt`
  - `test_a_recoverable_error_is_logged_and_the_call_goes_on`
  - `test_messages_of_two_turns_have_different_ids`
- `TestSampleRates.test_the_models_rates_are_used`, parametrized over 16000 and 24000.
- `TestTools`:
  - `test_a_tool_sees_the_tool_context`
  - `test_a_tool_that_raises_ends_the_call`
  - `test_a_model_retry_keeps_the_call_open`
  - `test_an_approval_raised_while_running_is_answered_and_the_call_goes_on`
- `TestRejected`, each asserting that the fake model was never opened:
  - `test_a_missing_model`
  - `test_a_text_model_is_not_a_realtime_model`
  - `test_an_unsupported_run_option`
  - `test_a_tool_that_needs_approval`
  - `test_an_approval_tool_in_the_toolsets_option`
- `TestNativeSession`:
  - `test_realtime_agent_gets_the_ak_system_tools_and_prompt_like_any_other_mode`
  - `test_the_users_text_and_audio_reach_the_native_session`
  - `test_a_session_that_ends_on_its_own_is_a_failure`
- `TestLifecycle`:
  - `test_a_cancelled_connect_closes_the_native_session`
  - `test_a_disconnect_from_inside_the_callback_closes_the_native_session`
- `TestModule`:
  - `test_the_default_realtime_runner_is_attached`
  - `test_a_custom_realtime_runner_wins`
  - `test_the_team_is_the_one_agent`

**Changed:**

- `tests/test_tool_gates_realtime.py`: a Pydantic AI class beside the OpenAI and ADK ones, over the real `RealtimeConnection` with an `authorization` policy. `test_the_gate_holds_when_the_filter_is_published_after_connect` connects first and publishes the principal afterwards, as the pool does. `test_a_tool_the_rooms_filter_denies_is_not_run_and_the_model_is_told` checks the answer. `test_asking_again_and_again_for_a_denied_tool_does_not_end_the_call` keeps the call open through five refusals. This is the riskiest behaviour of the change.
- `tests/test_trace_realtime.py`:
  - the provider test covers three classes and is renamed `test_each_builtin_provider_returns_its_traced_realtime_runner_classes`;
  - `_StubTracer`, `_PlainTracer` and the `module_cls` fixture gain a `pydanticai` case, and `_StubTracer.pydanticai` returns `"traced-pydanticai-runner"`;
  - new `test_pydantic_ai_spans_are_descendants_of_the_call_span`;
  - new `test_pydanticai_realtime_installs_the_span_processor_once`, for Langfuse and CloudWatch.
- `tests/test_trace_cloudwatch.py:405`: the patch targets (`Agent`, `OpenInferenceSpanProcessor` in `trace.cloudwatch.pydanticai`) stay valid.
- `tests/test_pydanticai_runner.py`, `tests/test_tool_pydanticai.py`, `tests/test_tool_gates_pydanticai.py`: no edits; they must pass on 2.31.x.

## Done map

| Done item | Proved by |
|---|---|
| D1 | `uv run pytest tests/test_pydanticai_realtime.py` |
| D2 | `TestSampleRates` |
| D3 | the three Pydantic AI tests in `tests/test_tool_gates_realtime.py` |
| D4 | `TestRejected` |
| D5 | `grep -A1 '^name = "pydantic-ai-slim"' uv.lock` shows 2.31.x; `uv sync --extra pydanticai` succeeds, after it `python -c "import agentkernel.pydanticai"` works, and the example, which adds the realtime extras, installs; the three existing Pydantic AI test files pass |
| D6 | `uv run pytest tests/test_trace_realtime.py` with `langfuse`, `openllmetry`, `logfire` and `cloudwatch` installed, none skipped |
| D7 | `npm run build` in `docs/`; each limit in the design's documentation requirement found in `docs/docs/frameworks/pydantic-ai.md` or `docs/docs/integrations/livekit.md` |
| D8 | the example run twice, once per provider; the log lines and transcript of each call go into the PR description |
| Standard items | plan, iterations 4 to 6 |
