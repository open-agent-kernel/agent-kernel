# #948: Run voice calls on many servers, implementation spec

- **Issues:** #948
- **Follows:** `design.md`, approved 2026-12-31
- **Readers:** the agent that implements it, then a maintainer spot-checking.

A new class, `CallHost`, owns every live voice call of one process: the edge, two private in-memory voice queues, the model connections, the lease and the load report. On `in_memory` the web process hosts it. On a broker the Agent Runner hosts it, and the web process sends it one start message per call through a queue of its own.

**Base.** The code is written on `develop` after #1070 merges (DD14). This spec uses #1070's names. Line numbers are from `develop` at `2835ef66a`, so find the code by symbol if they moved.

| On `develop` today | After #1070, used here |
|---|---|
| `pipeline/io_handler.py`, `IOHandler` | `pipeline/rest_gateway.py`, `RESTGateway` |
| `ak-py/tests/test_pipeline_io_handler.py` | `ak-py/tests/test_pipeline_rest_gateway.py` |
| Helm `ioHandler`, `deployment-io.yaml`, `hpa-io.yaml` | `restGateway`, `deployment-rest-gateway.yaml`, `hpa-rest-gateway.yaml` |
| ECS and Azure `queue_mode.tf`, `var.queue_mode` | `queues.tf`; the variable is gone and the queues always exist |

Paths without a root are under `ak-py/src/agentkernel/`.

## Design

### New and changed files

```
core/session/base.py            LeaseStore (ABC), SessionStore.get_lease_store()
core/session/in_memory.py       InMemoryLeaseStore
core/session/redis_like.py      RedisLikeLeaseStore
core/session/redis.py, valkey.py, dynamodb.py   get_lease_store(); DynamoDBLeaseStore
core/session/testing.py         LeaseStoreContract (new)
realtime/call_start.py          CallStart, CallStartQueue, CallStartConsumer (new)
realtime/call_host.py           CallHost (new)
realtime/lease.py               LeaseStoreFactory (new)
realtime/load/__init__.py       lazy exports (new)
realtime/load/base.py           CallLoad, CallLoadReporter (ABC) (new)
realtime/load/factory.py        CallLoadReporterFactory (new)
realtime/load/http.py           HttpCallLoadReporter (new)
realtime/load/ecs.py            EcsCallLoadReporter (new)
integration/adapter/edge_runner.py   EdgeRunner, moved from lifecycle.py (new)
```

Rules for all of them:

1. Every component is a class. This change adds no module-level function.
2. `core/` imports nothing from `realtime/`. `pipeline/` imports `realtime/` and `integration/` inside methods only, as it does today.
3. Only `CallHost.from_config`, `CallStartQueue.from_config` and the two factories read `AKConfig`. Other new classes take constructor arguments.
4. New exports: `CallHost`, `CallStart`, `CallStartQueue`, `LeaseStoreFactory` in `realtime/__init__.py`, and `CallLoad`, `CallLoadReporter`, `CallLoadReporterFactory` in `realtime/load/__init__.py`, all lazy.

### Lease store

In `core/session/base.py`, beside `WSConnectionStore`:

```python
class LeaseStore(ABC):
    @property
    def shared(self) -> bool: ...                 # True unless overridden: other processes see the lease
    @abstractmethod
    def acquire(self, key: str, owner: str, ttl_seconds: float) -> bool: ...
    @abstractmethod
    def release(self, key: str, owner: str) -> None: ...

class SessionStore(ABC):
    def get_lease_store(self) -> LeaseStore | None: ...   # default: None
```

1. `acquire` is one atomic step. It succeeds when the key is free, has expired, or already belongs to `owner`, and then sets the expiry to now + `ttl_seconds`. It returns `False` when another owner holds the key. Renewing is calling `acquire` again.
2. `release` deletes the key only when `owner` holds it. Otherwise it does nothing.
3. Both raise the backend's own exception when the backend cannot be reached.
4. Both are safe to call from any thread.

| Class | How |
|---|---|
| `InMemoryLeaseStore` | Class-level dict `key -> (owner, expiry)` under a class-level lock, `time.monotonic()`. `shared` is `False`. `reset()` classmethod for tests. |
| `RedisLikeLeaseStore(driver)` | Two Lua scripts through `driver.client.eval(script, 1, driver.key(key), ...)`, below. |
| `DynamoDBLeaseStore(driver)` | Conditional writes through `driver.table`, below. |

Redis and Valkey scripts, as class constants:

```lua
-- ACQUIRE_SCRIPT: KEYS[1]=key ARGV[1]=owner ARGV[2]=ttl in ms
local owner = redis.call('GET', KEYS[1])
if owner == false or owner == ARGV[1] then
  redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2])
  return 1
end
return 0
-- RELEASE_SCRIPT: KEYS[1]=key ARGV[1]=owner
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
```

DynamoDB uses the session table, so no new table is needed:

- Key: `session_id = "ak:call_lease:<key>"`, `key = "lease"`. No session has this id, so a session load never returns it.
- `acquire`: `put_item` with `owner`, `lease_until` (epoch milliseconds, an `int`) and `expiry_time` (epoch seconds, the lease end plus 3600, for the table's cleanup). `ConditionExpression`: `attribute_not_exists(session_id) OR lease_until < :now OR #owner = :owner`, with `#owner` mapped to `owner`.
- `release`: `delete_item` with `ConditionExpression` `#owner = :owner`.
- `botocore.exceptions.ClientError` with code `ConditionalCheckFailedException` means `False` in `acquire` and "nothing to do" in `release`. Every other error is raised.
- The expiry compares clocks of different machines. The class docstring says that they must agree to within a few seconds.

`get_lease_store()` per session store:

| Session store | Returns |
|---|---|
| `in_memory` | `InMemoryLeaseStore()` |
| `redis`, `valkey` | `RedisLikeLeaseStore` over the store's own driver class, with the session URL, prefix `ak:call_lease:`, `ttl=0`, `decode_responses=True` |
| `dynamodb` | `DynamoDBLeaseStore` over a `DynamoDBDriver` for `session.dynamodb.table_name`, `partition_key="session_id"`, `sort_key="key"`, `ttl=0` |
| `cosmosdb`, `firestore` | `None`, from the base class |
| Bring-your-own | `None` until the class overrides the method |

`realtime/lease.py`:

```python
class LeaseStoreFactory:
    @staticmethod
    def create() -> LeaseStore: ...
```

1. The store of `SessionStoreBuilder.build().get_lease_store()`, if it exists and is `shared`.
2. Otherwise a `RedisLikeLeaseStore` over `execution.response_store`, when its `type` is `redis` or `valkey` and that sub-block is set. The driver imports are wrapped in `require_extra("redis", "execution.response_store.type: redis")` and the `valkey` equivalent.
3. Otherwise the session store's own lease store, or `InMemoryLeaseStore()` when it has none.

The bring-your-own branch is the user's `SessionStore` subclass (a dotted path in `session.type`), so the factory needs no type of its own.

### Call start

`realtime/call_start.py`:

```python
class CallStart(BaseModel):
    integration: str                 # the lifecycle adapter's name
    session_id: str
    event_id: str | None = None      # the platform's id for this event
    received_at: float = Field(default_factory=time.time)   # epoch seconds, set by the web process
    data: dict[str, str] = Field(default_factory=dict)      # extra platform data for the edge
    attempt: int = 0                 # raised by one each time a process gives the start back

class CallStartQueue:
    def __init__(self, transport: QueueTransport, max_receive_count: int): ...
    @classmethod
    def from_config(cls) -> "CallStartQueue": ...
    def send(self, start: CallStart) -> None: ...
    def give_back(self, start: CallStart) -> None: ...      # sends a copy with attempt + 1

class CallStartConsumer:
    def __init__(self, queue: CallStartQueue, host: "CallHost"): ...
    def run(self) -> None: ...
```

`CallStartQueue.send` puts one message on `QueueName.INPUT` of its transport:

- body: `start.model_dump_json()`; `group_id`: the session id; attributes: `{ATTR_INTEGRATION: start.integration}`
- `dedup_id`: `<integration>:<event_id>:<attempt>`. Without an event id, a new `uuid4` takes its place.

`CallStartQueue.from_config` builds the transport with `QueueTransportFactory.create(queues_config=execution.realtime.queue, config_path="execution.realtime.queue", input_only=True)` and takes `max_receive_count` from `execution.realtime.queue.input`. It raises `AKConfigError` when:

| Case | Message |
|---|---|
| No `queue` block | `voice calls on the <type> transport need a queue for call starts: set execution.realtime.queue (same fields as execution.queues; only its input side is used)` |
| `queue.type` is `in_memory` | `execution.realtime.queue.type in_memory cannot reach another process: use a broker, as execution.queues does` |
| Same `type` as `execution.queues` and the same address | `execution.realtime.queue must not share <field> with execution.queues: call starts and text requests would mix` |

The fields compared per type: `input.url` (sqs, servicebus); `kafka.input_topic` and `kafka.group_id`; `nats.input_stream` and `nats.input_subject_prefix`; `pubsub.input_topic` and `pubsub.input_subscription`; `type` itself for a dotted path. One equal field is enough to fail, because the config defaults are the text queue's own names. A shared Kafka group would also rebalance the text consumers each time a runner fills up.

`CallStartConsumer.run` repeats until the host stops:

1. `closed = host.wait_until_accepting()`. It blocks until the host can take a call, and returns `None` when the host is stopping, which ends `run`.
2. Run a `ConsumerLoop` with `num_consumers=1`, `batch_size=1`, `queue=QueueName.INPUT`, `thread_name_prefix="call-start"`, `stop_event=closed`, `exit_on_shutdown=False` and the queue's `max_receive_count`. It returns, and closes its consumer, once the host sets `closed`.

Its `process(message)`: parse the `CallStart`; call `host.submit(start)`; on `False`, call `queue.give_back(start)`. The loop then acknowledges the message. If `give_back` raises, the message is not acknowledged and the broker sends it again. Its `on_permanent_failure` logs an error with the message id and never raises.

`QueueTransportFactory.create` gains `input_only: bool = False`. With it, `sqs` and `servicebus` need only `input.url`, and the error names only that field. `SQSTransport` and `ServiceBusTransport` accept `output_url: str | None`; with `None` they have no entry for `QueueName.OUTPUT`, and Service Bus skips the check that both queues share a namespace. Kafka, NATS and Pub/Sub touch their output side only when it is used, so they do not change.

`KafkaTransportConsumer.fetch` logs once, at info, when `self._consumer.assignment()` has stayed empty for `UNASSIGNED_LOG_SECONDS = 30`: `No partition of <topic> is assigned to this consumer yet: other consumers hold them all; waiting for one`. The flag resets when a partition arrives. (R15)

### Call host

`realtime/call_host.py`:

```python
class CallHost:
    LEASE_SECONDS = 15.0
    RENEW_SECONDS = 5.0
    WATCH_SECONDS = 1.0             # how often waiting starts are tried
    MAX_START_AGE_SECONDS = 60.0
    REPORT_SECONDS = 30.0
    PAUSE_SECONDS = 60.0            # after the reporter refuses a call
    CLOSE_SECONDS = 35.0            # for stopping every edge and saving every session
    REPLY_THREADS = 2

    def __init__(self, adapters: list[EdgeLifecycleAdapter], lease_store: LeaseStore, *, max_calls: int,
                 drain_timeout_seconds: float, playback_lead_ms: int, max_receive_input: int, max_receive_output: int,
                 reporter: CallLoadReporter | None = None, start_queue: CallStartQueue | None = None,
                 chat_service: ChatService | None = None): ...
    @classmethod
    def from_config(cls, adapters: list[EdgeLifecycleAdapter]) -> "CallHost": ...   # also becomes current()
    @classmethod
    def current(cls) -> "CallHost | None": ...
    @classmethod
    def reset(cls) -> None: ...                       # tests only

    def submit(self, start: CallStart) -> bool: ...   # False: this process cannot take it
    def end(self, session_id: str) -> None: ...       # the platform's end webhook
    def load(self) -> CallLoad: ...
    def wait_until_accepting(self) -> threading.Event | None: ...
    def get_tasks(self) -> list[ThreadRunner.Task]: ...
```

**`from_config`** checks, in this order, and raises `AKConfigError`:

1. No adapters: `voice calls need at least one lifecycle adapter: pass AgentRunner.run(adapters=[LiveKitLifecycleAdapter()])` (on a broker), or `... mount EdgeLifecycleRESTRequestHandler in RESTGateway.run(handlers=[...])` (on `in_memory`).
2. Two adapters with one `name`: `two lifecycle adapters are named '<name>'`.
3. On a broker, `CallStartQueue.from_config()` with its own errors.
4. On a broker, a lease store that is not `shared`: `voice calls on a broker need a shared lease store: set session.type to redis, valkey or dynamodb, or execution.response_store.type to redis or valkey`.

It then logs two warnings when they apply:

- `in_memory`, a lease store that is not shared, and `session.type` other than `in_memory`: `call leases live in this process only: run one replica, or use redis, valkey or dynamodb`.
- A shared lease store and a `session.cache` block: `session.cache may give a call an old session when the last call ran in another process: remove session.cache for voice`.

**State.** One lock, `_lock` (a `threading.Condition`), guards:

- `_calls: dict[str, _Call]`: calls that hold a slot.
- `_waiting: dict[str, CallStart]`: starts whose lease another owner holds. They hold no slot.
- `_stopping: bool`, `_paused_until: float`, `_closed: threading.Event | None` (the event given to the start consumer).

`_Call` is a private dataclass: `start`, `runner: EdgeRunner | None`, `stop_requested`, `edge_done`, `released`, `dispatch_lock`, `lease_lock`. No I/O runs under `_lock`.

`_owner` is `f"{socket.gethostname()}:{uuid.uuid4()}"`, created with the host.

**`submit(start)`**, from any thread:

1. `integration` has no adapter here: log an error, return `True` (no other runner of this deployment has it either).
2. Older than `MAX_START_AGE_SECONDS`: log a warning, return `True`.
3. Under `_lock`: stopping or paused → `False`. A call for the session exists → if its edge is ending (`runner.adapter.ending` or `edge_done`), put the start in `_waiting`; return `True`. The session is in `_waiting` → replace the start, return `True`. `len(_calls) >= max_calls` → `False`. Otherwise add a `_Call`, which takes the slot.
4. `lease_store.acquire(session_id, _owner, LEASE_SECONDS)`. On `False`, or on an exception (logged), give the slot back, put the start in `_waiting`, return `True`.
5. Under `_report_lock`: `reporter.admit_call()`. On `False`: release the lease, give the slot back, set `_paused_until` to now + `PAUSE_SECONDS`, set `_closed`, return `False`. An exception is logged and counts as `True`.
6. Start the daemon thread `<integration>-<session_id>` on `_run_call`. When the host is now full, set `_closed`. Return `True`. It is set here and not in step 3, because a slot that is taken and given back at once must not make a Kafka consumer leave its group.

Giving a slot back notifies `_lock` and wakes the report thread.

**`_run_call(call)`**, on the call's own thread:

1. `edge = adapter.build_edge(event)`, then `edge.use_transport(self._transport)`, then `call.runner = EdgeRunner(edge)`.
2. Unless `call.stop_requested`, `call.runner.start()`, which blocks until the edge ends. An exception is logged.
3. Always `_finish(call)`:
   1. Set `edge_done`. Take `dispatch_lock` once, waiting at most 15 s, so that an input that is still connecting is done.
   2. `pool.end_session(session_id)`, then `pool.wait_for_close(session_id)`.
   3. Under `lease_lock`: set `released`, then `lease_store.release(session_id, _owner)`. An exception is logged; the lease then expires by itself.
   4. Remove the call under `_lock`, notify, wake the report thread.

**`end(session_id)`** drops a waiting start for the session, sets `stop_requested` on its call and calls `runner.stop()`. It does nothing for a session it does not hold.

**Voice queues.** `self._transport` is a `PrivateInMemoryTransport`, new in `pipeline/transport/in_memory.py`: a subclass of `InMemoryTransport` whose `__init__` sets `_queues` and `_queues_lock` on the instance, and passes `dedup_window=0.0` to the base class. With a window of 0 the queue forgets each id at the next send. (R2)

**Tasks.** `get_tasks()` returns these, each with `stop_all_on_failure=True, graceful=True`:

| Thread | Runs |
|---|---|
| `call-host` | `_drain`, below |
| `realtime-pool` | the pool's loop (`pool.start`) |
| `voice-input` | `ConsumerLoop` with `max_calls` threads over `QueueName.INPUT` of the private transport; `process=_process_voice`, `on_permanent_failure` of the `RealtimeAgentRunner` |
| `voice-replies` | `ConsumerLoop` with `REPLY_THREADS` threads over `QueueName.OUTPUT`; `ResponseHandler(transport=self._transport).process` and `.on_permanent_failure` |
| `call-watch` | `_watch`, below |
| `call-report` | only with a reporter |
| `call-start` | only with a start queue: `CallStartConsumer.run` |

All loops use `batch_size=1`, `exit_on_shutdown=False` and, except `call-start`, `stop_event=self._stopped`. A wrapper around each task except `call-host` sets `_abort` when the task raises, then raises again.

**`_process_voice(message)`**: find the call by `message.group_id`. With no call, drop the message at debug. Otherwise take `call.dispatch_lock`, drop the message if `edge_done`, else pass it to `RealtimeAgentRunner.process`.

**`_watch`**, every `WATCH_SECONDS` until `_stopped`:

1. Every `RENEW_SECONDS`, for each call: under its `lease_lock`, and unless `released`, `acquire` again. `False` → log an error and stop the edge. An exception → log a warning and skip the rest of this round, because the store is down for all of them.
2. For each waiting start: too old → drop it, log at info. Otherwise, when the host is not paused, has a free slot and has no call for the session, take the slot and go on from step 4 of `submit`. If that ends in `False`, give the start back to the queue, or drop it with a warning on `in_memory`.

**`_drain`**:

1. Wait for `ThreadRunner.shutdown_event`.
2. Under `_lock`: `_stopping = True`, take all waiting starts, set `_closed`, notify. Give the taken starts back to the queue when there is one.
3. Wait until there are no calls, `drain_timeout_seconds` have passed, or `_abort` is set.
4. Call `runner.stop()` for each remaining call and wait up to `CLOSE_SECONDS` for them to finish.
5. Set `_stopped`, so the pool and the loops end. The outer `ThreadRunner.run` then ends the process.

`wait_until_accepting()` waits on `_lock` until the host is not stopping, not paused and has a free slot. It then creates a new `_closed` event and returns it.

### Load reporters

`realtime/load/base.py`:

```python
@dataclass(frozen=True)
class CallLoad:
    live_calls: int      # slots in use
    max_calls: int
    accepting: bool      # not stopping, not paused, a slot is free

class CallLoadReporter(ABC):
    def start(self) -> None: ...                        # default: nothing
    @abstractmethod
    def report(self, load: CallLoad) -> None: ...
    def admit_call(self) -> bool: ...                   # default: True; False sends the call to another process
    def stop(self) -> None: ...                         # default: nothing
```

- `CallLoadReporterFactory.create() -> CallLoadReporter | None` reads `execution.realtime.load_reporter`: unset → `None`; `http`; `ecs` (inside `require_extra("aws", "execution.realtime.load_reporter: ecs")`); a value with a dot → `resolve_dotted(value, base=CallLoadReporter)()`; anything else → `AKConfigError` naming the two built-ins and the dotted path.
- The `call-report` thread calls `start()`, then `report(self.load())` on every change and at least every `REPORT_SECONDS`, then `stop()`. It reads the load and reports it under `_report_lock`, the lock `admit_call` also runs under. A report of 0 calls can therefore never undo the protection of a call that was just admitted.
- `start()` may raise, and the process then stops. An exception from `report` or `stop` is logged as a warning.

`HttpCallLoadReporter(port: int = 8081)`: a `ThreadingHTTPServer` from the standard library on `0.0.0.0`, in a daemon thread. `GET /realtime/load` answers 200 with `{"live_calls": 3, "max_calls": 20, "accepting": true}`. Every other path answers 404. It keeps answering while the process drains.

`EcsCallLoadReporter(cloudwatch=None, metadata_uri=None, agent_uri=None)`; the arguments exist for tests and default to a boto3 client and to `ECS_CONTAINER_METADATA_URI_V4` and `ECS_AGENT_URI`.

- `start()`: raises `AKConfigError` when either variable is missing. Reads `<metadata_uri>/task`. `ClusterName` is the part of `Cluster` after the last `/`, because AWS gives a name or an ARN. `ServiceName` comes from `ServiceName`; missing → `AKConfigError`.
- Metric: `put_metric_data` with namespace `Custom/ECS`, name `LiveCallsPerTask`, unit `Count`, value `live_calls`, dimensions `ClusterName` and `ServiceName`. It is sent at most once per `METRIC_SECONDS = 30`, and not on each change: the policy averages over samples, so a task that reported more often would count more.
- Protection: `PUT <agent_uri>/task-protection/v1/state` with `{"ProtectionEnabled": true, "ExpiresInMinutes": 120}` or `{"ProtectionEnabled": false}`, with a 10 s timeout. An HTTP error's body is read as an answer too.

| Answer | Meaning |
|---|---|
| has `protection` | Granted. Protected until now + 7,200 s |
| has `failure`, or `error` with code `DEPLOYMENT_BLOCKED` | Refused. The earlier end time stays |
| anything else, or no answer | Unknown. Logged as a warning |

- `admit_call()`: a grant younger than `RENEW_SECONDS = 300` → `True` without asking. Otherwise ask. Granted or unknown → `True`. Refused → `True` only while at least `MIN_LEFT_SECONDS = 3600` are left.
- `report()`: with calls and a grant older than 300 s, ask again. With no calls and a protection set, clear it and forget its end time.

HTTP calls use `urllib.request`, as `research/fargate-protection-test/task.py` does.

### Consumer changes

- **`pipeline/consumer.py`, `ConsumerLoop`**: new keyword `stop_event: threading.Event | None = None`. The loop runs until that event is set. `None` means `ThreadRunner.shutdown_event`, as today.
- **`pipeline/thread_runner.py`, `call_on_shutdown`**: new keyword `event: threading.Event | None = None`, with the same default.
- **`pipeline/agent_runner.py`**
  - `AgentRunner.run(cls, adapters: list["EdgeLifecycleAdapter"] | None = None)`. In realtime mode it builds `CallHost.from_config(adapters or [])` after the credential checks, installs the signal handlers, and calls `cls().start(extra_tasks=host.get_tasks())`. In another mode, given adapters are ignored with a warning.
  - `start(self, exit_on_shutdown=True, extra_tasks: list[ThreadRunner.Task] | None = None)` replaces `_get_extra_tasks`, which is removed.
  - The main queue is read by the plain `AgentRunner` in realtime mode. Only A2A, MCP and AG-UI requests reach it, because the chat route is refused in this mode (`pipeline/request_handler.py:655`).
  - `RealtimeAgentRunner(transport, pool, chat_service=None)` now handles voice messages only. `_process_run` calls `self._pool.dispatch(...)`; its protocol branch goes, and so do the protocol and AG-UI branches of `on_permanent_failure`.
- **`pipeline/rest_gateway.py`, `RESTGateway.run`**: in realtime mode on `in_memory`, collect `handler.adapter` of every `EdgeLifecycleRESTRequestHandler` in `handlers`, build the `CallHost`, and start `AgentRunner().start(exit_on_shutdown=False, extra_tasks=host.get_tasks())` in place of `RealtimeAgentRunner().start(...)`. The host is built before the REST app.
- **`realtime/pool.py`, `RealtimeConnectionPool`**
  - Constructor: `(transport, playback_lead_ms, stop_event)`, all required. `get`, `initialize`, `reset` and `_instance` are removed, because the host owns the pool.
  - `_warn_unchecked_audio()` runs at the start of `start()`.
  - The three reads of `ThreadRunner.shutdown_event` (`:204`, `:323`, `:407`) and the `call_on_shutdown` call (`:173`) use `stop_event`. Calls therefore keep working during a drain, and a caller can still reconnect to the model.
  - `_wait_for_close` becomes public, `wait_for_close(session_id) -> bool`: `True` when the close finished in time.
- **`integration/adapter/base.py`**
  - `EdgeLifecycleEvent` gains `event_id: str | None = None` and `data: dict[str, str]` (empty by default).
  - `EdgeLifecycleAdapter` gains `build_edge(self, event: EdgeLifecycleEvent) -> StatefulEdgeAdapter`, which returns `self.create_edge(event.session_id)`. An adapter that needs `event.data` overrides it.
  - `StatefulEdgeAdapter` gains `use_transport(self, transport: QueueTransport) -> None`. `_init_producer` builds `IntegrationProducer(self._transport)`. `_transport` is a class attribute that starts as `None`, so a subclass that skips `super().__init__()` still works.
  - The docstring of `start` gains the rule: an edge that finds no caller ends by itself (R3).
- **`integration/adapter/producer.py`**: `_validate_attachment_storage` is skipped when the given transport is an `InMemoryTransport`, because the agent then runs in the same process.
- **`integration/adapter/edge_runner.py`**: `_EdgeRunner` moves here as `EdgeRunner`. `_run_until_stopped` no longer reads `shutdown_event`; the host stops it.
- **`integration/adapter/lifecycle.py`, `EdgeLifecycleRESTRequestHandler`**: `_runners`, `_restart`, `_start`, `_run`, `_stop_all`, `_stop` and the shutdown watcher are removed. The constructor, `adapter` and the route stay.
  - `get_router()` raises `AKConfigError` when the mode is not realtime: `<adapter name> calls need execution.mode: realtime`. On a broker it builds the `CallStartQueue`, so a missing block stops startup.
  - `handle()`: for a start that `should_start` allows, build a `CallStart` and pass it on in `asyncio.to_thread`: to `CallHost.current().submit` on `in_memory`, to `CallStartQueue.send` on a broker. `False` or an exception (logged) → `HTTPException(503, "No capacity for a new call right now")`. For an end, call `CallHost.current().end(session_id)` when there is a host.
- **`integration/livekit/adapter.py`, `LiveKitLifecycleAdapter.parse`**: passes `event_id=event.id or None`. The edge itself does not change.
- **Verified unchanged**: `RealtimeConnection`, `ResponseHandler`, `StatefulEdgeRegistry`, `RequestProducer`, `Runtime._publish`, `Session._publish_run`, and `deployment/gcp/`, which refuses realtime on Pub/Sub.

### Config changes

In `core/config.py`, `_RealtimeConfig`. `_QueuesConfig` is defined above it and is reused whole.

| Field | Type and default | Description | Why it cannot be derived |
|---|---|---|---|
| `queue` | `_QueuesConfig \| None = None` | Queue that carries call starts to the agent runners. Required for voice on a broker. Only its input side is used; give it names of its own | It is another queue at another address |
| `max_calls` | `int = 20`, `ge=1` | Most voice calls one process holds at once. A full process takes no new call | It depends on the machine |
| `drain_timeout_seconds` | `int = 0`, `ge=0` | How long a stopping process lets its live calls finish. Keep it at least 40 s below the platform's own stop limit. 0 ends calls at once | Only the deployment knows its stop limit |
| `load_reporter` | `str \| None = None` | How the number of live calls reaches the platform: `http`, `ecs`, or a dotted path to a `CallLoadReporter` | SQS also runs on Kubernetes, so the queue type does not tell |

- The class docstring and the description of `execution.realtime` say "Realtime voice settings" in place of "playback pacing".
- The description of `playback_lead_ms` drops the advice about brokers. Its default stays 50.
- Existing YAML files and `AK_*` variables load as before. The new variables are `AK_EXECUTION__REALTIME__MAX_CALLS`, `..__DRAIN_TIMEOUT_SECONDS`, `..__LOAD_REPORTER` and `..__QUEUE__*`.
- No `enabled` field: realtime mode plus a broker already says that the queue is needed.

### Deployment changes

**Helm chart** (`ak-deployment/ak-k8s/chart`). New values:

```yaml
restGateway:
  terminationGracePeriodSeconds: 60
realtime:                 # read only when execution.mode is realtime
  maxCalls: 20
  targetCallsPerPod: 14   # KEDA adds pods above this average
  queue:                  # call starts, only on a broker
    nats: { inputStream: CALL_STARTS, inputSubjectPrefix: call.start, partitions: 4, ackWait: 30 }
    kafka: { inputTopic: call-starts, groupId: agent-kernel-calls, partitions: 32 }
    sqs: { inputUrl: "" }
```

- `configmap-env.yaml`, in realtime mode: `AK_EXECUTION__REALTIME__MAX_CALLS`, `..__LOAD_REPORTER: "http"`, and on a broker the `..__QUEUE__*` variables, built like the sandbox queue's block in the same file.
- `AK_EXECUTION__REALTIME__DRAIN_TIMEOUT_SECONDS` = the grace period − the preStop sleep − 40, never below 0. The grace period is the one of the tier that holds the calls: `agentRunner` on a broker, `restGateway` on `in_memory`.
- `deployment-rest-gateway.yaml` gets `terminationGracePeriodSeconds`. The tier that holds the calls gets a container port `call-load` (8081).
- New `service-call-load.yaml`: a headless Service `<fullname>-call-load` for that tier, port 8081, only in realtime mode.
- `scaledobject.yaml`, in realtime mode, targets the tier that holds the calls, with one trigger and no queue trigger:

  ```yaml
  - type: metrics-api
    metricType: AverageValue
    metadata:
      url: http://<fullname>-call-load.<namespace>.svc.cluster.local:8081/realtime/load
      valueLocation: live_calls
      targetValue: "14"
      aggregateFromKubeServiceEndpoints: "true"
      aggregationType: sum
  ```

  `minReplicaCount` is at least 1. An empty `keda.maxReplicaCount` means 10 here, because a start queue's partitions do not limit live calls. The guard on `agentRunner.enabled` becomes "the tier that holds the calls is enabled".
- `nats-resources.yaml` and `kafka-cluster.yaml` add the start stream or topic. They add no output one.
- `_helpers.tpl`, `executionValidate`, fails in realtime mode when: `targetCallsPerPod` is above `maxCalls`; transport `sqs` has no `realtime.queue.sqs.inputUrl`; or `keda.enabled` and `restGateway.autoscaling.enabled` are both on with `in_memory`, because two autoscalers would fight.
- New `values-realtime.yaml` (NATS, both tiers, KEDA on, a grace period of 600 s) and `values-realtime-in-memory.yaml` (`agentRunner.enabled: false`, 2 REST replicas, Valkey, KEDA on).

**ECS** (`ak-deployment/ak-aws/containerized`), when `execution_mode = "realtime"`:

- New variable `realtime`: `object({ max_calls = optional(number, 20), target_calls_per_task = optional(number, 14) })`, default `{}`, with a validation that the target is not above the limit. `agent_runner` gains `stop_timeout = optional(number, 120)`, validated 2 to 120.
- `modules/queues`: a third queue, `call_start_queue` (`count` 1 in realtime mode), built like the input queue with name `call-start-queue`, visibility timeout 30 s, retention 300 s, 3 receives and no dead-letter queue. New outputs `call_start_queue_url` and `call_start_queue_arn`, `null` otherwise.
- `modules/agent-runner`:
  - Environment: `AK_EXECUTION__REALTIME__QUEUE__INPUT__URL`, `..__MAX_CALLS`, `..__LOAD_REPORTER = "ecs"`, `..__DRAIN_TIMEOUT_SECONDS = max(0, stop_timeout - 40)`. The app's `config.yaml` declares `execution.realtime.queue.type: sqs`, as it declares the other types.
  - Container definition: `stopTimeout`.
  - Task role: read and send on the start queue; `cloudwatch:PutMetricData` with the condition `cloudwatch:namespace = Custom/ECS`; `ecs:GetTaskProtection` and `ecs:UpdateTaskProtection` on `arn:aws:ecs:<region>:<account>:task/<cluster>/*`.
  - With `scaling_config.enabled`: the backlog Lambda, its rule, role, log group and policy are not created. A target-tracking policy `<prefix>-agent-runner-live-calls` follows `LiveCallsPerTask`, statistic `Average`, target `target_calls_per_task`. `min_capacity = max(1, min_count)`.
- `modules/rest-service` and `iam.tf`: the start queue's URL in the environment, and `sqs:SendMessage` on it.

**Azure** (`ak-deployment/ak-azure/containerized`). This module has no mode variable, so a new `realtime_enabled` (bool, default `false`) switches it:

- A Service Bus queue `call-start` with sessions and duplicate detection, like `input`, `lock_duration = "PT30S"`. The edge app is Sender. The runner is Sender and Receiver.
- `AK_EXECUTION__REALTIME__QUEUE__INPUT__URL` for both apps.
- The runner has `min_replicas = max_replicas = max(1, var.container_min_replicas)` and no `custom_scale_rule`.
- New `runner_termination_grace_period_seconds` (default 300, validated 40 to 600), also used to set the drain time to its value − 40.

**Examples** (`examples/api/livekit-voice/`):

- `openai/{kafka,nats}/app.py`: the runner role calls `AgentRunner.run(adapters=[LiveKitLifecycleAdapter()])`. `openai/sqs` and `google/sqs`: the same in `app_agent_runner.py`.
- Each of the four `config.yaml` files gets `execution.realtime.queue` and `session.type` (`valkey` for Kafka and NATS, `dynamodb` for SQS). `playback_lead_ms: 250` goes from the SQS ones.
- `openai/kafka/docker-compose.yaml` gets the Valkey service that the NATS file has, and `kafka_tester.py` also creates `call-starts` and `call-starts.dlq`. The Kafka and NATS `pyproject.toml` files add the `valkey` extra.
- `*/sqs/deploy/main.tf`: `create_dynamodb_memory_table = true`, `rest_service.desired_count = 2`, `agent_runner.desired_count = 2`, `scaling_config = { enabled = true, max_count = 4 }`, and `AK_LIVEKIT__URL` also in `agent_runner.environment_variables`.

### Behavioural changes

All are intended.

1. Voice on a broker needs `execution.realtime.queue`, a shared lease store and `AgentRunner.run(adapters=[...])`. It does not start without them (DD15).
2. On a broker, the edge runs in the Agent Runner, which needs the platform's credentials and network access (DD2).
3. Audio does not cross the broker or the `in_memory` text queues (DD1).
4. A process takes at most `max_calls` calls. On `in_memory` the next webhook is answered 503 (DD8).
5. A failed or refused start is answered 503. Today the webhook is always answered 200.
6. A LiveKit webhook sent twice to different processes starts one edge (DD4).
7. A start that finds the call taken is held for up to 60 s. Today a start is held only while the edge in the same process is ending (DD5).
8. `EdgeLifecycleRESTRequestHandler` in a mode other than `realtime` fails at startup. Today the edge starts, and the text runner receives audio it cannot use.
9. `max_receive_count` of the main queues still limits voice retries. `no_of_consumers` of the main queues no longer affects voice.
10. ECS and Helm scale voice on live calls. The Azure module gains a fixed-size voice setup.
11. Removed Python names: `RealtimeConnectionPool.get`, `.initialize` and `.reset`, and `AgentRunner._get_extra_tasks`. `RealtimeAgentRunner` takes a pool.

**Non-changes**: text, A2A, MCP and AG-UI paths; the default 5 input and 2 output consumers; the stored session format, which reads back as before; `create_edge(session_id)`; `EdgeLifecycleRESTRequestHandler(adapter)`; a plain `in_memory` voice app, which needs no edit.

## Implementation decisions

- **SD1: Renewing a lease is acquiring it again.**
  - Chosen: `LeaseStore` has two operations.
  - Rejected: a third method, `renew` (its rule would be the same, in four backends).
- **SD2: Voice queues keep no message ids.**
  - Chosen: `dedup_window=0.0` in the private transport.
  - Rejected: the default 300 s (20 calls with 20 messages per second each fell 1.5 s behind, `research/findings.md`).
  - Why it is safe: nothing sends a voice message twice inside one process.
- **SD3: A start that waits for a lease holds no slot.**
  - Chosen: only opened calls count.
  - Rejected: counting it (each LiveKit call sends two webhooks, so half of the slots could be held by copies).
- **SD4: A start that cannot be served is sent to the queue again.**
  - Chosen: a new message with a new deduplication id, then acknowledge the old one.
  - Rejected: a negative acknowledgement (on SQS it does nothing for 30 s, and on Kafka the same process gets the message again).
- **SD5: The host tells the pool that a call ended.**
  - Chosen: `_finish` calls the pool for every edge, under a lock per call.
  - Rejected: trusting the edge's own end message (an edge that crashed sends none, and late audio could open a new model session after the lease is gone).
- **SD6: Two threads deliver replies.**
  - Chosen: `REPLY_THREADS = 2`.
  - Rejected: one per call (at 40 calls, 10 threads gave a worst delay of 765 ms where 2 gave 271 ms, `research/findings.md`).
- **SD7: `ecs` sends its metric on a fixed clock.**
  - Rejected: on every change (busy tasks would count more in the average).
- **SD8: `session.cache` gets a warning, not an error.**
  - Why: text on several replicas has the same limit today and only the docs mention it.

## Error handling

| Failure | What happens |
|---|---|
| A piece of the configuration is missing | `AKConfigError` at startup, with the texts above |
| The broker is down when a webhook arrives | 503, logged. LiveKit says it retries failed deliveries, without promising it |
| The lease store is down at a start | The start waits, and is tried each second until it is 60 s old |
| The lease store is down during a call | The call goes on. Renewal is tried every 5 s |
| Another process holds the lease of a live call | The edge is stopped, and an error is logged. The session is still saved, so the later save wins |
| `build_edge` or the edge raises | Logged. The slot and the lease are given back |
| The runner is killed | Its calls end. Their leases expire within 15 s |
| The model connection fails | As today: one error chunk to the edge, then back-off |
| A voice thread, the pool or the watch thread crashes | Calls are closed without waiting, and the process exits with code 1 |
| A reporter fails while running | A warning. Calls are not affected |
| ECS refuses protection with under 1 hour left | The call goes back to the queue, and the runner pauses for 60 s |
| The `aws` extra is missing for `ecs` | `ImportError` from `require_extra`, naming the extra |

Concurrency: `submit`, `end` and `load` are safe from any thread. One lease read and write per call every 5 s is the only new regular cost. Audio gets one lock without contention per message and loses its broker round trip.

## Testing

Run in `ak-py`: `uv run pytest`. Fakes: an edge that records its transport, a model runner that echoes audio, and `FakeCfg` or a real `_ExecutionConfig` as `ak-dev-testing-conventions` says.

New files:

| File | Asserts |
|---|---|
| `tests/test_lease_store.py` | `LeaseStoreContract` for in-memory, Redis-like, Valkey and DynamoDB: free, own, foreign and expired keys; release by owner and by others; 20 threads, one winner. The Redis fake implements `eval` for the two script constants, the DynamoDB fake the two conditions. Also `LeaseStoreFactory`'s order. |
| `tests/test_lease_store_live.py` | The same contract on a real Valkey, with `AK_TEST_VALKEY_URL` |
| `tests/test_call_start.py` | Message shape and dedup ids; each `from_config` error; a round trip on each of the six transports with no output queue, using the fakes of the `test_pipeline_*_transport.py` files; give-back; the consumer closes when the host is full and opens again |
| `tests/test_call_host.py` | Slots, waiting starts, leases, the finish order, drain, abort, load. Two hosts in one process share one `InMemoryLeaseStore`, each with its own transport |
| `tests/test_call_load_reporters.py` | Factory, HTTP answers, ECS metric and protection against a local fake HTTP server |
| `tests/test_realtime_scaling_live.py` | D6 on real NATS and Kafka, with two runner processes and fake model and edge. The scenario is in `research/prototype.md`, *What it does* |

Existing files:

| File | Change |
|---|---|
| `tests/test_integration_edge_lifecycle.py` | `lifecycle_module._EdgeRunner` patches move to `agentkernel.realtime.call_host.EdgeRunner`. The start, stop, restart and shutdown cases move to `test_call_host.py`. The handler cases assert the `CallStart` and the 503. The runner cases import `EdgeRunner` |
| `tests/test_realtime_pool.py`, `test_realtime_edge_path.py` | `RealtimeConnectionPool.initialize()` and `.reset()` become a fixture that builds the pool with a `PrivateInMemoryTransport` and its own `stop_event`. Tests that set `ThreadRunner.shutdown_event` set that event |
| `tests/test_pipeline_agent_runner.py` | Realtime dispatch builds a host; `adapters` in other modes warns; A2A and MCP in realtime mode take the plain path |
| `tests/test_pipeline_rest_gateway.py` | Realtime on `in_memory` starts a host with the mounted adapters |
| `tests/test_pipeline_consumer_loop.py` | `stop_event` stops one loop and not another |
| `tests/test_pipeline_in_memory_transport.py` | Two `PrivateInMemoryTransport` objects share nothing, and keep no ids |
| `tests/test_pipeline_factory_seams.py`, `test_pipeline_sqs_transport.py`, `test_pipeline_servicebus_transport.py` | `input_only` |
| `tests/test_pipeline_kafka_transport.py` | The log line without partitions |
| `tests/test_livekit_lifecycle_adapter.py` | `event_id` |
| `tests/test_config.py` | The four fields, defaults and limits |

CI: `test-reusable.yaml`, job `transport-integration-tests`, runs the two live files. `chart-test.yaml` renders both new values files and asserts the `metrics-api` trigger, the drain time and the three refused settings.

## Done map

| Done item | Proved by |
|---|---|
| D1 | `test_call_host.py::test_two_starts_on_two_hosts_open_one_edge` |
| D2 | `test_call_host.py::test_waiting_start_takes_over_after_an_empty_room`, `::test_waiting_start_takes_over_after_the_owner_died` |
| D3 | `test_lease_store.py`, and `test_lease_store_live.py` in CI |
| D4 | `test_call_host.py::test_no_voice_on_the_text_queues`, for `in_memory` and a fake broker |
| D5 | `test_call_host.py::test_connecting_calls_do_not_delay_live_calls` |
| D6 | `test_realtime_scaling_live.py`; by hand on SQS with `examples/api/livekit-voice/openai/sqs` |
| D7 | `test_call_host.py::test_drain_lets_a_call_finish`, `::test_drain_refuses_new_starts`, `::test_drain_deadline_ends_calls`, `::test_no_drain_ends_calls_at_once` |
| D8 | `test_call_host.py::test_next_call_loads_the_session_saved_by_another_host` |
| D9 | `test_call_start.py::test_missing_queue`, `test_call_host.py::test_missing_shared_lease_store`, `::test_missing_adapters` |
| D10 | `test_call_start.py::test_round_trip_without_an_output_queue`, one case per transport |
| D11 | `test_call_host.py::test_load_follows_calls`, `::test_failing_reporter_leaves_calls_running` |
| D12 | `test_call_load_reporters.py::test_protection_follows_calls`, `::test_refusal_keeps_the_last_hour_free` |
| D13 | By hand on ECS Fargate; steps and result in `research/ecs-run.md` |
| D14 | By hand on Kubernetes with KEDA; steps and result in `research/kubernetes-run.md` |
| D15 | `chart-test.yaml`; `terraform init -backend=false && terraform validate` in `ak-aws/containerized` and `ak-azure/containerized` |
| D16 | By hand with real LiveKit and a real model; result in `research/live-run.md` |
| D17 | `test_pipeline_in_memory_transport.py::test_private_transport_keeps_no_ids` |
| Standard items | `uv run pytest`; `make lint-check-all`; the last iteration of `plan.md` |
