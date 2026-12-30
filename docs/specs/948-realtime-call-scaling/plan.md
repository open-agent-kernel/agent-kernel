# #948: Run voice calls on many servers, implementation plan

- **Issues:** #948
- **Follows:** `design.md` and `spec.md`
- **Readers:** the agent that implements it, then a maintainer tracking progress.

**Before iteration 1:** #1070 is merged into `develop`, and this branch has merged `develop`. Then check the name table at the top of `spec.md` against the code.

Voice keeps working after every iteration. Iterations 1 to 3 only add parts. Iteration 4 switches voice over to them.

## Progress

- [ ] Iteration 1: Leases
- [ ] Iteration 2: Queue parts and settings
- [ ] Iteration 3: Load reporters
- [ ] Iteration 4: The call host, without a broker
- [ ] Iteration 5: The call host, with a broker
- [ ] Iteration 6: Kubernetes
- [ ] Iteration 7: ECS and Azure
- [ ] Iteration 8: Examples
- [ ] Iteration 9: Tests
- [ ] Iteration 10: Runs on real systems
- [ ] Iteration 11: Sync docs, skills and changelog

## Iteration 1: Leases

- **Goal:** a process can take, renew and give back a lease on every supported store.
- **Files:** `ak-py/src/agentkernel/core/session/{base,in_memory,redis_like,redis,valkey,dynamodb,testing}.py`, `ak-py/src/agentkernel/realtime/lease.py`, `ak-py/tests/test_lease_store.py`, `test_lease_store_live.py`
- **Steps:**
  1. Write `LeaseStoreContract` and the in-memory store (spec, *Lease store*).
  2. Add the Redis-like and DynamoDB stores, and `get_lease_store()` on each session store.
  3. Add `LeaseStoreFactory`.
- **Closes:** D3
- **Verify:** `cd ak-py && uv run pytest tests/test_lease_store.py tests/test_session_connection_store.py`, and `AK_TEST_VALKEY_URL=valkey://localhost:6379 uv run pytest tests/test_lease_store_live.py --no-cov` with a local Valkey

## Iteration 2: Queue parts and settings

- **Goal:** the new settings load, one loop can be stopped alone, and a queue can be used with its input side only.
- **Files:** `ak-py/src/agentkernel/core/config.py`, `pipeline/consumer.py`, `pipeline/thread_runner.py`, `pipeline/transport/{base,in_memory,sqs,servicebus,kafka}.py`, and their tests
- **Steps:**
  1. Add the four fields (spec, *Config changes*).
  2. Add `stop_event` and `event` (spec, *Consumer changes*).
  3. Add `PrivateInMemoryTransport` (spec, *Call host*, "Voice queues").
  4. Add `input_only` and the Kafka log line (spec, *Call start*).
- **Closes:** D17
- **Verify:** `cd ak-py && uv run pytest tests/test_config.py tests/test_pipeline_consumer_loop.py tests/test_pipeline_in_memory_transport.py tests/test_pipeline_factory_seams.py tests/test_pipeline_sqs_transport.py tests/test_pipeline_servicebus_transport.py tests/test_pipeline_kafka_transport.py`

## Iteration 3: Load reporters

- **Goal:** the live-call number can be read over HTTP, or sent to ECS with task protection.
- **Files:** `ak-py/src/agentkernel/realtime/load/{__init__,base,factory,http,ecs}.py`, `ak-py/tests/test_call_load_reporters.py`
- **Steps:**
  1. Add the interface and the factory.
  2. Add `http`, then `ecs` against a fake server (spec, *Load reporters*).
- **Closes:** D12
- **Verify:** `cd ak-py && uv run pytest tests/test_call_load_reporters.py`

## Iteration 4: The call host, without a broker

- **Goal:** voice on `in_memory` runs through `CallHost`, with leases, the limit, the drain and the load report. Voice on a broker still runs the old way.
- **Files:** `ak-py/src/agentkernel/realtime/{call_start,call_host,pool,__init__}.py`, `integration/adapter/{base,edge_runner,lifecycle,producer}.py`, `integration/livekit/adapter.py`, `pipeline/{agent_runner,rest_gateway}.py`, and their tests
- **Steps:**
  1. Move `_EdgeRunner` to `edge_runner.py`. Add `build_edge`, `use_transport` and the event fields.
  2. Give the pool its constructor arguments. Until iteration 5, keep `initialize()` for the broker path only.
  3. Write `CallStart` and `CallHost` (spec, *Call host*).
  4. Start the host from `RESTGateway`. On `in_memory`, the webhook handler calls the host.
- **Closes:** D1, D2, D5, D7, D8, D11
- **Verify:** `cd ak-py && uv run pytest tests/test_call_host.py tests/test_integration_edge_lifecycle.py tests/test_realtime_pool.py tests/test_realtime_edge_path.py tests/test_livekit_lifecycle_adapter.py tests/test_pipeline_rest_gateway.py`

## Iteration 5: The call host, with a broker

- **Goal:** the web process sends start messages and the runners take the calls. The old broker path is gone.
- **Files:** `ak-py/src/agentkernel/realtime/{call_start,call_host,pool}.py`, `pipeline/agent_runner.py`, `integration/adapter/lifecycle.py`, `ak-py/tests/test_call_start.py`, `test_realtime_scaling_live.py`, `test_pipeline_agent_runner.py`
- **Steps:**
  1. Add `CallStartQueue` and `CallStartConsumer`, with the startup errors (spec, *Call start*).
  2. Add `adapters` to `AgentRunner.run`, and make `RealtimeAgentRunner` handle voice only.
  3. Remove the pool's `get`, `initialize` and `reset`, and the old edge code in the webhook handler.
  4. Write the live test, with the scenario of `research/prototype.md`, *What it does*.
- **Closes:** D4, D9, D10
- **Verify:** `cd ak-py && uv run pytest tests/test_call_start.py tests/test_call_host.py tests/test_pipeline_agent_runner.py`. With local NATS and Kafka: `AK_TEST_NATS_URL=nats://localhost:4222 AK_TEST_KAFKA_BOOTSTRAP=localhost:9092 uv run pytest tests/test_realtime_scaling_live.py --no-cov`

## Iteration 6: Kubernetes

- **Goal:** the chart runs and scales voice, with and without a broker.
- **Files:** `ak-deployment/ak-k8s/chart/values.yaml`, `values-realtime.yaml`, `values-realtime-in-memory.yaml`, `templates/{_helpers.tpl,configmap-env.yaml,deployment-agent-runner.yaml,deployment-rest-gateway.yaml,scaledobject.yaml,service-call-load.yaml,nats-resources.yaml,kafka-cluster.yaml}`, `.github/workflows/chart-test.yaml`
- **Steps:** follow spec, *Deployment changes*, "Helm chart": values, then the environment, then the Service and scaling, then the checks.
- **Closes:** none
- **Verify:** `helm template t ak-deployment/ak-k8s/chart -f ak-deployment/ak-k8s/chart/values-realtime.yaml`, the same with `values-realtime-in-memory.yaml`, and the existing renders in `chart-test.yaml`

## Iteration 7: ECS and Azure

- **Goal:** both modules create the start queue. ECS scales on live calls.
- **Files:** `ak-deployment/ak-aws/containerized/{variables,queues,rest_service,iam,outputs}.tf`, `modules/{queues,agent-runner,rest-service}/*.tf`; `ak-deployment/ak-azure/containerized/{variables,queues,container_app}.tf`
- **Steps:** follow spec, *Deployment changes*, "ECS" and "Azure".
- **Closes:** D15
- **Verify:** `terraform init -backend=false && terraform validate` and `terraform fmt -check -recursive` in both module folders, and both renders of iteration 6

## Iteration 8: Examples

- **Goal:** the four broker voice examples use the new setup with two runners.
- **Files:** `examples/api/livekit-voice/openai/{kafka,nats,sqs}/`, `examples/api/livekit-voice/google/sqs/`, `examples/api/livekit-voice/README.md`
- **Steps:**
  1. Change the apps, configs and compose files (spec, "Examples").
  2. Change the SQS Terraform.
  3. Rewrite the README parts that ask for one replica, and show how to start two runners.
- **Closes:** none
- **Verify:** in the NATS example with the local wheel, `python app.py io` and two `python app.py runner` start and stay up; `terraform validate` in both `deploy/` folders

## Iteration 9: Tests

- **Goal:** the whole suite passes, and CI runs the live tests.
- **Files:** every test file in spec, *Testing*; `.github/workflows/test-reusable.yaml`; `.agents/skills/ak-dev-testing-conventions/test-files.md`
- **Steps:**
  1. Compare the tests with the tables in spec, *Testing*, and add what is missing.
  2. Add the two live files to the `transport-integration-tests` job.
  3. Add a row for each new test file, and `LeaseStoreContract` to the contract list in `.agents/skills/ak-dev-testing-conventions/SKILL.md`.
- **Closes:** none
- **Verify:** `cd ak-py && uv run pytest`, then `make lint-check-all` from the repository root

## Iteration 10: Runs on real systems

- **Goal:** the design is proven outside of tests. These runs cost money, so each `terraform apply` needs the requester's word first.
- **Files:** `research/{live-run,ecs-run,kubernetes-run}.md` in this folder; `core/config.py` if the default limit changes
- **Steps:**
  1. **LiveKit and a real model:** two calls on two replicas, with and without a broker, and a restart during a call. Then raise the calls in one runner to 20, and note the worst delay, CPU and memory. If 20 is too many, lower the default of `max_calls` and the 70% targets.
  2. **SQS:** two runners with room for 2 calls each answer 4 calls.
  3. **ECS:** more calls than one task can hold, a scale-in and a deployment, all during calls. Destroy everything afterwards.
  4. **Kubernetes:** the same with KEDA, on a local cluster.
- **Closes:** D6, D13, D14, D16
- **Verify:** each file in `research/` states what ran, when, and the result for its done item

## Iteration 11: Sync docs, skills and changelog

- **Goal:** nothing in the repository still describes the old way.
- **Files and steps:**
  1. `ak-dev-sync-docs-from-branch`:
     - `docs/docs/integrations/livekit.md` (lines 9, 10, 129, 135-158, 251): the two setups, the new settings, no single-replica rule, and a migration note.
     - `docs/docs/architecture/realtime-internals.md`: the call host, leases, drain, scaling.
     - `docs/docs/core-concepts/configuration.md`: the four settings.
     - `docs/docs/advanced/queue-mode-guide.md`, `docs/docs/deployment/aws-containerized.md` (line 196).
     - `ak-deployment/ak-k8s/README.md`, `ak-deployment/ak-aws/containerized/README.md` ("Realtime Mode", "Auto Scaling"), `ak-deployment/ak-azure/containerized/README.md`.
     - State in the docs: `max_calls` depends on the machine; on ECS a deployment can wait up to 2 hours and a call over 1 hour can be cut; Service Bus and Pub/Sub are not proven for voice.
     - `docs/versioned_docs/` is never edited.
  2. `ak-dev-sync-skills-from-branch`:
     - `.agents/skills/ak-dev-architecture/references/{realtime,pipeline,ecs,directory-structure,core-abstractions}.md`, and `SKILL.md`, principle 4, for `get_lease_store()`.
     - `ak-py/src/agentkernel/skills/ak-add-capabilities/SKILL.md` and `ak-cloud-deploy/SKILL.md` (line 697 onwards).
  3. `ak-dev-sync-changelog-from-branch`:
     - `changelog.d/948.breaking.md`: what voice on a broker now needs, and how to migrate.
     - `changelog.d/948.added.md`: voice on many replicas, the call limit, the drain, scaling on live calls in Helm and ECS, and the Azure setup.
     - `changelog.d/948.changed.md`: 503 when a call cannot be taken.
- **Closes:** Standard items
- **Verify:** `git grep -n -i "single replica" -- docs/docs examples/api/livekit-voice ak-deployment .agents ak-py/src` finds nothing about voice; `uvx towncrier@26.9.0 build --draft --version next` shows the three entries; `make lint-check-all` passes
