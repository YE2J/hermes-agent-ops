---
name: safe-disk-cleanup
description: "Use when 用户要清理磁盘/删备份/释放空间。先证覆盖度再删，含救出/台账/df 验收。"
version: 1.0.0
author: hermes-agent
license: MIT
platforms: [macos, linux]
metadata:
  hermes:
    tags: [disk, cleanup, backup, deletion, verification, macos]
    related_skills: [hermes-environment-migration, hermes-upgrade-local-patches]
---

# Safe Disk Cleanup — prove coverage before you delete

For the class of request "清一下磁盘 / 释放空间 / 这些备份能删吗". The user typically approves a cleanup
package in one line ("按推荐执行"); **that authorizes the plan, not skipping the checks below.** Run the checks
first, execute the plan they still support, and report whatever you narrowed.

Deletion is irreversible. Everything here exists so that a wrong guess costs a report line, not data.

## When to Use

- The user asks to free disk space, clean up, or whether old backups / snapshots / caches can be deleted.
- You are about to `rm` any artifact bigger than a few MB — especially backups, `state.db*` copies, profile copies.
- An approved cleanup package is in hand and you are about to execute its deletions.

Shell snippets here cover only the steps that genuinely need a shell (hashing, archive comparison, the deletions
themselves); for plain inspection prefer the native tools (`search_files`, `read_file`).

## Step 1 — Measure before you propose

1. Inventory the candidates with a sanctioned measuring command. On this Mac the boundary rules and the frozen
   whitelist entry point live in the `macos-file-access-boundaries` skill — use `~/.hermes/scripts/home_usage.sh`
   rather than hand-rolled `du`/`find`, because a whole-home sweep trips the TCC permission dialog.
2. Split the inventory into: (a) regenerable (caches, build artifacts), (b) redundant copies of something you keep,
   (c) the only copy of anything. Only (a) and (b) are candidates at all.
3. **Answer the question that was actually asked.** Users often assume the thing they noticed is the space hog —
   measure it and say so if it is single-digit MB (e.g. the kanban board with hundreds of archived cards is ~10 MB).
   Name the real consumers instead of quietly cleaning the small thing.
4. Present an options table with the recommended package first, the size each option frees, and the destructive/undo
   status of each. Do not delete anything before the user picks.

## Step 2 — Two proofs before any deletion

| Proof | Command | Pass condition |
|---|---|---|
| The artifact you KEEP is intact | `unzip -t <keep>.zip` | exit 0 and `No errors detected` |
| The artifact you KEEP actually contains what you are about to delete | `unzip -Z1 <keep>.zip \| grep -iE "state\.db\|<dir>/"` | the entries you are deleting appear (`unzip -l` shows sizes) |

If either proof fails, keep the files and report — a backup that does not hold what you deleted is not a rollback
point. An `.incomplete.zip` suffix means the backup failed; that one is free to delete.

Rollback capability is what you preserve: keep at least the newest **complete** archive, and confirm it contains
`state.db` before removing standalone `state.db.pre-update-emergency-*.bak` copies. Several dated copies of the same
pre-upgrade state are redundancy, not safety.

## Step 2b — Prove the two copies are DIFFERENT physical objects

"We already have a copy elsewhere" is only valid if the two paths resolve to **different inodes**. A symlinked
directory silently turns the comparison into a file compared with itself — every check passes, and the deletion
destroys the only copy. This caused a real irreversible loss (11.2 GiB of DB snapshots): `<PROJECT_DIR>/backups`
was a symlink to `<DATA_VOLUME>/backups`, so "local" and "external" were the same file.

```bash
[ -L "$L" ] && echo "REFUSE: $L is a symlink"
[ -L "$E" ] && echo "REFUSE: $E is a symlink"
realpath "$L"; realpath "$E"              # must NOT be equal
stat -f "%d %i" "$L"; stat -f "%d %i" "$E" # device+inode must differ
```

Pass condition: `realpath` differ **and** `stat` device+inode differ. Equal byte size and equal md5 prove nothing on
their own — two paths to one file is exactly what a symlink (or hardlink) makes trivially true.

`du` also follows symlinks, so a symlinked directory inflates another volume's apparent usage on this one. Run
`ls -ld` on every candidate before measuring; a leading `l` means the bytes live somewhere else entirely.

## Step 3 — Align contents (archive vs directory)

```bash
export LC_ALL=C                     # mandatory — see the pitfall below
S=<scratch dir>; Z=<keep>.zip
unzip -Z1 "$Z" | grep "^<dir>/" | grep -v '/$' | sed 's|^<dir>/||' | sort > "$S/zip.txt"
find "<dir>" -type f | sed 's|.*<dir>/||' | sort > "$S/disk.txt"
wc -l "$S/zip.txt" "$S/disk.txt"      # assert the archive side is NON-ZERO before trusting the diff
comm -23 "$S/disk.txt" "$S/zip.txt"   # on disk, absent from the archive
```

**Pitfall — the comparison can be silently invalid.** Filenames carrying non-UTF8 bytes (Chinese names produced by
other tools) make `sort` abort with `sort: Illegal byte sequence`; the redirect leaves an empty/partial list, and
`comm -23` then prints *every* disk file as "missing". That reads as a catastrophic coverage gap when nothing was
compared at all, and it is the second time this exact trap produced a false result. Two defences: `export LC_ALL=C`,
and assert the archive-side line count is non-zero before believing any gap. "All N missing" is the signature of the
bug, not of a bad archive. Use `unzip -Z1` (names only) or `unzip -l`; do not parse `unzip -l` columns for names.

## Step 4 — Classify the gap, then rescue what is unique

- Ignore regenerable sidecars and caches: `*.db-wal`, `*.db-shm`, `*.pyc`, `*.lock`.
- Everything else is rescued **before** the `rm`. For each "the live tree still has it" claim, verify name **and**
  size per file — do not generalise from one match, and check the live path that actually exists (a skill may live
  only under `profiles/<name>/skills/...` with no copy in the top-level `skills/` tree).

```bash
comm -23 "$S/disk.txt" "$S/zip.txt" | grep -vE "db-wal$|db-shm$|\.pyc$|\.lock$" > "$S/rescue.txt"
mkdir -p <dest>
cd "<dir>" && rsync -a --files-from="$S/rescue.txt" ./ <dest>/
find <dest> -type f | wc -l     # must equal `wc -l < $S/rescue.txt`, or the rescue itself failed
```

## Step 5 — Manifest, then delete, then prove it

Write the manifest **before** deleting, so the decision stays auditable after the bytes are gone: `shasum -a 256`,
byte size and mtime per item into a 台账 md, plus `df -h` before and after. Explicit paths or `--` + exact path for
directories — never a glob.

```bash
for f in <explicit paths>; do printf -- "- %s\n  - sha256: %s\n  - 大小/时间: %s\n" \
  "$(basename "$f")" "$(shasum -a 256 "$f" | awk '{print $1}')" \
  "$(ls -l "$f" | awk '{print $5" B  "$6" "$7" "$8}')"; done
rm -f <explicit paths>            # directory: rm -rf -- "$HOME/<exact-dir>"
ls -l <path>                      # expect "No such file or directory"
```

`rm` returning 0 is **not** proof of deletion — `ls` afterwards is.

**Shell cwd trap:** if you `cd`'d into a directory you then deleted, every later command dies with
`getcwd: cannot access parent directories`. `cd ~` before the next command.

## Step 6 — Report shape

The user reads this to decide the next cleanup, so numbers must be measured, not estimated:

| Field | Content |
|---|---|
| Net freed | `df` before → after (also the directory total, e.g. `~/.hermes` 20G → 15G) |
| Deleted | each item + its sha256 manifest path |
| Kept / rescued | what survives, why, and where the rescued files went |
| Deliberately not done | the optional items and the reason each is not worth it |
| Still pending | checks that need time (an observation window, a scheduled run) |

## Hard rules

- Nothing gets deleted without the user picking an option — no "harmless" pre-cleaning.
- Before ANY `rm`/`mv`, run `[ -L <path> ]` and `realpath <path>` on the target itself. A symlink target is refused
  outright — resolve it and re-derive the plan first, because the bytes are on the other volume.
- "There is another copy" requires different `realpath` **and** different `stat -f "%d %i"`. Same size + same md5 is
  not evidence of a second copy; it is what a symlink guarantees.
- When a promised pre-check narrows the plan, execute the narrowed version and say so explicitly; never silently
delete the item the check flagged, and never silently skip the check to match the approved list.
- A file you are keeping for rollback must be shown to be intact **and** covering what you deleted; "it is the newest
  backup" is not either of those proofs.
- Report a root cause you could not reproduce as *most likely*, and name the natural run that will settle it.
