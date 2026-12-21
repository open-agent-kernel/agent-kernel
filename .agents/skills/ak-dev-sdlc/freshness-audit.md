# Freshness Audit

The check that an issue still matches the code, read from `ak-dev-implement-issue` when the work starts and from `ak-dev-reconcile-pr` before its merge.

An issue can sit in the backlog long after it was written, and the code moves on under it. Before any code is written, check that what the issue asks for still holds, and bring the issue up to date when it does not. The audit window runs from the issue's `createdAt` to now.

When no `develop` commit in the window touches the paths the issue cites or touches (the `git log` command below prints nothing), the code under the issue has not moved: report the one line `Freshness audit: skipped, no develop commit on the issue's paths since <date>` and skip the rest.

1. **Gather the evidence.** Use every source below that bears on the issue, and put independent reads in one call (`token-use.md`, rule 5).
   - The issue: its body, its comments, and the state of every issue it links (blocked-by, sub-issues, `References`).
   - The code on the branch, which now matches the latest `develop`: every `path:line` the issue cites, and the code each `R` and `T` touches. For a bug, run its reproduction, or a failing test when one is cheap to write.
   - The commits on `develop` in the window that touch those paths, and the pull requests merged on the same topic in that time.
   - The open pull requests that reference the issue, touch the same files, or aim at the same outcome. Any of them may already do this work or change the ground under it.
   - The open issues on the same topic opened since, found with the search of `ak-dev-create-issue`, Step 1.
   - The decision records that apply, found from the index in `docs/adr/README.md`, and the spec documents that cite the issue's paths, found with `git grep -l -F -e <path> -- docs/specs/` (one `-e` per path). Only those hits are read.
   - The developer, for what none of these settle: the intent behind an item, or a decision made outside GitHub.

   ```bash
   gh issue view <n> --json createdAt,body,comments --jq '{createdAt, body, comments: [.comments[] | {author: .author.login, createdAt, body}]}'
   gh api repos/{owner}/{repo}/issues/<n>/dependencies/blocked_by --jq '.[] | {number, state, title}'
   # issues and pull requests that mention this issue
   gh api repos/{owner}/{repo}/issues/<n>/timeline --paginate --jq '.[] | select(.event=="cross-referenced") | .source.issue | {number, state, title, pr: (.pull_request != null)}'
   git log --since=<createdAt> --oneline origin/develop -- <the paths the issue cites or touches>
   gh pr list --state merged --search "<keywords> merged:>=<createdAt date>" --limit 20 --json number,title,mergedAt
   # open pull requests that touch the same files; the list holds only the first 100 files of each,
   # so a pull request with more is read in full with the second command
   gh pr list --state open --limit 1000 --json number,title,url,changedFiles,files --jq '.[] | select(.changedFiles > 100 or any(.files[]; .path | test("<path regex>"))) | {number, title, url, changedFiles}'
   gh api --paginate repos/{owner}/{repo}/pulls/<m>/files --jq '.[].filename | select(test("<path regex>"))'
   ```

2. **Judge each item.** Give each `R`, `T` and `D`, and each fact under `Problem`, one verdict:

   | Verdict | Meaning |
   |---|---|
   | holds | still true and still needed as written; a moved line number alone still holds |
   | reworded | still needed, but a name, path, behaviour or limit in it has changed |
   | delivered | `develop` already does it |
   | obsolete | no longer needed, or what it rests on is gone |
   | taken | an open pull request already does it |
   | new | work the issue misses, which the audit found |

3. **Act on the verdicts.**
   - Every item holds: report the one line `Freshness audit: the issue holds` and continue.
   - An item is `taken`, or the whole issue is `delivered` or `obsolete`: stop before writing code. Name the pull request or commit, and ask the developer whether to continue, narrow the issue or close it.
   - Items are `reworded`, `delivered` or `obsolete`: show the developer each one before and after, with its evidence. On their word, run `ak-dev-create-issue` on the issue (its Step 10) to apply the changes. A `delivered` or `obsolete` item is struck through with its reason (`ak-dev-sdlc`, *Definition of Done and IDs*, rule 2). The estimate is redone and, above 8 points, the issue is split. A split ends this run: the issue becomes the Epic, and the handover block names the piece that `ak-dev-create-issue` picks, for `ak-dev-implement-issue` to start on its own branch.
   - `new` work that serves this issue's outcome is added to the issue the same way. Work outside that outcome becomes a follow-up issue made with `ak-dev-create-issue`, listed under `References`, or under `Dependencies` when this issue cannot finish without it.
   - On the full path, any change to the issue leaves the spec set stale: stop with `State: blocked` and `Next: ak-dev-write-spec`, which realigns all three documents before implementation resumes. On the short path, continue from the updated issue.
4. **Stop and ask when the choice is not clear.** When the evidence does not settle a verdict, or no option is safe to take, stop and ask the developer: name what is unclear, what was checked, and the options. Never guess an issue item. With no person present, write the findings and the proposed changes under `Open questions` of the issue, and end with `State: blocked` and `Needs human: <the decision>`.
5. **Report the audit** in the stage report:

   ```text
   Freshness audit: since <createdAt date>, <n> commits on the issue's paths, <n> open pull requests checked
   Verdicts: <item: verdict, comma separated; or all hold>
   Issue changes: <applied, proposed, or none>
   Follow-up issues: <#n, comma separated; or none>
   ```
