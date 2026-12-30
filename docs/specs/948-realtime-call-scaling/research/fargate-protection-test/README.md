# Test: ECS Task Protection on Fargate

The evidence for DD12 of [design.md](../../design.md). The AWS pages do not name Fargate, and do not say whether a renewal can be refused.

## Result

Run once on 2026-12-30 in `us-east-2`, on Fargate platform version 1.4.0. **Protection works on Fargate, but renewals are refused once ECS wants the task gone.** Times count from the start of the deployment; the scale-in was due at 56 s.

| Tasks | First refused renewal | Stopped | Call |
|---|---|---|---|
| 2 idle, scaled in | None asked | 100 s | None |
| 2 busy, scaled in | 104 s and 123 s | 388 s and 407 s | Cut; it would have ended at about 664 s |
| 2 old busy, deployment | 81 s and 83 s | 367 s | Cut; it would have ended at about 661 s |
| 2 new, deployment | Never | Not stopped | Finished |

- Each busy task ran until its last granted protection expired, about 5 minutes after the last accepted renewal. So a grant is honoured after a refusal.
- Every refusal was `DEPLOYMENT_BLOCKED`.
- Old tasks were refused about 3 minutes before the new tasks asked for protection. The new tasks were never refused.

Not tested: a scale-in to a number above 0 with every task busy, clearing protection after a refusal, and more than one run.

## Questions

1. Does Fargate accept task scale-in protection?
2. Do protected tasks stay up until their call ends, during a scale-in and during a deployment?
3. When does ECS refuse a renewal, and does a refusal cut the call once the current protection runs out?
4. During a deployment, is an old task refused before the new tasks hold calls, only after, or never?

Question 4 was open because AWS [describes](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-scale-in-protection.html) `DEPLOYMENT_BLOCKED` as "more protected tasks than the desired count", which is not yet true when a deployment begins.

## What runs

No Open Agent Kernel code runs. Each task pretends to hold a 12-minute call and renews a 5-minute protection every 20 s.

| Service | Tasks | What happens |
|---|---|---|
| `scalein-busy` | 2, in a call | Application Auto Scaling lowers it to 0 |
| `scalein-idle` | 2, no call | The same. It shows that the scale-in really happened |
| `deploy` | 2 old in a call, then 2 new | A new version is deployed. The new tasks take a call 4 minutes after they start |

`main.tf` creates 20 resources: a small network of its own, a cluster, the three services, two roles and a log group. Nothing can connect in, and there is no NAT gateway. ECS and Application Auto Scaling may also add their standard service-linked roles to an account that has never used them; `terraform destroy` leaves those.

## Run

Needs Terraform, Python 3.11 or newer, and AWS CLI credentials that may create these resources. It takes about 25 minutes in all and should cost around 0.10 USD (an estimate).

```bash
terraform init
terraform plan -var region=<region> -out tfplan   # read it first
terraform apply tfplan                            # starts no tasks
python3 run_test.py                               # about 15 minutes; saves results/<time>.json
terraform destroy -var region=<region>            # always, also after a failure
```

`run_test.py` sets every service to 0 tasks when it ends or fails.
