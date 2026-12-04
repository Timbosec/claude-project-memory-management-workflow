## Memory Audit & Cleanup (auto-memory + CLAUDE.md + rule homes + decisions log)

Goal: remove stale, conflicting, and low-value content from project memory and from the
standing-rule files; archive durable decisions+rationale to a git-tracked decisions log so
they're recallable without polluting task-oriented memory. Verify every claim against the
current codebase/skills before acting. Do not delete anything until the user approves the plan.

### Scope — discover, then confirm (don't hardcode paths)
1. Discover all auto-memory dirs: `find ~/.claude/projects -name MEMORY.md`.
   Each dir is keyed off a working directory, so one project's memory can be split
   across dirs (e.g. run-from-home vs run-from-repo). List them and ask which
   project(s) to audit — don't assume, don't touch unrelated projects.
2. Check for fragmentation: the same project's memories scattered across dirs.
   Consolidate into the project repo's dir (move files + reconcile both indexes).
Then, per chosen project, audit:
Auto memory (Claude-written; not git-tracked → deletions are unrecoverable):
  - ~/.claude/projects/<dir>/memory/  (MEMORY.md + topic files)
CLAUDE.md (human-written instructions):
  - ~/.claude/CLAUDE.md, ~/CLAUDE.md  (user scope)
  - <repo>/CLAUDE.md                  (project scope)
User-scope rule homes — standing rules, and they go stale like any other doc:
  - ~/.claude/CLAUDE.md § Working rules  (the agent at any other moment)
  - ~/.claude/writing-standing-docs.md   (the agent editing a standing doc or memory)
  - ~/.claude/writing-executor-briefs.md (the agent or the user writing a brief or prompt for an
                                          agent, or the agent verifying its work)
  - ~/.claude/skills/proving-tests-can-fail/SKILL.md (the agent proving a test can fail)
  ~/.claude/CLAUDE.md appears twice on purpose — audited as an instruction file above, and as
  a rule home here. The actor test that assigns a rule to one of these is stated in `/finalise`'s
  routing section (`~/.claude/skills/finalise/SKILL.md`, `<routing_logic>`, "Actor's home"); apply
  it from there, don't re-derive it.
Lesson ledgers — not rule homes; nothing in them is in force. Audit per Part 2.6, not Part 2:
  - ~/.claude/lesson-candidates.md    (first cases awaiting a second; origin logs of promoted rules)
  - <repo>/lesson-candidates.md       (this project's own ledger, if it has one — same schema,
    scoped to this project; see Part 2.6, which treats every project's ledger and the global one
    as one pool)
Evidence logs and repo docs — same directory, not rule homes, easy to miss:
  - ~/.claude/under-explained-cases.md  (real instances of unclear writing; carries its own
    capture + evaluation protocol — read it, don't re-derive)
  - ~/.claude/doc-test-probes.md        (cold-reader probe inputs behind measured rule-wording
    verdicts; re-run the probes it names after editing the rule they test)
  - ~/.claude/README.md                 (what the config repo tracks and why, if present)
  **Glob `~/.claude/*.md` and account for every result** rather than trusting this list — a file
  added after the list was written would otherwise go unaudited.
  Anything the glob returns that is not named here is an unaudited standing surface; read it and
  say which category it falls in.
Decisions log (git-tracked, durable):
  - <repo>/decisions.md               (create if absent)
Read but never edit: any skill file or reference doc, wherever it lives
(`~/.claude/skills/*/SKILL.md`, a skill's `references/` directory, or a reference doc kept in
the project). On any conflict with this project's own docs (memory, decisions.md, project
CLAUDE.md) the reference wins — read them to decide whether a memory is still true, and report
defects found in them. Editing them would resolve a conflict by rewriting the source of truth
instead of the copy, and would bypass the reference's own gates (test runs after a constant
changes, completeness checks).
Out of scope entirely: unrelated projects.
Before editing any of the above, read `~/.claude/writing-standing-docs.md` — it carries the
operative rules for this work (contract-vs-snapshot, canonical-plus-pointers, replace-not-join,
audience-referent).
Note: paths starting with `-` (e.g. `-Users-alice-project/...`) break mv/shell commands —
prefix with `./` or use `--`.

### Part 0 — Safety
1. `cp -r` each auto-memory dir to a timestamped backup before any edit. On a
   continued/resumed run, take a new backup of the current dir — a prior session's
   backup predates its own edits and is not a clean baseline for this run's changes.
2. Produce the full change plan (Output section) and stop for the user's approval before
   deleting/editing/committing.
3. Work in batches: apply high-confidence changes first; defer per-file operational
   verification (checking memories against current skill code) to a focused pass —
   ideally a fresh session launched from the project repo, which is cheaper.
   For large dirs, assess from the index and deep-read only suspicious files per pass.
   When you defer, record the exact deferred set in the change-plan output (which
   files, which unverified claims) so a later "continue" run resumes from that list
   deterministically instead of reconstructing the queue from backups/git/mtimes.

### Part 1 — Instruction-file review (both CLAUDE.mds + the other four rule homes)
- Verify every command/path/skill-name actually exists and works (test one).
- Flag rules that contradict the current code or skills.
- Trim persona/vague lines: not "zero effect," but they dilute adherence and cost
  context — keep concrete, verifiable instructions and the short reasons that say what they
  protect.
- **Judge a trim by where the file loads, not by its size.** Only the always-loaded surfaces
  (both CLAUDE.mds and MEMORY.md) cost context every session; the other rule homes load on
  demand, so bytes cut from them reclaim none of that budget — judge those on whether the rule
  still fires, never on length. `context_budget_report.py` (Part 2.6) prints exactly those three
  figures plus their change since the last reading, so read its output rather than re-measuring.
- A rule that duplicates one in another home is the same defect as a duplicate memory —
  resolve to one canonical home and leave a pointer, per canonical-plus-pointers.
- **Go through both CLAUDE.mds rule by rule**, since they load every session. For each rule:
  1. **Check it against the list** in `~/.claude/writing-standing-docs.md`, "Before a new or
     reworded rule goes in", and draft a change for each line it fails: a move, a cut or a
     rewording.
  2. **Check the draft before proposing it.** Give a fresh agent the old and new wording and ask
     it to list every instruction, condition, scope qualifier, trigger or example the new one
     drops or weakens. Run that twice, then put back whatever sets where the rule applies.
     Where the cut sentences are reasons that might help an agent handle cases the rule doesn't
     name, offer the user a behaviour test, since it costs agent runs: scenarios from this
     project's real events, never the rule's own example, plus one the rule should leave alone;
     each run three times with each wording, then compared by an agent that sees only the
     answers. A match covers only those scenarios. Run fresh agents as
     `~/.claude/doc-test-probes.md` describes at its top.
     Then run the list's cold test on the new wording.
  A rule that passes every line needs no decision: list it as checked.
- **Find bundle rules the user has edited in place.** A rule edited in place differs from the
  bundle's wording at every upgrade; a rule of its own never does. Run
  `python3 ~/.claude/skills/finalise/scripts/check_rule_divergence.py`. It compares each bundle
  rule in `~/.claude/CLAUDE.md` with the bundle's wording as last installed and prints each
  difference inline, as `[-words only in the bundle's-]` and `{+words only in the user's+}`. It
  skips with a message when there is no install record. Take each rule it lists as EDITED, or as
  NO TAG and edited, with the user one at a time:
  1. **Quote both rules in full, not only the difference**, and say in plain words what the
     user's edit does. Never refer to an edit by a label of your own.
  2. **Classify the edit.** It is an addition if it adds a case, exception or condition and keeps
     the bundle's meaning. Otherwise it is a rewording or a deletion; only additions can be moved
     out, so for those the choices stay as in the installer: keep theirs, take the bundle's, or
     merge.
  3. **For an addition, check its evidence first,** as the lesson-routing rule in
     `~/.claude/CLAUDE.md` sets out. If one case supports it, say so and offer to move it to
     `~/.claude/lesson-candidates.md` or leave it in the rule for now.
  4. **To move an addition into a rule of its own,** put the bundle's rule back exactly as the
     bundle writes it, with its tag, and write the addition as a separate rule ending
     `→ [local: extends <id>]`. It must pass the list in `~/.claude/writing-standing-docs.md`,
     "Before a new or reworded rule goes in", including a cold test. Refuse the move if the new
     rule only restates the bundle's or contradicts it or another rule.
  5. **A rule listed as NO TAG and identical** needs only its `→ [id]` tag added. One listed as
     MISSING: ask whether it was left out on purpose.
  A rule the script does not list needs no decision.

### Part 2 — Auto-memory audit (MEMORY.md + every topic file)

**Keep/cut test** (mirrors Claude Code's own `/doctor` trim criterion): **cut** what can be
derived from the codebase in one cheap read — directory layouts, dependency lists, architecture
overviews, file counts, "X is currently pending". **Keep** pitfalls, rationale, and conventions
that differ from tool defaults — the things reading the code would actively mislead you about.
A derivable fact is worse than useless in a memory: the code stays correct as it changes, the
copy does not, and nothing announces the drift. If in doubt, ask whether a fresh agent could
recover the fact by reading one file. If yes, cut it.

For each entry classify as one of: TRUE+LIVE / OBSOLETE / DURABLE-DECISION / DUPLICATE.
- Still true vs current code/skills? (e.g. confirm skill names, file paths.)
- Conflicts with another memory? Resolve to the current truth (verify both — newest
  is not automatically right). Delete the false one.
- OBSOLETE (deleted file / finished task / project moved past it) → delete. Do not
  archive obsolete content into the decisions log.
- Relative dates ("recently") → absolute or delete.
- Old mtime/age = re-verify, not auto-delete.
- DUPLICATE → consolidate. Never judge duplication from index lines: read both
  bodies first; merge preserving every unique rule; delete a file only if its
  content is an exact subset of the other.
- Body vs metadata drift: a file's own `description:` frontmatter and its MEMORY.md
  index line can lag its body (e.g. the body says a task is done while the
  description/index still say "open task"). Reconcile all three to the body's
  current truth — and prioritise the description + index line, because those
  (not the body) are what actually load into context each session.

### Part 2.5 — Extract durable decisions to <repo>/decisions.md
For entries kept only for their rationale/"why we did X" (DURABLE-DECISION):
- Append to decisions.md (ADR-lite), append-only, dated:
    ## <decision title>
    - Date: <absolute date>
    - Decision: <what was decided>
    - Why: <1–2 lines>
    - Status: Active | Superseded by <entry/date>
- Then thin the auto-memory entry to a one-line pointer to decisions.md (or delete
  it if the live memory carried nothing but the rationale).
- Mark any decision the project has since reversed as Status: Superseded — don't delete it.
- **A generalisable rule is not a durable decision.** decisions.md records why this project did
  X. A rule that would transfer to an unrelated project belongs in a user-scope rule home per
  the actor test — or, if only one case supports it, in the ledger until a second arrives.
  Routing a rule into decisions.md buries it where no other project will ever read it.

### Part 2.6 — Lesson ledger: aging review
Two kinds of ledger hold first cases awaiting a second contrasting case, plus origin logs for
rules already promoted: `~/.claude/lesson-candidates.md` (global) and, per project, `<repo>/
lesson-candidates.md` (that project's own, where one exists). **Nothing in either is in force, so
the Part 2 keep/cut test does not apply** — a candidate is not stale for being unused; waiting is
what it is for.

Run `context_budget_report.py` exactly as `/finalise`'s own SKILL.md step 5 specifies for the
project being audited (same script, same flags — see there rather than re-deriving them here) and
read its counts: candidates awaiting a second case with the oldest age in days, and rules still
carrying a single-case "Provisional" marker per home. Consume that output; don't recount by hand.

**Read every project's ledger, not just the one(s) chosen for this audit run.** A candidate that
looks project-specific from inside a single `/finalise` session can turn out to match a case
sitting in a *different* project's ledger — the only way to see that is to look across all of them
together, which is exactly the corpus view `/finalise` doesn't have. Discover every project ledger
the same way the Scope section above discovers auto-memory dirs: `find ~/.claude/projects -name
MEMORY.md` gives every project path Claude Code has touched on this machine (decode each
directory name back to a real path — reverse the `/`-to-`-` substitution), then check each
decoded root for a `lesson-candidates.md`. **Reading these ledgers is not the same as auditing
those projects** — this step reads only that one named file from each; it does not open, and must
not touch, anything else in a project that wasn't chosen for full audit.

Treat every waiting candidate — the global ledger and every project ledger — as **one pool** when
looking for a pairing:
- **Same project** — promotes into that project's own `CLAUDE.md`.
- **Different projects, or one global candidate + one project-level candidate** — promotes to a
  global home instead. The project-level candidate's own "Would live in" guess was made from
  inside one session's limited view; a cross-project match is new information that supersedes it.
- Either way, **the proposal must name the shared mechanism, not just the resemblance.** Quote
  each candidate's `Case:` and `What a second case would need to show:` fields and state
  specifically what the two share. A surface-similar pair that turns out to rest on different
  underlying claims — one about verifying a single intel source, say, one about a single flaky
  test run — is not a match, whatever their one-line headlines look like. If the shared mechanism
  can't be named in one sentence, it isn't one: propose "still waiting" for both rather than
  forcing a pairing.
- **A promotion touching a project other than the one(s) chosen for this audit run still needs
  explicit approval before writing** — show the pairing and the target file plainly; don't fold it
  silently into this run's change plan as if it were local to the audited project.

Propose one outcome per waiting candidate, and ask before writing:
- **Promote** — a second, contrasting case has arrived (same project or a different one, per
  above). Name it and the shared mechanism. Then write the rule to its home, move both narratives
  to an origin log entry in the ledger, and delete both candidates.
- **Still waiting** — the claim is live and worth keeping parked. Age alone is not a reason to
  act, and neither is a similar-looking case that doesn't share the mechanism; say so and move on.
- **Retire** — the project has moved past it, or the first case no longer reproduces.

A rule still marked "Provisional" is the inverse case: it is in force but only one case supports
it. Flag it for a second case or for demotion back to a candidate — don't silently drop the
marker, and don't assume why it carries one.

**Scope split, so neither side assumes the other did it:** `/finalise` owns *pairing within one
project's own visibility* — matching a newly observed case against that project's own ledger (and
the global one) at the moment it happens. This audit owns two things `/finalise` structurally
cannot do from inside a single session: *aging* (how long a candidate has waited) and
*cross-project matching* (a pairing only visible once every project's ledger is read together).

### Part 3 — Index & link integrity (after every change)
- Every topic file has exactly one pointer line in MEMORY.md; remove dangling
  pointers for deleted files; add missing ones.
- Add a CLAUDE.md pointer in `<repo>/CLAUDE.md`: "Decision history & rationale: decisions.md" —
  only if this project has a project-level CLAUDE.md and the pointer isn't already there. Same
  check for a `lesson-candidates.md` pointer if the project has that file but no line naming it.
- Keep the frontmatter fields (name/description/metadata.type) on kept files, but
  update `description:` whenever it no longer matches the body — a stale description
  is what misleads the next session. Don't leave a wrong one in place as "preserved."
- Fix or remove `[[wikilinks]]` orphaned by deletions/renames.
- **Run the check rather than eyeballing it:**
  `python3 ~/.claude/skills/finalise/scripts/check_memory_index.py <memory-dir> <repo>`. It
  verifies the every-file↔exactly-one-index-line invariant, resolves `[[links]]` against the memory
  dir's slugs — inside memory-file bodies and inside every `*.md` in the repo (citations in code
  spans and fenced blocks are ignored) — and prints MEMORY.md against its load limit — the first
  200 lines **or 25,600 bytes, whichever comes first**, is all that loads at session start.
  **Bytes bind first** (long index lines), so watch that percentage rather than the line count.
  Non-zero exit = fix before finishing, not after. A project with no memory index yet reports
  that it is skipping the check and exits 0 — normal before its first `/finalise` run, not a
  failure.
- A dangling citation the check reports — inside a memory file or in the repo's docs — is a
  finding to verify, not an instruction to delete on sight: the claim it supports may be true
  and merely unsourced. Confirm live before removing it; if the mechanism holds, mark the claim
  unsourced in place rather than deleting it.

### Part 4 — Verification with real, on-domain probes
Check the right guidance is recalled for 3-4 real questions drawn from whatever this project
actually does — not hypothetical ones. Pick questions whose correct answer should resolve via a
specific memory, `decisions.md` entry, or the ledger, e.g. in the shape of:
- a question this project's memory demonstrably answers today (confirm it still resolves)
- "Why did we choose <a real past architecture/cost decision>?" (should resolve via decisions.md)
- "I've just noticed <a one-case lesson> — where does it go?" (should resolve to the ledger via
  the actor test, not straight into a rule home)
If a probe surfaces wrong/conflicting memory, that entry is a deletion candidate.

### Output — proposed change plan (await approval, then apply)
- Deletions: file/entry + reason + which system
- Decisions extracted: title → decisions.md (+ what was thinned/deleted in auto-memory)
- Consolidations: which entries merged → into what
- Conflicts resolved: which won and why (cite the code/skill checked)
- CLAUDE.md edits (incl. decisions.md pointer)
- Rule-home edits: which home, which rule, and whether it was trimmed, moved or de-duplicated
- Bundle rules edited in place: for each, the user's addition quoted, its classification, the
  evidence, and the proposed outcome (moved to its own rule, kept, taken or merged).
- The CLAUDE.md rule-by-rule pass: for each rule, the lines it failed, the proposed change and
  what the checks found, with a recommendation. Take these with the user one rule at a time.
- Ledger outcomes: each waiting candidate → promoted (naming the second case) / still waiting /
  retired; plus every rule whose "Provisional" marker was resolved or left standing
- Defects found in a skill file or reference doc: what and where, reported only — never edited here
- Index/link fixes
After the user approves: apply, then ask before committing or pushing either repo.
  - `<repo>` — decisions.md and CLAUDE.md
  - `~/.claude` — the rule homes and the ledger, which live in their own repo (if it is one);
    edits there are lost to the next audit's baseline if left uncommitted
Where either isn't a git repo, say once that its edits are saved but not committed, and carry
on. Never offer to initialise a repo.
Auto-memory stays local (not committed).
Since auto-memory isn't git-tracked, this report is its audit trail — be exact.
