#!/usr/bin/env python3
"""Install the workflow bundle into a Claude Code config directory (default ~/.claude).

Usage:
  python3 install.py [--target DIR] [--dry-run] [--with-subagent-guard]
  python3 install.py [--target DIR] decline subagent-guard
  python3 install.py [--target DIR] record PATH --decision kept|merged|replaced|removed
  python3 install.py [--target DIR] project-override PATH --decision install|hold
  python3 install.py [--target DIR] record-rule ID --decision taken|dropped|merged [--reason TEXT]
  python3 install.py [--target DIR] rules

Reads manifest.json and payload/ from this script's own directory.

Install (no subcommand): for each file in the selected components it copies the file if
missing, skips it if identical, and updates it to the bundle version if the install record
proves the user never edited it (the file still is the bundle version last installed or
decided on). Otherwise it leaves the existing file alone: a seed ledger is kept silently, a file
whose recorded decision still holds is skipped, and any other file is listed as needing a
decision. When the bundle has changed since the version recorded for a listed file, that change
alone (recorded version to current bundle version) is written as a diff under
workflow-bundle/changes/ and its path printed with the file. If the user's copy also holds
every line of that change in place, the listing says so in a note, and the file stays listed:
what is left to decide is the user's own additions. A check that finds any doubt prints no note.

rule-changes.json, beside this script, holds a one-line reason for each version of a rule or
file the bundle has shipped. Where a raised rule or a file needing a decision has such reasons for
the changes since the version the user last had, they are printed with it (under "Why the bundle
changed it:" in the rules file, as "why:" lines in the summary). A missing or unreadable
rule-changes.json gives one warning line and an install without reasons.

The shared file (the user-level CLAUDE.md) is the exception, because its user always edits it.
It is compared rule by rule instead: every rule in the bundle's copy carries an ID, and the
saved base copy of the bundle version the user last had is split into rules and compared with
the current one. Only the rules that are new, that the bundle has reworded since, or that it
has removed, and that the user has not decided on, are listed in the summary under "Rules in
CLAUDE.md that need a decision", and the old and new wording of each is written to
workflow-bundle/changes/CLAUDE.md.rules. A rule the user dropped earlier stays dropped when the
bundle rewords it: the summary shows the recorded reason, and it is the agent's call whether
the new wording answers it. The user's own file is read only to add a note to that listing:
a listed rule whose new wording it already holds as a whole bullet (ID tag ignored, whitespace
collapsed) is noted as already there word for word, and a removed rule whose old wording it does
not hold is noted as not there word for word; the note decides nothing, and the rule stays
listed. When nothing is left to decide, the record is refreshed to the current bundle version
silently. An edit to the file alone never lists it. With no usable base copy (none saved, or it
no longer matches the record) there is nothing to compare, so the file is listed under "Needs a
decision" for a pass through the whole file. A file the bundle no longer ships (the manifest's
"retired" list) is deleted if the install record proves the user never edited it, dropped from
the record silently if it is already gone, and otherwise listed and
left. A skill or command that a project already has its own copy of
is held back, because the user-level one would override it, unless a recorded decision says to
install it; one already installed is reported as overriding the project's copy. It adds the bundle's hook entries to settings.json, runs the
installed tests and prints a short summary. An optional component is selected when its
--with-... flag is given or when the install record shows it installed earlier.

decline: records that the user doesn't want an optional component, so the summary stops
offering it.

record: the agent calls this after resolving a listed file with the user. It records the
decision (kept, merged or replaced) so that later runs skip the file until it is edited again
or the bundle changes. For a file the bundle no longer ships it takes only kept, which leaves
the file alone until it is edited again, or removed, once the file has been deleted, which
stops tracking it. For the shared file it refuses, whatever the decision, while a rule is still
undecided, and on success it saves the current bundle version as the base to compare from next
time.

record-rule: the agent calls this for each rule it raised with the user. It records taken,
dropped (with a one-line reason; "declined, no reason given" if none) or merged against the
rule's current wording, so that the rule is not raised again until the bundle rewords it.
Recording again overwrites, which is how a decision is reversed. It refuses an ID the bundle
does not have.

rules: prints every recorded rule decision with its reason and date, and whether the bundle
has reworded the rule since.

project-override: the agent calls this after asking the user about a held-back skill or
command. install puts it in at user level on the next run; hold keeps it out. Either holds until
another project turns up with its own copy.

It never overwrites a file the user has edited, and never changes a settings.json hook entry
that already exists.

Exit codes: 0 when all is well (files needing a decision count as fine), 1 when an installed
test fails, 2 when the manifest, the payload, the install record or settings.json can't be
read, or a subcommand's arguments are wrong.
"""
import argparse
import copy
import datetime
import difflib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = "core"
RECORD_DIR = "workflow-bundle"
RECORD_FILE = "install-record.json"
RECORD_FORMAT = 4
BASE_SUFFIX = ".base"
# Each real run's bundle changes for files the user edited; emptied at the start of the run.
CHANGES_DIR = "changes"
CHANGE_SUFFIX = ".diff"
RULES_SUFFIX = ".rules"
# Why each shipped rule and file changed, beside this script; not in the manifest, never installed.
RULE_CHANGES_PATH = os.path.join(HERE, "rule-changes.json")
FULL_PASS_NOTE = "no earlier bundle version to compare against: full pass"
HOLDS_CHANGES_NOTE = ("your copy already holds every bundle change since your recorded version; "
                      "it differs only by your own additions")
# What the listing adds for a raised rule of the shared file, from the user's own copy of it.
IN_FILE_NOTE = "already in your CLAUDE.md word for word"
IN_FILE_ABSENT_NOTE = "its old wording is not in your CLAUDE.md word for word"
SETTINGS_FILE = "settings.json"
DECISIONS = ("kept", "merged", "replaced")
# The decisions on one rule of the shared rules file (record-rule).
RULE_DECISIONS = ("taken", "dropped", "merged")
NO_REASON = "declined, no reason given"
# The only decisions on a file the bundle no longer ships.
RETIRED_DECISIONS = ("kept", "removed")
OVERRIDE_DECISIONS = ("install", "hold")
PROJECTS_DIR = "projects"
SKILL_FILE = re.compile(r"^skills/([^/]+)/SKILL\.md$")
COMMAND_FILE = re.compile(r"^commands/([^/]+)\.md$")
NOT_ALNUM = re.compile(r"[^A-Za-z0-9]")
HEADING = re.compile(r"^#{1,6}\s")
# A rule's ID is a tag written `` → `[kebab-id]` `` at the end of one of its lines: the last line
# of the bullet, or, in one rule, the end of its first paragraph. The arrow also appears
# mid-sentence in rules, so only this exact form counts.
RULE_ID = re.compile(r"[ \t]*→[ \t]*`\[([a-z0-9]+(?:-[a-z0-9]+)*)\]`[ \t]*$", re.M)
SESSION_LINES_READ = 50


class SetupError(Exception):
    """The manifest, the payload, the install record or settings.json can't be used."""


class UpdateError(Exception):
    """`update` started changing the clone and could not finish; the message says what state
    it is in."""


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def rule_blocks(text):
    """The top-level bullets of a rules file as (first line, whole text), in order.

    A bullet starts at a line beginning '- ' and runs to the next such line or to a heading.
    Indented lines and blank lines inside it belong to it; text before the first bullet, and
    headings, are not rules.
    """
    blocks, current = [], None
    for line in text.splitlines():
        if line.startswith("- "):
            current = [line]
            blocks.append(current)
        elif HEADING.match(line):
            current = None
        elif current is not None:
            current.append(line)
    return [(b[0], "\n".join(b).strip()) for b in blocks]


def split_rules(text):
    """Each rule in a rules file as (id or None, body), in order.

    The ID is the `` → `[id]` `` tag (see RULE_ID), None when the bullet has none. The body is
    the bullet without that tag and with every run of whitespace collapsed to one space, so
    rewrapping a rule does not change it.
    """
    rules = []
    for _first, block in rule_blocks(text):
        ids = RULE_ID.findall(block)
        rules.append((ids[-1] if ids else None, " ".join(RULE_ID.sub(" ", block).split())))
    return rules


def check_rule_ids(text, rel):
    """Raise ValueError unless every rule in a shared file has one ID and no ID repeats."""
    seen = {}
    for (first, block), (rule_id, _body) in zip(rule_blocks(text), split_rules(text)):
        if rule_id is None:
            raise ValueError("%s: this rule has no ID (a `→ [id]` tag): %s" % (rel, first))
        if len(RULE_ID.findall(block)) > 1:
            raise ValueError("%s: this rule has more than one ID tag: %s" % (rel, first))
        if rule_id in seen:
            raise ValueError("%s: the ID [%s] is used twice, by %s and by %s"
                             % (rel, rule_id, seen[rule_id], first))
        seen[rule_id] = first


# What rules_to_raise reports for a rule.
RULE_NEW = "new"
RULE_CHANGED = "changed"
RULE_DROPPED_CHANGED = "dropped-changed"
RULE_REMOVED = "removed"


def body_sha256(body):
    """The hash recorded against a rule's decision: the collapsed body split_rules returns."""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _without_tag(line):
    """A bullet's first line with any ID tag stripped, for pairing a rule with its old self."""
    return RULE_ID.sub("", line).strip()


def titled_rules(text):
    """Each rule as (id or None, body, first line), in order."""
    return [(rule_id, body, first)
            for (first, _block), (rule_id, body) in zip(rule_blocks(text), split_rules(text))]


def rules_to_raise(base_text, bundle_text, rule_records):
    """The rules in the bundle's rules file the user has to decide on, worked out from the
    bundle version they last had (`base_text`), the current one and their recorded decisions.

    Returns a list of dicts with the keys "id", "status", "old", "new", "reason", "first_line",
    "old_text" and "new_text": the bundle's rules in bundle order, then the removed ones in
    base order. `old` is the base body, or None when the base has none for the rule; `new` is
    the bundle body, or None for a removed rule; `reason` is the recorded reason for a
    dropped-changed rule and None otherwise; `first_line` is the first line of the bullet that
    is shown. `old_text` and `new_text` are the same bullets exactly as written (line breaks,
    paragraphs and ID tag included), or None; `old` and `new` are the collapsed bodies that
    comparison and hashing use.

    Statuses:
      new              not in the base and not decided
      changed          in the base with a different body, and no decision on the current body
      dropped-changed  as changed, but the earlier decision was `dropped`: it stays dropped
                       unless the caller judges the new wording answers the reason
      removed          in the base and not in the bundle (id None for a base without IDs),
                       unless the user had dropped that rule, so never had it
    A decision recorded on the current body, or a body equal to the base's, raises nothing.
    A taken or merged decision recorded on an earlier body does not: the user holds the old
    wording. `base_text` None means no base copy: every rule not yet decided is new.
    In a base without IDs a rule is matched to its base bullet by equal body, then, if the rule
    was reworded, by equal first line (ID tag stripped), which makes it changed rather than a
    new rule plus a removed one.
    """
    bundle = titled_rules(bundle_text)
    base = titled_rules(base_text) if base_text is not None else []
    # The bullets exactly as written, ID tag included, for showing to the user.
    bundle_raw = {rid: raw for (rid, _b, _f), (_ff, raw) in zip(bundle, rule_blocks(bundle_text))}
    base_raw = [raw for _f, raw in rule_blocks(base_text)] if base_text is not None else []
    base_by_id = {rid: (body, raw) for (rid, body, _f), raw in zip(base, base_raw)
                  if rid is not None}
    # A base from before rules had IDs: its bullets are matched to the bundle's by body, and
    # then a reworded rule to its earlier version by first line.
    idless = [(body, first, raw) for (rid, body, first), raw in zip(base, base_raw)
              if rid is None]
    records = rule_records or {}
    for rule_id, _body, first in bundle:
        if rule_id is None:
            raise ValueError("the bundle rule has no ID: %s" % first)

    same, old_of, old_raw = set(), {}, {}
    for rule_id, body, _first in bundle:
        if rule_id in base_by_id:
            old_of[rule_id], old_raw[rule_id] = base_by_id[rule_id]
            if old_of[rule_id] == body:
                same.add(rule_id)
            continue
        match = next((i for i, (b, _f, _r) in enumerate(idless) if b == body), None)
        if match is not None:
            del idless[match]
            same.add(rule_id)
    for rule_id, _body, first in bundle:
        if rule_id in base_by_id or rule_id in same:
            continue
        match = next((i for i, (_b, f, _r) in enumerate(idless)
                      if _without_tag(f) == _without_tag(first)), None)
        if match is not None:
            old_of[rule_id], _first, old_raw[rule_id] = idless.pop(match)

    items, bundle_ids = [], set()
    for rule_id, body, first in bundle:
        bundle_ids.add(rule_id)
        record = records.get(rule_id)
        record = record if isinstance(record, dict) else None
        if rule_id in same:
            continue
        if record is not None and record.get("body_sha256") == body_sha256(body):
            continue
        old = old_of.get(rule_id)
        if record is not None and base_text is not None and record.get("decision") == "dropped":
            status, reason = RULE_DROPPED_CHANGED, record.get("reason")
        elif record is not None and base_text is not None:
            status, reason = RULE_CHANGED, None
        elif old is not None:
            status, reason = RULE_CHANGED, None
        else:
            status, reason = RULE_NEW, None
        items.append({"id": rule_id, "status": status, "old": old, "new": body,
                      "reason": reason, "first_line": first,
                      "old_text": old_raw.get(rule_id), "new_text": bundle_raw[rule_id]})
    for (rule_id, body, first), raw in zip(base, base_raw):
        if rule_id is None or rule_id in bundle_ids:
            continue
        record = records.get(rule_id)
        if isinstance(record, dict) and record.get("decision") == "dropped":
            continue  # the user never had it, so there is nothing to remove
        items.append({"id": rule_id, "status": RULE_REMOVED, "old": body, "new": None,
                      "reason": None, "first_line": first, "old_text": raw, "new_text": None})
    for body, first, raw in idless:
        items.append({"id": None, "status": RULE_REMOVED, "old": body, "new": None,
                      "reason": None, "first_line": first, "old_text": raw, "new_text": None})
    return items


def load_manifest():
    path = os.path.join(HERE, "manifest.json")
    try:
        with open(path, encoding="utf-8") as f:
            manifest = json.load(f)
        files = manifest["files"]
        tests = manifest.get("tests", [])
        for entry in files:
            for key in ("source", "target", "kind", "component", "executable"):
                entry[key]
            if entry["kind"] not in ("owned", "seed", "shared"):
                raise ValueError("unknown kind %r for %s" % (entry["kind"], entry["target"]))
            if not os.path.isfile(os.path.join(HERE, entry["source"])):
                raise ValueError("payload file missing: %s" % entry["source"])
            if entry["kind"] == "shared":
                with open(os.path.join(HERE, entry["source"]), encoding="utf-8") as src:
                    check_rule_ids(src.read(), entry["source"])
        live = {entry["target"] for entry in files}
        for entry in manifest.setdefault("retired", []):
            if not isinstance(entry.get("target"), str) or not entry["target"]:
                raise ValueError("retired entry has no target")
            if entry["target"] in live:
                raise ValueError("%s is listed both as installed and as retired"
                                 % entry["target"])
        for entry in tests:
            entry["component"], entry["file"]
        for entry in manifest.get("settings", []):
            entry["component"], entry["event"]
            if not bundle_commands(entry["entry"]):
                raise ValueError("settings entry for %s has no command" % entry["event"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise SetupError("can't read %s: %s" % (path, e))
    return manifest


def optional_components(manifest):
    names = {e["component"] for e in manifest["files"]}
    names |= {e["component"] for e in manifest.get("settings", [])}
    return sorted(names - {CORE})


def load_rule_changes(path=None):
    """The file of reasons for changes (rule-changes.json) as (changes, problem).

    `changes` is {"rules": {id: [entry, ...]}, "files": {target path: [entry, ...]}}, each entry
    a dict, oldest first. When the file is missing or can't be used, `changes` is empty and
    `problem` says why (None otherwise): an install goes ahead without reasons.
    """
    path = path or RULE_CHANGES_PATH
    empty = {"rules": {}, "files": {}}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("not an object")
        changes = {}
        for section in ("rules", "files"):
            lists = data.get(section, {})
            if not isinstance(lists, dict):
                raise ValueError("'%s' is not an object" % section)
            for key, entries in lists.items():
                if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
                    raise ValueError("'%s' of '%s' is not a list of objects" % (key, section))
                if not all(isinstance(e.get("note", ""), str) for e in entries):
                    raise ValueError("a note under '%s' is not text" % key)
            changes[section] = lists
    except (OSError, ValueError) as e:
        return empty, "%s: %s" % (os.path.basename(path), e)
    return changes, None


def notes_since(entries, fingerprint):
    """The reasons to show for a rule or file whose published versions are `entries` (oldest
    first), to a machine whose last version had `fingerprint`.

    That is the note of every entry after the one with that fingerprint (the first, if it
    appears twice). When the fingerprint is None or not in the list, every non-empty note.
    """
    start = 0
    if fingerprint is not None:
        for i, entry in enumerate(entries):
            if entry.get("sha256") == fingerprint:
                start = i + 1
                break
    return [" ".join(entry["note"].split()) for entry in entries[start:]
            if entry.get("note", "").strip()]


def rule_notes(changes, item):
    """The reasons for the changes to a raised rule since the wording the user last had.

    A rule with an ID is looked up by it. A removed rule from a base copy made before rules had
    IDs is found by searching every list for the base wording; if none holds it, no reasons.
    A rule with no base wording gets every reason.
    """
    fingerprint = body_sha256(item["old"]) if item["old"] is not None else None
    rule_id = item["id"]
    if rule_id is None:
        rule_id = next((key for key, entries in changes["rules"].items()
                        if any(e.get("sha256") == fingerprint for e in entries)), None)
        if rule_id is None:
            return []
    return notes_since(changes["rules"].get(rule_id, []), fingerprint)


def file_notes(changes, record, entry):
    """The reasons for the changes to a file since the bundle version the record says the user
    last had (every reason when the record has none)."""
    seen = record["files"].get(entry["target"])
    fingerprint = seen.get("bundle_sha256") if isinstance(seen, dict) else None
    return notes_since(changes["files"].get(entry["target"], []), fingerprint)


def load_record(target):
    path = os.path.join(target, RECORD_DIR, RECORD_FILE)
    if not os.path.exists(path):
        return {"format": RECORD_FORMAT, "files": {}, "components": {}, "settings_added": [],
                "project_overrides": {}, "retired_kept": {}, "rules": {}}
    try:
        with open(path, encoding="utf-8") as f:
            record = json.load(f)
        if not isinstance(record.get("files"), dict):
            raise ValueError("no 'files' object")
        if record.get("format", 1) > RECORD_FORMAT:
            raise ValueError("written by a newer install.py (format %s)" % record["format"])
        record.setdefault("components", {})
        record.setdefault("settings_added", [])
        record.setdefault("project_overrides", {})
        record.setdefault("retired_kept", {})
        record.setdefault("rules", {})
        if not isinstance(record["components"], dict):
            raise ValueError("'components' is not an object")
        if not isinstance(record["project_overrides"], dict):
            raise ValueError("'project_overrides' is not an object")
        if not isinstance(record["retired_kept"], dict):
            raise ValueError("'retired_kept' is not an object")
        if not isinstance(record["rules"], dict):
            raise ValueError("'rules' is not an object")
        if not isinstance(record["settings_added"], list):
            raise ValueError("'settings_added' is not a list")
        record["format"] = RECORD_FORMAT
    except (OSError, ValueError, AttributeError, TypeError) as e:
        raise SetupError("can't read install record %s: %s" % (path, e))
    return record


def save_record(target, record):
    path = os.path.join(target, RECORD_DIR, RECORD_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def bundle_commit():
    try:
        out = subprocess.run(["git", "-C", HERE, "rev-parse", "HEAD"],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def run_git(path, args, timeout=30, env=None):
    """Run git on the clone at `path`. A missing git or a timeout comes back as a failed run."""
    cmd = ["git", "-C", path] + list(args)
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(cmd, 1, "", str(e))


def first_line(text):
    lines = text.strip().splitlines()
    return lines[0] if lines else "no reason given"


def git_out(path, args):
    """The stripped output of a git command that has to work, or a SetupError."""
    r = run_git(path, args)
    if r.returncode != 0:
        raise SetupError("couldn't read the state of this clone (git %s: %s)"
                         % (" ".join(args), first_line(r.stderr)))
    return r.stdout.strip()


def plural(n, one, many):
    return "%d %s" % (n, one if n == 1 else many)


def is_clone_top(path):
    """Whether `path` is the top folder of a Git clone, not a folder inside one or elsewhere."""
    top = run_git(path, ["rev-parse", "--show-toplevel"], timeout=10)
    return top.returncode == 0 and os.path.realpath(top.stdout.strip()) == os.path.realpath(path)


def rebase_in_progress(path):
    for name in ("rebase-merge", "rebase-apply"):
        r = run_git(path, ["rev-parse", "--git-path", name], timeout=10)
        if r.returncode == 0 and r.stdout.strip() and \
                os.path.exists(os.path.join(path, r.stdout.strip())):
            return True
    return False


def own_changes_text(ahead, files):
    """What the clone holds of its own, in words: '1 commit and 2 edited or new files'."""
    parts = []
    if ahead:
        parts.append(plural(ahead, "commit", "commits"))
    if files:
        parts.append(plural(files, "edited or new file", "edited or new files"))
    return " and ".join(parts)


def own_changes_note(path):
    """The note a plain install prints when the clone at `path` holds changes of its own, else None.

    Read-only and offline: it compares with the upstream reference as the clone last fetched it.
    Anything unexpected (git missing or failing, not a clone, no branch, no upstream) gives None.
    """
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")  # `git status` must not rewrite the index

    def git(*args):
        r = run_git(path, args, timeout=10, env=env)
        return r.stdout.strip() if r.returncode == 0 else None
    if not is_clone_top(path) or not git("symbolic-ref", "-q", "--short", "HEAD"):
        return None
    if git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}") is None:
        return None
    ahead = git("rev-list", "--count", "@{u}..HEAD")
    status = git("status", "--porcelain", "--untracked-files=all")
    if ahead is None or status is None or not ahead.isdigit():
        return None
    what = own_changes_text(int(ahead), len(status.splitlines()))
    if not what:
        return None
    return ("Note: this clone has changes of its own (%s). Run `python3 install.py update` to "
            "save them to a backup branch and match the bundle, before the next upgrade." % what)


def update_clone(path, now):
    """Bring the clone at `path` to the remote branch it follows; return the report to print.

    Anything the clone holds of its own (commits not on the remote branch, edited tracked files,
    new untracked files) is saved to a branch named backup-YYYYMMDD-HHMM first (with -2, -3 and
    so on added if that name is taken). Nothing is discarded and nothing is asked.
    """
    if not is_clone_top(path):
        raise SetupError("this folder isn't a Git clone, so it can't be updated in place; "
                         "download the bundle again")
    if rebase_in_progress(path):
        raise SetupError("a rebase is half-finished in this clone; finish it or run "
                         "`git rebase --abort`, then run update again")
    branch = run_git(path, ["symbolic-ref", "-q", "--short", "HEAD"])
    if branch.returncode != 0 or not branch.stdout.strip():
        raise SetupError("this clone isn't on a branch, so update can't tell what to update to")
    branch = branch.stdout.strip()
    if run_git(path, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"]
               ).returncode != 0:
        raise SetupError("this branch isn't linked to a remote branch, so update can't tell "
                         "what to update to")
    remote = run_git(path, ["config", "branch.%s.remote" % branch]).stdout.strip()
    fetch_env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    fetched = run_git(path, ["fetch", remote], timeout=120, env=fetch_env)
    if fetched.returncode != 0:
        raise SetupError("couldn't download the latest bundle (%s)" % first_line(fetched.stderr))

    upstream = git_out(path, ["rev-parse", "@{u}"])
    head = git_out(path, ["rev-parse", "HEAD"])
    ahead = int(git_out(path, ["rev-list", "--count", "%s..%s" % (upstream, head)]))
    status = git_out(path, ["status", "--porcelain", "--untracked-files=all"])
    files = len(status.splitlines())
    old_short = git_out(path, ["rev-parse", "--short", head])
    new_short = git_out(path, ["rev-parse", "--short", upstream])

    if head == upstream and not files:
        return "The bundle is already up to date (at %s)." % old_short
    if not files and ahead == 0:
        r = run_git(path, ["reset", "--hard", upstream])
        if r.returncode != 0:
            raise UpdateError("couldn't bring the bundle up to date (%s); nothing of yours was "
                              "lost" % first_line(r.stderr))
        return "Updated the bundle from %s to %s." % (old_short, new_short)

    name = save_backup(path, branch, "backup-" + now.strftime("%Y%m%d-%H%M"), upstream, files)
    if head == upstream:
        first = "The bundle already matches the published version (at %s)." % new_short
    else:
        first = "Updated the bundle from %s to %s." % (old_short, new_short)
    return ("%s\nYour clone had changes of its own (%s). They are saved in the branch %s. "
            "The bundle files are now exactly the published version."
            % (first, own_changes_text(ahead, files), name))


def free_backup_name(path, base):
    """`base`, or base-2, base-3 ... (up to -99): the first that is not already a branch."""
    for n in range(1, 100):
        name = base if n == 1 else "%s-%d" % (base, n)
        if run_git(path, ["rev-parse", "--verify", "-q", "refs/heads/" + name]).returncode != 0:
            return name
    raise UpdateError("couldn't find a free name for the backup branch (%s through %s-99 are "
                      "all taken), so the clone was not changed" % (base, base))


def save_backup(path, branch, base, upstream, dirty):
    """Save the clone's own work on a new branch named from `base`, then make `branch` match
    `upstream`; return the branch name used.

    The reset happens only if every earlier step worked; otherwise the original branch is checked
    out again and an UpdateError says what state the clone is in.
    """
    name = free_backup_name(path, base)
    created = False
    committed = False

    def fail(step, r):
        run_git(path, ["checkout", branch])
        if committed:
            raise UpdateError("couldn't confirm that your changes were saved (%s: %s). They were "
                              "committed to the branch %s, so they are no longer in the working "
                              "folder; %s is checked out again but was not brought up to date"
                              % (step, first_line(r.stderr), name, branch))
        saved = (" Whatever was saved so far is in the branch %s." % name) if created else ""
        raise UpdateError("couldn't save your changes (%s: %s), so the clone was not changed.%s"
                          % (step, first_line(r.stderr), saved))

    r = run_git(path, ["checkout", "-b", name])
    if r.returncode != 0:
        fail("git checkout -b %s" % name, r)
    created = True
    if dirty:
        r = run_git(path, ["add", "-A"])
        if r.returncode != 0:
            fail("git add -A", r)
        r = run_git(path, ["-c", "user.name=install.py update", "-c", "user.email=update@invalid",
                           "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                           "commit", "--no-verify", "-m", "Saved by install.py update"])
        if r.returncode != 0:
            run_git(path, ["reset", "-q"])  # unstage what `add` staged
            fail("git commit", r)
        committed = True
    r = run_git(path, ["rev-parse", "--verify", "refs/heads/" + name])
    if r.returncode != 0:
        fail("git rev-parse --verify", r)
    r = run_git(path, ["checkout", branch])
    if r.returncode != 0:
        raise UpdateError("your changes are saved in the branch %s, but going back to %s failed "
                          "(%s), so the clone was not brought up to date"
                          % (name, branch, first_line(r.stderr)))
    r = run_git(path, ["reset", "--hard", upstream])
    if r.returncode != 0:
        raise UpdateError("your changes are saved in the branch %s, but making %s match the "
                          "published version failed (%s)" % (name, branch, first_line(r.stderr)))
    return name


def copy_file(src, dst, executable):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    if executable:
        mode = os.stat(dst).st_mode
        os.chmod(dst, mode | 0o111)


def lacks_exec_bit(entry, dst):
    """The manifest says executable but the installed file can't be run directly."""
    return entry["executable"] and not os.stat(dst).st_mode & 0o100


def base_path(target, rel):
    # The suffix keeps a base copy from being taken for a live file: Claude Code auto-loads
    # CLAUDE.md, and tools that scan ~/.claude for Markdown would find the rule copies.
    return os.path.join(target, RECORD_DIR, "base", rel + BASE_SUFFIX)


def note_in_record(record, target, entry, src, dst, decision, commit, today):
    """Record a decision for one file and keep a base copy of the bundle version."""
    base = base_path(target, entry["target"])
    record["files"][entry["target"]] = {
        "kind": entry["kind"],
        "bundle_sha256": sha256_of(src),
        "current_sha256": sha256_of(dst),
        "decision": decision,
        "bundle_commit": commit,
        "date": today,
        "base": os.path.relpath(base, target).replace(os.sep, "/"),
    }
    os.makedirs(os.path.dirname(base), exist_ok=True)
    shutil.copyfile(src, base)


def previously_decided(record, entry, bundle_sha, current_sha):
    """Call 4: a decision was recorded, the bundle hasn't changed, the file still matches."""
    seen = record["files"].get(entry["target"])
    return (isinstance(seen, dict)
            and seen.get("bundle_sha256") == bundle_sha
            and seen.get("current_sha256") == current_sha)


def changes_dir(target):
    return os.path.join(target, RECORD_DIR, CHANGES_DIR)


def recorded_base(record, target, entry):
    """The path of the base copy of a file, if it is still the bundle version the record says
    the user last had; None when there is no record entry or the copy is missing or differs."""
    seen = record["files"].get(entry["target"])
    if not isinstance(seen, dict):
        return None
    base = base_path(target, entry["target"])
    if not os.path.isfile(base) or sha256_of(base) != seen.get("bundle_sha256"):
        return None
    return base


def bundle_change(record, target, entry, bundle_sha):
    """The bundle's own change since the version the user last had, as unified-diff text.

    None when there is nothing to compare against (no record entry, or its base copy is
    missing or no longer the recorded bundle version) or when the bundle hasn't changed since.
    The diff runs from the base copy to the bundle version and never reads the user's file, so
    it holds none of the user's edits.
    """
    seen = record["files"].get(entry["target"])
    if not isinstance(seen, dict) or seen.get("bundle_sha256") == bundle_sha:
        return None
    base = recorded_base(record, target, entry)
    if base is None:
        return None
    with open(base, encoding="utf-8", errors="replace", newline="") as f:
        old = f.read().splitlines(keepends=True)
    with open(os.path.join(HERE, entry["source"]), encoding="utf-8", errors="replace",
              newline="") as f:
        new = f.read().splitlines(keepends=True)
    rel = entry["target"]
    lines = []
    for line in difflib.unified_diff(old, new, "a/" + rel + " (bundle version you last had)",
                                     "b/" + rel + " (bundle version now)"):
        if not line.endswith("\n"):
            line += "\n\\ No newline at end of file\n"
        lines.append(line)
    return "".join(lines)


def read_lines(path):
    """A file's lines the way bundle_change reads them, line endings kept."""
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return f.read().splitlines(keepends=True)


def has_run(lines, run):
    """Whether `run` (a non-empty list of lines) appears in `lines` as consecutive lines."""
    n = len(run)
    return n > 0 and any(lines[i:i + n] == run for i in range(len(lines) - n + 1))


def holds_bundle_changes(base, new, mine):
    """Whether the user's lines already hold every change from the base lines to the bundle's.

    For each place the bundle changed, the bundle's new text must stand in the user's lines in
    place: the new text together with the bundle line before it, or together with the line after
    it, must appear there as consecutive lines (one neighbour is enough, since the user may have
    edited the other beside it). Without a neighbour a short or blank added block would match
    unrelated places in the user's file. Where the bundle removed or replaced base text, that
    text with the same neighbour must not still appear. A false "yes" is worse than a false
    "no", so anything unclear gives False, and so does a bundle that changed nothing.
    """
    changed = False
    matcher = difflib.SequenceMatcher(None, base, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        changed = True
        before, after = new[max(j1 - 1, 0):j1], new[j2:j2 + 1]
        if not (has_run(mine, before + new[j1:j2]) or has_run(mine, new[j1:j2] + after)):
            return False
        if i2 > i1 and (has_run(mine, before + base[i1:i2])
                        or has_run(mine, base[i1:i2] + after)):
            return False
    return changed


def copy_holds_bundle_changes(record, target, entry, bundle_sha, dst):
    """Whether the user's file already holds the bundle's changes since the version the record
    says they last had. False when there is nothing to compare against, under the same
    conditions as bundle_change. Reads files only; writes nothing."""
    seen = record["files"].get(entry["target"])
    if not isinstance(seen, dict) or seen.get("bundle_sha256") == bundle_sha:
        return False
    base = recorded_base(record, target, entry)
    if base is None:
        return False
    return holds_bundle_changes(read_lines(base), read_lines(os.path.join(HERE, entry["source"])),
                                read_lines(dst))


def write_change(target, rel, text, suffix=CHANGE_SUFFIX):
    path = os.path.join(changes_dir(target), rel + suffix)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


def drop_tracking(record, target, rel):
    """Forget a file: its record entry, its base copy and any kept-while-retired hash."""
    record["files"].pop(rel, None)
    record["retired_kept"].pop(rel, None)
    base = base_path(target, rel)
    if os.path.isfile(base):
        os.remove(base)


def untouched(record, entry, current_sha):
    """The user had the bundle version exactly when it was last recorded, and still has it.

    Decided by hashes only, never by the recorded decision's label.
    """
    seen = record["files"].get(entry["target"])
    return (isinstance(seen, dict)
            and seen.get("current_sha256") == current_sha
            and seen.get("bundle_sha256") == seen.get("current_sha256"))


# --- projects with their own command -------------------------------------------------------
#
# A user-level skill or command overrides a project's own of the same name, so installing one
# silently replaces it in that project. The projects are found from <target>/projects/, which
# has a folder for each directory Claude Code has been used in.

def slash_name(rel):
    """The /name a skill or command file defines, or None for any other file."""
    m = SKILL_FILE.match(rel) or COMMAND_FILE.match(rel)
    return m.group(1) if m else None


def decode_project_folder(name):
    """Every existing directory Claude Code would name its project folder `name` after.

    Claude Code replaces each character other than a letter or digit with '-', so a name can
    fit more than one path; each one that exists is returned.
    """
    found = []

    def walk(path, rest):
        if not rest:
            found.append(path)
            return
        try:
            entries = os.listdir(path)
        except OSError:
            return
        for entry in entries:
            encoded = "-" + NOT_ALNUM.sub("-", entry)
            if rest == encoded or rest.startswith(encoded + "-"):
                full = os.path.join(path, entry)
                if os.path.isdir(full):
                    walk(full, rest[len(encoded):])

    walk(os.sep, name)
    return found


def session_dirs(folder):
    """The working directories recorded near the top of the folder's session logs."""
    dirs = set()
    try:
        logs = [n for n in os.listdir(folder) if n.endswith(".jsonl")]
    except OSError:
        return dirs
    for log in logs:
        try:
            with open(os.path.join(folder, log), encoding="utf-8", errors="replace") as f:
                for _ in range(SESSION_LINES_READ):
                    line = f.readline()
                    if not line:
                        break
                    try:
                        cwd = json.loads(line).get("cwd")
                    except (ValueError, AttributeError):
                        continue
                    if isinstance(cwd, str) and cwd:
                        dirs.add(cwd)
                        break
        except OSError:
            continue
    return dirs


def project_dirs(target):
    """Directories Claude Code has been used in, as far as <target>/projects/ shows."""
    root = os.path.join(target, PROJECTS_DIR)
    try:
        folders = sorted(os.listdir(root))
    except OSError:
        return []
    dirs = set()
    for name in folders:
        folder = os.path.join(root, name)
        if not os.path.isdir(folder):
            continue
        dirs.update(decode_project_folder(name))
        dirs.update(session_dirs(folder))
    # Folders under the system temp dir are scratch (probe runs and the like), not projects.
    scratch = os.path.realpath(tempfile.gettempdir())
    found = {os.path.realpath(d) for d in dirs if os.path.isdir(d)}
    return sorted(d for d in found if os.path.commonpath([d, scratch]) != scratch)


def projects_with_own(target, names):
    """Map each /name to the projects that have their own skill or command of that name."""
    own = {name: [] for name in names}
    if not own:
        return own
    # The home directory is a project too, and its .claude is the user-level directory: the
    # install target, or the real one when --target points elsewhere.
    user_level = {os.path.realpath(target), os.path.realpath(os.path.expanduser("~/.claude"))}
    for d in project_dirs(target):
        config = os.path.join(d, ".claude")
        if os.path.realpath(config) in user_level:
            continue
        for name in own:
            if (os.path.isfile(os.path.join(config, "skills", name, "SKILL.md"))
                    or os.path.isfile(os.path.join(config, "commands", name + ".md"))):
                own[name].append(d)
    return own


def override_covered(record, rel, decision, projects):
    """A recorded decision for this file covers every project that now has its own."""
    seen = record["project_overrides"].get(rel)
    return (isinstance(seen, dict) and seen.get("decision") == decision
            and isinstance(seen.get("projects"), list)
            and set(projects) <= set(seen["projects"]))


# --- settings.json -------------------------------------------------------------------------

def bundle_commands(entry):
    hooks = entry.get("hooks") if isinstance(entry, dict) else None
    if not isinstance(hooks, list):
        return set()
    return {h.get("command") for h in hooks
            if isinstance(h, dict) and isinstance(h.get("command"), str) and h.get("command")}


HOME_CLAUDE = "~/.claude/"
INTERPRETER = re.compile(r"^python[0-9.]*$")


def hook_file(command):
    """The file a hook command runs, as an absolute path, or None.

    Accepts a leading interpreter (python3, /usr/bin/python3, env python3, /usr/bin/env
    python3) and expands ~, $HOME and ${HOME}. Anything else (extra arguments, a relative
    path, unparseable quoting) isn't recognised.
    """
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    if len(words) > 1 and os.path.basename(words[0]) == "env":
        words = words[1:]
    if len(words) > 1 and INTERPRETER.match(os.path.basename(words[0])):
        words = words[1:]
    if len(words) != 1:
        return None
    path = words[0]
    home = os.path.expanduser("~")
    for prefix in ("${HOME}", "$HOME"):
        if path == prefix or path.startswith(prefix + "/"):
            path = home + path[len(prefix):]
            break
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        return None
    return os.path.realpath(path)


def command_aliases(entries, target):
    """Map each file a bundle command could be written as to that bundle command.

    The bundle writes ~/.claude/<rel>. The same file is found in two places: <rel> under the
    install target (the file this run installs), and <rel> under the real ~/.claude (what the
    command says, and what an install that expanded ~ by hand would hold). Both count.
    """
    aliases = {}
    for s in entries:
        for command in bundle_commands(s["entry"]):
            path = hook_file(command)
            if path:
                aliases[path] = command
            if command.startswith(HOME_CLAUDE):
                rel = command[len(HOME_CLAUDE):]
                aliases[os.path.realpath(os.path.join(target, rel))] = command
    return aliases


def normalised(entry, aliases):
    """A copy of a settings entry with each command that runs a bundle file written the
    bundle's way, so path form alone never makes two entries differ."""
    if not isinstance(entry, dict):
        return entry
    out = copy.deepcopy(entry)
    if isinstance(out.get("hooks"), list):
        for h in out["hooks"]:
            if isinstance(h, dict) and isinstance(h.get("command"), str):
                h["command"] = aliases.get(hook_file(h["command"]), h["command"])
    return out


def load_settings(target):
    """Return (settings, existed). An absent file counts as {}."""
    path = os.path.join(target, SETTINGS_FILE)
    if not os.path.exists(path):
        return {}, False
    try:
        with open(path, encoding="utf-8") as f:
            settings = json.load(f)
    except (OSError, ValueError) as e:
        raise SetupError("can't read %s: %s" % (path, e))
    if not isinstance(settings, dict):
        raise SetupError("can't read %s: it is not a JSON object" % path)
    if not isinstance(settings.get("hooks", {}), dict):
        raise SetupError("can't read %s: 'hooks' is not an object" % path)
    return settings, True


def plan_settings(settings, entries, target):
    """Sort the bundle's entries into (to_add, present, differing).

    Only entries holding one of the bundle's own commands are looked at; hooks the user made
    are neither reported nor touched. A command counts as the bundle's when it runs the same
    file, whatever form the path is written in (see command_aliases).
    """
    hooks = settings.get("hooks", {})
    aliases = command_aliases(entries, target)
    to_add, present, differing = [], [], []
    for s in entries:
        existing = hooks.get(s["event"], [])
        if not isinstance(existing, list):
            raise SetupError("can't read %s: 'hooks.%s' is not a list"
                             % (SETTINGS_FILE, s["event"]))
        ours = bundle_commands(s["entry"])
        matches = [normalised(e, aliases) for e in existing]
        matches = [e for e in matches if bundle_commands(e) & ours]
        if not matches:
            to_add.append(s)
        elif s["entry"] in matches:
            present.append(s)
        else:
            differing.append(s)
    return to_add, present, differing


def write_settings(target, settings, existed, to_add):
    """Append the new entries, back up the old file, write. Return the backup's name."""
    path = os.path.join(target, SETTINGS_FILE)
    hooks = settings.setdefault("hooks", {})
    for s in to_add:
        hooks.setdefault(s["event"], []).append(copy.deepcopy(s["entry"]))
    backup = None
    os.makedirs(target, exist_ok=True)
    if existed:
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = "%s.bak-%s" % (SETTINGS_FILE, stamp)
        n = 1
        while os.path.exists(os.path.join(target, backup)):
            n += 1
            backup = "%s.bak-%s-%d" % (SETTINGS_FILE, stamp, n)
        shutil.copy2(path, os.path.join(target, backup))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
        f.write("\n")
    if existed:
        shutil.copymode(path, tmp)
    os.replace(tmp, path)
    return backup


def describe(s):
    return "%s hook %s" % (s["event"], ", ".join(sorted(bundle_commands(s["entry"]))))


# --- tests ---------------------------------------------------------------------------------

def run_tests(target, test_files):
    """Run each installed test file; return a list of (path, passed, count, output)."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    results = []
    for rel in test_files:
        path = os.path.join(target, rel)
        if not os.path.isfile(path):
            results.append((rel, False, 0, "test file missing: %s" % path))
            continue
        module = os.path.splitext(os.path.basename(rel))[0]
        proc = subprocess.run([sys.executable, "-m", "unittest", module],
                              cwd=os.path.dirname(path), env=env,
                              capture_output=True, text=True)
        ran = re.findall(r"^Ran (\d+) tests? in ", proc.stderr, re.M)
        count = int(ran[-1]) if ran else 0
        results.append((rel, proc.returncode == 0, count, proc.stdout + proc.stderr))
    return results


# --- commands ------------------------------------------------------------------------------

def cmd_install(args, manifest, record, target):
    write = not args.dry_run
    commit = bundle_commit()
    today = datetime.date.today().isoformat()
    optional = optional_components(manifest)
    states = {name: (record["components"].get(name) or {}).get("state") for name in optional}
    components = {CORE}
    requested = set()
    if args.with_subagent_guard:
        requested.add("subagent-guard")
    components |= requested
    components |= {name for name, state in states.items() if state == "installed"}

    # settings.json is read and checked before anything is written, so a file that can't be
    # parsed stops the run with nothing changed.
    settings, settings_existed = load_settings(target)
    to_add, present, differing = plan_settings(
        settings, [s for s in manifest.get("settings", []) if s["component"] in components],
        target)

    # Only after settings.json has passed, so a run that stops on it has written nothing.
    if write and os.path.isdir(changes_dir(target)):
        shutil.rmtree(changes_dir(target))

    installed, unchanged, needs_decision = [], [], []
    seeds_kept, earlier_decision, exec_fixed, updated = [], [], [], []
    held_back, held_earlier, overriding = [], [], []
    raised_rules, rules_file = [], None
    changes, changes_problem = load_rule_changes()

    selected = [e for e in manifest["files"] if e["component"] in components]
    own = projects_with_own(target, {n for n in map(slash_name, (e["target"] for e in selected))
                                     if n})

    for entry in selected:
        src = os.path.join(HERE, entry["source"])
        dst = os.path.join(target, entry["target"])
        bundle_sha = sha256_of(src)

        name = slash_name(entry["target"])
        projects = own.get(name) or []
        if projects and not override_covered(record, entry["target"], "install", projects):
            if os.path.exists(dst):
                overriding.append((entry["target"], name, projects))
            elif override_covered(record, entry["target"], "hold", projects):
                held_earlier.append(entry["target"])
                continue
            else:
                held_back.append((entry["target"], name, projects))
                continue

        if not os.path.exists(dst):
            installed.append(entry["target"])
            if write:
                copy_file(src, dst, entry["executable"])
                note_in_record(record, target, entry, src, dst, "installed", commit, today)
            continue

        current_sha = sha256_of(dst)
        if current_sha == bundle_sha:
            unchanged.append(entry["target"])
            if write:
                note_in_record(record, target, entry, src, dst, "identical", commit, today)
        elif entry["kind"] == "seed":
            # The user's own ledger: keep it, silently.
            seeds_kept.append(entry["target"])
            if write:
                note_in_record(record, target, entry, src, dst, "kept", commit, today)
            continue
        elif previously_decided(record, entry, bundle_sha, current_sha):
            earlier_decision.append(entry["target"])
        elif untouched(record, entry, current_sha):
            # Reached only when the bundle version differs from the file, so from the
            # recorded one too: the bundle has changed since, and the user never edited it.
            updated.append(entry["target"])
            if write:
                copy_file(src, dst, entry["executable"])
                note_in_record(record, target, entry, src, dst, "updated", commit, today)
            continue
        elif entry["kind"] == "shared":
            # The user always edits this file, so it is compared rule by rule: only the rules
            # the bundle has changed since the version the user last had, and not yet decided,
            # are raised.
            if recorded_base(record, target, entry) is None:
                needs_decision.append((entry["target"], entry["kind"], None, FULL_PASS_NOTE, []))
            else:
                items = pending_rules(record, target, entry)
                for item in items:
                    item["notes"] = rule_notes(changes, item)
                # dst is the user's own copy; it exists here, but a missing one notes nothing.
                mark_rules_in_file(items, read_utf8(dst) if os.path.exists(dst) else None)
                if items:
                    raised_rules = items
                    if write:
                        rules_file = write_change(target, entry["target"],
                                                  rules_file_text(items), RULES_SUFFIX)
                else:
                    earlier_decision.append(entry["target"])
                    if write:
                        note_in_record(record, target, entry, src, dst, "kept-rules", commit,
                                       today)
            continue
        else:
            change = bundle_change(record, target, entry, bundle_sha) if write else None
            diff = write_change(target, entry["target"], change) if change else None
            # CLAUDE.md is the shared kind and never reaches here, so no whole-file reasons.
            held = copy_holds_bundle_changes(record, target, entry, bundle_sha, dst)
            needs_decision.append((entry["target"], entry["kind"], diff,
                                   HOLDS_CHANGES_NOTE if held else None,
                                   file_notes(changes, record, entry)))
            continue

        # A file the bundle's content is settled for: restore a lost executable bit. This
        # changes the mode only, never the content.
        if lacks_exec_bit(entry, dst):
            exec_fixed.append(entry["target"])
            if write:
                os.chmod(dst, os.stat(dst).st_mode | 0o111)

    # Files the bundle used to install and no longer ships.
    removed, retired_listed = [], []
    for entry in manifest["retired"]:
        rel = entry["target"]
        dst = os.path.join(target, rel)
        if not os.path.isfile(dst):
            # Already gone: stop tracking it, without a word.
            if write:
                drop_tracking(record, target, rel)
            continue
        current_sha = sha256_of(dst)
        if record["retired_kept"].get(rel) == current_sha:
            # The user chose to keep it and hasn't edited it since. The label is honoured
            # here, unlike for a live file: there is no bundle version to bring it up to.
            earlier_decision.append(rel)
        elif untouched(record, entry, current_sha):
            removed.append(rel)
            if write:
                os.remove(dst)
                drop_tracking(record, target, rel)
        else:
            retired_listed.append((rel, entry.get("note")))

    backup = None
    if write:
        if to_add:
            backup = write_settings(target, settings, settings_existed, to_add)
            for s in to_add:
                for command in sorted(bundle_commands(s["entry"])):
                    record["settings_added"].append({
                        "event": s["event"], "command": command,
                        "bundle_commit": commit, "date": today})
        for name in requested:
            record["components"][name] = {"state": "installed", "bundle_commit": commit,
                                          "date": today}
        save_record(target, record)
        test_files = [t["file"] for t in manifest.get("tests", [])
                      if t["component"] in components]
        results = run_tests(target, test_files)
    else:
        results = None

    print("Workflow bundle install into %s%s" % (target, " (DRY RUN: nothing written)"
                                                  if args.dry_run else ""))
    if changes_problem:
        print("Warning: can't read the reasons for the bundle's changes (%s); installing without "
              "them." % changes_problem)
    print("Installed: %d" % len(installed))
    print("Unchanged: %d" % len(unchanged))
    print("%s: %d" % ("Would update" if args.dry_run else "Updated", len(updated)))
    for path in updated:
        print("  %s" % path)
    print("Left as you have them: %d (seed ledgers kept: %d; skipped by an earlier decision: %d)"
          % (len(seeds_kept) + len(earlier_decision), len(seeds_kept), len(earlier_decision)))
    print("Needs a decision (existing file differs, left as it is): %d" % len(needs_decision))
    for path, kind, diff, note, why in needs_decision:
        print("  %s (%s)%s%s" % (path, kind, " (%s)" % note if note else "",
                                 ", bundle change: %s" % diff if diff else ""))
        for line in why:
            print("    why: %s" % line)
    if raised_rules:
        print("Rules in CLAUDE.md that need a decision: %d" % len(raised_rules))
        for item in raised_rules:
            print("  %s" % rule_line(item))
        if rules_file:
            print("  old and new wording of each: %s" % rules_file)
    print("%s (no longer in the bundle): %d" % ("Would remove" if args.dry_run else "Removed",
                                               len(removed)))
    for path in removed:
        print("  %s" % path)
    print("No longer in the bundle, you edited it or it isn't in the record: %d"
          % len(retired_listed))
    for path, note in retired_listed:
        print("  %s%s" % (path, " (%s)" % note if note else ""))
    print("Held back, because a project has its own and a user-level copy would override it: %d"
          % len(held_back))
    for path, name, projects in held_back:
        print("  %s (/%s), own copy in: %s" % (path, name, ", ".join(projects)))
    if held_earlier:
        print("Held back by an earlier decision: %d" % len(held_earlier))
        for path in held_earlier:
            print("  %s" % path)
    if overriding:
        print("Installed at user level and overriding a project's own: %d" % len(overriding))
        for path, name, projects in overriding:
            print("  %s (/%s), own copy in: %s" % (path, name, ", ".join(projects)))
    if exec_fixed:
        print("Executable bit %s (content not changed): %d" % (
            "would be restored" if args.dry_run else "restored", len(exec_fixed)))
        for path in exec_fixed:
            print("  %s" % path)

    verb = "would add" if args.dry_run else "added"
    for s in to_add:
        print("settings.json: %s %s" % (verb, describe(s)))
    if to_add and not args.dry_run:
        if backup:
            print("settings.json: rewritten; the previous version is saved as %s" % backup)
        else:
            print("settings.json: created")
    if present:
        print("settings.json: already has %d of the bundle's hook entries" % len(present))
    if differing:
        print("settings.json: entries that differ from the bundle's, left as they are: %d"
              % len(differing))
        for s in differing:
            print("  %s; the bundle's entry is %s" % (describe(s), json.dumps(s["entry"])))

    if results is None:
        print("Tests: not run (dry run)")
    else:
        passed = sum(1 for r in results if r[1])
        total = sum(r[2] for r in results)
        print("Tests: %d of %d files passed, %d tests run" % (passed, len(results), total))
        for rel, ok, count, output in results:
            print("  %s %s (%d tests)" % ("PASS" if ok else "FAIL", rel, count))
            if not ok:
                for line in output.rstrip().splitlines()[-40:]:
                    print("    | " + line)

    not_selected = [name for name in optional if name not in components]
    declined = [name for name in not_selected if states[name] == "declined"]
    offered = [name for name in not_selected if states[name] != "declined"]
    # Installed before the install record existed, so present but never recorded: say so
    # rather than offer it as if it were absent.
    untracked = [name for name in offered
                 if any(os.path.exists(os.path.join(target, e["target"]))
                        for e in manifest["files"] if e["component"] == name)]
    offered = [name for name in offered if name not in untracked]
    for name in untracked:
        print("Optional component %s: its files are present but not in the install record; "
              "re-running with --with-%s will start tracking it." % (name, name))
    if offered:
        print("Optional components not installed: %s" % ", ".join(
            "%s (add with --with-%s)" % (name, name) for name in offered))
    if declined:
        print("Optional components declined earlier: %s" % ", ".join(declined))

    note = own_changes_note(HERE)
    if note:
        print(note)
    if results is not None and not all(r[1] for r in results):
        return 1
    return 0


def cmd_decline(args, manifest, record, target):
    name = args.component
    if name not in optional_components(manifest):
        print("install.py: %s is not an optional component" % name, file=sys.stderr)
        return 2
    state = (record["components"].get(name) or {}).get("state")
    if state == "installed":
        print("install.py: %s is already installed, so it can't be declined. Removing it means "
              "deleting its files and its settings.json entry by hand." % name, file=sys.stderr)
        return 2
    record["components"][name] = {"state": "declined", "bundle_commit": bundle_commit(),
                                  "date": datetime.date.today().isoformat()}
    save_record(target, record)
    print("Recorded: %s declined. Later runs won't offer it; add it any time with --with-%s."
          % (name, name))
    return 0


def target_rel(target, path):
    """A path as the user gave it, as a target path relative to the install target."""
    path = os.path.expanduser(path)
    if os.path.isabs(path):
        path = os.path.relpath(path, target)
    return os.path.normpath(path).replace(os.sep, "/")


def manifest_entry_for(manifest, target, path):
    """The entry for a file the bundle installs. Never a retired one: see retired_entry_for."""
    rel = target_rel(target, path)
    for entry in manifest["files"]:
        if entry["target"] == rel:
            return entry
    return None


def retired_entry_for(manifest, target, path):
    """The retired-list entry for a file the bundle no longer ships, or None.

    Kept apart from manifest_entry_for so that project-override, which uses that, never accepts
    a retired file.
    """
    rel = target_rel(target, path)
    for entry in manifest["retired"]:
        if entry["target"] == rel:
            return entry
    return None


def record_retired(args, record, target, entry):
    """record on a file the bundle no longer ships: kept or removed only."""
    rel = entry["target"]
    dst = os.path.join(target, rel)
    if args.decision not in RETIRED_DECISIONS:
        print("install.py: %s is no longer in the bundle, so it can only be recorded as kept or "
              "removed." % rel, file=sys.stderr)
        return 2
    if args.decision == "removed":
        if os.path.lexists(dst):
            print("install.py: %s still exists. Delete it first, once the user has said to, then "
                  "record it as removed." % dst, file=sys.stderr)
            return 2
        drop_tracking(record, target, rel)
        save_record(target, record)
        print("Recorded: %s removed. Later runs no longer track it." % rel)
        return 0
    if not os.path.isfile(dst):
        print("install.py: %s doesn't exist, so there is no decision to record." % dst,
              file=sys.stderr)
        return 2
    # Kept: there is no bundle version to compare with any more, so the file's own hash is all
    # that is recorded, apart from record["files"].
    drop_tracking(record, target, rel)
    record["retired_kept"][rel] = sha256_of(dst)
    save_record(target, record)
    print("Recorded: %s kept. Later runs leave it alone until it is edited again." % rel)
    return 0


def rule_label(item):
    """How a raised rule is named in the summary and the rules file."""
    return item["id"] if item["id"] is not None else "(no ID) " + item["first_line"]


def in_file_note(item):
    """What the listing says about the user's own CLAUDE.md for a raised rule (see
    mark_rules_in_file), or None: a new or changed rule already there word for word, or a
    removed rule whose old wording is not. The absence note does not say the rule is gone, since
    a reworded copy may still be there. An item with no "in_file" gets no note."""
    if "in_file" not in item:
        return None
    if item["status"] == RULE_REMOVED:
        return None if item["in_file"] else IN_FILE_ABSENT_NOTE
    return IN_FILE_NOTE if item["in_file"] else None


def rule_line(item):
    """One line of the install summary for a raised rule."""
    label = rule_label(item)
    note = in_file_note(item)
    note = "; " + note if note else ""
    if item["status"] == RULE_DROPPED_CHANGED:
        return '%s (dropped earlier: "%s"; the bundle has changed it since%s)' % (
            label, item["reason"], note)
    if item["status"] == RULE_REMOVED:
        return "%s (removed from the bundle%s)" % (label, note)
    return "%s (%s%s)" % (label, item["status"], note)


def rules_file_text(items):
    """The old and new wording of every raised rule, for the agent to show the user."""
    def block(text, none):
        # The rule exactly as the bundle writes it, so it can be copied as it stands.
        if not text:
            return "    " + none
        return "\n".join(("    " + line) if line.strip() else "" for line in text.split("\n"))

    out = ["Rules in CLAUDE.md that need a decision: %d" % len(items), "",
           "Old is the bundle version you last had; new is the bundle version now.", ""]
    for item in items:
        out.append("== %s ==" % rule_line(item))
        if item["status"] == RULE_DROPPED_CHANGED:
            out.append("Status: dropped-changed. You dropped it earlier, for this reason: %s"
                       % item["reason"])
        else:
            out.append("Status: %s" % item["status"])
        note = in_file_note(item)
        if note:
            out.append(note[0].upper() + note[1:] + ".")
        if item.get("notes"):
            out += ["Why the bundle changed it:"] + ["  " + note for note in item["notes"]]
        out += ["Old wording:", block(item["old_text"], "(not in the version you last had)"),
                "New wording:", block(item["new_text"], "(no longer in the bundle)"), ""]
    return "\n".join(out)


def read_utf8(path):
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def shared_entry(manifest):
    """The manifest entry of the shared rules file (the user-level CLAUDE.md), or None."""
    for entry in manifest["files"]:
        if entry["kind"] == "shared":
            return entry
    return None


def pending_rules(record, target, entry):
    """What rules_to_raise reports for a shared file: the bundle's rules against the base copy
    the record says the user last had (None when that copy is missing or no longer matches)
    and the recorded per-rule decisions."""
    base = recorded_base(record, target, entry)
    return rules_to_raise(read_utf8(base) if base else None,
                          read_utf8(os.path.join(HERE, entry["source"])), record["rules"])


def mark_rules_in_file(items, user_text):
    """Set "in_file" on each raised rule from `items`, against `user_text`, the text of the
    user's own CLAUDE.md (None when there is none, which sets nothing). It reads no file.

    The user's file is split the way the bundle's is (split_rules: ID tag stripped, whitespace
    collapsed), and only a whole bullet counts: a copy the user extended with a clause of their
    own, or the wording inside a longer bullet, does not match. The tag is ignored, since some
    copies carry a rule without it. For a new, changed or dropped-changed rule, in_file says
    whether the user holds the bundle's new wording; for a removed rule, its old wording.
    in_file only adds a note to the listing (in_file_note); it decides nothing.
    """
    if user_text is None:
        return
    bodies = {body for _id, body in split_rules(user_text)}
    for item in items:
        wording = item["old"] if item["status"] == RULE_REMOVED else item["new"]
        item["in_file"] = wording in bodies


def undecided_rules(items):
    """The raised rules that still need a decision recorded. A dropped-changed rule does not:
    its earlier `dropped` record stands unless the agent raises it again, and a removed rule
    has nothing to decide."""
    return [i for i in items if i["status"] in (RULE_NEW, RULE_CHANGED)]


def cmd_record_rule(args, manifest, record, target):
    entry = shared_entry(manifest)
    bundle = {rid: body for rid, body, _first
              in titled_rules(read_utf8(os.path.join(HERE, entry["source"])))}
    if args.id not in bundle:
        print("install.py: the bundle has no rule with the ID %s. The IDs are: %s."
              % (args.id, ", ".join(bundle)), file=sys.stderr)
        return 2
    reason = (args.reason or "").strip()
    if args.decision == "dropped" and not reason:
        reason = NO_REASON
    record["rules"][args.id] = {
        "decision": args.decision, "reason": reason, "body_sha256": body_sha256(bundle[args.id]),
        "bundle_commit": bundle_commit(), "date": datetime.date.today().isoformat()}
    save_record(target, record)
    print("Recorded: rule %s %s." % (args.id, args.decision))
    return 0


def cmd_rules(args, manifest, record, target):
    entry = shared_entry(manifest)
    bundle = {rid: body for rid, body, _first
              in titled_rules(read_utf8(os.path.join(HERE, entry["source"])))}
    rules = record["rules"]
    print("Recorded rule decisions: %d" % len(rules))
    for rule_id in sorted(rules):
        seen = rules[rule_id] if isinstance(rules[rule_id], dict) else {}
        if rule_id not in bundle:
            since = "no longer in the bundle"
        elif seen.get("body_sha256") == body_sha256(bundle[rule_id]):
            since = "decided on the current wording"
        else:
            since = "the bundle has reworded it since"
        print("  %s: %s, %s (%s)" % (rule_id, seen.get("decision"), seen.get("date"), since))
        if seen.get("reason"):
            print("    reason: %s" % seen["reason"])
    return 0


def cmd_record(args, manifest, record, target):
    retired = retired_entry_for(manifest, target, args.path)
    if retired is not None:
        return record_retired(args, record, target, retired)
    entry = manifest_entry_for(manifest, target, args.path)
    if entry is None:
        print("install.py: %s is not a file this bundle installs. Use a path as the install "
              "summary lists it, relative to %s." % (args.path, target), file=sys.stderr)
        return 2
    if args.decision == "removed":
        print("install.py: %s is still in the bundle, so it can't be recorded as removed. "
              "Record kept, merged or replaced." % entry["target"], file=sys.stderr)
        return 2
    src = os.path.join(HERE, entry["source"])
    dst = os.path.join(target, entry["target"])
    if not os.path.isfile(dst):
        print("install.py: %s doesn't exist, so there is no decision to record." % dst,
              file=sys.stderr)
        return 2
    if args.decision == "replaced" and sha256_of(dst) != sha256_of(src):
        print("install.py: %s doesn't match the bundle version, so it can't be recorded as "
              "replaced. Copy %s over it first, or record kept or merged."
              % (dst, os.path.join(HERE, entry["source"])), file=sys.stderr)
        return 2
    if entry["kind"] == "shared":
        undecided = undecided_rules(pending_rules(record, target, entry))
        if undecided:
            print("install.py: %s still has rules that need a decision: %s. Record each with "
                  "record-rule first, whatever you record for the file."
                  % (entry["target"], ", ".join(i["id"] for i in undecided)), file=sys.stderr)
            return 2
    note_in_record(record, target, entry, src, dst, args.decision, bundle_commit(),
                   datetime.date.today().isoformat())
    save_record(target, record)
    if entry["kind"] == "shared":
        print("Recorded: %s %s. Later runs raise only the rules the bundle changes after this "
              "version, and not any you have decided; editing the file does not list it again."
              % (entry["target"], args.decision))
    else:
        print("Recorded: %s %s. Later runs skip it until it is edited again or the bundle "
              "version changes." % (entry["target"], args.decision))
    return 0


def cmd_project_override(args, manifest, record, target):
    entry = manifest_entry_for(manifest, target, args.path)
    name = slash_name(entry["target"]) if entry else None
    if name is None:
        print("install.py: %s is not a skill or command this bundle installs. Use a path as the "
              "install summary lists it, relative to %s." % (args.path, target), file=sys.stderr)
        return 2
    projects = projects_with_own(target, {name})[name]
    if not projects:
        print("install.py: no project has its own /%s, so there is no decision to record."
              % name, file=sys.stderr)
        return 2
    record["project_overrides"][entry["target"]] = {
        "decision": args.decision, "projects": projects, "bundle_commit": bundle_commit(),
        "date": datetime.date.today().isoformat()}
    save_record(target, record)
    if args.decision == "install":
        print("Recorded: /%s goes in at user level, overriding the copy in %s. Run install.py "
              "again to install it." % (name, ", ".join(projects)))
    else:
        print("Recorded: /%s held back. Later runs skip it until another project gets its own."
              % name)
    return 0


def cmd_update():
    """Bring this clone up to date. Needs no manifest or install record, so it works on an old
    one."""
    try:
        text = update_clone(HERE, datetime.datetime.now())
    except UpdateError as e:
        print("install.py: %s" % e, file=sys.stderr)
        return 2
    print(text)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Install the workflow bundle.")
    parser.add_argument("--target", default=os.path.expanduser("~/.claude"),
                        help="config directory to install into (default: ~/.claude)")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the summary and write nothing")
    parser.add_argument("--with-subagent-guard", action="store_true",
                        help="also install the optional sub-agent record guard")
    sub = parser.add_subparsers(dest="command")
    # --target is accepted after the subcommand too; SUPPRESS keeps an absent one from
    # overriding the value given before it.
    p_decline = sub.add_parser("decline", help="record that an optional component isn't wanted")
    p_decline.add_argument("component")
    p_decline.add_argument("--target", default=argparse.SUPPRESS)
    p_record = sub.add_parser("record", help="record the decision on a listed file")
    p_record.add_argument("path", help="the file's path as the install summary lists it")
    p_record.add_argument("--decision", required=True, choices=DECISIONS + ("removed",))
    p_record.add_argument("--target", default=argparse.SUPPRESS)
    p_override = sub.add_parser(
        "project-override",
        help="record whether a skill or command a project has its own copy of goes in at "
             "user level")
    p_override.add_argument("path", help="the file's path as the install summary lists it")
    p_override.add_argument("--decision", required=True, choices=OVERRIDE_DECISIONS)
    p_override.add_argument("--target", default=argparse.SUPPRESS)
    p_rule = sub.add_parser("record-rule",
                            help="record the decision on one rule of the user-level CLAUDE.md")
    p_rule.add_argument("id", help="the rule's ID, as the install summary lists it")
    p_rule.add_argument("--decision", required=True, choices=RULE_DECISIONS)
    p_rule.add_argument("--reason", default="",
                        help="why, in one line (stored as '%s' for dropped if omitted)"
                             % NO_REASON)
    p_rule.add_argument("--target", default=argparse.SUPPRESS)
    p_rules = sub.add_parser("rules", help="list the recorded per-rule decisions")
    p_rules.add_argument("--target", default=argparse.SUPPRESS)
    sub.add_parser("update", help="bring this clone up to date, saving any changes of its own")
    args = parser.parse_args(argv)

    if args.command and (args.dry_run or args.with_subagent_guard):
        parser.error("--dry-run and --with-subagent-guard apply to an install, not to %s"
                     % args.command)

    target = os.path.abspath(os.path.expanduser(args.target))
    try:
        if args.command == "update":
            return cmd_update()
        manifest = load_manifest()
        record = load_record(target)
        if args.command == "decline":
            return cmd_decline(args, manifest, record, target)
        if args.command == "record":
            return cmd_record(args, manifest, record, target)
        if args.command == "record-rule":
            return cmd_record_rule(args, manifest, record, target)
        if args.command == "rules":
            return cmd_rules(args, manifest, record, target)
        if args.command == "project-override":
            return cmd_project_override(args, manifest, record, target)
        return cmd_install(args, manifest, record, target)
    except SetupError as e:
        print("install.py: %s. Nothing was written." % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
