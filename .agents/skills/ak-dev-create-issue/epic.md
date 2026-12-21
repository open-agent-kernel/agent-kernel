# Epics

How `ak-dev-create-issue` splits work above 8 points into an Epic, turns an existing issue into one, and picks the piece to start with. Read from its Step 6 when an estimate is above 8, and from `existing-issue.md` for an Epic or an issue that grows above 8 points.

## Split the Work

1. Split the work into the fewest issues that each come to 8 points or less. Aim for pieces of 3 to 8 points. Do not cut the work into 1- or 2-point fragments unless a piece is naturally that small.
2. Split by outcome, not by layer. Each piece delivers one result a user or caller can see, has its own `R` and `D` items, tests and docs, and can merge on its own. "Write the code", "write the tests" and "update the docs" as three issues is not a valid split.
3. When no split brings every piece to 8 or less, unknowns remain. Put them under `Open questions` and ask the requester; with no person present, end with `State: blocked`.
4. Create one parent issue of type `Epic`, with the title prefix `[EPIC] `. It holds `Summary`, `Problem`, `Out of scope`, `References` and the ordered list of its pieces. It has no estimate of its own: its size is the sum of its pieces. Specs, branches and pull requests run on the pieces, never on the Epic.
5. Each piece is a normal issue from its own template (Steps 2 to 5), attached to the Epic as a sub-issue in Step 9. A piece that needs another piece first lists it under `Dependencies` (Step 7).

## Turn an Existing Issue Into the Epic

When an existing issue comes to more than 8 points, propose the split above and apply it only on the requester's word (`ak-dev-sdlc`, *Review Stops and Questions*, rule 5). The existing issue becomes the Epic, so its number, discussion and links stay. Only the pieces are new issues.

1. Edit it into the Epic: `--type Epic` (when the second command of Step 9 lists it), the `[EPIC] ` title prefix, the Epic's sections, and its former body in the `Original description` block of `existing-issue.md`, whoever wrote it.
2. Clear its `Estimate` and `Size` on the project, because an Epic has neither. The project and field ids are found as in Step 9. Name a call that fails in the report.

   ```bash
   # the issue's items on projects
   gh api graphql -F owner='{owner}' -F name='{repo}' -F n=<n> -f query='query($owner:String!,$name:String!,$n:Int!){repository(owner:$owner,name:$name){issue(number:$n){projectItems(first:10){nodes{id project{id number}}}}}}' --jq '.data.repository.issue.projectItems.nodes[]'
   gh project item-edit --id <item-id> --project-id <project-id> --field-id <estimate-field-id> --clear
   gh project item-edit --id <item-id> --project-id <project-id> --field-id <size-field-id> --clear
   ```

## The Piece to Start With

The handover block's `Issue:` names the first piece, in the Epic's order, that is open and has no open blocker. List the pieces, then read the open blockers of each open piece, in order, until one has none:

```bash
gh api --paginate repos/{owner}/{repo}/issues/<epic>/sub_issues --jq '.[] | {number, state, title}'
gh api --paginate repos/{owner}/{repo}/issues/<m>/dependencies/blocked_by --jq '.[] | select(.state == "open") | .number'
```

- Every piece is closed: `State: done`, `Issue:` the Epic, and `Next: none`. The report says the Epic can be closed.
- Every open piece has an open blocker: `State: blocked`, `Issue:` the Epic, and `Needs human:` names each open blocker.
