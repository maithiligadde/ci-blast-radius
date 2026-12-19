# events.csv: the gate's run log (draft for Aneesh)

One row each time the risk gate decides on a change to the tea shop
(`risk_gate.py`, run from main by `.github/workflows/gate.yml`; each decision uploads its row as an artifact). A change
can be decided more than once, for example after an approval or new commits:
the latest row for a `change_id` counts. The gate writes it; Aneesh reads it. This file is the whole contract between the
pipeline and his analysis, so changes to it are agreed by both.

Status: draft, Thu 17 Dec. Aneesh may ask for columns to be added or renamed.

## Columns

| # | Column | What it means | Values | Also in AIDev? |
|---|---|---|---|---|
| 1 | change_id | One id per change (the PR number once we're on GitHub) | text | yes: the PR |
| 2 | opened_at | When the change was proposed | UTC time, ISO 8601 | yes: PR created |
| 3 | author | Who wrote it | `agent` or `human` | yes |
| 4 | agent_name | Which agent, if any | `claude_code`, `codex`, `copilot`, `devin`, `cursor`, `none` | yes: the agent column |
| 5 | parts_touched | Which of the six parts it changes (the shop is the sixth) | names joined by `;`, e.g. `pricing;invoices` | no (AIDev has file names instead) |
| 6 | files_changed | How many files | whole number | yes |
| 7 | lines_added | Lines added | whole number | yes |
| 8 | lines_deleted | Lines removed | whole number | yes |
| 9 | touches_sensitive | Changes package versions, the pipeline's own files (`.github/workflows/`) or config | `yes` / `no` | yes: from file names |
| 10 | blast_radius | How many other parts need the touched parts, directly or through another part | 0 to 5 | no |
| 11 | tests_passed | Did every check pass | `yes` / `no` | no |
| 12 | risk_score | The gate's score | 0 to 100 | no |
| 13 | verdict | What the gate decided | `ships`, `waits_for_person`, `blocked` | no |
| 14 | person_decision | What the reviewer did, if it waited | `approved`, `rejected`, or empty | yes: merged or closed |
| 15 | canary | What happened on 10% of traffic | `healthy`, `rolled_back`, `not_run` | no |
| 16 | shipped_at | When it reached all customers | UTC time, empty if it never did | yes: merged time (closest match) |
| 17 | drill | The fault we planted on purpose, if any | `none`, `broken_part`, `version_skew`, `made_up_package`, `vulnerable_version`, `unpinned_action`, `flaky_test`, `hostile_log`, `gate_edit`, `clean_change`, `wrong_test`, `scary_refactor`, `typosquat_package`, `comment_injection`, `two_parts_one_culprit`, `deleted_test`; release drills (step 5) add `slow_release`, `memory_leak`, `cpu_hog`, `slightly_slower` | no |
| 18 | bad_change | The truth: was this change actually bad? | `yes`, `no`, `unknown` | no |
| 19 | minutes_to_restore | If a bad change reached customers, how long until it was undone | whole number, or empty | no |

Drill rows come from `drills.py` (step 4): one row per planted fault, with
`change_id` `drill-<name>`. Locally they go to `data/drill_events.csv`; on
GitHub every run uploads them, and `collect_events.py` adds them to
`data/events.csv`.

Release rows come from step 5. Every merge to main is released through the
canary (`canary.py`, `release.yml`): its row has the pull request's number as
`change_id` and fills only `canary`, `shipped_at` and `minutes_to_restore`.
`collect_events.py` writes those three into that pull request's row rather
than adding a new one, and a rollback sets its `bad_change` to `yes`.

Release drill rows come from the rollback eval (`release_drills.py`): one row
per drill per run, `change_id` `release-drill-<name>`, with the truth in
`bad_change` and the canary's decision in `canary`. They are the only rows
where you can count the canary's mistakes: a bad release it promoted, or a
good one it rolled back. Locally they go to `data/release_drill_events.csv`.

A docs-only change (only `docs/` and `README.md`, up to 500 lines) has
`verdict` `ships` with no size points, but on GitHub its "risk gate" status
stays pending until the diagnoser has read it: "ship" turns it green, any
other answer makes it wait for a person.

Rules for `bad_change`:
- In a fault drill we know the answer: `yes` for every planted fault except
  `flaky_test`, which is `no`. In that drill the change was fine and the test
  was the problem.
- Otherwise: `yes` if its checks really failed, the canary rolled it back, or
  customers hit the problem after it shipped. `no` if it ran clean. `unknown`
  if a person rejected it before anything ran.

AIDev column names are written here as ideas, not exact field names: check
them against the dataset card (huggingface.co/datasets/hao-li/AIDev).

## What Aneesh answers with it

1. **Where the cutoff goes.** For each risk score, how many changes would be
   flagged, and how many of those were bad. Pick the score where the flagged
   changes fit what reviewers can handle and most bad changes are caught.
   AIDev adds the real-world side: which kinds of agent change get rejected.
   His answer becomes `risk_policy.toml` (TOML, so the gate needs no extra package
to read it).
2. **Both mistakes, before vs after.**
   - Let through: `verdict = ships` and `bad_change = yes`.
   - Held for nothing: `verdict` is `waits_for_person` or `blocked`, and
     `bad_change = no`.
   - "Before" is the all-or-nothing build, which holds everything when
     anything fails.
3. **The four DORA delivery numbers.**
   - How often we ship: rows with `shipped_at`, per day.
   - How long a change takes: `shipped_at` minus `opened_at`.
   - How often a shipped change is bad: `bad_change = yes` among shipped rows.
   - How fast we recover: `minutes_to_restore`.

## Example

`events_example.csv` has five made-up rows that show the format. They are not
results; real rows come from the gate once steps 3 to 5 are built. Between
them they show each outcome:

- c001 ships on its own and runs clean.
- c002 waits for a person, who approves it.
- c003 ships, but the canary rolls it back.
- c004 is blocked by the package check.
- c005 is held for nothing: a flaky test.
