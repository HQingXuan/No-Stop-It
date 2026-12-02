# Decisions

## D-001: A stdlib-only checker over a ruff or ESLint plugin
- **Status:** Active
- **Origin:** new
- **Where:** nostopit/checks.py, nostopit/cli.py, pyproject.toml
- **Context:** The checks must run from an agent hook in any repository, in any language, on a machine with Python and git and nothing else installed.
- **Options:**
  - ruff/ESLint plugins: precise ASTs, but one plugin per language and a toolchain the target repo may not have.
  - A model-judged check: catches judgment habits, but costs tokens per edit and is the thing we are trying not to rely on.
  - Stdlib Python over the unified diff, Python `ast` where a file is Python: runs anywhere, regex elsewhere.
- **Choice:** Stdlib Python over the diff.
- **Trade-off:** AST-level checks (tests, commented-out code) are Python-only; other languages get regexes. The README points at ruff/ESLint rules for what they already own.
- **Revisit when:** a second language needs the test checks, or the regexes produce a false positive a user hits more than once.

## D-002: Hooks talk through exit code 2 and stderr, not JSON hook output
- **Status:** Active
- **Origin:** new
- **Where:** nostopit/cli.py (`hook`), hooks/claude-code.json, hooks/kiro-agent.json
- **Context:** Claude Code and Kiro CLI both read exit 2 as "block, show stderr to the model". Claude Code also accepts JSON on stdout with `additionalContext` or `decision: block`; Kiro's JSON contract was not verifiable from here.
- **Options:**
  - JSON output: non-blocking context on PostToolUse, but one shape per runtime.
  - Exit 2 and stderr: one code path for both runtimes; on PostToolUse it reads as an error even though nothing is blocked.
- **Choice:** Exit 2 and stderr.
- **Trade-off:** PostToolUse findings arrive as a blocking error message. The Stop hook fails only on `error` findings and honors `stop_hook_active`, so warnings cannot loop the agent.
- **Revisit when:** Kiro documents its JSON hook output, or a user reports the agent treating warnings as blockers.

## D-003: The send gate can be overridden by `NOSTOPIT_ALLOW_SEND=1` in the command
- **Status:** Active
- **Origin:** new
- **Where:** nostopit/cli.py (`send_block`)
- **Context:** A hook cannot know whether the user asked for the push. Writing rule 17 says "when they asked, do it".
- **Options:**
  - Hard deny, user runs every send: safe, but breaks every "create a PR for me" request.
  - Allow-file written by the user: an agent with a shell can write it too, and it is invisible in the transcript.
  - Env var in the command itself: the agent can set it, but the override is in the transcript and in any audit log of commands.
- **Choice:** Env var in the command, with the message telling the agent to say so in its reply.
- **Trade-off:** Not a hard gate against an agent with a shell. It makes sending a deliberate, visible act.
- **Revisit when:** a runtime offers a user-only approval channel the hook can call.

## D-004: Stale mentions only for removed definitions, flags and files, not every removed token
- **Status:** Active
- **Origin:** new
- **Where:** nostopit/checks.py (`stale_mentions`, `identifier_shaped`)
- **Context:** Grepping every removed word floods the report: removed prose words appear everywhere. deslop 2's finding was about removed flags, files and env vars.
- **Options:**
  - Every removed token: catches removed usages too, at a false-positive rate that would make the agent ignore the rule.
  - Removed definitions (`def`, `class`, `const`, UPPER_CASE, module-level assignment), quoted `--flags` in argparse-like calls, deleted file stems, all identifier-shaped (underscore, camel hump or dash) and absent from the added lines.
- **Choice:** Definitions, flags and files, identifier-shaped only.
- **Trade-off:** A renamed single-word function (`parse` to `load`) is not caught. First dogfood run already removed one false positive (`--git` inside a regex string).
- **Revisit when:** the check has run on 50 real PRs and the false-positive rate is known.

## D-005: One implementation for the benchmark counters and the checker
- **Status:** Active
- **Origin:** follows benchmarks/score.py
- **Where:** nostopit/checks.py (`STYLE`, `PROSE`, `style`, `prose`), benchmarks/score.py
- **Context:** The scorer already had the regexes. A second copy in the checker would drift, as the earlier comment-regex bug showed.
- **Options:**
  - Copy the regexes into the checker: no import path games, two copies to keep equal.
  - Scorer imports from the checker: one copy; `score.py` puts the repo root on `sys.path`.
- **Choice:** Scorer imports from the checker.
- **Trade-off:** The benchmark measures exactly what the hook enforces, which is also what makes a `hooks` arm a fair experiment.
- **Revisit when:** the checker needs a dependency the benchmark should not carry.

## D-006: `pyproject.toml` added, so a third copy of the version
- **Status:** Active
- **Origin:** new
- **Where:** pyproject.toml, .claude-plugin/plugin.json, gemini-extension.json
- **Context:** `pip install git+...`, the `nostopit` command and pre-commit's `language: python` all need a package definition.
- **Options:**
  - Ship only `python -m nostopit` from a checkout: no package, but pre-commit and the hooks need a path.
  - A package: installable anywhere, one more version string.
- **Choice:** A package.
- **Trade-off:** Three files carry the version; the `duplicated_version` check now guards them.
- **Revisit when:** publishing to PyPI, which would make the version matter beyond the repo.

## D-007: Files in a run directory as the handoff between agents
- **Status:** Active
- **Origin:** new
- **Where:** nostopit/team.py (`new_run`, `dispatch`, `accept`), nostopit/team/*.schema.json
- **Context:** The organizer, workers and reviewer may run on different CLIs. The one thing every CLI can do is read and write files in the repository.
- **Options:**
  - Runtime tool messages (Claude's Agent tool, Kiro's sub-agent tool): streaming, but one protocol per runtime and nothing a gate can re-read later.
  - A server or database (Paperclip, Gas Town, CAO): durable and queryable, but a process to run and a dependency for one repository.
  - Files: `task.md`, `requirement.md`, `result.json`, `review.json`, `state.json`, `log.jsonl` under `.nostopit/runs/<id>/`.
- **Choice:** Files.
- **Trade-off:** No streaming; the organizer learns a result when the dispatch command returns. Two workers need separate worktrees, which the harness creates.
- **Revisit when:** a run needs more than two agents working at once, or a runtime offers a durable mailbox every other runtime can read.

## D-008: `team accept` is a command, not the organizer's judgment
- **Status:** Active
- **Origin:** user
- **Where:** nostopit/team.py (`accept`), nostopit/cli.py (`TaskCompleted` hook)
- **Context:** Of twelve surveyed agent-team tools, most let an agent decide when work is done; the complaints that followed were optimistic reports and polite reviewers.
- **Options:**
  - The organizer reads `review.json` and decides: flexible, and the thing the survey showed fails.
  - A command that requires verdict `ship`, every criterion `PASS`, checker exit 0, artifacts from the current round and the current commit.
- **Choice:** The command. The organizer's prompt forbids reporting done before it exits 0; on Claude Code the `TaskCompleted` hook calls it.
- **Trade-off:** A one-line change still needs a reviewer round. `UNKNOWN` on any criterion blocks, so a reviewer that cannot run a check must say so and the run waits for a human.
- **Revisit when:** a run type exists where a reviewer adds nothing (none known yet).

## D-009: Agent profiles use cli-agent-orchestrator's field names
- **Status:** Active
- **Origin:** new
- **Where:** nostopit/adapters.py (`profile`), nostopit/team/agents/*.md
- **Context:** The neutral profile needed a schema; CAO (awslabs, Apache-2.0) already has one with per-provider effort fields and a `role` that its providers enforce.
- **Options:**
  - Our own field names: full control, one more schema in the world, no interoperability.
  - CAO's names (`name`, `description`, `role`, `provider`, `model`, `skills`, `allowedTools`, `claudeConfig.effort`, `kiroConfig.effort`, `codexConfig`): CAO can load the rendered profiles unchanged and become an optional backend later.
- **Choice:** CAO's names.
- **Trade-off:** Field names we did not pick, and compatibility is "same names today", not a contract; CAO's docs say pass-through fields differ per provider.
- **Revisit when:** CAO renames a field we use, or a second orchestrator with a wider install base defines a profile format.

## D-010: ponytail fetched at a pinned commit, not vendored
- **Status:** Active
- **Origin:** new
- **Where:** nostopit/team.py (`PONYTAIL`, `fetch_ponytail`)
- **Context:** Workers follow ponytail and the reviewer follows ponytail-review; both are another author's MIT-licensed work (DietrichGebert/ponytail).
- **Options:**
  - Vendor copies into the package: works offline, drifts from upstream, carries another author's text in our repo.
  - Fetch two `SKILL.md` files from raw.githubusercontent.com at a pinned commit during `team init`, into `.nostopit/skills/`.
- **Choice:** Fetch, pinned. `--offline` skips it and the prompt carries a one-line note that the skill is missing.
- **Trade-off:** `team init` needs network once; a removed upstream repository would need the pin moved to a fork.
- **Revisit when:** ponytail publishes a package, or the pinned commit becomes unreachable.

## D-011: One stub-driven selftest instead of the benchmark
- **Status:** Active
- **Origin:** user
- **Where:** nostopit/team.py (`STUB`, `selftest`); benchmarks/ removed
- **Context:** The benchmark cost money per run, had not been re-run since the scorer changed, and measured whether prose rules changed habit counts, a question the checker now answers deterministically.
- **Options:**
  - Keep the benchmark and add a `hooks` arm: an honest experiment, at API cost, needing a key in CI.
  - A selftest that runs the whole protocol with a stub CLI playing each role: happy path, a `fix` round, escalation, the round cap, a reviewer that writes nothing, schema validation. Free and deterministic.
- **Choice:** The stub selftest. It tests the harness, not the models.
- **Trade-off:** Nothing measures whether real agents follow the skills better with or without the checker. The old benchmark is in git history (up to tag-less commit 7301310) if that question returns.
- **Revisit when:** someone wants to compare models or runtimes on the same tasks under the harness.
