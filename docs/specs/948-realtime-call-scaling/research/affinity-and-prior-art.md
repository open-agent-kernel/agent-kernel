# Research: Session Affinity, Platform Webhooks and Prior Art

> Written for an earlier draft that ran realtime on `in_memory` only. The facts hold; [design.md](../design.md) also covers broker transports.

The evidence behind the design decisions of `design.md`. Code claims were checked on `develop` at `138749b15`. Each external claim says whether it was checked in official documentation.

## 1. Does a queue transport keep one session on one replica?

The realtime pool holds one model connection per session in the memory of one process (`ak-py/src/agentkernel/realtime/pool.py:134`). Several Agent Runner replicas work only when every message of a session reaches the same replica for the whole call.

| Transport | Keeps a session on one replica? | Evidence |
|---|---|---|
| `kafka` | Until a rebalance only. A rebalance happens on scale-up, scale-down, pod restart and crash, so the session moves at the moments that need more than one replica. The old replica keeps its model connection until the 300 s idle sweep. | `pipeline/transport/kafka.py:13-20`, `:195-207` (partitions revoked); `realtime/pool.py` `IDLE_TIMEOUT_SECONDS` |
| `sqs` (FIFO) | No. A message group is locked only while a message is in flight; the next message can go to any consumer. | `pipeline/transport/sqs.py:168` (`MessageGroupId` only) |
| `nats` | No. Each partition has one durable consumer, and every replica pulls from it. | `pipeline/transport/nats.py:15-20`, `:283-291` |
| `servicebus` | No. A held session is released when it has no message within about 0.5 s, and the next message can be accepted by any replica. | `pipeline/transport/servicebus.py:37-38`, `:87-94` |
| `pubsub` | Not guaranteed. Ordering keys order delivery but do not pin a key to one subscriber. | Not checked in Google documentation. |

Conclusion: no transport keeps a call on one replica through a restart or a scaling event.

## 2. Does an edge end its call by itself?

The question decides whether an end webhook that reaches the wrong pod must be forwarded.

- LiveKit: the edge ends the session when the last caller leaves the room, without waiting for `room_finished` (`integration/livekit/adapter.py:297-310`).
- WhatsApp calling (PR #1102, not on `develop` yet): the edge ends the call when the WebRTC connection state is `failed` or `closed`, or stays `disconnected` (`integration/whatsapp/calling.py`, `connectionstatechange` handler on that branch).

Conclusion: an end webhook on another pod only makes the end slower. No pod-to-pod forwarding is needed for correctness.

## 3. Can one call start twice on two pods?

- LiveKit: `room_started` and `participant_joined` both start an edge (`integration/livekit/adapter.py:710`). With two pods behind a load balancer, the two webhooks of one room can reach different pods, and each starts an edge.
- Both platforms redeliver a webhook that did not get a success response. A redelivery can reach another pod.
  - LiveKit retries a non-2xx webhook a limited number of times. The number and the timing are not documented. Source: [LiveKit blog, managing webhook event streams](https://livekit.com/blog/managing-webhook-event-streams); [Hookdeck guide quoting LiveKit's docs](https://hookdeck.com/webhooks/platforms/guide-to-livekit-webhooks-features-and-best-practices). Not checked in LiveKit's own webhook reference.
  - Meta counts only HTTP 200 as success and retries with decreasing frequency for up to 7 days. Source: [Meta, create a webhook endpoint](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint); [Hookdeck guide](https://hookdeck.com/webhooks/whatsapp/guide-duplicates-ordering-retries-timeouts). No calling-specific retry policy was found.

Conclusions:

- Something shared must decide which pod hosts a session.
- A 503 answer is a safety valve only: neither platform says how soon it retries, and a live call cannot wait long.

## 4. Shutdown: text modes against realtime

- Text modes: SIGTERM sets `ThreadRunner.shutdown_event`; each consumer finishes its in-flight message and returns, and the broker keeps the rest for another replica (`pipeline/thread_runner.py:29-57`, `pipeline/consumer.py:17-20`). The chart sets `agentRunner.terminationGracePeriodSeconds: 120` for that drain (`ak-deployment/ak-k8s/chart/values.yaml:180-184`).
- Realtime: the same signal makes `EdgeLifecycleRESTRequestHandler._stop_all` stop every live edge at once (`integration/adapter/lifecycle.py:211`), and the pool closes every connection (`realtime/pool.py`, `start()`). Every live call ends.
- The IO deployment of the chart sets no `terminationGracePeriodSeconds` (`templates/deployment-io.yaml`), so Kubernetes' default of 30 s applies.

## 5. Prior art: how voice-agent frameworks scale

| Framework | Unit of placement | Load signal | Source | Checked |
|---|---|---|---|---|
| LiveKit Agents | LiveKit routes each job to an available agent server, which starts a new process for it | `load_fnc` (default CPU), stops taking jobs above `load_threshold` (default 0.7); an agent that drops out is replaced in about 15 s | [server lifecycle](https://docs.livekit.io/agents/server/lifecycle/), [agent dispatch](https://docs.livekit.io/agents/worker/agent-dispatch/) | Search summaries of the official pages |
| Pipecat | One bot process per session (warm subprocess pool or VM per session); Pipecat Cloud runs one session per instance | Session count; HPA or KEDA on a custom session metric on Kubernetes | [running bots in production](https://docs.pipecat.ai/pipecat/deployment/running-bots-in-production), [scaling](https://docs.pipecat.ai/pipecat-cloud/fundamentals/scaling) | Search summaries of the official pages |

Conclusion: both keep a whole call in one place and scale by adding places. Neither spreads one call across tiers.

## 6. Queue latency on audio

Spec #405 had to raise `execution.realtime.playback_lead_ms` to 250 ms for the SQS examples to absorb broker jitter (`docs/specs/405-livekit-realtime-voice/design.md:124`). The in-process transport removes that hop.
