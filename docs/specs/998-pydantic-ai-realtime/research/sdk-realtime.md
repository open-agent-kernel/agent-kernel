# Pydantic AI realtime: what was checked

Research behind `design.md`. Every result was produced on 2026-12-29 with `pydantic-ai-slim` 2.31.1 installed in a copy of `ak-py`, unless a line says otherwise. The model was a scripted `RealtimeModel` (the SDK's public interface) under the SDK's real session. **No call to a live provider was made.**

## Versions

Read from the wheels and metadata on PyPI.

| Version | Date | Realtime | `openai-realtime` extra needs |
|---|---|---|---|
| 2.13.0 (the pin today) | 2026-07-18 | no | n/a |
| 2.27.0 | 2026-08-08 | no | n/a |
| **2.28.0** | 2026-08-12 | first release with it | `openai>=2.45.0` |
| **2.31.1** | | yes | `openai>=2.45.0` (last line that accepts `openai` 2) |
| 2.32.0 | | yes | `openai>=3.0.0` |
| 2.85.0 (latest) | 2026-12-28 | yes | `openai>=3.70.0,<4` |

- The SDK source does not mark `Agent.realtime()` as beta or experimental. Upstream still changes it often.
- With `pydantic-ai-slim[openai-realtime,google-realtime]~=2.31.0`, `uv lock` resolves all of `ak-py`. Two packages change: `pydantic-ai-slim` and `pydantic-graph`, both 2.13.0 to 2.31.1.
- With `>=2.85.0`, `uv lock` fails: `openai-agents` 0.20 needs `openai<3`.
- Raising `openai-agents` to 0.30 as well still fails: `litellm>=1.100.3,<1.106` needs `openai<3`.
- On 2.31.1 the existing Pydantic AI tests pass (145), and so do the existing realtime tests. Tests that need `langfuse` or `traceloop` were skipped, because those packages were not installed.

## Session behaviour

| Question | Result |
|---|---|
| Does a throwaway adapter pass `RealtimeRunnerContract`? | Yes, every contract test. |
| Does a tool see `ToolContext`? | Yes, when `connect()` creates the task that opens and reads the session. |
| A tool is denied after the session opened | `AKToolGateCapability` answers the call with the reason, and the function does not run. |
| A tool is hidden on a later turn (`prepare_tools`) and the model calls it | Answered `Unknown tool name`, counted against the tool's retry limit; past the limit the session raises. So the realtime gate hides nothing. |
| A tool is hidden when the session opens and allowed later | The model never gets it: tools are fixed at connect. A call to it is answered `Unknown tool name`. |
| A tool raises an ordinary exception | The exception leaves the session's iterator, so the call ends. |
| A tool raises `ModelRetry` | The model reads the message and the call goes on. |
| A tool raises `ApprovalRequired` with no handler | The SDK answers the model that the tool "requires approval and cannot be completed during a realtime session", and the call goes on. |
| `connect()` is cancelled by a timeout | The native session closes. |
| `disconnect()` is called from inside the runner's own callback | The native session closes, provided the listening task checks `_closing` after each event. |
| Spans with `Agent.instrument_all()` | `invoke_agent <agent>` is a child of the span current at `connect()`. It holds `chat <model>`, `execute_tool <tool>` and `model turn complete`. |

## Sample rates

From the SDK's model profiles: OpenAI and xAI take 24000 Hz, and Gemini Live takes 16000 Hz. The session exposes `audio_input_sample_rate` and `audio_output_sample_rate`.

## Barge-in

- OpenAI and xAI report the start of speech (`RealtimeInputSpeechStartEvent`), and server-side `interrupt_response` defaults to true.
- Gemini reports no start of speech. It reports `RealtimeResponseInterruptedEvent` when it cuts a response.
- `session(handle_barge_in=...)`, which trims the model's memory to what the caller heard, is in 2.85.0 and not in 2.31.1.
