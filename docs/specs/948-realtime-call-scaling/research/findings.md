# Realtime voice: where a call should live

> Research for #948 and #1100. It holds findings, not requirements: the decisions are in [design.md](../design.md).
> Code references are to `develop` at `2835ef66a`; paths are under `ak-py/src/agentkernel/` unless they start at the repository root.
> Each finding says whether it was **measured** or **read** from the code. The prototype is in [prototype.md](prototype.md). The measurement scripts are not kept in the repository.

## Summary

- A live call is two open sockets (caller and model). Both live in one process's memory, so a queue cannot move, share or retry a call.
- Voice is limited to one replica because both sockets are process-local. Sending audio over a shared queue makes it worse: any replica can take the next piece.
- **Proposed direction:** put the *start of a call* on a broker queue, and keep the *audio* inside the runner that takes the call.
  - More runners take more calls, and the agent stays out of the web tier.
  - Each broker refuses work differently, so each needs its own handling and test. Kafka needs the most.
- The prototype did this on NATS and Kafka. It also showed that call starts need **their own queue** and **one owner per call**.
- Calls should run in a **voice worker**, a process apart from text runners, except in a single-process `in_memory` deployment.
- Memory across chat and calls is a separate problem and is not covered here.

## How text and voice differ

| | Text run | Live call |
|---|---|---|
| Unit of work | One message | One conversation, minutes long |
| Who can take the next message | Any runner: the session is loaded from the store | Only the runner holding the model connection |
| Retry later | Useful | Useless: late audio has no value |
| Scaling | More runners empty the queue faster | More runners take more *new* calls; a running call never moves |

## Problems in the code today

| # | Problem | Evidence | Tracked by |
|---|---|---|---|
| 1 | Audio goes through the shared broker, and nothing drops audio that is too old | Read: `integration/livekit/adapter.py:363-389`; no age check in `realtime/` | #1100, #948 |
| 2 | Only one replica works, and nothing enforces it. The Helm chart defaults both tiers to 2 replicas and accepts `realtime` | Read: `realtime/pool.py:134`, `integration/adapter/registry.py:9`, `ak-deployment/ak-k8s/chart/values.yaml:148,171`; the limit is documented in `docs/docs/integrations/livekit.md:129` | #948 |
| 3 | Opening a call holds a consumer thread for up to 15 s, so calls that start together freeze running ones | Measured, see below; `realtime/pool.py:94,336` | None found |
| 4 | `realtime` is a mode for the whole deployment, though the other modes only say how a reply travels | Read: `pipeline/agent_runner.py:267`, `pipeline/io_handler.py:136` | #1100 |
| 5 | A restart or scale-down cuts live calls. If only the runner restarts, the edge stays in the room and later audio opens a new model session, blank for OpenAI | Read: `integration/adapter/lifecycle.py:211`, `realtime/pool.py:407` | #948 |
| 6 | An OpenAI or Pydantic AI call does not load the earlier conversation or save the new one, so a reconnect starts blank. ADK does both | Measured with two calls on one session id | None found |
| 7 | When the model session fails, a LiveKit caller gets a chat message only, and hears silence | Read: `integration/livekit/adapter.py:426-431` | None found |
| 8 | No voice metrics (reply delay, dropped audio, active calls); tracing gives one span per call | Read: `trace/base.py`, `TracedRealtimeRunner` | None found |
| 9 | No end-to-end voice test | Read: `e2e/` | #963, #964 |

Limits to decide on, not defects: guardrails do not check caller audio or streamed replies; the model hears a room as one
speaker; tools that need approval do not work in a call; a crashed process loses its calls.

## Measurements

Framework code was real; the model, the text agent and the edge were fakes. Single runs on one machine, so read them as
orders of magnitude.

**Text and voice on the same consumer threads** (5 threads, 4 s text runs; run on the unmerged #1100 implementation):

| Text runs at once | Worst voice delay |
|---|---|
| 4 | 1 ms |
| 5 | 3,801 ms |

**Voice on its own in-process queue and threads** (`develop`, 5 text runs busy, 5 live calls, 1 s connect):

| Voice threads | New calls at once | Worst delay in running calls |
|---|---|---|
| 5 | 4 | 8 ms |
| 5 | 5 | 1,055 ms |
| 5 | 10 | 2,088 ms |
| 20 | 10 | 117 ms |

So a separate queue removes the text problem, but opening a call must also stop holding a thread.

**A slow audio hook does the same**, because each piece of audio waits for its pre-hook (`realtime/connection.py:490-511`). With a 0.3 s hook in 5 calls,
other calls were delayed by 1,514 ms at worst on 5 threads and 17 ms on 20.

**Two runners on one shared queue** (two real pools, one call): the call opened 2 model sessions, its audio was split 26/14, and one session was still open after the call ended.

**Live calls in one process** (20 voice threads): 53 ms worst at 20 calls. At 40 calls, 209 and 271 ms in two runs, and
765 ms with 10 output threads instead of 2. More threads do not help; more processes do.

**Remembered message ids in the in-memory queue** (20 calls after 5 minutes, one queue). The queue keeps each message id for 300 s and scans all of them on every send (`pipeline/transport/in_memory.py`, `_prune_dedup`):

| Messages per call and second | Ids kept for 300 s | Ids not kept |
|---|---|---|
| 10 | median 3 ms, worst 27 ms | median 4 ms, worst 12 ms |
| 20 | median 1,504 ms, worst 3,285 ms; 525 of 2,400 delivered | median 3 ms, worst 13 ms |

At 20 per second the scan uses a whole CPU core and the queue cannot keep up. A voice queue inside one process needs no such memory, because nothing sends a message twice.

## Options compared

| Option | Works with any broker | Voice scales | Main cost |
|---|---|---|---|
| A. Audio on the shared broker (today) | Yes | No | None, but one replica |
| B. Audio on the broker, routed to the owner | Needs work per broker | Yes | An address per runner and per edge process, on every transport |
| C. Whole call in the web process that got the webhook | Voice does not use it | Yes | The agent leaves the runner tier; broker deployments must change |
| **D. Call start on a broker queue, audio inside the runner** | Tried on NATS and Kafka; each needs its own refusal handling | **Yes** | A start queue in every chart and module; Google Meet needs its own path |

D is proposed for broker deployments. C is the smaller first step, and is what a single-process `in_memory` deployment does already; but it runs the agent in the
web tier, which #1070 removes. Both need the same owner record, shutdown and call limit, so that work is shared. LiveKit's own agent framework has the same shape: a server accepts a job, then handles that whole call.

```mermaid
flowchart LR
    P[Platform webhook] --> W[Web process]
    W -- "start call: 1 message" --> Q[(Call-start queue)]
    Q --> R
    subgraph R[Voice worker that takes the call]
        E[Edge] <--> L[In-process voice queue] <--> M[Realtime pool]
    end
    C((Caller)) <-- audio --> E
    M <-- audio --> X((Model))
```

### Per platform

| Platform | Fits D? | Why |
|---|---|---|
| LiveKit | Yes | The edge dials out and joins the room, so any runner can do it |
| WhatsApp calling (#1009) | Likely, not tested | The message must carry the call offer, which the open PR keeps in process memory; the runner needs WebRTC network access |
| Google Meet through Attendee (#1035) | Not directly | Attendee opens the audio socket to a public URL, so it reaches a web process |

## What D needs

- **A queue for call starts, apart from text.** On a shared queue a call waited more than 4 s behind a text run ([prototype.md](prototype.md)).
- **One owner per call.** LiveKit's `room_started` and `participant_joined` both start an edge (`integration/livekit/adapter.py:710`). Without an owner record every call was answered twice.
- **A voice worker process,** so text load, text releases and queue-depth scaling do not touch calls.
- **An in-process voice queue with its own threads,** and a connect and audio hooks that hold none of them. `InMemoryTransport` queues are shared by the whole process
  (`pipeline/transport/in_memory.py:181`), so the voice queues need their own.
- **A clean shutdown:** stop taking calls, let running ones finish, then exit.
- **A capacity limit, per transport.** On Kafka, a full runner that stopped fetching kept its partitions: an idle runner got only 8 of 20 starts in 40 s, and all 20 once the full one left the group (measured).
  SQS does nothing on `nack`, so a refused start waits for the visibility timeout (read). `in_memory` has no other runner, so the webhook must answer 503.
- **Autoscaling on active calls.** The call-start queue is empty as soon as calls are picked up, so queue depth says nothing about load.

## Failure cases the design must cover

Reasoned from the code, not run:

- A runner crashes after claiming a call but before acking: the redelivered start meets the dead owner's record and is lost if it is acked. An unconfirmed owner must mean "retry later".
- An owner crashes during a call: the caller stays in the room, and nothing starts the call again.
- A caller rejoins while the old owner is ending: the start must wait, not be dropped.
- The owner record is released before the session is saved: the next runner loads an old session.
- A start arrives late: it needs a maximum age.
- The deduplication key must be the webhook's event id. A room name would block a real rejoin.
- Queue-depth autoscaling can remove a runner that has live calls.

## Proposed order

Written before the design, which keeps `realtime` mode and leaves step 6 out.

1. Agree the direction, together with #1070, and record the decision. Limit voice to one replica in Helm and Terraform.
2. Local end-to-end test with a fake model (#963, first part of #964), before the structure changes.
3. #1100: voice worker with its own in-process queues; connect and hooks hold no shared thread; `realtime` mode removed.
4. #948, first half: owner record, clean shutdown, call limit, two-worker test. Lift the replica limit for `in_memory`.
5. #948, second half: call-start queue for broker deployments, one transport at a time.
6. Voice adapters keep history, and caller identity before connect. This does not depend on steps 3 to 5.
7. Later: a hook for failed and ended calls, call metrics, a scheduled test with a real model.

#1056 (video) should not need a queue of its own if audio and frames stay in one process. That is not tested.

## Open questions

- How long may the owner record outlive a crashed runner?
- How do WhatsApp `terminate` events and Meet chat events reach the process that owns the call? LiveKit and WhatsApp edges also end by themselves.
- Should Google Meet use option C, or a worker address in its media URL?
