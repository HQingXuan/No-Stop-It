"""The team harness: one organizer, two workers, one reviewer, with files as the handoff and a code gate on "done".

nostopit team init [--runtime claude|kiro|codex|headless] [--model A=M ...] [--effort A=E ...] [--escalate-model M] [--command TMPL] [--offline]
nostopit team run "<task>" [--no-start]        new run: task.md, a worktree on branch nostopit/<id>, the organizer started on it
nostopit team split <run> "<item>"             a child run for one independent item
nostopit team dispatch <agent> <run> [--fix]   start one agent on a run and wait for its artifact
nostopit team accept <run> [--check]           the gate: reviewer verdict ship, every criterion PASS, checker exit 0
nostopit team status <run>
"""
import argparse, datetime, json, os, pathlib, random, re, shutil, subprocess, sys, tempfile, tomllib, urllib.request

from . import adapters, checks

PKG = pathlib.Path(__file__).parent
AGENTS = {"organizer": "organizer", "worker-1": "worker", "worker-2": "worker", "reviewer": "reviewer"}
PONYTAIL = ("DietrichGebert/ponytail", "ebd8654c2c627f721eb8f9c0d1bd4090a29f9e10", ("ponytail", "ponytail-review"))  # MIT; pinned, not vendored
ARTIFACT = {"worker": "result.json", "reviewer": "review.json"}
DEFAULT_MODEL = {"claude": {"organizer": "opus", "worker": "sonnet", "reviewer": "opus"}, "kiro": {"organizer": "auto", "worker": "auto", "reviewer": "auto"},
                 "codex": {"organizer": "gpt-5.1-codex", "worker": "gpt-5.1-codex", "reviewer": "gpt-5.1-codex"}, "headless": {"organizer": "", "worker": "", "reviewer": ""}}
DEFAULT_EFFORT = {"organizer": "high", "worker": "medium", "reviewer": "high"}


def root_of(cwd):
    return checks.git(cwd, "rev-parse", "--show-toplevel").strip() or str(cwd)


def load(root):
    d = pathlib.Path(root) / ".nostopit"
    if not (d / "team.json").exists():
        sys.exit(f"no team in {root}; run `nostopit team init` there first")
    cfg = json.loads((d / "team.json").read_text())
    cfg["dir"] = str(d)
    routing = tomllib.loads((d / "routing.toml").read_text())
    cfg["limits"] = routing["limits"] | cfg.get("limits", {})
    return cfg, routing


def ask(prompt, default, choices=()):
    hint = f" [{', '.join(choices)}]" if choices else ""
    got = input(f"{prompt}{hint} ({default}): ").strip() if sys.stdin.isatty() else ""
    return got or default


def init(a):
    root = pathlib.Path(root_of(os.getcwd()))
    d = root / ".nostopit"
    d.mkdir(exist_ok=True)
    runtime = a.runtime or ask("Runtime", "claude", list(adapters.EFFORTS))
    if runtime not in adapters.EFFORTS:
        sys.exit(f"unknown runtime {runtime}; one of {', '.join(adapters.EFFORTS)}")
    chosen = {k: v for k, v in (x.split("=", 1) for x in a.model or [])}
    efforts = {k: v for k, v in (x.split("=", 1) for x in a.effort or [])}
    agents = {}
    for agent, role in AGENTS.items():
        model = chosen.get(agent) or ask(f"{agent}: model", DEFAULT_MODEL[runtime][role], adapters.MODELS[runtime])
        effort = efforts.get(agent) if agent in efforts else (ask(f"{agent}: effort", DEFAULT_EFFORT[role], adapters.EFFORTS[runtime]) if adapters.EFFORTS[runtime] else "")
        agents[agent] = {"model": model, "effort": effort or None}
    escalate = a.escalate_model or ask("Escalation model for late fix rounds", agents["reviewer"]["model"])
    if agents["reviewer"]["model"] == agents["worker-1"]["model"]:
        print("note: the reviewer and worker-1 share a model; a different model family catches more of the worker's blind spots", file=sys.stderr)
    cfg = {"runtime": runtime, "agents": agents, "escalate_model": escalate, "command": a.command or ""}
    if runtime == "headless" and not cfg["command"]:
        sys.exit("headless needs --command, a template with {prompt_file} {model} {effort} {cwd} {agent}, e.g. --command 'mycli --model {model} --file {prompt_file}'")
    (d / "team.json").write_text(json.dumps(cfg, indent=2) + "\n")
    (d / ".gitignore").write_text("runs/\nworktrees/\nskills/\n*.prompt.md\n")
    if not (d / "routing.toml").exists():
        shutil.copy(PKG / "team" / "routing.toml", d / "routing.toml")
    for name in ("requirement.md.template", "result.schema.json", "review.schema.json"):
        shutil.copy(PKG / "team" / name, d / name)
    fetch_ponytail(d, a.offline)
    render(root, cfg)
    print(f"team ready in {d}: runtime {runtime}; " + ", ".join(f"{k} {v['model']}" + (f"/{v['effort']}" if v["effort"] else "") for k, v in agents.items()))
    print("next: nostopit team run \"<task>\"")


def fetch_ponytail(d, offline):
    repo, sha, names = PONYTAIL
    for name in names:
        dest = d / "skills" / name / "SKILL.md"
        if dest.exists() or offline:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://raw.githubusercontent.com/{repo}/{sha}/skills/{name}/SKILL.md"
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                dest.write_text(r.read().decode())
        except OSError as e:
            print(f"could not fetch {url}: {e}; the {name} skill will be missing from prompts until `team init` runs with network", file=sys.stderr)


def skill_text(root, name):
    """The body of a skill: the repo's own from the package, ponytail's from the pinned fetch, else a one-line note."""
    for p in (PKG / "skills" / name / "SKILL.md", pathlib.Path(root) / ".nostopit" / "skills" / name / "SKILL.md"):
        if p.exists():
            return adapters.frontmatter(p.read_text())[1].strip()
    return f"(skill {name} not installed; run `nostopit team init` with network)"


def render(root, cfg):
    """Neutral profiles, then the native configs for the chosen runtime."""
    d = pathlib.Path(root) / ".nostopit"
    cfg = dict(cfg, dir=str(d), limits=load(root)[0]["limits"])
    (d / "agents").mkdir(exist_ok=True)
    agents_json = {}
    for agent, role_name in AGENTS.items():
        fields, body = adapters.frontmatter((PKG / "team" / "agents" / f"{role_name}.md").read_text())
        role = {"description": fields["description"], "role": fields["role"], "skills": fields["skills"]}
        (d / "agents" / f"{agent}.md").write_text(adapters.profile(role, agent, cfg, body))
        prof_fields, _ = adapters.frontmatter((d / "agents" / f"{agent}.md").read_text())
        if cfg["runtime"] == "claude":
            md, entry = adapters.claude_agent(agent, prof_fields, body, cfg)
            (pathlib.Path(root) / ".claude" / "agents").mkdir(parents=True, exist_ok=True)
            (pathlib.Path(root) / ".claude" / "agents" / f"nostopit-{agent}.md").write_text(md)
            agents_json[f"nostopit-{agent}"] = entry
        elif cfg["runtime"] == "kiro":
            (pathlib.Path(root) / ".kiro" / "agents").mkdir(parents=True, exist_ok=True)
            (pathlib.Path(root) / ".kiro" / "agents" / f"nostopit-{agent}.json").write_text(json.dumps(adapters.kiro_agent(agent, prof_fields, body, cfg), indent=2) + "\n")
    if agents_json:
        (d / "agents.json").write_text(json.dumps(agents_json, indent=2) + "\n")
    if cfg["runtime"] == "kiro" and shutil.which("kiro-cli"):
        for agent in AGENTS:
            p = pathlib.Path(root) / ".kiro" / "agents" / f"nostopit-{agent}.json"
            v = subprocess.run(["kiro-cli", "agent", "validate", "--path", str(p)], capture_output=True, text=True)
            if v.returncode:
                print(f"kiro-cli agent validate {p.name}: {(v.stderr or v.stdout).strip()[:300]}", file=sys.stderr)


def new_run(root, task, parent=None):
    rid = datetime.datetime.now(datetime.timezone.utc).strftime("r%Y%m%d-%H%M%S-") + f"{random.randrange(16**4):04x}"
    rd = pathlib.Path(root) / ".nostopit" / "runs" / rid
    rd.mkdir(parents=True)
    (rd / "task.md").write_text(task.strip() + "\n")
    base = checks.git(root, "rev-parse", "HEAD").strip()
    if not base:
        sys.exit("the repository has no commits yet; the worktree needs one")
    wt = pathlib.Path(root) / ".nostopit" / "worktrees" / rid
    subprocess.run(["git", "worktree", "add", "-q", "-b", f"nostopit/{rid}", str(wt), base], cwd=root, check=True, capture_output=True)
    state = {"run": rid, "status": "queued", "round": 0, "base": base, "worktree": str(wt), "branch": f"nostopit/{rid}", "parent": parent, "created": now()}
    save(rd, state)
    return rid, rd, state


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def save(rd, state):
    (rd / "state.json").write_text(json.dumps(state, indent=2) + "\n")


def log(rd, **event):
    with open(rd / "log.jsonl", "a") as fh:
        fh.write(json.dumps({"at": now(), **event}) + "\n")


def run_dir(root, rid):
    rd = pathlib.Path(root) / ".nostopit" / "runs" / rid
    if not rd.exists():
        sys.exit(f"no run {rid}")
    return rd, json.loads((rd / "state.json").read_text())


def requirement(rd):
    """(fields, criteria) from requirement.md: the frontmatter and the numbered acceptance criteria."""
    text = (rd / "requirement.md").read_text() if (rd / "requirement.md").exists() else ""
    fields, body = adapters.frontmatter(text)
    section = body.split("# Acceptance criteria", 1)[-1] if "# Acceptance criteria" in body else ""
    criteria = {int(m.group(1)): m.group(2).strip() for m in re.finditer(r"^(\d+)\.\s+(.+)$", section, re.M)}
    return fields, criteria


def kickoff(root, cfg, routing, agent, rd, state, fix):
    """The prompt one dispatch starts from: the agent's own text, its skills, and this run's paths and facts."""
    role = AGENTS[agent]
    body = adapters.frontmatter((pathlib.Path(cfg["dir"]) / "agents" / f"{agent}.md").read_text())[1]
    fields, criteria = requirement(rd)
    skills = list(adapters.frontmatter((PKG / "team" / "agents" / f"{role}.md").read_text())[0]["skills"])
    if role in ("worker", "reviewer"):
        skills = fields.get(f"{role}_skills") or skills
    parts = [body.strip(), "", f"## Role: {role}", "", "## Skills you follow", ""]
    parts += [f"### {s}\n\n{skill_text(root, s)}\n" for s in skills]
    parts += ["## This run", "", f"- run: `{state['run']}`", f"- run directory: `{rd}`", f"- repository: `{root}`", f"- worktree (your working copy): `{state['worktree']}` on branch `{state['branch']}`",
              f"- base commit: `{state['base']}`", f"- round: {state['round']}", f"- schemas: `{cfg['dir']}/result.schema.json`, `{cfg['dir']}/review.schema.json`",
              f"- routing table: `{cfg['dir']}/routing.toml`; requirement template: `{cfg['dir']}/requirement.md.template`",
              f"- limits: fix rounds {cfg['limits']['fix_rounds']}, stall {cfg['limits']['stall_minutes']} min", ""]
    if role == "organizer":
        parts += ["## Task (verbatim from task.md)", "", (rd / "task.md").read_text().strip(), "",
                  "Begin with step 1. Write requirement.md, then dispatch with the `nostopit team` commands above. Report when `nostopit team accept` exits 0 or when you must stop.", ""]
    else:
        parts += ["## Requirement (verbatim from requirement.md)", "", (rd / "requirement.md").read_text().strip() if (rd / "requirement.md").exists() else "(missing)", ""]
    if fix and (rd / "review.json").exists():
        rev = json.loads((rd / "review.json").read_text())
        open_items = [f"- criterion {c['id']}: {c['verdict']}: {c['evidence']}" for c in rev.get("criteria", []) if c.get("verdict") != "PASS"]
        open_items += [f"- finding {f['id']} ({f['severity']}, {f['path']}:{f['line']}): {f['problem']} Fix: {f['fix']}" for f in rev.get("findings", []) if f.get("severity") == "must"]
        parts += ["## Fix round: address every item below, then write result.json with a `fixes` entry per item", ""] + open_items + [""]
    parts += [f"When finished, write `{rd / ARTIFACT[role]}` in the schema's shape." if role in ARTIFACT else "", ""]
    return "\n".join(parts)


def dispatch(a):
    root = root_of(os.getcwd())
    cfg, routing = load(root)
    rd, state = run_dir(root, a.run)
    agent = a.agent
    if agent not in AGENTS:
        sys.exit(f"agent must be one of {', '.join(AGENTS)}")
    role = AGENTS[agent]
    if role != "organizer" and not (rd / "requirement.md").exists():
        sys.exit("no requirement.md yet; the organizer writes it before any worker or reviewer runs")
    if a.fix:
        if role != "worker":
            sys.exit("--fix is for workers")
        if state["round"] + 1 > cfg["limits"]["fix_rounds"]:
            state["status"] = "cap"
            save(rd, state)
            log(rd, event="cap", round=state["round"])
            print(f"fix round cap ({cfg['limits']['fix_rounds']}) reached; hand the run to the user with the open findings", file=sys.stderr)
            return 3
        state["round"] += 1
        if (rd / "result.json").exists():
            (rd / "result.json").rename(rd / f"result-{state['round'] - 1}.json")
        if (rd / "review.json").exists():
            (rd / "review.json").rename(rd / f"review-{state['round'] - 1}.json")
    escalated = role == "worker" and state["round"] >= cfg["limits"]["escalate_after"] and cfg.get("escalate_model")
    run_cfg = dict(cfg, agents={**cfg["agents"], agent: {**cfg["agents"][agent], **({"model": cfg["escalate_model"]} if escalated else {})}})
    prompt_file = rd / f"{agent}-{state['round']}.prompt.md"
    prompt_file.write_text(kickoff(root, run_cfg, routing, agent, rd, state, a.fix))
    cwd = root if role == "organizer" else state["worktree"]
    argv = adapters.command(run_cfg, agent, prompt_file, cwd)
    state["status"] = {"organizer": "organizing", "worker": "working", "reviewer": "review"}[role]
    save(rd, state)
    log(rd, event="dispatch", agent=agent, round=state["round"], model=run_cfg["agents"][agent]["model"], escalated=bool(escalated), argv=argv)
    env = os.environ | {"NOSTOPIT_RUN": state["run"], "NOSTOPIT_ROOT": root, "NOSTOPIT_ROLE": role, "NOSTOPIT_RUN_DIR": str(rd)}
    try:
        p = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=cfg["limits"]["stall_minutes"] * 60)
        (rd / f"{agent}-{state['round']}.log").write_text(p.stdout + ("\n--- stderr ---\n" + p.stderr if p.stderr else ""))
        exit_code = p.returncode
    except subprocess.TimeoutExpired as e:
        (rd / f"{agent}-{state['round']}.log").write_text((e.stdout or "") + "\n--- killed: stall timeout ---\n")
        exit_code = "stalled"
    except FileNotFoundError:
        sys.exit(f"cannot run {argv[0]}: not installed or not on PATH")
    log(rd, event="returned", agent=agent, exit=exit_code)
    if role == "organizer":
        return 0 if exit_code == 0 else 1
    want = rd / ARTIFACT[role]
    problems = [] if want.exists() else [f"{want.name} missing after the {role} returned (exit {exit_code}); see {rd / f'{agent}-{state['round']}.log'}"]
    if not problems:
        try:
            problems += validate(json.loads(want.read_text()), json.loads((pathlib.Path(cfg["dir"]) / f"{ARTIFACT[role].split('.')[0]}.schema.json").read_text()))
        except ValueError as e:
            problems.append(f"{want.name} is not JSON: {e}")
    state["status"] = "stalled" if exit_code == "stalled" else ("invalid" if problems else {"worker": "reviewable", "reviewer": "reviewed"}[role])
    save(rd, state)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 2
    print(f"{agent} finished round {state['round']}: {want}")
    return 0


def validate(obj, schema, path="$"):
    """The slice of JSON Schema the two artifacts use: type, required, properties, items, enum."""
    kinds = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}
    out = []
    t = schema.get("type")
    if t and not isinstance(obj, kinds[t]) or (t == "integer" and isinstance(obj, bool)):
        return [f"{path}: expected {t}"]
    if "enum" in schema and obj not in schema["enum"]:
        out.append(f"{path}: {obj!r} not one of {schema['enum']}")
    if t == "object":
        out += [f"{path}.{k}: missing" for k in schema.get("required", []) if k not in obj]
        out += [e for k, v in obj.items() if k in schema.get("properties", {}) for e in validate(v, schema["properties"][k], f"{path}.{k}")]
    if t == "array" and "items" in schema:
        out += [e for i, v in enumerate(obj) for e in validate(v, schema["items"], f"{path}[{i}]")]
    return out


def accept(a):
    root = os.environ.get("NOSTOPIT_ROOT") or root_of(os.getcwd())
    cfg, routing = load(root)
    rid = a.run or os.environ.get("NOSTOPIT_RUN")
    if not rid:
        sys.exit("which run? pass it, or set NOSTOPIT_RUN")
    rd, state = run_dir(root, rid)
    reasons = []
    _, criteria = requirement(rd)
    if not criteria:
        reasons.append("requirement.md has no numbered acceptance criteria")
    for name in ("result.json", "review.json"):
        if not (rd / name).exists():
            reasons.append(f"{name} missing: the {dict(zip(ARTIFACT.values(), ARTIFACT))[name]} has not reported for round {state['round']}")
    if reasons:
        return refuse(rd, state, reasons, a.check)
    result = json.loads((rd / "result.json").read_text())
    review = json.loads((rd / "review.json").read_text())
    reasons += [f"result.json: {e}" for e in validate(result, json.loads((pathlib.Path(cfg["dir"]) / "result.schema.json").read_text()))]
    reasons += [f"review.json: {e}" for e in validate(review, json.loads((pathlib.Path(cfg["dir"]) / "review.schema.json").read_text()))]
    if reasons:
        return refuse(rd, state, reasons, a.check)
    if review["round"] != state["round"] or result["round"] != state["round"]:
        reasons.append(f"artifacts are from round {result['round']}/{review['round']}, run is on round {state['round']}")
    if review["verdict"] != "ship":
        reasons.append(f"reviewer verdict is {review['verdict']}: {review['summary']}")
    judged = {c["id"]: c for c in review["criteria"]}
    for cid in criteria:
        v = judged.get(cid, {}).get("verdict", "missing")
        if v != "PASS":
            reasons.append(f"criterion {cid} {v}: {judged.get(cid, {}).get('evidence', 'not in review.json')}")
    for f in review["findings"]:
        if f["severity"] == "must":
            reasons.append(f"must-fix finding {f['id']} at {f['path']}:{f['line']}: {f['problem']}")
    diff = checks.git(state["worktree"], "diff", "--no-color", f"{state['base']}..HEAD")
    found, allowed = checks.collect(diff, state["worktree"])
    errors = [f for f in found if f.level == "error"]
    if errors:
        reasons += [f"checker error {f.rule} at {f.path}:{f.line}: {f.msg}" for f in errors[:10]]
    if result["checker"]["allowed"] != allowed:
        reasons.append(f"result.json says {result['checker']['allowed']} allow lines, the diff has {allowed}")
    head = checks.git(state["worktree"], "rev-parse", "HEAD").strip()
    if result["commit"] not in (head, head[:len(result["commit"])]) or len(result["commit"]) < 7:
        reasons.append(f"result.json commit {result['commit']!r} is not the worktree head {head[:12]}")
    if reasons:
        return refuse(rd, state, reasons, a.check)
    state["status"] = "accepted"
    state["accepted"] = now()
    save(rd, state)
    log(rd, event="accepted", round=state["round"], commit=head)
    print(f"accepted {rid} at round {state['round']}: {len(criteria)} criteria PASS, verdict ship, checker 0 errors ({len(found)} warnings, {allowed} allowed)")
    print(f"branch {state['branch']} in {state['worktree']} is at {head[:12]}; the user merges or publishes it, for example: git merge {state['branch']}")
    return 0


def refuse(rd, state, reasons, check):
    log(rd, event="refused", round=state["round"], reasons=reasons)
    print(f"not accepted ({len(reasons)} reasons):\n" + "\n".join(f"- {r}" for r in reasons), file=sys.stderr)
    return 2 if check else 1


def status(a):
    root = root_of(os.getcwd())
    rd, state = run_dir(root, a.run)
    have = [p.name for p in sorted(rd.iterdir()) if p.suffix in (".md", ".json") and p.name != "state.json"]
    print(json.dumps(state | {"files": have}, indent=2))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="nostopit team", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    i = sub.add_parser("init")
    i.add_argument("--runtime", choices=list(adapters.EFFORTS))
    i.add_argument("--model", action="append", metavar="AGENT=MODEL")
    i.add_argument("--effort", action="append", metavar="AGENT=EFFORT")
    i.add_argument("--escalate-model")
    i.add_argument("--command", help="headless only: argv template with {prompt_file} {model} {effort} {cwd} {agent}")
    i.add_argument("--offline", action="store_true", help="do not fetch the ponytail skills")
    r = sub.add_parser("run")
    r.add_argument("task")
    r.add_argument("--no-start", action="store_true", help="create the run and the worktree, do not start the organizer")
    s = sub.add_parser("split")
    s.add_argument("run")
    s.add_argument("item")
    d = sub.add_parser("dispatch")
    d.add_argument("agent")
    d.add_argument("run")
    d.add_argument("--fix", action="store_true")
    c = sub.add_parser("accept")
    c.add_argument("run", nargs="?")
    c.add_argument("--check", action="store_true", help="hook mode: exit 2 and reasons on stderr when not acceptable")
    sub.add_parser("status").add_argument("run")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.cmd == "init":
        return init(a)
    if a.cmd in ("run", "split"):
        root = root_of(os.getcwd())
        load(root)
        task = a.task if a.cmd == "run" else a.item
        rid, rd, state = new_run(root, task, parent=a.run if a.cmd == "split" else None)
        print(f"run {rid}: {rd}")
        if a.cmd == "run" and not a.no_start:
            return dispatch(argparse.Namespace(agent="organizer", run=rid, fix=False))
        return 0
    if a.cmd == "dispatch":
        return dispatch(a)
    if a.cmd == "accept":
        return accept(a)
    if a.cmd == "status":
        return status(a)
    ap.print_help()
    return 0


STUB = r'''#!/usr/bin/env python3
"""A stand-in CLI for the selftest: reads the kickoff prompt, plays the role it names, writes the artifact the harness expects."""
import json, os, pathlib, re, subprocess, sys
prompt = pathlib.Path(sys.argv[1]).read_text()
role = re.search(r"^## Role: (\w+)", prompt, re.M).group(1)
rd = pathlib.Path(re.search(r"run directory: `(.+?)`", prompt).group(1))
wt = re.search(r"worktree \(your working copy\): `(.+?)`", prompt).group(1)
state = json.loads((rd / "state.json").read_text())
rnd = state["round"]
if role == "worker":
    pathlib.Path(wt, "feature.py").write_text(f"ROUND = {rnd}\n\n\ndef add(a, b):\n    return a + b\n" + ("" if rnd else "\n# TODO\n"))
    g = lambda *a: subprocess.run(["git", "-c", "user.name=stub", "-c", "user.email=s@s", *a], cwd=wt, check=True, capture_output=True, text=True).stdout
    g("add", "-A"); g("commit", "-q", "-m", f"Add add() round {rnd}")
    sha = g("rev-parse", "HEAD").strip()
    (rd / "result.json").write_text(json.dumps({"run": state["run"], "round": rnd, "status": "done", "commit": sha,
        "criteria": [{"id": 1, "met": True, "how": "feature.py:1 defines add"}, {"id": 2, "met": True, "how": "python -c 'from feature import add; assert add(1,2)==3'"}],
        "ran": ["nostopit diff"], "not_run": [], "checker": {"errors": 0, "warnings": 0 if rnd else 1, "allowed": 0}}))
elif role == "reviewer":
    verdict = os.environ.get("STUB_VERDICT", "ship")
    fail = verdict != "ship"
    (rd / "review.json").write_text(json.dumps({"run": state["run"], "round": rnd, "verdict": verdict, "summary": "stub review",
        "criteria": [{"id": 1, "verdict": "PASS", "evidence": "read feature.py:1"}, {"id": 2, "verdict": "FAIL" if fail else "PASS", "evidence": "ran the import" if not fail else "TODO left in feature.py:3"}],
        "findings": [] if not fail else [{"id": 1, "severity": "must", "confidence": "high", "path": "feature.py", "line": 3, "what": "a TODO", "problem": "a TODO with no reason stays in the file", "fix": "delete it", "if_skipped": "it ships"}],
        "checker": {"errors": 0, "warnings": 1 if fail else 0, "allowed": 0}}))
else:
    (rd / "requirement.md").write_text("---\nrun: %s\ntype: code\nworker_skills: [no-stop-it, ponytail]\nreviewer_skills: [no-stop-it, ponytail-review]\n---\n\n# Task\n\nadd\n\n# Acceptance criteria\n\n1. feature.py defines add(a, b)\n2. add(1, 2) == 3\n" % state["run"])
'''


def selftest():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = os.path.realpath(tmp)
        g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp, check=True, capture_output=True, text=True).stdout
        g("init", "-q"), pathlib.Path(tmp, "README.md").write_text("seed\n"), g("add", "."), g("commit", "-q", "-m", "seed")
        stub = pathlib.Path(tmp, "stub.py")
        stub.write_text(STUB)
        cwd = os.getcwd()
        os.chdir(tmp)
        try:
            agents = [f"--model={a}=m-{a}" for a in AGENTS]
            assert main(["init", "--runtime", "headless", "--command", f"{sys.executable} {stub} {{prompt_file}}", "--offline", "--escalate-model", "m-big", *agents]) is None
            cfg = json.loads(pathlib.Path(tmp, ".nostopit", "team.json").read_text())
            assert cfg["agents"]["reviewer"]["model"] == "m-reviewer" and cfg["escalate_model"] == "m-big", cfg
            prof = adapters.frontmatter(pathlib.Path(tmp, ".nostopit", "agents", "reviewer.md").read_text())[0]
            assert prof["role"] == "reviewer" and prof["allowedTools"] == ["read", "shell"] and prof["model"] == "m-reviewer", prof
            # Rendering for the real runtimes: reviewer is read-only, model and effort are explicit, hooks are present.
            for rt in ("claude", "kiro"):
                c2 = cfg | {"runtime": rt, "agents": {k: {"model": "x", "effort": "high"} for k in AGENTS}}
                pathlib.Path(tmp, ".nostopit", "team.json").write_text(json.dumps(c2))
                render(tmp, c2)
            claude = adapters.frontmatter(pathlib.Path(tmp, ".claude", "agents", "nostopit-reviewer.md").read_text())[0]
            assert claude["disallowedTools"].startswith("Edit") and claude["effort"] == "high" and claude["model"] == "x", claude
            aj = json.loads(pathlib.Path(tmp, ".nostopit", "agents.json").read_text())
            assert "TaskCompleted" in aj["nostopit-organizer"]["hooks"] and "disallowedTools" not in aj["nostopit-worker-1"]
            kiro = json.loads(pathlib.Path(tmp, ".kiro", "agents", "nostopit-reviewer.json").read_text())
            assert kiro["tools"] == adapters.READ_ONLY["kiro"]["tools"] and kiro["hooks"]["preToolUse"][0]["matcher"] == "execute_bash"
            assert "tools" not in json.loads(pathlib.Path(tmp, ".kiro", "agents", "nostopit-worker-2.json").read_text())
            pathlib.Path(tmp, ".nostopit", "team.json").write_text(json.dumps(cfg))
            # A run: organizer writes the requirement, worker builds, reviewer ships, the gate accepts.
            rid = new_run(tmp, "add a function")[0]
            ns = lambda **kw: argparse.Namespace(**{"fix": False, "check": False, **kw})
            assert dispatch(ns(agent="organizer", run=rid)) == 0 and pathlib.Path(tmp, ".nostopit", "runs", rid, "requirement.md").exists()
            assert accept(ns(run=rid)) == 1  # nothing built yet
            assert dispatch(ns(agent="worker-1", run=rid)) == 0
            assert accept(ns(run=rid)) == 1  # no review yet
            os.environ["STUB_VERDICT"] = "fix"
            assert dispatch(ns(agent="reviewer", run=rid)) == 0
            assert accept(ns(run=rid)) == 1  # verdict fix, criterion 2 FAIL, a must finding
            log_text = pathlib.Path(tmp, ".nostopit", "runs", rid, "log.jsonl").read_text()
            assert "criterion 2 FAIL" in log_text and "must-fix finding 1" in log_text and "verdict is fix" in log_text, log_text
            assert dispatch(ns(agent="worker-1", run=rid, fix=True)) == 0  # round 1, same model
            assert json.loads(pathlib.Path(tmp, ".nostopit", "runs", rid, "state.json").read_text())["round"] == 1
            os.environ["STUB_VERDICT"] = "ship"
            assert dispatch(ns(agent="reviewer", run=rid)) == 0
            assert accept(ns(run=rid)) == 0
            st = json.loads(pathlib.Path(tmp, ".nostopit", "runs", rid, "state.json").read_text())
            assert st["status"] == "accepted" and pathlib.Path(tmp, ".nostopit", "runs", rid, "result-0.json").exists()
            # Escalation and the cap: round 2 runs on the escalation model, round 4 is refused.
            assert dispatch(ns(agent="worker-1", run=rid, fix=True)) == 0
            events = [json.loads(l) for l in pathlib.Path(tmp, ".nostopit", "runs", rid, "log.jsonl").read_text().splitlines()]
            last = [e for e in events if e["event"] == "dispatch"][-1]
            assert last["round"] == 2 and last["escalated"] and last["model"] == "m-big", last
            assert dispatch(ns(agent="worker-1", run=rid, fix=True)) == 0  # round 3 = fix_rounds
            assert dispatch(ns(agent="worker-1", run=rid, fix=True)) == 3  # past the cap
            # A reviewer that never writes review.json is reported, not trusted.
            rid2 = new_run(tmp, "second")[0]
            assert dispatch(ns(agent="organizer", run=rid2)) == 0 and dispatch(ns(agent="worker-2", run=rid2)) == 0
            os.environ["STUB_VERDICT"] = "ship"
            pathlib.Path(tmp, ".nostopit", "team.json").write_text(json.dumps(cfg | {"command": f"{sys.executable} -c pass"}))
            assert dispatch(ns(agent="reviewer", run=rid2)) == 2
            assert json.loads(pathlib.Path(tmp, ".nostopit", "runs", rid2, "state.json").read_text())["status"] == "invalid"
            # The validator: a wrong enum and a missing key are both named.
            bad = validate({"run": "r", "round": 0, "verdict": "maybe", "summary": "", "criteria": [], "findings": [], "checker": {"errors": 0, "warnings": 0}},
                           json.loads((PKG / "team" / "review.schema.json").read_text()))
            assert any("verdict" in b for b in bad) and any("allowed: missing" in b for b in bad), bad
            # Every agent profile and skill the routing table names exists.
            routing = tomllib.loads((PKG / "team" / "routing.toml").read_text())
            named = {s for t in routing["types"].values() for k in ("worker_skills", "reviewer_skills") for s in t[k]}
            named |= {s for r in set(AGENTS.values()) for s in adapters.frontmatter((PKG / "team" / "agents" / f"{r}.md").read_text())[0]["skills"]}
            missing = [s for s in named if not (PKG / "skills" / s / "SKILL.md").exists() and s not in PONYTAIL[2]]
            assert not missing, missing
        finally:
            os.chdir(cwd)
            os.environ.pop("STUB_VERDICT", None)
    print("team selftest ok")
    return 0
