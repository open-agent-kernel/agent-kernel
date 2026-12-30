# #948: Run voice calls on many servers

- **Issues:** #948
- **Status:** Approved
- **Readers:** the maintainer who approves it, then the agent that writes `spec.md` from it.

Today, live voice calls work only when one copy of the app handles all of them. After this change you can run many copies, and the platform adds or removes copies as calls come and go. The idea: **one copy takes a whole call and keeps it until it ends.**

It works like a call centre. A new call rings in a shared line. A free agent picks it up and stays on it. More calls need more agents, and a call is never cut in half between two of them.

```mermaid
flowchart LR
    P[LiveKit: a call started] --> W[Web process]
    W -- "1. one small start message" --> Q[(Call-start queue)]
    Q -- "2. a free runner takes it" --> R
    subgraph R[Runner: owns the whole call]
        E[Caller connection] <-- audio in memory --> M[Model connection]
    end
    R -. "3. writes its name on the call" .-> L[(Shared store)]
```

**Words used here**

| Word | Meaning |
|---|---|
| Web process | Receives web requests and webhooks. It is `IOHandler` today, and `RESTGateway` after #1070. |
| Runner | One running copy of the Agent Runner: one ECS task or one Kubernetes pod. |
| Edge | The connection between a runner and the caller, for example a LiveKit room. |
| Broker | A queue outside our process: SQS, Kafka, NATS, Service Bus or Pub/Sub. |
| Lease | A note in shared storage: "runner A owns this call". It expires if runner A dies. |

## How it works

### One call, from start to end

1. A caller joins. LiveKit sends a webhook to the web process.
2. The web process checks the webhook and puts one small start message on the call-start queue. It then answers "OK".
3. A runner with a free place takes the message.
4. The runner takes the lease: it writes "this call is mine" in the shared store. If another runner already has the call, this one does not open it.
5. The runner opens both connections, one to the caller and one to the model. From here on, all audio stays inside this runner.
6. During the call, the runner renews the lease every 5 seconds.
7. The caller leaves. The runner closes both connections, saves the session, gives back the lease and has a free place again.

Without a broker (`in_memory`), there is no start queue and no separate runner. The web process that gets the webhook does steps 3 to 7 itself.

### Where each thing is kept

| Thing | Where | Who can see it |
|---|---|---|
| Limit of calls per runner (`max_calls`, 20) | Settings: `execution.realtime.max_calls` | Every runner has the same limit |
| Calls a runner has now | The runner's own memory: its `CallHost` keeps a list of its live calls | Only that runner. It reports the number for scaling |
| Who owns a call (the lease) | Shared store: Redis, Valkey or DynamoDB | All runners |
| A call nobody has taken yet | Call-start queue | All runners |
| Audio of a call | The runner's own memory | Only that runner |
| The session | Session store, saved when the call ends | All runners |

No central counter says how many calls each runner has, and none is needed. Each runner knows its own number, and it asks for a new call only when it has a free place.

### When runners fill up

An example with a limit of 20:

| Moment | Runner A | Runner B | What happens |
|---|---|---|---|
| Normal | 12 calls | 9 calls | Both ask for calls. Either one can get the next call |
| A is full | 20 calls | 13 calls | A stops asking. Every new call goes to B |
| Average passes 14 | 20 calls | 13 calls | The average is 16.5, so the platform starts runner C |
| All are full | 20 calls | 20 calls | New calls wait in the queue. After 60 seconds a start is too old and is dropped |
| A call ends on A | 19 calls | 20 calls | A asks for calls again |

The platform starts a new runner at 14 calls, not at 20, because a new runner needs time to start. The 6 free places on each runner cover that time.

Without a broker, a full process answers the webhook with 503, because it has no queue to leave the call in.

### Threads inside one runner

| Work | Threads | Setting |
|---|---|---|
| Text requests | 5, as today | `execution.queues.input.no_of_consumers` |
| Audio from callers | 20, one for each possible call | Follows `max_calls` |
| Audio back to callers | 2 | Fixed |

A thread is not tied to one call. There are enough of them that a slow call never holds up another one. Text and voice never share a thread.

### When a runner stops or crashes

| Case | What happens to its calls |
|---|---|
| Planned stop, with a drain time | It takes no new calls. Its live calls go on until they end or the time is up |
| Planned stop, with the default of 0 | They end at once, as today |
| Crash | They end. The leases expire within 15 seconds. A caller who joins again gets a new call on another runner |
| Removed by AWS while busy | AWS waits while the runner is protected (DD12) |

## Motivation

The issue describes the problem. The code shows why it happens. Paths are under `ak-py/src/agentkernel/`.

- **A call is split between runners.** The caller connection and the model connection each live in the memory of one process (`integration/adapter/registry.py:9`, `realtime/pool.py:134`), but the audio goes through a shared queue. With two runners, one call opened two model sessions and its audio was split 26/14 (`research/findings.md`).
- **One call can start twice.** LiveKit sends two webhooks for one call, and both start an edge (`integration/livekit/adapter.py:710`).
- **Calls slow each other down.** 5 calls connecting at once froze the other calls for about 1 s. An in-memory queue with 20 busy calls fell more than 1 s behind after 5 minutes (`research/findings.md`).
- **The platform removes busy runners.** Autoscaling looks at queue length. A voice queue is almost empty during calls, so a busy runner looks idle (`research/scaling-signals.md`).
- **A restart cuts every live call** (`integration/adapter/lifecycle.py`, `_stop_all`).

A prototype of the new design answered 18 of 18 calls on NATS and on Kafka, with a fake model (`research/prototype.md`).

## Design decisions

### Who owns a call

- **DD1: One process owns a whole call.**
  - Chosen: the edge, the audio, the model connection and the replies stay in one process. New runners take new calls.
  - Rejected: sending audio through a broker (each piece of audio must then find the right runner, and takes a detour).
  - Why: a call is two open connections, and an open connection cannot move to another process. No broker keeps a call on one runner either (`research/affinity-and-prior-art.md`).
  - ADR: `docs/adr/948-realtime-call-in-one-process.md`.
- **DD2: With a broker, the runner owns the call.**
  - Chosen: the web process only checks the webhook and sends a start message.
  - Rejected: the web process owns the call (it would then run agents, which is the runner's job).
- **DD3: Start messages have their own queue.**
  - Chosen: a new `execution.realtime.queue` setting, in the same form as the other queue settings.
  - Rejected: the text queue (a call waited more than 4 s behind a text request).
- **DD4: A lease stops two runners from taking one call.**
  - Chosen: a runner takes the lease before it opens the edge, renews it during the call and gives it back at the end.
  - Rejected: dropping repeated start messages (LiveKit's two webhooks are different messages).
- **DD5: A start that finds the call taken waits for a short time.**
  - Chosen: it takes the call if the lease becomes free within 60 s.
  - Rejected: dropping it (a caller who joins again just after a crash would get no answer).
- **DD6: Leases use storage that is already set up.**
  - Chosen: the session store if it is Redis, Valkey or DynamoDB; if not, a Redis or Valkey response store.
  - Rejected: a separate lease setting (one more thing to configure for the same database).

### Keeping calls smooth

- **DD7: Each call can have its own thread.**
  - Chosen: a process has as many voice threads as it can hold calls, so a slow call delays only itself. Text keeps its own threads.
  - Rejected: rewriting connect and hooks to need no threads (a much larger change for the same result).
- **DD8: A process has a call limit.**
  - Chosen: `max_calls`, 20 by default. A full runner stops asking for calls until one ends.
  - Rejected: taking a start and then refusing it (Kafka and SQS would hold it back from free runners).
  - Why 20: the worst delay was 53 ms at 20 calls and over 200 ms at 40. This was one machine with a fake model, so a real test must confirm it (D16).

### Adding and removing runners

- **DD9: A stopping process can let its calls finish.**
  - Chosen: it takes no new calls and waits up to `drain_timeout_seconds`. The default is 0, which ends calls at once, as today.
  - Rejected: a longer default (the platform would kill the process before it closed its calls).
- **DD10: The number of live calls decides the number of runners.**
  - Chosen: add runners when they are 70% full, which is 14 of 20 calls. 40 calls then need 3 runners.
  - Rejected: queue length (it grows only when everyone is already full).
  - Rejected: CPU (it does not show how many calls still fit).
- **DD11: Each platform reads that number through a small adapter.**
  - Chosen: `http` for Kubernetes and `ecs` for AWS are built in. Users can add their own.
  - Rejected: AWS or Kubernetes code inside the call code (the pipeline must not name a cloud).
- **DD12: On AWS, a runner with calls asks not to be stopped.**
  - Chosen: it asks ECS for 2 hours of protection and renews it during calls. If ECS refuses, it takes new calls only while at least 1 hour is left. Calls of up to 1 hour are then never cut.
  - Rejected: only waiting at shutdown (AWS Fargate allows 2 minutes at most).
  - Rejected: short protection, renewed often (in our test, ECS refused the renewals and cut the calls).
  - Cost: a deployment can wait up to 2 hours for old runners.
  - Why: `research/fargate-protection-test/README.md`.

### Scope of the change

- **DD13: `execution.mode: realtime` stays.**
  - Why: scaling works without removing it. #1100 can remove it later.
- **DD14: The code is written after #1070.**
  - Why: both change the web process and how the runner starts.
- **DD15: Voice on a broker needs new settings, and does not start without them.**
  - Chosen: the startup error says what to add.
  - Rejected: keeping the old way as well (it cannot scale, and two ways are harder to maintain).

## Requirements

The issue has no numbered requirements yet, so these IDs are proposed for it.

### Holding calls

- One class, `CallHost`, holds all live calls of a process. It runs in the runner, or in the web process when there is no broker. (R1)
- Audio never enters a broker or the text queues. A2A and MCP requests keep their current path. (R1)
- A call never waits for another call's connect, session load or audio hook. A voice queue does not get slower as calls go on. (R2)
- An edge ends itself when it finds no caller. This becomes a written rule for every edge. (R3)

### Starting calls

- The web process says "OK" to a webhook only when the start is safe: the broker has it, or this process has it. Otherwise it answers 503. (R4)
- A start message names the platform, the session, the event and the time. It can carry extra platform data, which WhatsApp calls will need. (R4)
- `AgentRunner.run()` is told which voice platforms it serves. (R5)
- A start older than 60 s is dropped with a warning. A start that a runner cannot serve goes back to the queue for another runner. (R6)

### Leases

- `LeaseStore` is the interface. Redis, Valkey, DynamoDB and in-memory versions are built in, and a user's own session store can provide one. All pass one shared test suite. (R7)
- Voice on a broker does not start without a shared lease store. (R7)
- A lease lasts 15 s and is renewed every 5 s. If the store fails for a moment, calls go on. If another process has the lease, the call ends. (R8)
- The lease is given back only after the session is saved, so the next call starts from the latest one. If saving hangs, the wait has a time limit. (R8)

### Limits, shutdown and scaling

- A process never holds more than `max_calls` calls. (R9)
- While it stops, a process keeps its live calls working and leaves new ones to others. It exits when its last call ends or the time is up. (R10)
- Each process reports its live calls. A failing report never harms a call. (R14)
- On Kafka, a runner that has no share of the start queue says so in its log. (R15)

### Configuration

- Reused: the existing queue settings model, the session store and the response store.
- New, in `execution.realtime`:

| Setting | Default | Why we need it |
|---|---|---|
| `queue` | none | The address of the start queue. Only for a broker. |
| `max_calls` | 20 | It depends on the size of the machine. |
| `drain_timeout_seconds` | 0 | Only the deployment knows how long it may wait. |
| `load_reporter` | none | `http`, `ecs` or your own class. The Helm chart and the ECS module set it. |

### Deployment

- **Kubernetes (Helm):** voice with and without a broker, with an example of each. KEDA scales on live calls and keeps at least 1 pod. (R11)
- **AWS (ECS):** the module creates the start queue, scales on live calls, keeps at least 1 task and gives the needed permissions. (R12)
- **Azure:** the module creates the start queue and runs a fixed number of runners. (R12)
- **Google Cloud Run:** still refuses voice on a broker. (R12)
- **Examples and docs:** the Kafka, NATS and SQS voice examples use the new setup, and the "one replica only" notes go. (R13)

## What users will notice

- Voice on a broker needs three things: a start queue, a shared lease store, and `AgentRunner.run(adapters=[...])`.
- With a broker, the runner now connects to LiveKit, so it needs the LiveKit keys and network access.
- A process takes 20 calls at most by default. Today there is no limit.

## Definition of done

The issue has no list yet, so this one is proposed for it.

- [ ] **D1:** A test sends both LiveKit start webhooks to two processes, and one edge serves the call.
- [ ] **D2:** Tests show a waiting start takes the call after the first edge found an empty room, and after its owner died.
- [ ] **D3:** All four lease stores pass the shared test suite.
- [ ] **D4:** A test shows no voice message in the text queues during a call, with and without a broker.
- [ ] **D5:** 10 new calls that each take 1 s to connect delay 5 live calls by less than 250 ms.
- [ ] **D6:** Two runners with room for 2 calls each answer 4 calls, 2 on each. It passes on real NATS and Kafka, and once by hand on real SQS.
- [ ] **D7:** Tests show a live call finishes while its process stops, new starts are refused, and the time limit ends what is left. With 0, calls end at once.
- [ ] **D8:** A test shows the next call loads the session that the last call saved in another process.
- [ ] **D9:** Startup fails with a clear error for a missing start queue, shared lease store or adapter.
- [ ] **D10:** A start message is sent and received on all six queue types, with no output queue set.
- [ ] **D11:** A test shows the reported number follows calls, and a failing reporter leaves calls running.
- [ ] **D12:** Tests with a fake ECS show protection on with the first call and off after the last. After a refusal, new calls are taken only while 1 hour is left.
- [ ] **D13:** A run on AWS Fargate shows runners are added as calls grow, removing runners never cuts a call of up to 1 hour, and a deployment finishes while calls go on.
- [ ] **D14:** A run on Kubernetes with KEDA shows runners are added as calls grow, and that removing runners and deploying never cut a call shorter than the drain time.
- [ ] **D15:** Both Helm examples render, and `terraform validate` passes for ECS and Azure.
- [ ] **D16:** With real LiveKit and a real model, two runners serve two calls, with and without a broker. A restart lets a live call finish. One runner holds 20 calls, or the default changes to what it can hold.
- [ ] **D17:** A test shows a voice queue keeps no message ids after sending, so it does not slow down.
- [ ] **Standard items:** tests; `make lint-check-all`; docs; dev skills; bundled skills; changelog; example; migration note

## Non-goals

- Moving a live call to another process. If a process crashes, its calls end, and a caller who joins again gets a new one.
- Removing `realtime` mode, or text and voice in one process (#1100).
- Sharing one conversation between a chat and a call.
- Google Meet (#1035). Its audio arrives at the web process, so it needs another way in.
- Automatic scaling of voice on Azure.
- Testing Service Bus and Pub/Sub voice on real servers. The docs will say so.
- The planned end-to-end voice tests (#963, #964).

## Open questions

None.
