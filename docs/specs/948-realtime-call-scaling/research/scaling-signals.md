# Research: What Should Scale Voice Processes

The evidence behind DD10 to DD12 of [design.md](../design.md). Code was read on `develop` at `2835ef66a`. External pages were read on 2026-12-30. Task protection was then tested on Fargate ([results](fargate-protection-test/README.md)); nothing else here was run.

## Today

| Target | Runner scales on | Minimum | Evidence |
|---|---|---|---|
| ECS | `BacklogPerTask`, computed each minute from the main SQS queue by a Lambda function | 0 | `ak-deployment/ak-aws/containerized/modules/agent-runner/main.tf`, `variables.tf` (`scaling_config`) |
| Kubernetes | Queue depth, through KEDA | 1 | `ak-deployment/ak-k8s/chart/templates/scaledobject.yaml`, `values.yaml` (`keda`) |
| Azure Container Apps | Service Bus message count | Module variable | `ak-deployment/ak-azure/containerized/queue_mode.tf` |

ECS runs on Fargate in this module, and sets neither `stopTimeout` nor task protection.

## What the platforms offer

| Question | Answer | Source |
|---|---|---|
| Can ECS scale on our own metric? | Yes. The module already does, with `BacklogPerTask`. | `modules/agent-runner/main.tf` |
| How long may a stopping Fargate container run? | 120 s at most, 30 s by default. | [ContainerDefinition](https://docs.aws.amazon.com/AmazonECS/latest/APIReference/API_ContainerDefinition.html) |
| What does task scale-in protection cover? | Scale-in by autoscaling and by deployments. 2 hours by default, 48 hours at most. | [Task scale-in protection](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-scale-in-protection.html) |
| How does a task protect itself? | A `PUT` to `${ECS_AGENT_URI}/task-protection/v1/state`. The task role needs `ecs:GetTaskProtection` and `ecs:UpdateTaskProtection`. | [Protection endpoint](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-scale-in-protection-endpoint.html) |
| Is an old task told to stop taking work during a deployment? | No such signal is documented. An old task runs until its protection is cleared or expires. | Task scale-in protection |
| When is `DEPLOYMENT_BLOCKED` returned? | On a protection update, when the service has more protected tasks than its desired count. The page does not say whether renewals are included; our test shows they are. | Task scale-in protection |
| Does protection work on Fargate? | Yes, on platform version 1.4.0. The page does not name Fargate. | [Our test](fargate-protection-test/README.md) |
| Can KEDA read a number from our pods? | Yes. `metrics-api` reads JSON over HTTP, and can sum it over the endpoints of a Service. | [metrics-api](https://keda.sh/docs/latest/scalers/metrics-api/) |
| What does LiveKit advise for its own agent servers? | CPU load with a threshold of 0.7, scaling up earlier than that, and a grace period of 10 minutes or more. | [Self-hosted deployments](https://docs.livekit.io/deploy/custom/deployments/) |

LiveKit uses CPU. The design uses live calls instead, because the call limit of a process is a number of calls.
