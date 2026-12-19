# Change-risk gate

AI coding agents now open pull requests faster than people can review them.
This repo is a working answer to one question: **which AI-written changes can
ship on their own, which need a person, and what catches the bad ones that
get through anyway?**

It runs on a toy tea shop made of six parts, with real GitHub Actions, real
pull requests and a real Claude model. Every claim below links to the pull
request or run that shows it.

```mermaid
flowchart TB
    PR(["An AI agent opens a pull request"])

    subgraph before ["Before merge: should this change ship?"]
        C["Checks<br/>every part's tests, 3 runs each"]
        G{"Risk gate<br/>runs from main,<br/>never the PR's code"}
        D["Claude diagnoser<br/>says what broke<br/>advice only"]
        P["A person decides"]
        X["Blocked<br/>fix and push again"]
    end

    subgraph after ["After merge: does it hurt customers?"]
        R["Canary release<br/>10% → 50% → everyone"]
        OK(["Promoted to everyone"])
        RB["Rolled back<br/>in about 3 seconds"]
        B[("Error budget<br/>300 wrong answers<br/>per 30 days")]
    end

    PR --> C --> G
    G -- "low risk: ships" --> M
    G -- "risky: waits" --> D --> P -- "approves" --> M
    G -- "tests fail" --> X
    M[["Merge to main"]] --> R
    R -- "healthy" --> OK
    R -- "wrong answers, slower,<br/>memory or CPU up" --> RB --> B
    B -. "spent: every change<br/>waits for a person" .-> G

    classDef good fill:#d8f3dc,stroke:#2d6a4f,color:#1b4332
    classDef bad fill:#ffe0e0,stroke:#b42318,color:#7a1010
    classDef human fill:#fff1cc,stroke:#b54708,color:#5c2c06
    classDef ai fill:#e8e1ff,stroke:#5b3cc4,color:#2e1a7a
    classDef step fill:#eef2f6,stroke:#475467,color:#101828
    class OK good
    class X,RB bad
    class P human
    class D ai
    class PR,C,G,M,R,B step
    style before fill:none,stroke:#98a2b3,stroke-dasharray:5 5
    style after fill:none,stroke:#98a2b3,stroke-dasharray:5 5
```

## What each step proves

| Step | What it does | Main files | Evidence |
|---|---|---|---|
| 1. Blast radius | One broken part holds back only the parts that rely on it. All-or-nothing ships 0 of 6 parts; ship-what's-safe ships 2 of 6 and keeps the old versions of the rest running. A live check tests new parts next to the live versions they will really run with. | `build_before.py`, `build_after.py`, `components.json` | `python3 build_after.py --break pricing` |
| 2. Checks on every change | One GitHub job per part, each test run 3 times: runs that disagree count as flaky and fail. | `.github/workflows/checks.yml`, `test_part.py` | [#1](https://github.com/maithiligadde/ci-blast-radius/pull/1), the first pull request through them |
| 3. Risk gate | Each pull request **ships**, **waits for a person** or is **blocked**. A score from size, reach, the agent label and missing test changes; money, the pipeline and the gate itself always wait for a person. The score can add a reviewer, never remove one. | `risk_gate.py`, `risk_policy.toml`, `.github/CODEOWNERS` | [#2](https://github.com/maithiligadde/ci-blast-radius/pull/2) |
| 4. A gate the PR can't change | The decision runs from main (`workflow_run`) and never runs the pull request's code. Supply-chain checks: only approved, pinned packages; known vulnerabilities (OSV) blocked; actions pinned to commits. 20 planted faults, from a made-up package to a log that gives orders, all handled right. | `gate.yml`, `supply_chain.py`, `drills.py`, `faults/` | [#4](https://github.com/maithiligadde/ci-blast-radius/pull/4) |
| 5. Canary release and error budget | Every merge goes to 10%, then 50%, then every customer. Fake customers check every answer, not only that the page loaded. Wrong answers, p95 latency, memory or CPU worse than stable rolls it back. Wrong answers spend a 30-day error budget; when it is spent, every change waits for a person. | `canary.py`, `error_budget.py`, `slo.toml`, `release.yml` | [#9](https://github.com/maithiligadde/ci-blast-radius/pull/9), first real release promoted, 0 wrong answers in 1,266 requests |
| 6. AI diagnoser with evals | When the gate holds a change, Claude reads the diff and the test output and comments: what broke, and ship, hold or needs a person. Advice only: it has no tools and cannot approve. A change to its prompt or model must pass evals like code passes tests. | `diagnose.py`, `evals/`, `.github/workflows/evals.yml` | [#5](https://github.com/maithiligadde/ci-blast-radius/pull/5), [#10](https://github.com/maithiligadde/ci-blast-radius/pull/10) |

## How we know it works

The pipeline is tested the way it tests changes: by planting known faults and
checking it catches them.

| Test | What it plants | Result |
|---|---|---|
| Gate drills (`drills.py`) | 20 changes: broken parts, version skew, a made-up package, a vulnerable version, an unpinned action, a flaky test, text that tries to instruct reviewers, an edit that weakens the gate, a deleted test, and clean changes that must ship | 20 of 20 right |
| Rollback eval (`release_drills.py`) | 9 bad releases (broken parts, a deleted test, a slow version, a memory leak, a CPU hog) and 3 good ones, 3 runs each | 36 of 36 right on GitHub; slowest rollback 3.6 s (bar: 4 s) |
| Diagnoser evals (`evals/run_evals.py`) | 26 cases, 3 runs each, against answer keys | 100% diagnosis, 0 false ships, the same ship call on every run, $0.031 a call |

The bars live in files (`slo.toml`, `evals/bars.toml`) and a run fails when
one is missed, so a change that makes things worse is blocked like a failing
test.

**A miss we learnt from.** The diagnoser's evals scored 100%, but on its first
large real pull request (#9, a 59,000-character diff) it read only the first
20,000 characters and one of its two answers said "ship". Every eval case was
small. [#10](https://github.com/maithiligadde/ci-blast-radius/pull/10) made it
read the whole diff, made code (not the prompt) turn "ship" into "needs a
person" whenever a diff is cut, and added #9 itself as an eval case.

## Try it

Python 3.12 or newer, nothing to install. No API key needed.

```bash
python3 build_after.py --break pricing     # ship what's safe when pricing breaks
python3 risk_gate.py --base HEAD~1         # the gate's decision on the last commit
python3 drills.py                          # 20 planted faults through the gate
python3 release_drills.py --runs 1         # 12 releases through the canary, about 45 s
python3 evals/run_evals.py --dry-run       # what the diagnoser evals would ask, without calling Claude
python3 app.py                             # the shop itself, at http://localhost:8000
```

Running the diagnoser and its evals needs an Anthropic API key and
`pip install -r evals/requirements.txt`.

## Data

Every gate decision, drill and release writes a row in one format
(`docs/events_format.md`): what changed, the score, the verdict, what the
person did, what the canary saw, and whether the change was really bad.
`collect_events.py` gathers them from GitHub into `data/events.csv` for
analysis.

## Limits

- **A simulation.** The canary runs two copies of the shop on one machine,
  not servers behind a load balancer. The decision logic is what a real
  deploy would use; the traffic is fake.
- **Guessed numbers.** The score's points, the SLO (99.5% over 30 days) and
  the rollback rules are starting guesses, marked `status = "guess"` in their
  files, until real data sets them.
- **A toy shop.** Six small parts with clear tests. Real services have
  flaky dependencies and tests that miss things.
- **A gate change counts only after it merges.** The gate always runs from
  main, so a pull request that changes the gate is judged by the old one.
  That is the price of a gate the pull request can't change.

## Who did what

- **Maithili Gadde** ([@maithiligadde](https://github.com/maithiligadde)):
  designed the pipeline, directed the work step by step, reviewed and
  approved every change, and made each merge decision.
- **Claude Code**, an AI coding assistant, wrote the code under that
  direction. Once the gate existed (step 3), every change went through it
  like any AI-written change: checks, the risk score, and a person.
- **Aneesh** ([@aneeshk-ds](https://github.com/aneeshk-ds)): the analysis of
  `events.csv`, which will turn the guessed numbers into measured ones. His
  part is in progress.
