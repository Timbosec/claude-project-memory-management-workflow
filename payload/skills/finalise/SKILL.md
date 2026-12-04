---
# The menu shows /finalize; the folder name keeps /finalise working too.
name: finalize
description: Session-close doc review — captures decisions, fixes and lessons into decisions.md and memory before context clears.
disable-model-invocation: true
---

<definitions>
- `<project root>`: the git top-level directory of this session's repo.
- `<memory dir>`: `~/.claude/projects/<project root's absolute path, every / replaced by ->/memory/`.
- The run's write list: every file this run writes, with its repo. Step 7 commits from this list.
</definitions>

<global_constraints>
- Writes: save each change to disk when it is approved (the three writes step 3 exempts, when they
  are made), and add its path to the run's write list.
  Commit nothing until step 7.
- Two repos: `<project root>` (decisions.md, backlog.md, the project ledger) and `~/.claude`
  (CLAUDE.md, the rule files, lesson-candidates.md, under-explained-cases.md). If either is not a
  git repo, its writes are saved but not committed: say so once, and don't offer to initialise it.
- `<memory dir>` is never committed, even when `~/.claude` is a repo. Leave memory files untracked.
- Push a repo only if a `CLAUDE.md` explicitly pre-authorizes routine pushes of it: the project's
  for `<project root>`; the project's or `~/.claude/CLAUDE.md` for `~/.claude`. Otherwise ask.
  Never infer permission from a past push, a memory note or the decision log.
</global_constraints>

Copy this checklist into your reply and tick items off as you go:

```
- [ ] 1 Sweep the session (recover compacted messages first)
- [ ] 2 Cross-check candidates against existing docs
- [ ] 3 Triage, then propose survivors one at a time
- [ ] 4 Move outstanding work into backlog.md
- [ ] 5 Run the three checks; answer every flag
- [ ] 6 Replace the Next up block
- [ ] 7 Commit the write list, push per the rules, report
```

<routing_logic>
A lesson is a mistake that cost or nearly cost something: the user caught something wrong by a
standard that already existed (the facts, the task, an instruction in force); it took several
attempts; or a wrong result reached, or nearly reached, a file, plan, report or the user. A
preference the user states for the first time is feedback. A better approach with no failure behind
it is a decision. Route each lesson by the first row that fits:

| Condition | First case goes to | Second, contrasting case promotes to |
| :--- | :--- | :--- |
| (a) Generalises across projects | `~/.claude/lesson-candidates.md` | The actor's home (below) |
| (b) Recurs in this project and should be enforced every time | `<project root>/lesson-candidates.md` | `<project root>/CLAUDE.md` |
| (c) A one-off fact or decision | Memory or `decisions.md` | Not gated |

Actor's home, for (a), by who performs the action the rule governs:
- the agent editing a standing doc or memory → `~/.claude/writing-standing-docs.md`
- the agent or user writing a brief or prompt for an agent, or the agent verifying its checkpoint
  → `~/.claude/writing-executor-briefs.md`
- the agent proving a test can fail → `~/.claude/skills/proving-tests-can-fail/SKILL.md`
- the agent at any other moment → `~/.claude/CLAUDE.md` § Working rules

- One case is a candidate: write it to the ledger and touch no rule file. Promotion writes the rule
  to its home and logs both cases in the ledger's origin log.
- An amendment that sharpens an existing rule needs its own second case, and re-derives its home.
- Write the entry's `Case:` and `What a second case would need to show:` about the mechanism, not
  the symptom, so a later match is on substance rather than wording.
- Split, don't copy: a rule-shaped core goes to its ledger; a one-off residue not already recorded
  goes to memory or `decisions.md`, with a one-way note saying where the rule went.
- Route on what this session can see. Matching against other projects' ledgers is `/memory-audit`'s
  job. User-level files never link to project files; an origin log names the project in prose.
</routing_logic>

<triage_panel_schema>
Each candidate gets its own question panel, except the three writes step 3 exempts. The question
field opens with these lines:

    File:     <every path it writes: a new memory also needs its MEMORY.md line;
               a promotion also needs its cases in the ledger's origin log>
    Problem:  <what goes wrong, in one or two plain sentences>
    Proposal: <what the new text would do about it>
    Actor:    <who performs the action it governs> → <that actor's home>
    Evidence: <number of real cases; "provisional — single observed case" if one>
              (rule-shaped candidates only)

- `Problem:` must still make sense with every identifier struck out (task numbers, filenames,
  function names); keep identifiers as trailing pointers.
- `Actor:` states a fact. If its home differs from `File:`, fix the routing before asking. If the
  actor is unclear, say so.
- The apply option's preview holds the exact text to write. The options are apply and reject.

<examples>
<example>
    File:     <project root>/decisions.md
    Problem:  One data source labels an item with a word our code reads as "not available yet",
              so valid results under that label were discarded for weeks.
    Proposal: Record why the fix is a narrow exception for that source: a second source uses a
              near-identical label for a genuinely different state.
    Actor:    the agent recording a shipped fix → decisions.md
</example>
<example>
    File:     ~/.claude/CLAUDE.md § Working rules; ~/.claude/lesson-candidates.md (origin log)
    Problem:  A keyword search that found nothing was reported as "it isn't there", and the claim
              was wrong because the idea was worded differently.
    Proposal: Promote the waiting candidate: a report that something is missing says what was
              searched and how.
    Actor:    the agent at any other moment → ~/.claude/CLAUDE.md § Working rules
    Evidence: two real cases, from different projects
</example>
</examples>
</triage_panel_schema>

<execution_steps>
<step number="1" name="Sweep the session">
<intent>Catches decisions, fixes and lessons before the context clears, including any that a
compaction already removed.</intent>

From `<project root>` run `python3 ${CLAUDE_SKILL_DIR}/scripts/list_compacted_messages.py`. It
lists the user's messages since the last `/finalise`, each marked COMPACTED or IN-CONTEXT.
- Exit 2, or it cannot read the transcript: tell the user in one line, then sweep what you can see.
  This is not the same as "no compaction".
- "no compaction since the last /finalise": sweep as usual.
- Otherwise, for each COMPACTED message that looks like a decision, feedback or a lesson, run the
  script with `--around <line>` and read what came before and after it. Note its date and model.
  Keep what the transcript shows separate from guesses about why. If a message is ambiguous (a new
  preference, or a mistake by an existing standard?), put the excerpt to the user in the text that
  ends your turn before writing anything.

Then sweep the session for:
- Decisions and the trade-offs behind them
- Bugs fixed whose root cause is worth remembering
- New patterns, tools or behaviours found
- Anything that contradicts or supersedes an existing memory
- Feedback from the user on approach, tone or process
- Lessons: route each with `<routing_logic>`
- Thread state in `backlog.md`. Closed: replace the Open entry with a one-line stub under Closed
  (date, task number, title, commit, `decisions.md` pointer if it has a rationale). Advanced,
  including a changed scope or blocker: update the entry in place with what shipped and what is
  left. Write it without a panel (step 3) and add `backlog.md` to the write list. Never renumber
  tasks; `decisions.md` cites them.
- Under-explained moments: the user asked "what is X?" about a term used as if they knew it. Append
  each to `~/.claude/under-explained-cases.md` (entry format in the file) without a panel, and
  add it to the write list. Only unambiguous cases; "tell me more about X" is not one. At about ten
  entries, propose re-evaluating the working rule the file serves.
</step>

<step number="2" name="Cross-check">
<intent>Stops duplicates, and notices when today's case is the second one a parked lesson was
waiting for.</intent>

- For every lesson, check the ledger the routing picked. If today's case is the second,
  contrasting case for an entry there, the outcome is a promotion, not a new entry.
- Check `<project root>/decisions.md`, `<memory dir>/MEMORY.md` and any memory file it points to.
- Check the rule's home. A candidate that sharpens an existing rule proposes an amendment.
- Before proposing a new or reworded rule, read `~/.claude/writing-standing-docs.md` and check the
  rule against its "Before a new or reworded rule goes in" list.
</step>

<step number="3" name="Triage and propose">
<intent>Spends the user's attention only on what would change a future action.</intent>

For each candidate, name the future moment that goes differently because it was written down. If
you can't, drop it. Most sessions produce nothing, which is a normal result; don't drop a real one
to keep the count low. Ask about each survivor using `<triage_panel_schema>`. Write nothing until
it is approved.
Three writes skip the panel because they record rather than instruct: a first case parked in a
ledger, an under-explained entry, and a backlog thread closed or updated to match what this session
committed. List each in step 7's report.
- Applied: write it, add it to the write list, then re-read the enclosing section and remove
  wording the new text supersedes.
- Rejected: move on and log nothing.
</step>

<step number="4" name="Save outstanding work">
<intent>Moves work tracked only in the session into the backlog before `/clear` erases it.</intent>

Anything recording outstanding work that won't survive `/clear` (a harness task list, a plan or a
to-do list held only in the conversation) goes into `backlog.md` under Open or Closed. Propose each
move with apply/reject and the exact text in the preview. Write the content, never a pointer such as
"see the task list". Check the scratchpad for work products (a plan, a measurement) and propose
moving them into the repo, or say they are disposable. State what you checked and what you found,
including "nothing outside the backlog".
</step>

<step number="5" name="Run the checks">
<intent>Catches index, backlog and context-size problems that code can find.</intent>

Answer every item a report lists: fix it, move it, or say why it stays. "Still correct" is an
answer; silence is not.
1. `python3 ${CLAUDE_SKILL_DIR}/scripts/check_memory_index.py <memory dir> <project root>`
   Gates: on a non-zero exit, fix what it lists and re-run until it passes.
2. `python3 ${CLAUDE_SKILL_DIR}/scripts/check_thread_state.py --repo <project root> --backlog
   <project root>/backlog.md` Reports only. Skip if there is no `backlog.md`.
3. `python3 ${CLAUDE_SKILL_DIR}/scripts/context_budget_report.py --project-claude <project
   root>/CLAUDE.md --memory-index <memory dir>/MEMORY.md --ledger ~/.claude/lesson-candidates.md
   --writing-standing-docs ~/.claude/writing-standing-docs.md --writing-executor-briefs
   ~/.claude/writing-executor-briefs.md --history <project root>/context_budget_log.csv`
   Reports only. Move each bookkeeping item it lists to the decision log or the ledger's origin log,
   or say why it stays. Add `context_budget_log.csv` to the write list if the script wrote to it.
</step>

<step number="6" name="Replace the Next up block">
<intent>Leaves the next session a current plan.</intent>

Skip if there is no `backlog.md`. The block now at the top of `backlog.md` shows the shape. The new
block names 1–3 next threads, each with a one-line reason; lists decisions awaiting the user; and
carries today's date and a basis line naming the latest commit as "Basis: commits through `<hash>`"
(step 5's staleness check reads exactly that form), with the Open threads. Pipe the whole block,
from `## Next up` through its closing `---`, into the script with a quoted heredoc, and never edit
the file by hand:

    python3 ${CLAUDE_SKILL_DIR}/scripts/write_next_up.py --backlog <project root>/backlog.md <<'EOF'

If it refuses, fix the block and run it again. Add `backlog.md` to the write list.
</step>

<step number="7" name="Commit, push, report">
<intent>Commits exactly this run's changes, as one commit per repo.</intent>

1. In each repo, stage only the write-list paths that belong to it (never `-A`, never everything
   `git status` shows), and commit with a message listing what was applied.
2. Push per `<global_constraints>`.
3. Run `git status` in each repo to confirm every write-list path is committed.
4. Report: each candidate and its outcome (file written, or rejected); each first case parked, each
   under-explained entry and each backlog thread closed or updated, written without a panel; the
   step 4 result; each check's result with your answers; the new Next up block; memory writes,
   named as saved but not committed; and each repo's push status (pushed on the user's say-so or a
   `CLAUDE.md` pre-authorization, or left for the user).
</step>
</execution_steps>

Don't record routine task detail, anything already recorded with nothing new, or what the code or
git history already shows. Scope is this session only.
