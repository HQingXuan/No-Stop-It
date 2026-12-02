"""Render the team's neutral agent profiles into each runtime's native config, and build the command that starts one agent headlessly.

The neutral profile is Markdown with YAML-style frontmatter using cli-agent-orchestrator's field names (name, description, role, provider,
model, skills, allowedTools, claudeConfig.effort, kiroConfig.effort, codexConfig), so a CAO installation can load the same files.
"""
import json, pathlib, re, shlex

READ_ONLY = {"claude": {"disallowedTools": ["Edit", "Write", "MultiEdit", "NotebookEdit"]},
             "kiro": {"tools": ["fs_read", "execute_bash", "grep", "glob", "code"]},
             "cao": ["read", "shell"]}
HOOKS = {"claude": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "nostopit hook"}]}],
                    "PostToolUse": [{"matcher": "Edit|Write|MultiEdit|NotebookEdit", "hooks": [{"type": "command", "command": "nostopit hook"}]}],
                    "TaskCompleted": [{"hooks": [{"type": "command", "command": "nostopit hook"}]}]},
         "kiro": {"preToolUse": [{"matcher": "execute_bash", "command": "nostopit hook"}],
                  "postToolUse": [{"matcher": "fs_write", "command": "nostopit hook"}]}}
EFFORTS = {"claude": ["low", "medium", "high", "xhigh", "max"], "kiro": ["low", "medium", "high", "xhigh", "max"],
           "codex": ["minimal", "low", "medium", "high", "xhigh"], "headless": []}
MODELS = {"claude": ["opus", "sonnet", "haiku"], "kiro": ["auto"], "codex": ["gpt-5.1-codex", "gpt-5.1", "o3"], "headless": []}


def frontmatter(text):
    """(fields, body) of a Markdown file with a leading --- block. Values: scalars, [a, b] lists, and one level of `key.sub: value`."""
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not m:
        return {}, text
    fields = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        if not _ or line.startswith((" ", "\t")):
            continue
        v = v.strip()
        v = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip()] if v.startswith("[") else v.strip("\"'")
        if "." in k:
            a, b = k.split(".", 1)
            fields.setdefault(a, {})[b] = v
        else:
            fields[k] = v
    return fields, m.group(2)


def profile(role, agent, cfg, body):
    """The neutral profile for one agent: CAO field names, this user's model and effort, the role's tool ceiling."""
    rt, a = cfg["runtime"], cfg["agents"][agent]
    lines = [f"name: nostopit-{agent}", f"description: {role['description']}", f"role: {role['role']}", f"provider: {rt}", f"model: {a['model']}",
             f"skills: [{', '.join(role['skills'])}]"]
    if role["role"] == "reviewer":
        lines.append(f"allowedTools: [{', '.join(READ_ONLY['cao'])}]")
    if a.get("effort"):
        lines += [f"claudeConfig.effort: {a['effort']}", f"kiroConfig.effort: {a['effort']}", f"codexConfig.model_reasoning_effort: {a['effort']}"]
    return "---\n" + "\n".join(lines) + "\n---\n\n" + body


def claude_agent(agent, fields, body, cfg):
    """One `.claude/agents/*.md` file and the matching `--agents` JSON entry."""
    a = cfg["agents"][agent]
    fm = {"name": fields["name"], "description": fields["description"], "model": a["model"], "maxTurns": cfg["limits"]["max_turns"], "omitClaudeMd": "true"}
    if a.get("effort"):
        fm["effort"] = a["effort"]
    if fields.get("role") == "reviewer":
        fm["disallowedTools"] = ", ".join(READ_ONLY["claude"]["disallowedTools"])
    hooks = HOOKS["claude"] if fields.get("role") != "supervisor" else {"TaskCompleted": HOOKS["claude"]["TaskCompleted"], "PreToolUse": HOOKS["claude"]["PreToolUse"]}
    md = "---\n" + "\n".join(f"{k}: {v}" for k, v in fm.items()) + "\nhooks:\n" + indent_yaml(hooks, 2) + "---\n\n" + body
    entry = {"description": fields["description"], "prompt": body, "model": a["model"], "maxTurns": cfg["limits"]["max_turns"], "hooks": hooks}
    if a.get("effort"):
        entry["effort"] = a["effort"]
    if fields.get("role") == "reviewer":
        entry["disallowedTools"] = READ_ONLY["claude"]["disallowedTools"]
    return md, entry


def indent_yaml(obj, depth):
    """Enough YAML for the hooks block: dicts, lists of dicts, strings."""
    pad = "  " * depth
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                out.append(f"{pad}{k}:\n{indent_yaml(v, depth + 1)}")
            else:
                out.append(f"{pad}{k}: {json.dumps(v)}\n")
    else:
        for item in obj:
            inner = indent_yaml(item, depth + 1).lstrip()
            out.append(f"{pad}- {inner}")
    return "".join(out)


def kiro_agent(agent, fields, body, cfg):
    """One `.kiro/agents/*.json` file."""
    a = cfg["agents"][agent]
    out = {"name": fields["name"], "description": fields["description"], "model": a["model"], "prompt": body, "includeMcpJson": False, "resources": [],
           "hooks": HOOKS["kiro"] if fields.get("role") != "supervisor" else {"preToolUse": HOOKS["kiro"]["preToolUse"]}}
    if fields.get("role") == "reviewer":
        out["tools"] = READ_ONLY["kiro"]["tools"]
    return out


def command(cfg, agent, prompt_file, cwd):
    """The argv that runs one agent headlessly on the prompt in prompt_file. The runtime's model and effort flags are verified against each CLI's --help."""
    rt, a = cfg["runtime"], cfg["agents"][agent]
    model, effort = a["model"], a.get("effort")
    if rt == "claude":
        # Headless agents cannot answer permission prompts, so the hooks (send gate, checker) are the guardrail, and each agent works in its own worktree.
        argv = ["claude", "-p", "--agents", str(pathlib.Path(cfg["dir"]) / "agents.json"), "--agent", f"nostopit-{agent}", "--model", model,
                "--permission-mode", cfg.get("permission_mode", "bypassPermissions"), "--max-budget-usd", str(cfg["limits"]["budget_usd"])]
        if effort:
            argv += ["--effort", effort]
        return argv + [f"Read and follow the instructions in {prompt_file}."]
    if rt == "kiro":
        argv = ["kiro-cli", "chat", "--no-interactive", "--trust-workspace", "--trust-all-tools", "--agent", f"nostopit-{agent}", "--model", model]
        if effort:
            argv += ["--effort", effort]
        return argv + [f"Read and follow the instructions in {prompt_file}."]
    if rt == "codex":
        argv = ["codex", "exec", "-m", model, "--sandbox", "workspace-write", "--approve-for-me", "-C", str(cwd)]
        if effort:
            argv += ["-c", f"model_reasoning_effort={json.dumps(effort)}"]
        return argv + [f"Read and follow the instructions in {prompt_file}."]
    tmpl = cfg.get("command") or ""
    return [x.format(prompt_file=prompt_file, model=model, effort=effort or "", cwd=cwd, agent=agent) for x in shlex.split(tmpl)]
