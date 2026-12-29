# #998: Realtime voice calls for Pydantic AI agents

- **Issues:** #998
- **Status:** Approved (2026-12-29)
- **Readers:** the maintainer who approves it, then the agent that writes `spec.md` from it.

A Pydantic AI agent can take a live voice call through `execution.mode: realtime`, as OpenAI Agents SDK and Google ADK agents can today. A new adapter, `PydanticAIRealtimeRunner`, wraps the SDK's own `agent.realtime(model).session()` behind the existing `RealtimeRunner` contract. The connection pool, the LiveKit edge and the configuration do not change.

```mermaid
flowchart LR
    EDGE["LiveKit edge"] <--> POOL["RealtimeConnection<br/>(unchanged)"]
    POOL <--> R["PydanticAIRealtimeRunner<br/>(new)"]
    R <--> S["Pydantic AI<br/>RealtimeSession"]
    S <--> M["OpenAI / Gemini<br/>live model"]
```

## Motivation

- The problem is stated in [#998](https://github.com/open-agent-kernel/agent-kernel/issues/998).
- `PydanticAIAgent` (the class that wraps a Pydantic AI agent) passes no realtime runner class to its base (`ak-py/src/agentkernel/framework/pydanticai/pydanticai.py:863`), so a connection for it is refused with `has no realtime_runner_cls configured` (`ak-py/src/agentkernel/realtime/connection.py:199`).
- The pinned SDK, `pydantic-ai-slim~=2.13.0` (`ak-py/pyproject.toml:77`), has no realtime support. It arrived in 2.28.0.
- The evidence behind the decisions is in `research/sdk-realtime.md`.

## Design decisions

- **DD1: The SDK pin moves to `~=2.31.0`.**
  - Chosen: the 2.31 line, agreed with the requester on 2026-12-29.
  - Rejected: 2.32 or later (its OpenAI extra needs `openai` 3, which the `openai-agents` and `litellm` pins do not allow); 2.28 to 2.30 (same limits, older).
- **DD2: One task owns the native session from opening to closing.**
  - Chosen: `connect()` starts one task that opens the session, reads its events and closes it, and waits until the session is open.
  - Rejected: opening in `connect()` and closing in `disconnect()`, which the pool runs in different tasks (toolsets such as MCP servers can hold cancel scopes that must close in the task that opened them).
- **DD3: The tool gate is always attached to a realtime session.**
  - Chosen: add `AKToolGateCapability` (the class that checks each tool call against the caller's permissions) to every session. The realtime session checks each call and hides no tool (changed during implementation, spec section 1).
  - Rejected: `PydanticAIRunner._gated`, the text path's helper, which adds the gate only when a tool filter is already published. The pool publishes the filter after the session opens (`ak-py/src/agentkernel/realtime/pool.py:435-437`), so a voice call would run ungated.
- **DD4: The live model is the `model` run option.**
  - Chosen: `Module.run_options(agent, model=...)`, as a `provider:model` string or a `RealtimeModel` object. It is required.
  - Rejected: the agent's own `model` (a text model, which cannot open a live session); a new `AKConfig` field (the run option already expresses it).
- **DD5: A tool declared with `requires_approval=True` is refused before the call opens.**
  - Chosen: a `ValueError` that names the tool, as the OpenAI adapter does.
  - Rejected: leaving it to the SDK, which tells the model on each call that the tool cannot be completed.
  - Why: a tool that raises `ApprovalRequired` only while it runs cannot be known in advance. That case keeps the SDK's answer, and the call goes on.
- **DD6: A tool that raises an unexpected exception ends the call.**
  - Chosen: the SDK's own behaviour, reported as an `error` event and documented, with `ModelRetry` as the way to let the model recover.
  - Rejected: turning the exception into a tool result inside the adapter (it changes the SDK's default for one mode only).
- **DD7: The conversation is not carried from one call to the next.**
  - Chosen: a new call starts fresh, as on the OpenAI adapter.
  - Rejected: seeding `message_history` from the stored text conversation, and storing the call's messages back (the issue does not ask for it, and it can be added later without breaking anything).
- **DD8: The application installs the live client of its provider.**
  - Chosen: no new OAK extra. The application adds `pydantic-ai-slim[openai-realtime]` or `[google-realtime]` next to `agentkernel[pydanticai]`, as it adds its provider for text.
  - Rejected: a `pydanticai-realtime` extra (no other framework has a second one); adding the clients to `pydanticai` (that extra is provider-agnostic by design, and text users would install `websockets`, `openai` and `google-genai` for nothing).

## Requirements

### Dependency

- `agentkernel[pydanticai]` installs `pydantic-ai-slim` 2.31.x. (T1)
- The docs and the example name what to install for an OpenAI or a Gemini live call. (T2)
- `import agentkernel.pydanticai` keeps working with the `pydanticai` extra alone. (T2)

### Realtime adapter

- A Pydantic AI agent answers a call in `execution.mode: realtime`, with audio and text in both directions. (R1)
- The adapter reports the SDK's events as `RealtimeRunner.Event` members: (R2)
  - agent speech as `audio_delta` and `transcript_delta`;
  - each finished, non-empty caller utterance as `input_transcript`;
  - the end of a model turn as one `done`;
  - the caller speaking over a response as `interrupt`, and outside one as `speech_started`;
  - a failed or ended native session as `error`.
- An error the session survives is logged and does not end the call. (R2)
- The adapter takes its input and output sample rates from the open session, and the pool resamples as it does today. (R3)
- `team()` returns only the agent the call started with. (R1)
- `disconnect()` leaves no task or native session open, also after a failed, cancelled or missing `connect()`. (R1)

### Tools, hooks and permissions

- Tools run in the SDK and can read `ToolContext`, `Session.current()` and `Agent.current()`. (R4)
- OAK system tools are attached as in every other mode. (R4)
- OAK hooks keep running in the pool; the adapter calls none. (R4)
- A tool that the caller may not use is not run, and the model is told the reason. (R5)

### Rejected before anything opens

- A missing `model`, any run option outside the accepted list, and a tool declared with `requires_approval=True` each raise a `ValueError` that names the agent and the problem. (R6)

### Module and tracing

- `PydanticAIModule` accepts `realtime_runner_cls`, with the same default and the same precedence as `OpenAIModule` and `GoogleADKModule`. (T3)
- `BaseTrace` gains an optional `pydanticai_realtime()`, which returns `None` by default, so existing custom tracers keep working. (T4)
- Langfuse, OpenLLMetry, Logfire and CloudWatch each trace a call as one span named `Agent Kernel Pydantic AI realtime`, tagged with the session id. (R7, T4)

### Configuration

- No new `AKConfig` field. The existing `execution.mode: realtime` and `execution.realtime` blocks apply unchanged.

### Documentation and example

- The docs state how to run a call, which run options it takes, and these limits: one agent per call; no `output_type`; tools are fixed when the call opens; an unexpected tool exception ends the call; a new call starts fresh; after a barge-in the model may believe the caller heard its full reply. (R8)
- An in-memory LiveKit example runs a Pydantic AI voice agent. (R8)

## Definition of done

- [ ] **D1:** A Pydantic AI agent passes `RealtimeRunnerContract` and the event mapping tests: `uv run pytest tests/test_pydanticai_realtime.py` passes.
- [ ] **D2:** Tests prove that 16000 Hz and 24000 Hz models set the adapter's sample rates.
- [ ] **D3:** A test through the real `RealtimeConnection` proves that a denied tool is not run and that the model reads the reason.
- [ ] **D4:** Tests prove that a missing model, an unsupported run option and an approval tool are each refused before a native session opens.
- [ ] **D5:** `ak-py/uv.lock` holds `pydantic-ai-slim` 2.31.x, the `pydanticai` extra installs with and without the SDK's realtime extras, and the existing Pydantic AI tests pass.
- [ ] **D6:** Tests prove that all four tracing providers return a traced Pydantic AI realtime runner, and that a tracer without the method still works.
- [ ] **D7:** The docs describe Pydantic AI realtime calls and every limit in the Requirements, and the docs site builds.
- [ ] **D8:** `examples/api/livekit-voice/pydanticai/in_memory` completes one live call on OpenAI and one on Gemini, each with speech, a tool call and a barge-in.
- [ ] **Standard items:** tests; `make lint-check-all`; docs; dev skills; bundled skills; changelog; example; migration note

## Non-goals

- Agent handoffs in a Pydantic AI call: the SDK has none in a realtime session.
- A human approval route during a call: no realtime adapter has one.
- Moving to Pydantic AI 2.32 or later, or to `openai` 3.
- Tested support for Azure and xAI. The adapter does not block them.
- ElevenLabs, which the issue lists: 2.31 has no ElevenLabs realtime provider.
- Image or video input during a call.

## Open questions

None.
