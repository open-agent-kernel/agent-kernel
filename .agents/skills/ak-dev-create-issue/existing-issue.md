# Complete an Existing Issue

How `ak-dev-create-issue` completes an issue that already exists, read from its Step 10: when the requester names the issue, or when Step 1 or Step 9 finds one.

1. Read it with `gh issue view <n> --json title,body,author,issueType,labels`.
2. An Epic (`issueType.name` is `Epic`, or the title starts with `[EPIC] `) is never completed or estimated: find the piece to start with (`epic.md`, *The Piece to Start With*) and end as on a split (Output).
3. Otherwise, map its text into the sections, add what is missing, and update it with `gh issue edit <n> --body-file <file>`, adding `--type <type>` when `issueType` is null and the second command of Step 9 lists the type. When `author.login` is not the current user (`gh api user --jq .login`), keep the original body at the end:

   ```markdown
   <details><summary>Original description</summary>

   <the original body, unchanged>

   </details>
   ```

4. With no estimate, or one that the changed items no longer fit, estimate again (Step 5) and set the project fields (Step 9).
5. With an estimate above 8, the issue becomes the Epic (`epic.md`, *Turn an Existing Issue Into the Epic*).
6. Add any missing dependency (Step 7).
