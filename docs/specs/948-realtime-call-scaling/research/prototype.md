# Prototype: call starts on a broker queue, audio inside the runner

> A throwaway spike for option D in [findings.md](findings.md). The scripts are not kept in the repository.

## What it does

- Two runner processes read the same broker. A third starts later, before the second group of calls.
- The driver sends 4 text runs (4 s each) and 18 calls: 12, then 6. Each call start is sent **twice**, as LiveKit's two webhooks would.
- The runner that takes a start claims the call in Valkey (`SET NX`), opens the edge, and serves 40 audio frames (4 s) on its own in-process queue.

**Real:** the `nats` and `kafka` transports against local servers, `ConsumerLoop`, `IntegrationProducer`,
`RealtimeAgentRunner`, `RealtimeConnectionPool`, `ResponseHandler`, all unmodified. **Fake:** the model (echoes audio), the
text agent (sleeps), and the edge.

## Results

One run each.

| Broker | Owner record | Call-start queue | Calls answered | Answered twice | Slowest pickup | Worst audio delay |
|---|---|---|---|---|---|---|
| NATS | Yes | Shared with text | 18 / 18 | 0 | 4,417 ms | 137 ms |
| NATS | **No** | Shared with text | 18 / 18 | **18** | 4,169 ms | 93 ms |
| NATS | Yes | **Its own** | 18 / 18 | 0 | 866 ms | 119 ms |
| Kafka | Yes | Shared with text | 18 / 18 | 0 | 4,340 ms | 8 ms |
| Kafka | Yes | **Its own** | 18 / 18 | 0 | **18 ms** | 10 ms |

With one runner killed (`SIGKILL`) during its calls, on NATS:

| Call-start queue | Calls answered | Calls lost |
|---|---|---|
| Shared with text | 16 / 18 | The 6 calls on the killed runner; 2 more were never picked up during the run |
| **Its own** | 18 / 18 | The 6 calls on the killed runner |

## What it shows

- **Audio never reached the broker.** Each run put 40 messages on it (4 text, 36 starts) while 400 to 1,363 audio frames were played.
- **Calls spread over the runners,** and the third runner took new calls in every run.
- **The owner record is required.** Without it every call was answered twice.
- **Call starts need their own queue.** On the shared one, a start waits behind a slow text run, about as long as that run lasts.
  The two calls not picked up are consistent with a text run the killed runner still held: its partition stays blocked until `ack_wait` (300 s by default).
- **A crash loses only that runner's calls.** Other calls went on, and new ones were answered.

## What it does not show

- A real model, a real LiveKit room, WebRTC or real network delay.
- SQS, Pub/Sub or Service Bus.
- Which agent a real LiveKit room keeps when two join: both would use the same identity, so the second probably replaces the first. The fake edge has no such rule.
- Clean shutdown, a capacity limit, or autoscaling.
- A kill on Kafka, where the group must rebalance first.
- NATS pickup is slower than Kafka here. The likely cause is that its consumer polls partitions in turn; this was not confirmed.
