# #1084: Every taggable AWS resource carries the caller's tags, implementation spec

- **Issues:** #1084
- **Follows:** `design.md`, in review
- **Readers:** the agent that implements it, then a maintainer spot-checking.

Only Terraform files and two READMEs change. The change has five kinds of edit: 11 fixed tag maps become `merge(var.tags, {...})`; 35
untagged resources get `tags = var.tags`; 5 modules get a `tags` input; 24 module calls pass `tags = var.tags`; and 4
community-module calls pass the tags on. No output, version pin or Python file changes.

Paths are under `ak-deployment/ak-aws/` unless they say otherwise. Line numbers are those of `develop` at `2835ef66a`.

## Design

### Placement rules (all edits)

1. A new `tags` argument is the last argument of its block, before any meta-argument (`depends_on`, `lifecycle`) and
   after any nested block (`route`, `egress`).
2. `terraform fmt` sets the `=` alignment of each added line. 13 of the 21 edited files are not `fmt`-clean on `develop`, so
   `fmt` is not applied to whole files: only the alignment it gives the added lines is kept, and every other line stays as
   it is on `develop` (SD4).
3. A `tags` line is `tags = var.tags`, except where this spec gives a `merge`.

### 1. The 11 fixed tag maps

`common/modules/vpc/main.tf`: `var.tags` already exists (`common/modules/vpc/variables.tf:24`, `map(string)`, default `{}`).
Each block keeps its multi-line layout and its `Name` value.

| Line | Resource | `Name` value (unchanged) |
|---|---|---|
| 11 | `aws_vpc.main` | `"${var.prefix}-vpc"` |
| 23 | `aws_subnet.public` | `"${var.prefix}-public-subnet-${count.index + 1}"` |
| 34 | `aws_subnet.private` | `"${var.prefix}-private-subnet-${count.index + 1}"` |
| 42 | `aws_internet_gateway.igw` | `"${var.prefix}-igw"` |
| 50 | `aws_eip.nat` | `"${var.prefix}-nat-eip"` |
| 59 | `aws_nat_gateway.nat` | `"${var.prefix}-nat"` |
| 73 | `aws_route_table.public` | `"${var.prefix}-public-route-table"` |
| 86 | `aws_route_table.private` | `"${var.prefix}-private-route-table"` |

```hcl
  # before                          # after
  tags = {                          tags = merge(var.tags, {
    Name = "${var.prefix}-vpc"        Name = "${var.prefix}-vpc"
  }                                 })
```

`serverless/state.tf`: the 3 security groups keep their one-line style.

| Line | Resource | After |
|---|---|---|
| 109 | `aws_security_group.request_handler` | `tags = merge(var.tags, { Name = "${var.prefix}-request-handler-sg" })` |
| 125 | `aws_security_group.agent_runner` | `tags = merge(var.tags, { Name = "${var.prefix}-agent-runner-sg" })` |
| 141 | `aws_security_group.response_handler` | `tags = merge(var.tags, { Name = "${var.prefix}-response-handler-sg" })` |

### 2. The 5 new `tags` inputs

Each of these files gets the block below, appended at the end:

- `common/modules/s3/variables.tf`
- `common/modules/ecr/variables.tf`
- `serverless/modules/agent-runner/variables.tf`
- `serverless/modules/request-handler/variables.tf`
- `serverless/modules/response-handler/variables.tf`

```hcl
variable "tags" {
  type        = map(string)
  description = "Resource tags"
  default     = {}
}
```

What each module does with it:

| Module | Edit |
|---|---|
| `common/modules/s3` | `aws_s3_bucket.source-storage` (`main.tf:9`): `tags = merge(var.tags, { <the 5 current keys, unchanged> }, var.s3_bucket_tags)` (design DD3) |
| `common/modules/ecr` | `module "docker_build_from_ecr"` (`main.tf:12` to `:42`): `ecr_repo_tags = var.tags` |
| `serverless/modules/agent-runner` | its 9 resources in section 3, and `module "agent_runner_lambda"` (`main.tf:295` to `:370`): `tags = var.tags` |
| `serverless/modules/request-handler` | its 10 resources in section 3, and `module "lambda_deployment"` (`main.tf:337` to `:433`): `tags = var.tags` |
| `serverless/modules/response-handler` | its 7 resources in section 3, and `module "response_handler_lambda"` (`main.tf:235` to `:295`): `tags = var.tags` |

The three Lambda modules pass `create_role = false` and `lambda_role = <our role>`, so `tags` on
`terraform-aws-modules/lambda/aws` tags the function and the log group it creates (`use_existing_cloudwatch_log_group =
false`); our role is tagged in section 3.

### 3. The 35 untagged resources

Each gets `tags = var.tags`. The module of each already has `var.tags`, or gets it in section 2.

| Module (`main.tf`) | `tags` input | Lines and resources |
|---|---|---|
| `common/modules/authorizer` | has it | 40 `aws_iam_policy.ssm_secret_policy` |
| `common/modules/redis` | has it | 23 `aws_elasticache_subnet_group.redis` |
| `common/modules/valkey` | has it | 23 `aws_elasticache_subnet_group.valkey` |
| `containerized/modules/agent-runner` | has it | 583 `aws_appautoscaling_target.agent_runner` |
| `serverless/modules/api-gateway` | has it | 222 `aws_cloudwatch_log_group.api_gateway`; 230 `aws_api_gateway_stage.stage` |
| `serverless/modules/websocket-api-gateway` | has it | 102 `aws_iam_policy.route_handler_websocket_api_policy` |
| `serverless/modules/ws-connection-handler` | has it | 14 `aws_iam_role.ws_connection_handler_lambda_role`; 44 `aws_iam_policy.ws_connection_handler_dynamodb_policy` |
| `serverless/modules/agent-runner` | section 2 | 20 `aws_iam_policy.agent_runner_dynamodb_memory_policy`; 50 `..._dynamodb_multimodal_policy`; 83 `..._dynamodb_thread_policy`; 146 `aws_iam_role.agent_runner_lambda_role`; 173 `aws_iam_policy.agent_runner_sqs_policy`; 207 `..._scheduler_policy`; 243 `aws_iam_policy.ssm_secret_policy`; 266 `aws_iam_policy.agent_runner_schedule_store_policy`; 372 `aws_lambda_event_source_mapping.agent_runner_input_queue` |
| `serverless/modules/request-handler` | section 2 | 1 `aws_iam_role.lambda_role`; 32 `aws_iam_policy.lambda_dynamodb_describe_policy`; 61 `..._dynamodb_multimodal_describe_policy`; 93 `..._dynamodb_thread_policy`; 124 `..._response_store_dynamodb_policy`; 158 `..._websocket_connections_dynamodb_policy`; 192 `aws_iam_policy.lambda_sqs_policy`; 218 `..._scheduler_policy`; 254 `aws_iam_policy.ssm_secret_policy`; 277 `aws_iam_policy.lambda_schedule_store_policy` |
| `serverless/modules/response-handler` | section 2 | 64 `aws_iam_role.response_handler_lambda_role`; 94 `aws_iam_policy.response_handler_sqs_policy`; 120 `..._dynamodb_policy`; 151 `..._websocket_connections_dynamodb_policy`; 185 `..._websocket_api_policy`; 211 `..._ssm_secret_policy`; 298 `aws_lambda_event_source_mapping.response_handler_output_queue` |

Count: 1 + 1 + 1 + 1 + 2 + 1 + 2 + 9 + 10 + 7 = 35.

### 4. The 24 module calls

Each gets `tags = var.tags`. `var.tags` is the caller's own input: `containerized/variables.tf:91`,
`serverless/variables.tf:70`, and `common/modules/authorizer/variables.tf` for the authorizer.

| File | Line | Call | Module | Has `tags` in `0.10.2` |
|---|---|---|---|---|
| `containerized/state.tf` | 112 | `redis` | `ak-common` `redis` | yes |
| `containerized/state.tf` | 122 | `valkey` | `ak-common` `valkey` | yes |
| `containerized/state.tf` | 132 | `docker_image` | `ak-common` `ecr` | no, added in section 2 |
| `containerized/state.tf` | 141 | `agent_runner_docker_image` | `ak-common` `ecr` | no, added in section 2 |
| `containerized/state.tf` | 149 | `dynamodb_memory` | `ak-common` `dynamodb` | yes |
| `containerized/state.tf` | 165 | `dynamodb_thread` | `ak-common` `dynamodb` | yes |
| `serverless/state.tf` | 145 | `lambda_source_storage` | `ak-common` `s3` | no, added in section 2 |
| `serverless/state.tf` | 285 | `docker_image` | `ak-common` `ecr` | no |
| `serverless/state.tf` | 293 | `agent_runner_docker_image` | `ak-common` `ecr` | no |
| `serverless/state.tf` | 301 | `response_handler_docker_image` | `ak-common` `ecr` | no |
| `serverless/state.tf` | 309 | `redis` | `ak-common` `redis` | yes |
| `serverless/state.tf` | 319 | `valkey` | `ak-common` `valkey` | yes |
| `serverless/state.tf` | 329 | `dynamodb_memory` | `ak-common` `dynamodb` | yes |
| `serverless/state.tf` | 345 | `dynamodb_multimodal_memory` | `ak-common` `dynamodb` | yes |
| `serverless/state.tf` | 361 | `dynamodb_thread` | `ak-common` `dynamodb` | yes |
| `serverless/state.tf` | 377 | `dynamodb_schedule` | `ak-common` `dynamodb` | yes |
| `serverless/state.tf` | 485 | `websocket_connections` | `ak-common` `dynamodb` | yes |
| `serverless/state.tf` | 509 | `dynamodb_response_store` | `ak-common` `dynamodb` | yes |
| `serverless/state.tf` | 532 | `ws_connection_handler` | `./modules/ws-connection-handler` | local module, has it |
| `serverless/state.tf` | 555 | `request_handler` | `./modules/request-handler` | local, added in section 2 |
| `serverless/state.tf` | 644 | `agent_runner` | `./modules/agent-runner` | local, added in section 2 |
| `serverless/state.tf` | 714 | `response_handler` | `./modules/response-handler` | local, added in section 2 |
| `common/modules/authorizer/state.tf` | 1 | `authorizer_source_storage` | `ak-common` `s3` | no |
| `common/modules/authorizer/state.tf` | 23 | `authorizer_docker_image` | `ak-common` `ecr` | no |

Placement notes:

1. `request_handler`, `agent_runner` and `response_handler` end with `depends_on`; `tags` goes before it (rule 1).
2. `dynamodb_schedule` has a comment between `hash_key` and `ttl_enabled`; `tags` goes after `table_name`.
3. `ws_connection_handler` ends with `websocket_connection_table_arn`; `tags` goes after it.
4. The 4 `lambda-package` calls (`serverless/state.tf:156`, `:167`, `:178`, `common/modules/authorizer/state.tf:12`) get
   no `tags` (design DD4).

### 5. Docs

- `serverless/README.md:499`: the `tags` row's description becomes "Tags for every AWS resource the module creates that AWS
  can tag (see [Tags](#tags))". The type and default columns stay.
- `serverless/README.md`: a `### Tags` section after the inputs table, before `### Authorizer Object Structure`.
- `containerized/README.md` has no inputs table: a `### Tags` section goes under `## Configuration`, before
  `### Scheduling (EventBridge Scheduler)`, and names the input's type and default.
- Each section says, as bullets:
  - which resources `tags` reaches, named for that module (the containerized one names no source bucket, because it uses
    none);
  - the module's own `Name` and `Type` win on a clash, except on the SQS queues (and, on serverless, the source bucket),
    where a `Name` in `tags` wins (design DD3);
  - provider `default_tags` also works, and the resource's own tags win over it;
  - AWS allows at most 50 tags on a resource: the source bucket adds five and an SQS queue four (`Type`, `Name`, `Region`,
    `ResourceName`), so `tags` holds at most 45 keys on serverless and 46 on containerized;
  - on serverless only: the Lambda zip packages (S3 objects) are not tagged.

### Consumer changes

- The examples under `examples/aws-containerized/` and `examples/aws-serverless/` call the published modules. They need no
  edit and get the change when the next release moves the pins.
- Already-tagged calls are verified unchanged, for example `containerized/dynamodb.tf:52`
  (`merge(var.tags, { Type = "WebSocketConnections" })`) and the `queues` modules.

### Config changes

No `AKConfig` change. Terraform: 5 new optional inputs named `tags` (`map(string)`, default `{}`), on internal modules
and on `common/modules/s3` and `ecr`. No input is removed or renamed, and no output changes. A module call written before
the change, with no `tags`, behaves as before.

### Behavioural changes

1. Every taggable resource the modules create carries the caller's `tags`. Intentional: that is what the `tags` input says.
   Users see it after the next release.
2. On the VPC resources and the 3 serverless security groups, the module's `Name` wins over a caller's `Name`. On the S3
   bucket and SQS queues, the caller still wins, as today (design DD3).
3. A caller who sets `Name` in `tags` now sees it on the resources that set no `Name` of their own (IAM, DynamoDB, Redis,
   Valkey, Lambda, ECR).

**Non-changes:** every existing `Name` and `Type` value; every resource address, so nothing is replaced, moved or destroyed;
every output; the provider pin `6.70.0` and the module version pins; `aws_s3_object` stays untagged.

## Implementation decisions

- **SD1: Each edited block keeps its current map layout.**
  - Chosen: multi-line `merge` in the VPC module, one-line `merge` in the security groups.
  - Rejected: one layout everywhere (it reformats lines the change does not need to touch).
- **SD2: A new `variable "tags"` block goes at the end of its `variables.tf`.**
  - Chosen: append it.
  - Rejected: next to `prefix` (the five files order their inputs differently, so there is no common spot).
- **SD3: Validation runs with `terraform init -backend=false`.**
  - Chosen: `inject_dependencies.py` switches the module sources to local paths and also writes `backend.tf` files;
    `-backend=false` skips the backend, so no AWS credentials are needed. `inject_dependencies.py --revert` undoes both.
  - Rejected: validate against the registry sources (the `s3` and `ecr` calls fail against `0.10.2`, which has no `tags`
    input).

- **SD4: `terraform fmt` output is kept only for the added lines.**
  - Chosen: run `terraform fmt` on the edited files, keep the alignment it gives each added `tags` line, and leave every
    other line as it is on `develop`.
  - Rejected: format the 21 files whole (it rewrites unrelated lines in the 13 files that are not `fmt`-clean on `develop`,
    for example `"${var.prefix}"` to `var.prefix` in `common/modules/ecr/main.tf`, and hides the change in the diff).

## Error handling

- A caller's tag that AWS refuses (a key over 128 characters, a value over 256, the reserved `aws:` prefix) fails at
  `terraform apply` with an AWS API error that names the resource, as it already did on every tagged resource. No new
  handling is added.
- A caller with more than 45 tags gets an apply error on the S3 source bucket, with more than 46 on an SQS queue, and with
  more than 49 on the resources that add `Name`. The READMEs state the limit (section 5).

## Testing

No Python code changes, so no pytest file is added or changed. The checks run from the repository root.

Audit (D2, D3). It lists each taggable resource, and each call to a module with a `tags` input, that has no `tags` line,
skipping `.terraform/` folders. It prints nothing when the change is complete:

```bash
python3 - <<'EOF'
import re, subprocess
TAGGABLE = {"aws_iam_policy", "aws_iam_role", "aws_cloudwatch_log_group", "aws_api_gateway_stage",
            "aws_elasticache_subnet_group", "aws_lambda_event_source_mapping", "aws_appautoscaling_target",
            "aws_security_group", "aws_vpc", "aws_subnet", "aws_internet_gateway", "aws_eip", "aws_nat_gateway",
            "aws_route_table", "aws_s3_bucket", "aws_dynamodb_table", "aws_sqs_queue", "aws_lambda_function",
            "aws_lb", "aws_lb_target_group", "aws_lb_listener", "aws_ecs_service", "aws_ecs_task_definition",
            "aws_api_gateway_rest_api", "aws_apigatewayv2_api", "aws_apigatewayv2_stage", "aws_api_gateway_vpc_link",
            "aws_apigatewayv2_vpc_link", "aws_cloudwatch_event_rule", "aws_scheduler_schedule_group",
            "aws_elasticache_cluster", "aws_elasticache_replication_group", "aws_service_discovery_http_namespace"}
NO_TAGS_MODULES = ("modules/lambda-package",)
files = subprocess.run(["git", "ls-files", "ak-deployment/ak-aws/*.tf"], capture_output=True, text=True).stdout.split()
for f in files:
    text = open(f).read()
    for m in re.finditer(r'^(resource|module)\s+"([^"]+)"(?:\s+"([^"]+)")?\s*\{', text, re.M):
        i, depth = m.end(), 1
        while depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0); i += 1
        body = text[m.end():i]
        has_tags = re.search(r'^\s*(tags|ecr_repo_tags)\s*=', body, re.M)
        line = text[:m.start()].count("\n") + 1
        if m.group(1) == "resource" and m.group(2) in TAGGABLE and not has_tags:
            print(f"{f}:{line} {m.group(2)}.{m.group(3)}")
        if m.group(1) == "module" and not has_tags:
            src = re.search(r'source\s*=\s*"([^"]+)"', body).group(1)
            if not src.endswith(NO_TAGS_MODULES):
                print(f"{f}:{line} module {m.group(2)} ({src})")
EOF
```

Format and validation (D4):

```bash
# no edited file becomes fmt-dirty (prints nothing)
for f in $(git diff --name-only origin/develop -- 'ak-deployment/ak-aws/*.tf'); do
  base=$(git show origin/develop:$f | terraform fmt -check - >/dev/null 2>&1 && echo clean || echo dirty)
  now=$(terraform fmt -check $f >/dev/null 2>&1 && echo clean || echo dirty)
  [ "$base" = clean ] && [ "$now" = dirty ] && echo "fmt regression: $f"
done

python3 scripts/deploy/inject_dependencies.py
for d in containerized serverless; do
  (cd ak-deployment/ak-aws/$d && terraform init -backend=false -input=false && terraform validate)
done
python3 scripts/deploy/inject_dependencies.py --revert
git status --short   # only the edited .tf and README files and the spec folder remain
```

Plan checks (D5, D6). They need AWS credentials and are run by a person:

- **D5:** in `examples/aws-containerized/openai-dynamodb-scalable/deploy/` (it sets `tags` at `main.tf:105`) and in one
  `examples/aws-serverless/*/deploy/` folder with `tags = { check = "1084" }` added locally (no serverless example sets `tags`
  today), run `inject_dependencies.py`, then `terraform plan -var-file=<file>` with a variables file that sets
  `vpc_id = null`. Every resource of a type in the audit's `TAGGABLE` set shows the custom tags in `tags_all`. The local
  `tags` edit is not committed.
- **D6:** against an existing deployment of one example built from `develop`, `terraform plan` with this branch's sources
  ends `0 to add, <n> to change, 0 to destroy`, and every change is to `tags` and `tags_all`.

## Done map

| Done item | Proved by |
|---|---|
| D1 | `grep -c 'merge(var.tags' ak-deployment/ak-aws/common/modules/vpc/main.tf` prints `8`; `grep -c 'tags = merge(var.tags, { Name' ak-deployment/ak-aws/serverless/state.tf` prints `3` |
| D2 | the audit prints no `resource` line |
| D3 | the audit prints no `module` line; `grep -c 'variable "tags"'` prints `1` for each of the 5 `variables.tf` files in section 2 |
| D4 | the format and validation commands pass |
| D5 | the D5 plan check |
| D6 | the D6 plan check |
| D7 | `grep -n '^### Tags' ak-deployment/ak-aws/{serverless,containerized}/README.md` finds both sections; `grep -n '(see \[Tags\](#tags))' ak-deployment/ak-aws/serverless/README.md` finds the row |
