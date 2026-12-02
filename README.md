<h1 align="center">No-Stop-It</h1>

<p align="center"><em>A harness for a small team of coding agents: an organizer, two workers, a reviewer. Rules the agents load, a checker that runs in their hooks, and a gate in code that decides when work is done.</em></p>

<p align="center">
  <img src="https://img.shields.io/github/stars/HQingXuan/No-Stop-It?style=flat-square&color=111111&label=stars" alt="Stars">
  <img src="https://img.shields.io/badge/runtimes-Claude%20Code%20%C2%B7%20Kiro%20CLI%20%C2%B7%20Codex%20%C2%B7%20any%20CLI-111111?style=flat-square" alt="Runtimes">
  <img src="https://img.shields.io/badge/license-MIT-111111?style=flat-square" alt="MIT license">
</p>

<br>

## What it is

Four agents, one job each:

| Agent | Loads | Does | May not |
|---|---|---|---|
| Organizer | `no-stop-it-writing` | turns the task into numbered acceptance criteria, dispatches a worker, then the reviewer, then calls the accept gate | edit files, publish, say "done" |
| Worker, two of them | the skills the routing table names for the task type | one item, in its own git worktree, with the checker in its hooks; reports `result.json` | pick its own rules, publish, review itself |
| Reviewer | the worker's skills plus `ponytail-review` | checks every criterion against the files and commands, not the worker's claims; then bug, risk, scale, missing-test and lean; reports `review.json` | edit files, soften a FAIL |

Three things make it a harness rather than a set of prompts:

1. **Routing is data.** `routing.toml` maps a task type (code, document, message) to the skills each agent loads, the criteria the organizer starts from, and the limits: fix rounds, escalation, stall timeout, budget.
2. **Handoffs are files.** A run directory holds `task.md`, `requirement.md`, `result.json`, `review.json`. Every runtime can read and write files, so the protocol is the same on all of them.
3. **"Done" is a command.** `nostopit team accept` passes only when the reviewer's verdict is `ship`, every criterion is `PASS`, the checker reports no errors on the worktree diff, and the artifacts match the round and the commit. The organizer cannot report done without it; on Claude Code the `TaskCompleted` hook calls it too.

Nobody publishes. The accepted branch sits in a worktree and the user merges or pushes it.

<br>

## Install

```
pip install git+https://github.com/HQingXuan/No-Stop-It
```

Python 3.11 or newer, git, and the CLI of the runtime you pick (`claude`, `kiro-cli`, `codex`, or any command that takes a prompt file).

<br>

## Set up the team

```
cd your-repo
nostopit team init
```

It asks for the runtime and, for each of the four agents, a model and an effort level, with the runtime's known values offered as choices, plus the model to escalate to in late fix rounds. Nothing is inherited: every agent runs on the model and effort you named. It warns when the reviewer and a worker share a model. Non-interactive:

```
nostopit team init --runtime claude --model organizer=opus --model worker-1=sonnet --model worker-2=sonnet --model reviewer=opus \
                   --effort organizer=high --effort worker-1=medium --effort worker-2=medium --effort reviewer=high --escalate-model opus
```

What it writes:

| Path | What |
|---|---|
| `.nostopit/team.json` | your choices |
| `.nostopit/routing.toml` | the routing table and limits, yours to edit |
| `.nostopit/agents/*.md` | the four agent profiles: Markdown with frontmatter using [cli-agent-orchestrator](https://github.com/awslabs/cli-agent-orchestrator)'s field names (`name`, `role`, `provider`, `model`, `skills`, `allowedTools`, `claudeConfig.effort`, `kiroConfig.effort`), so CAO can load them unchanged |
| `.claude/agents/nostopit-*.md`, `.nostopit/agents.json` | Claude Code: subagents with `model`, `effort`, `maxTurns`, hooks; the reviewer has `disallowedTools: Edit, Write` |
| `.kiro/agents/nostopit-*.json` | Kiro CLI: agents with model, prompt, hooks; the reviewer's `tools` are read-only; validated with `kiro-cli agent validate` when it is installed |
| `.nostopit/skills/ponytail*/` | [ponytail](https://github.com/DietrichGebert/ponytail) and ponytail-review, fetched at a pinned commit (MIT), not vendored |

Codex gets no config files: dispatch passes `-m` and `-c model_reasoning_effort=` and the agent's prompt. For any other CLI, `--runtime headless --command 'mycli --model {model} --file {prompt_file}'`.

<br>

## Run a task

```
nostopit team run "Add --ignore-case to dedupe.py with a test"
```

1. The harness creates `.nostopit/runs/<id>/task.md` and a worktree on branch `nostopit/<id>`, then starts the organizer.
2. The organizer picks the task type from `routing.toml`, writes `requirement.md` with numbered criteria a reviewer can mark PASS or FAIL by reading a file or running a command, and runs `nostopit team dispatch worker-1 <id>`.
3. The worker works in the worktree with `nostopit` in its hooks, commits, and writes `result.json`: per criterion how it is met and where, what ran, what did not, the checker counts.
4. The organizer runs `nostopit team dispatch reviewer <id>`. The reviewer re-runs the checker, judges each criterion with evidence, does the review pass, and writes `review.json`: verdict `ship`, `fix` or `reject`; per criterion `PASS`, `FAIL` or `UNKNOWN`; findings with severity, confidence, path and line.
5. `nostopit team accept <id>` either accepts or prints the reasons. On `fix`, the organizer dispatches the worker again with `--fix`; the harness counts rounds, refuses past `fix_rounds` (default 3), and from `escalate_after` (default 2) runs a fresh worker on the escalation model. A reviewer that never writes `review.json`, or writes one that does not validate, is reported as `invalid`, not trusted.
6. The organizer reports: criteria and verdicts, what was checked, the branch, and the command the user runs to publish.

`nostopit team status <id>` shows the state; `.nostopit/runs/<id>/log.jsonl` has every dispatch, return, refusal and acceptance with its reasons.

<br>

## The checker

`nostopit` runs on a diff, from the agents' hooks and from your shell. Each finding says what to do instead.

```
nostopit diff                 # the working tree against HEAD, plus untracked files
nostopit diff --base main     # a branch
nostopit file src/app.py
nostopit commit-msg .git/COMMIT_EDITMSG
```

| Check | Fires on | Level |
|---|---|---|
| `emoji` | an emoji in code, a comment or a commit message (logs, fixtures and snapshots are skipped) | error |
| `summary_file` | a new `SUMMARY.md`, `NOTES.md`, `PLAN.md`, `CHANGES.md` | error |
| `assertless_test`, `mock_only_test` | a Python test touched by the diff with no assertion, or only `assert_called*` / `call_count` | error |
| `commit_subject`, `commit_paragraph` | a subject over 72 characters, a 40-word paragraph in the body | error |
| `provenance_comment` | a comment that describes the change or its review: "reviewer asked", "previously", "now uses" | warn |
| `ticket_comment` | a ticket id in a comment; off by default (`--on ticket_comment`) | warn |
| `commented_code` | a `#` or `//` comment that parses as code; doc comments never count | warn |
| `leftover_name`, `todo_without_reason` | `parse_old`, `_v2`; a TODO that opens a comment with no reason | warn |
| `long_name` | a definition over four words (type suffixes like `Test` do not count), unless the file and its siblings already name things that long | warn |
| `broad_except` | `except Exception:` in Python | warn |
| `stale_mention` | a definition, flag or file removed by the diff whose name still appears elsewhere in the repo | warn |
| `duplicated_version` | a version changed in one manifest while another still has the old value | warn |
| `new_dependency` | a dependency added to a manifest | warn |
| `big_diff` | more than 400 changed lines | warn |
| `adverb_claim`, `caveat_heading` | an adverb in front of "tested" or "reviewed", a "Caveats:" heading, in `.md` or a commit body | warn |

`--off RULE` and `--on RULE` per repo; `# nostopit: allow <rule>` on a line for the real exception, counted in the report. Precision was measured on 45 real commits; the lines that fired wrongly are selftest fixtures that must stay clean.

For one agent outside the team, `nostopit hooks claude` or `nostopit hooks kiro` prints the hook block to paste into its config: the checker after each edit, the diff at stop, and a gate on `git push`, `gh pr create|merge`, `npm publish` and other send commands that the agent can pass only by running the command with `NOSTOPIT_ALLOW_SEND=1` in front, visibly. `.pre-commit-hooks.yaml` has the pre-commit entries for humans.

<br>

## The skills

Five rule files under [`nostopit/skills/`](nostopit/skills/), each a list of signs and replacements, loaded by the agent the routing table says:

| Skill | For | Loaded by |
|---|---|---|
| [`no-stop-it`](nostopit/skills/no-stop-it/SKILL.md) | the code an agent writes: narrating comments, silent fallbacks, placeholder names, tests that cannot fail; the mechanical half is the checker's job | worker and reviewer on `code` tasks |
| [`no-stop-it-writing`](nostopit/skills/no-stop-it-writing/SKILL.md) | what an agent writes to people: length, audience, substance, claims, the send button | organizer; worker and reviewer on `message` and `document` tasks |
| [`no-stop-it-docs`](nostopit/skills/no-stop-it-docs/SKILL.md) | any document with sections: what goes in the body, an appendix or your notes; sweeping after edits; templates and predecessors | `document` tasks |
| [`no-stop-it-hld`](nostopit/skills/no-stop-it-hld/SKILL.md) | a high-level design: decisions as options with a verdict, the boundary with the low-level design | `document` tasks |
| [`no-stop-it-lld`](nostopit/skills/no-stop-it-lld/SKILL.md) | a low-level design: schema as a sample item, sequence with gates in code order, failure per call | `document` tasks |

Plus ponytail (the smallest complete change) for workers and ponytail-review (bug, risk, scale, test, lean) for the reviewer, fetched at `team init`.

<br>

## Where the shape comes from

Lauren Tan's [All Code Is Slop (Except Mine)](https://ai.engineer/code/2026/talks/lauren-tan): spend first on what lint rules, types and tests make impossible, then on verification, and last on prose for what needs judgment; turn each correction into a deterministic check. A survey of twelve open-source agent-team tools found none that gate "done" in code with a reviewer verdict plus acceptance criteria plus a checker, and several patterns worth taking: CAO's profile schema and read-only reviewer role, Claude Code's `TaskCompleted` hook, superpowers' capped fix loop with escalation, Symphony's one policy file with numeric limits, and reviewer verdicts that cannot be polite (per-criterion PASS / FAIL / UNKNOWN with severity and confidence). The design choices and their trade-offs are in [`docs/decisions.md`](docs/decisions.md).

<br>

## License

MIT
