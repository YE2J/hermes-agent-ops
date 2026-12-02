# Silent State-Watcher Jobs

Trigger: you need to watch an external page or state and notify **only when it changes** — gated signups / waitlist reopening, a status banner flipping, a quota window opening, a page's content changing. No LLM belongs in the loop; the job is a script plus a change gate.

> Note: the parent SKILL.md is at its 100 KB size cap, so this file carries no one-line pointer in the body. Load it by name when the trigger above matches.

## Recipe

1. Script at `~/.hermes/scripts/<name>.sh`, state file at `~/.hermes/state/<name>.txt` (outside the script so redeploys do not reset the baseline).
2. Fetch, compute the current state string, compare to the stored one, **write it back**, and `exit 0` with **no stdout** when unchanged. Empty stdout is what makes the job silent.
3. Register with `cronjob_manage(action="create")`:

```
schedule="every day at <hour>am", script="<name>.sh", no_agent=true, deliver="origin"
```

In `no_agent` mode stdout is delivered verbatim and empty stdout sends nothing at all (the watchdog pattern); non-zero exit or timeout sends an error alert, so never let an expected failure be a non-zero exit. Tell the user the stop command in the same message ("想停就回 …").

## Pitfalls

- **The human-readable sentence you saw in an extractor is usually NOT in the served HTML.** Client-rendered pages (Framer and similar) put only variant/state attributes in the raw HTML, so `grep -c "SIGNUPS PAUSED"` returns 0 forever and the watcher either never fires or fires every tick. Save the raw page (`curl -sL -A "Mozilla/5.0" <url> -o /tmp/p.html`) and search it for a **static marker** — a variant attribute such as `data-framer-name="paused"`, a class name, or an embedded JSON blob — then key the state on that marker's presence/absence.
- **Guard on response size before comparing.** A failed fetch returns an empty or tiny body, which naively reads as "state changed" and fires a false alarm. `[ ${#HTML} -lt 1000 ]` → print a warning and skip the tick (exit 0, quiet).
- **Test both branches before claiming the job works.** Run the script twice to prove the unchanged run emits zero bytes (`OUT=$(bash script.sh); echo ${#OUT}` must print 0), then copy it to `/tmp` with the marker replaced by an impossible string and the state file repointed to prove the change-branch message renders correctly. A watcher you only ran once is untested in the only path that matters.
- **The first run always emits one message** — it establishes the baseline. Either run it once yourself to seed the state file, or expect that one notification.
- **Do not chain `curl | python3`** for the comparison: the security scanner flags it. Keep the logic in shell (`grep -q`, string compare) or redirect to a temp file first.

## Reporting shape

Give a table (task name / job id / script path / next run) plus the exact commands to stop it, and one line on what the watched public source is. Users treat a silent background job as fine; a noisy one gets killed.
