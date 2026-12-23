# #1084: Every taggable AWS resource carries the caller's tags, implementation plan

- **Issues:** #1084
- **Follows:** `design.md` and `spec.md`
- **Readers:** the agent that implements it, then a maintainer tracking progress.

## Progress

- [x] Iteration 1: Fix the 11 fixed tag maps
- [x] Iteration 2: Tag the resources in `common/` and pass `tags` from the authorizer
- [x] Iteration 3: Tag the serverless modules and their calls
- [x] Iteration 4: Pass `tags` in the containerized root
- [ ] Iteration 5: Tests (D4 done; D5 and D6 wait for a person with AWS credentials)
- [x] Iteration 6: Sync docs, skills and changelog

Before each iteration's Verify, run `terraform fmt` on that iteration's files and keep only the alignment it gives the added
lines (spec, placement rule 2; SD4).

## Iteration 1: Fix the 11 fixed tag maps

- **Goal:** the VPC module's 8 resources and the 3 serverless security groups merge `var.tags` under their own `Name`.
- **Files:** `ak-deployment/ak-aws/common/modules/vpc/main.tf`, `ak-deployment/ak-aws/serverless/state.tf`.
- **Steps:**
  1. Wrap the 8 VPC maps in `merge(var.tags, {...})` (spec, section 1; SD1).
  2. Replace the 3 security group maps with the one-line `merge` of spec, section 1.
- **Closes:** D1.
- **Verify:** `grep -c 'merge(var.tags' ak-deployment/ak-aws/common/modules/vpc/main.tf` prints `8`;
  `grep -c 'tags = merge(var.tags, { Name' ak-deployment/ak-aws/serverless/state.tf` prints `3`.

## Iteration 2: Tag the resources in `common/` and pass `tags` from the authorizer

- **Goal:** every taggable resource and module call under `common/` takes `tags`.
- **Files:** `common/modules/s3/{main,variables}.tf`, `common/modules/ecr/{main,variables}.tf`,
  `common/modules/authorizer/{main,state}.tf`, `common/modules/redis/main.tf`, `common/modules/valkey/main.tf` (all under
  `ak-deployment/ak-aws/`).
- **Steps:**
  1. Add the `tags` input to `s3` and `ecr`, merge it into the bucket's tags, and pass it as `ecr_repo_tags` (spec,
     section 2; SD2).
  2. Add `tags = var.tags` to the authorizer's IAM policy and the two ElastiCache subnet groups (spec, section 3).
  3. Pass `tags = var.tags` in the authorizer's `s3` and `ecr` calls (spec, section 4).
- **Closes:** none (D2 and D3 close once every module is done, in iteration 4).
- **Verify:** the spec's audit prints no line under `ak-deployment/ak-aws/common/`.

## Iteration 3: Tag the serverless modules and their calls

- **Goal:** every taggable resource and module call under `serverless/` takes `tags`.
- **Files:** `serverless/modules/{agent-runner,request-handler,response-handler}/{main,variables}.tf`,
  `serverless/modules/{api-gateway,websocket-api-gateway,ws-connection-handler}/main.tf`, `serverless/state.tf` (all under
  `ak-deployment/ak-aws/`).
- **Steps:**
  1. Add the `tags` input to the three Lambda modules, pass it to the community Lambda module in each, and tag their 26
     resources (spec, sections 2 and 3).
  2. Tag the 5 resources in `api-gateway`, `websocket-api-gateway` and `ws-connection-handler` (spec, section 3).
  3. Pass `tags = var.tags` in the 16 serverless calls of spec, section 4, minding placement notes 1 to 4.
- **Closes:** none.
- **Verify:** the spec's audit prints no line under `ak-deployment/ak-aws/serverless/`.

## Iteration 4: Pass `tags` in the containerized root

- **Goal:** every taggable resource and module call under `containerized/` takes `tags`.
- **Files:** `containerized/state.tf`, `containerized/modules/agent-runner/main.tf` (under `ak-deployment/ak-aws/`).
- **Steps:**
  1. Tag `aws_appautoscaling_target.agent_runner` (spec, section 3).
  2. Pass `tags = var.tags` in the 6 containerized calls of spec, section 4.
- **Closes:** D2, D3.
- **Verify:** the spec's audit prints nothing; `grep -c 'variable "tags"'` prints `1` for each of the 5 `variables.tf`
  files of spec, section 2.

## Iteration 5: Tests

- **Goal:** the edited modules format and validate with local sources, and a real plan shows the tags with in-place updates
  only.
- **Files:** none committed. `inject_dependencies.py` edits module sources and writes `backend.tf` files, and its
  `--revert` undoes them.
- **Steps:**
  1. Run the format and validation commands of spec, *Testing* (SD3), and confirm `git status --short` afterwards lists
     only this change's files.
  2. Ask the person to run the D5 and D6 plan checks of spec, *Testing*, with their AWS credentials, and record what they
     report: for D5, that the custom tags appear on every taggable resource; for D6, the plan summary line.
- **Closes:** D4, D5, D6.
- **Verify:** `terraform validate` prints `Success!` for `containerized` and `serverless`; the person's D5 plan shows the
  custom tags; the person's D6 plan reads `0 to add, <n> to change, 0 to destroy`, with every change to `tags` and
  `tags_all`.

## Iteration 6: Sync docs, skills and changelog

- **Docs:** update `ak-deployment/ak-aws/serverless/README.md` (the `tags` row at line 499) and
  `ak-deployment/ak-aws/containerized/README.md` (a new "Tags" section) as spec, section 5 says.
  Run `ak-dev-sync-docs-from-branch`. The docs site (`docs/docs/`) has no page that lists the Terraform inputs, so it needs
  no update: `grep -rn 'var.tags\|tags = {' docs/docs` prints nothing.
- **Skills:** no dev skill under `.agents/skills/` and no bundled skill under `ak-py/src/agentkernel/skills/` describes the
  AWS `tags` input (`grep -rln -E 'ak-aws|terraform' .agents/skills ak-py/src/agentkernel/skills | xargs grep -n 'var.tags'`
  prints nothing). Run `ak-dev-sync-skills-from-branch` to confirm.
- **Changelog:** run `ak-dev-sync-changelog-from-branch`. One fragment, `changelog.d/1084.fixed.md`: the AWS modules now
  apply `tags` to every resource that AWS can tag (the VPC, the Lambda functions and their IAM roles, DynamoDB, Redis,
  Valkey, ECR and more), and the module's own `Name` wins on a clash.
- **Migration note:** the same fragment says that upgrading shows in-place tag updates only.
- **Closes:** D7, and the standard items.
- **Verify:** `ls changelog.d/1084.fixed.md`; `grep -n '^### Tags' ak-deployment/ak-aws/{serverless,containerized}/README.md`
  finds both sections; `make lint-check-all` passes.
