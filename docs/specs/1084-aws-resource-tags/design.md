# #1084: Every taggable AWS resource carries the caller's tags

- **Issues:** #1084
- **Status:** In review
- **Readers:** the maintainer who approves it, then the agent that writes `spec.md` from it.

## In one minute

- **What users do:** they pass `tags` to our AWS modules, for example `tags = { team = "payments", env = "prod" }`.
- **What they expect:** every AWS resource the modules create carries those tags, so the AWS bill, the ownership reports and
  the clean-up scripts can filter by them.
- **What happens today:** 74 resources and module calls drop the tags on the way down. The whole VPC, the serverless Lambda
  functions and their IAM roles, every DynamoDB table, and Redis and Valkey are missing from a `team = payments` view.
- **What this change does:**
  - it passes `var.tags` down to every resource that AWS lets you tag, in one pull request;
  - it keeps each resource's own `Name` and `Type` tags;
  - it tells users in the READMEs what `tags` covers.

### An example

A team deploys the serverless module with `tags = { team = "payments" }` and lets it create the VPC, then opens the AWS
console.

| Resource | Tags today | Tags after this change |
|---|---|---|
| Input queue (SQS) | `team`, `Name`, ... | the same |
| VPC, subnets, NAT gateway | `Name` only | `team`, `Name` |
| Agent runner Lambda and its IAM role | none | `team` |
| Memory table (DynamoDB) | none | `team` |
| Redis cluster | none | `team` |
| Lambda image repository (ECR) | none | `team` |

## Where the tags get lost today

Tags travel from the user's `main.tf`, to our root module, to the inner modules, to each AWS resource. Today they are lost
at four kinds of break (the dashed arrows). This change closes all four.

```mermaid
flowchart LR
    U["User's main.tf<br/>tags = { team = payments }"] --> R["Root module<br/>serverless / containerized"]

    R -- "passes tags" --> Q["queues module"] --> QR["SQS queues<br/>already tagged"]
    R -- "passes tags" --> V["vpc module"] -. "① ignores tags" .-> VR["VPC, subnets, NAT"]
    R -. "② never passes tags" .-> D["dynamodb / redis / valkey<br/>ws-connection-handler"] --> DR["tables, clusters,<br/>WS handler Lambda"]
    R -. "③ module has no tags input" .-> L["agent-runner / request-handler<br/>response-handler / s3 / ecr"] --> LR["Lambdas, IAM roles,<br/>source bucket, ECR"]
    R -- "passes tags" --> A["authorizer module"] -. "④ inner modules get no tags" .-> AR["its bucket, ECR repo"]

    classDef ok fill:#ddf1ee,stroke:#0a7c6e,color:#06332d
    classDef bad fill:#fde4e1,stroke:#c0392b,color:#5c1a12
    class QR ok
    class VR,DR,LR,AR bad
```

| Break | What goes wrong | Count | Examples (paths under `ak-deployment/ak-aws/`) | The fix |
|---|---|---|---|---|
| ① A resource ignores `tags` | it sets a fixed map, or no `tags` at all | 11 + 35 | the VPC module's 8 resources (`common/modules/vpc/main.tf:11` to `:86`); 3 serverless security groups (`serverless/state.tf:109`, `:125`, `:141`); IAM roles and policies; the API stage and its log group; ElastiCache subnet groups; event source mappings; the autoscaling target | add `var.tags` to the resource |
| ② The root never passes `tags` | the module accepts `tags` but defaults it to `{}`, so nothing fails | 13 | DynamoDB, Redis and Valkey in both roots; the WebSocket connection handler (`serverless/state.tf:532`) | add `tags = var.tags` to the call |
| ③ The module has no `tags` input | there is nowhere to pass the tags | 5 modules, 9 calls, 4 community calls | `common/modules/s3` and `ecr`; `serverless/modules/agent-runner`, `request-handler` and `response-handler` | add the input, pass it in, and pass it on to the community module inside |
| ④ A module inside a module | the authorizer calls `s3` and `ecr` without tags | 2 | `common/modules/authorizer/state.tf:1`, `:23` | same as ② |

Total: 11 + 35 resources, 13 + 9 + 2 = 24 module calls, and 4 community-module calls, which is 74.

A few more facts shape the design:

- **The roots load `common/` from the Terraform registry, pinned to `0.10.2`** (32 pins in `ak-deployment/ak-aws`). The
  roots and the authorizer will pass `tags` to `s3` and `ecr`, which only get the input in this change. Against `0.10.2`,
  `terraform validate` fails on those calls until the next release publishes `ak-common` and moves the pins
  (`scripts/update_terraform_versions.py`).
- **DynamoDB, Redis, Valkey and the VPC module already accept `tags` in `0.10.2`**
  (`git show v0.10.2:ak-deployment/ak-aws/common/modules/<name>/variables.tf`). The calls to them work against the current
  pin.
- `common/modules/lambda-package` has no `tags` input either. Its only resource is an S3 object, which stays untagged
  (DD4), so it needs none.
- Every tagged resource already in the modules (80 blocks, such as the queues, the ECS service and the authorizer Lambda)
  stays as it is.

## Design decisions

| # | Decision in short |
|---|---|
| DD1 | Each module tags its own resources. We don't rely on the user's provider settings. |
| DD2 | If the user's tags and the module's tags share a key, the module wins. |
| DD3 | The SQS module and the S3 bucket keep their current order, so nothing changes for current users. |
| DD4 | S3 objects stay untagged. |
| DD5 | Community modules get the tags through the tag input they already have. |
| DD6 | Module calls pass the user's tags as they are, with no extra `Type` key. |
| DD7 | One PR changes `common/` and the roots together. |

- **DD1: Each module tags its own resources from its `tags` input.**
  - Chosen: `tags = var.tags`, or `merge(var.tags, {...})`, on every taggable resource and module call.
  - Rejected: telling users to set `default_tags` on their own `provider "aws"` block instead (it is opt-in and easy to miss,
    and the modules would still ignore their own `tags` input).
  - Rejected: a `provider "aws"` block with `default_tags` inside our modules (a module with its own provider block cannot be
    used with `count`, `for_each` or `depends_on`, and our roots use `count` on modules such as `vpc`).
  - Why: users can still set `default_tags` as well. The provider merges both, and the resource's own tags win.
- **DD2: On a key clash, the module's own tag wins.**
  - Chosen: `merge(var.tags, { Name = ... })`. The module's keys come last, and the last one wins.
  - Rejected: caller wins (a caller's `Name` would give every VPC resource the same `Name`, which breaks the console views
    that list subnets and route tables by `Name`).
  - Example:

    ```hcl
    # the user passes:   tags = { team = "payments", Name = "my-app" }
    # the VPC sets:      merge(var.tags, { Name = "${var.prefix}-vpc" })
    # the VPC gets:      { team = "payments", Name = "demo-vpc" }   # team kept, the VPC keeps its own Name
    ```

- **DD3: The SQS module and the S3 bucket keep their current merge order.**
  - Chosen: no change. `common/modules/sqs/main.tf:62` puts `var.tags` last, and `common/modules/s3/main.tf:9` puts
    `s3_bucket_tags` last. The new `tags` input of `s3` goes first: `merge(var.tags, {module keys}, var.s3_bucket_tags)`.
  - Rejected: flip them to match DD2 (it changes the tags of callers who set `Name` today, and nothing is reported broken).
- **DD4: S3 objects are not tagged.**
  - Chosen: `aws_s3_object.source_code` (`common/modules/lambda-package/main.tf:13`) stays untagged, and `lambda-package`
    gets no `tags` input, because it has nothing else to tag.
  - Rejected: tag it (an S3 object takes at most 10 tags, so a caller with 11 tags would get a failed apply; cost reports
    group S3 cost by bucket, and the bucket is tagged).
- **DD5: Wrapped community modules get the caller's tags through their own tag input.**
  - Chosen: `tags` on `terraform-aws-modules/lambda/aws`, which tags the function and its log group (it is given our IAM
    role, `create_role = false`, so the role is tagged on our side). `ecr_repo_tags` on its `docker-build` sub-module,
    which tags the ECR repository (`variables.tf:68` and `main.tf:47` of that module at `v7.20.0`).
  - Why: they are what the modules offer. There is nothing to choose between.
- **DD6: Module calls pass `tags = var.tags`, with no `Type` key added.**
  - Chosen: `tags = var.tags`.
  - Rejected: `merge(var.tags, { Type = "..." })` per call, as `containerized/dynamodb.tf:52` and the queue modules do (it
    adds tag keys that no requirement asks for, and each key the module adds is one fewer the user can set under the AWS
    limit of 50).
- **DD7: `common/` and the roots change in one pull request.**
  - Chosen: one PR. Validation and the plan check run with the `ak-common` sources switched to local paths by
    `scripts/deploy/inject_dependencies.py`, which CI already uses.
  - Rejected: release `common/` first, then change the roots in a second PR (two releases for one fix, with roots that
    ignore tags in between).
  - Why: users get both together at the next release, which moves the `ak-common` pins.

```mermaid
flowchart LR
    PR["One PR<br/>common/ + roots"] --> T["Checked with local sources<br/>(inject_dependencies.py)"]
    T --> M["Merged to develop"]
    M --> REL["Next release<br/>publishes ak-common<br/>and moves the 0.10.2 pins"]
    REL --> USR["Users upgrade:<br/>terraform plan shows<br/>tag updates only"]
```

## Requirements

### Tag every taggable resource

- Every resource `ak-deployment/ak-aws` creates, of a type the AWS provider `6.70.0` lets you tag, has every key and value
  of the caller's `tags` (R1, T1).
  - The one exception is `aws_s3_object` (DD4).
  - Types the provider cannot tag stay as they are: policy attachments, inline role policies, Lambda permissions, API
    Gateway resources, methods, integrations, deployments and responses, the API Gateway account, the authorizer, the
    signing jobs, and the S3 bucket settings (policy, versioning, encryption, public access block).
- Each resource that has a `Name` or `Type` tag today keeps it with the same value (R2, T2).
- A resource that has its own tag keys uses `merge(var.tags, {...})`. A resource with none uses `tags = var.tags` (T2).

### Module inputs and calls

- These five modules gain `variable "tags"` (`map(string)`, default `{}`, description "Resource tags", the wording the roots
  use) (T1):
  - `common/modules/s3`, `common/modules/ecr`;
  - `serverless/modules/agent-runner`, `serverless/modules/request-handler`, `serverless/modules/response-handler`.
- `common/modules/lambda-package` gets no `tags` input (DD4).
- Every module call in the two roots and in `common/modules/authorizer/state.tf` passes `tags = var.tags` to every module
  that has the input: 24 calls (T1, DD6).
- The 4 community-module calls inside `ecr` and the 3 serverless Lambda modules pass the module's `tags` on (DD5).

### No disruptive change

- An existing deployment upgrades with a plan whose changes are in-place tag updates only: no replace, no destroy (R3).
- No version pin changes: the provider stays at `6.70.0`, and the community and `ak-common` module pins stay (T3).
- The `tags` default stays `{}`, so a caller that sets no tags sees no change apart from the `Name` and `Type` tags the
  resources already had (R3).

### Docs

- The `tags` row of `serverless/README.md:499` says that `tags` applies to every taggable resource and links to a new "Tags"
  section. `containerized/README.md` has no inputs table, so it gets the "Tags" section under `## Configuration` (R4).
- Both READMEs say that provider `default_tags` also works, and that a module's own `Name` and `Type` win on a clash (DD1, DD2).
- Both READMEs say that AWS allows at most 50 tags on a resource and how many the module adds itself: the S3 source bucket
  adds five (`common/modules/s3/main.tf:9`) and an SQS queue four (`Type` from the `queues` module, then `Name`, `Region` and
  `ResourceName` from `common/modules/sqs/main.tf:62`). So `tags` should hold at most 45 keys on serverless, which has the
  bucket, and 46 on containerized, which does not.

## Definition of done

- [ ] **D1:** The VPC module's 8 resources and the 3 serverless security groups use `merge(var.tags, { Name = ... })`: `grep -c 'merge(var.tags' ak-deployment/ak-aws/common/modules/vpc/main.tf` prints `8`.
- [ ] **D2:** The 35 taggable resources that have no `tags` line today have one; the audit command in `spec.md` prints no untagged taggable resource for `ak-deployment/ak-aws`.
- [ ] **D3:** The 5 modules have a `tags` input, the 24 module calls pass `tags = var.tags`, and the 4 community-module calls pass `tags` or `ecr_repo_tags`.
- [ ] **D4:** No `.tf` file this change edits fails `terraform fmt -check` where it passed on `develop` (13 of the 21 edited files already fail it there, so a repository-wide check cannot pass), and `terraform validate` passes for `containerized` and `serverless`, with the `ak-common` sources switched to local paths by `scripts/deploy/inject_dependencies.py`.
- [ ] **D5:** `terraform plan` for one containerized and one serverless example, with custom tags, `vpc_id = null` and the sources switched to local paths, shows the custom tags on every taggable resource it creates.
- [ ] **D6:** `terraform plan` against an existing deployment of one example, built from `develop`, shows only in-place tag updates: no replace, no destroy.
- [ ] **D7:** The serverless README's `tags` row points to a new "Tags" section, and both READMEs have one: it says what `tags` covers, mentions provider `default_tags`, and gives the key limit (45 for serverless, 46 for containerized).
- [ ] **Standard items:** tests; `make lint-check-all`; docs; dev skills; bundled skills; changelog; example; migration note

## Non-goals

- A CI check that fails a pull request adding an untagged resource, and an architecture decision record for the rule. They
  are new tooling, not part of the tag fix, so this issue leaves them out.
- Azure and GCP modules. They have their own `tags` and `labels` gaps.
- Changing the SQS module's or the S3 bucket's merge order (DD3).
- Tags on S3 objects (DD4).
- Required tag keys, tag policies or tag validation.
- New tag keys that the modules add by themselves, such as `Type` or a version tag (DD6).

## Open questions

None.
