# Open Agent Kernel Realtime Voice (Pydantic AI In-Memory)

This example runs a [Pydantic AI](https://ai.pydantic.dev/) agent in Open Agent Kernel's `REALTIME` execution pipeline: voice over
WebRTC using LiveKit. The same agent can speak through the **OpenAI Realtime API** (the default) or the **Google Gemini Live API**.

It uses the `in_memory` queue transport, so the LiveKit edge and the agent runner are threads of one Python process. No Docker,
SQS or Kafka is needed.

## Quickstart

### 1. Build and set up

```bash
# Install dependencies (./build.sh local links your local OAK clone instead)
./build.sh

# Set the LiveKit credentials
export AK_LIVEKIT__URL="wss://your-project.livekit.cloud"
export AK_LIVEKIT__API_KEY="..."
export AK_LIVEKIT__API_SECRET="..."
```

Then pick the provider of the live model:

```bash
# OpenAI (the default, openai:gpt-realtime)
export OPENAI_API_KEY="..."

# or Google Gemini
export GOOGLE_API_KEY="..."
export REALTIME_MODEL="google:gemini-3.1-flash-live-preview"
```

### 2. Run the server

```bash
source .venv/bin/activate
python server.py
```

Point LiveKit's webhook at the server (see the [parent README](../../README.md)), then join a room, for example `call_01`, and ask
about the weather somewhere. Each room is its own call.

What a Pydantic AI call can and cannot do is in [Realtime voice](https://openagentkernel.ai/docs/frameworks/pydantic-ai#realtime-voice).
