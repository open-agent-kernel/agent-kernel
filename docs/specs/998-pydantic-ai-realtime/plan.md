# #998: Realtime voice calls for Pydantic AI agents, implementation plan

- **Issues:** #998
- **Follows:** `design.md` and `spec.md`
- **Readers:** the agent that implements it, then a maintainer tracking progress.

## Progress

- [x] Iteration 1: Move the SDK pin
- [x] Iteration 2: The realtime runner and the module
- [x] Iteration 3: Tracing
- [x] Iteration 4: Tests
- [ ] Iteration 5: Example and live calls
- [x] Iteration 6: Sync docs, skills and changelog

## Iteration 1: Move the SDK pin

- **Goal:** `ak-py` runs on Pydantic AI 2.31.x, and text agents behave as before.
- **Files:** `ak-py/pyproject.toml`, `ak-py/uv.lock`
- **Steps:**
  1. Change the `pydanticai` pin (spec section 4).
  2. Run `uv lock` and read its diff for unexpected version changes.
- **Closes:** D5
- **Verify:** the D5 row of the spec's Done map.

## Iteration 2: The realtime runner and the module

- **Goal:** a Pydantic AI agent answers a scripted call through the `RealtimeRunner` contract.
- **Files:** `framework/pydanticai/pydanticai.py`, `framework/pydanticai/__init__.py`, `ak-py/tests/test_pydanticai_realtime.py`
- **Steps:**
  1. Write the scripted model and the contract class of the new test file (spec, Testing).
  2. Add `PydanticAIRealtimeRunner` (spec section 1).
  3. Wire the agent, the module and the export (spec section 2). Until iteration 3, the module uses the untraced class.
  4. Add the rest of the new test file.
- **Closes:** D1, D2, D4
- **Verify:** `cd ak-py && uv run pytest tests/test_pydanticai_realtime.py tests/test_pydanticai_runner.py` passes.

## Iteration 3: Tracing

- **Goal:** with `trace.enabled`, a Pydantic AI call is one span on each of the four providers.
- **Files:** `trace/base.py`, `trace/trace.py`, the main file and `pydanticai.py` of `trace/{langfuse,openllmetry,logfire,cloudwatch}/`, `framework/pydanticai/pydanticai.py`, `ak-py/tests/test_trace_realtime.py`
- **Steps:**
  1. Add the optional method and its delegate (spec section 3).
  2. Add `instrument()` for Langfuse and CloudWatch (spec SD2).
  3. Add the four traced classes and provider methods.
  4. Let the module pick the traced class, and extend the trace tests.
- **Closes:** D6
- **Verify:** `cd ak-py && uv run pytest tests/test_trace_realtime.py tests/test_trace_cloudwatch.py` passes with all four providers installed and none of their cases skipped.

## Iteration 4: Tests

- **Goal:** the permission path is proved through the real connection, and the whole suite passes.
- **Files:** `ak-py/tests/test_tool_gates_realtime.py`
- **Steps:**
  1. Add the Pydantic AI gate tests (spec, Testing).
  2. Temporarily use `PydanticAIRunner._gated` in `connect()` and confirm that the publish-after-connect test fails. Then undo it.
- **Closes:** D3
- **Verify:** `cd ak-py && uv run pytest` passes, and `make lint-check-all` passes from the repository root.

## Iteration 5: Example and live calls

- **Goal:** a person can speak to a Pydantic AI agent in a LiveKit room.
- **Files:** `examples/api/livekit-voice/pydanticai/in_memory/`, `examples/api/livekit-voice/README.md`
- **Steps:**
  1. Add the example (spec section 5) and name it in the parent README's list of variants.
  2. Build the local wheel, then run one call on OpenAI and one on Gemini: speak, trigger `get_weather`, interrupt a reply. This needs a LiveKit project, `OPENAI_API_KEY` and `GOOGLE_API_KEY`.
  3. Keep the log lines and transcript of each call for the PR description.
- **Closes:** D8
- **Verify:** each call logs `[REALTIME CALL START]` and `[REALTIME CALL END]`, answers with the tool's result, and stops speaking when interrupted.

## Iteration 6: Sync docs, skills and changelog

- **Goal:** no page or skill still says that realtime supports only OpenAI and Google ADK.
- **Files, docs** (under `docs/docs/`):
  - `frameworks/pydantic-ai.md`: a new "Realtime voice" section (install, `model` run option, accepted options, limits) and a Features line
  - `installation.md`, `intro.md:71`
  - `integrations/livekit.md:3`, `:12`, `:29`, `:162`, `:240`, `:245`, and `integrations/overview.md:19`
  - `core-concepts/module.md:75`, `core-concepts/runner.md:158`, `core-concepts/runtime.md:71`, `core-concepts/memory-backends.md:108`, `core-concepts/fault-tolerance.md:229`
  - `architecture/realtime-internals.md:5`, `:24` and "Native adapters"
  - `advanced/traceability.md:590-603`, `advanced/identity-and-access.md:817`, `advanced/secrets.md:306`
  - `whats-new.md`
- **Files, dev skills** (under `.agents/skills/`):
  - `ak-dev-architecture/references/realtime.md:5`, `:7`, `:14`
  - `ak-dev-new-tracing-provider/SKILL.md:21`, `:185-216`, `:351`, `:378`, `:385`
  - `ak-dev-testing-conventions/SKILL.md:42-44` and `test-files.md`
- **Files, bundled skills** (under `ak-py/src/agentkernel/skills/`): `ak-add-capabilities/SKILL.md:1771`.
- **Files, changelog:**
  - `changelog.d/998.added.md`: realtime calls for Pydantic AI
  - `changelog.d/998.changed.md`: the Pydantic AI 2.31 pin, with the migration note
  - `changelog.d/998.fixed.md`: the duplicate span processor
- **Steps:** run `ak-dev-sync-docs-from-branch`, `ak-dev-sync-skills-from-branch` and `ak-dev-sync-changelog-from-branch`, using the lists above as the minimum.
- **Closes:** D7, Standard items
- **Verify:** `npm run build` in `docs/` passes, `make lint-check-all` passes, and `grep -rn "Only OpenAI Agents SDK and Google ADK" docs/docs` prints nothing.
