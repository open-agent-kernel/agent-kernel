---
status: Accepted
date: 2026-12-30
issue: 948
source: "`docs/specs/948-realtime-call-scaling/design.md` (DD1)"
applies_to: "`ak-py/src/agentkernel/realtime/`, `ak-py/src/agentkernel/integration/adapter/lifecycle.py`, a new realtime edge, or a change to how realtime deployments scale"
---

# One process owns a whole realtime call, and only its start may cross a broker

## Context

A realtime call is two open sockets: one to the caller and one to the model. A socket cannot move between processes, and no queue transport keeps a session on one replica through a restart or a scaling event.

## Decision

- The edge, the voice queues, the model connection and the reply delivery of a call run in one process.
- Audio stays in that process's memory. A broker carries only the start of a call.
- A lease in shared storage decides which process owns a call.
- Realtime scales by adding processes. A running call never moves.

## Rejected

- Audio on the broker, routed to the owner: every process needs an address on every transport, and each audio chunk takes an extra network hop.
- Relying on the transport to keep a session on one replica: none does.

## Consequences

- A new realtime edge starts through the shared lifecycle handler, so it takes the lease. It ends itself when it finds no caller.
- A platform whose audio arrives at a web process needs its own routing to the owner.
- A crash ends the calls of that process only.
- Queue depth says nothing about realtime load, so it must not drive scaling.
