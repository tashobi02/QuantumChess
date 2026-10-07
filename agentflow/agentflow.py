#!/usr/bin/env python3
"""agentflow: a small, deterministic coordinator for Codex / Claude Code / Antigravity.

It owns what an LLM should not: task state, worktrees, commits, change-surface
checks, deterministic proof commands, budgets, concurrency and integration.
Agents only edit files (builders) or return verdicts (reviewers).

Stdlib only; Python 3.11+ (tomllib). Run `agentflow.py --help`.
"""
from __future__ import annotations

import argparse
import fcntl
import fnmatch
import json
import os
import re
import shlex
import shutil
import signal
import string
import subprocess
import sys
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path

RUN_DIR = ".agentflow-run"            # per-worktree, git-excluded scratch
CENTRAL = ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "agentflow/*", "docs/STATE.md",
           "docs/TASKS.md", "docs/DECISIONS.md", "docs/TOOLS.md")
DISPATCHABLE = {"READY", "REVISE"}
OPEN_STATES = {"READY", "BUILDING", "READY_FOR_REVIEW", "REVIEWING", "REVISE", "ACCEPTED", "BLOCKED"}
AUTH_RE = re.compile(r"not logged in|unauthori[sz]ed|\b401\b|invalid api key|please run /login|"
                     r"auth(entication)? (failed|required|expired)|token (has )?expired|sign[ -]?in required",
                     re.I)
INFRA_RE = re.compile(r"rate.?limit|\b429\b|\b529\b|\b503\b|overloaded|quota|usage limit|\bECONNREFUSED\b|\bENOTFOUND\b|"
                      r"connection (refused|reset|error)|network error|failed to connect|stream disconnected", re.I)


class Fail(RuntimeError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sh(args: list[str], cwd: Path | None = None, check: bool = True, **kw) -> subprocess.CompletedProcess:
    proc = subprocess.run(args, cwd=cwd, text=True, capture_output=True, **kw)
    if check and proc.returncode != 0:
        raise Fail(f"{' '.join(map(shlex.quote, args))} failed ({proc.returncode}): {proc.stderr.strip()[-400:]}")
    return proc


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def read_json(path: Path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def patterns_overlap(a: list[str], b: list[str]) -> list[tuple[str, str]]:
    return [(p, q) for p in a for q in b if p == q or fnmatch.fnmatchcase(p, q) or fnmatch.fnmatchcase(q, p)]


# --------------------------------------------------------------------------- repo
class Repo:
    """Main checkout, shared store under the git common dir, and git helpers."""

    def __init__(self, start: Path):
        common = sh(["git", "-C", str(start), "rev-parse", "--path-format=absolute", "--git-common-dir"]).stdout.strip()
        self.common = Path(common)
        if self.common.name != ".git":
            raise Fail("Bare repositories are not supported; use a normal checkout")
        self.root = self.common.parent
        env_bin = self.root / ".venv/bin"
        if env_bin.is_dir():
            os.environ["PATH"] = str(env_bin) + os.pathsep + os.environ["PATH"]
        self.store = self.common / "agentflow"
        cfg_path = self.root / "agentflow" / "config.toml"
        if not cfg_path.exists():
            raise Fail(f"Missing {cfg_path}; install the scaffold first")
        self.cfg = tomllib.loads(cfg_path.read_text())
        self.limits = self.cfg.get("limits", {})
        wt = self.cfg.get("git", {}).get("worktree_root") or str(self.root.parent / f"{self.root.name}-worktrees")
        self.wt_root = Path(wt).expanduser()
        if not self.wt_root.is_absolute():
            self.wt_root = self.root / self.wt_root
        self.wt_root = self.wt_root.resolve()

    def git(self, *args: str, cwd: Path | None = None, check: bool = True) -> str:
        return sh(["git", *args], cwd=cwd or self.root, check=check).stdout.strip()

    def sha(self, ref: str, cwd: Path | None = None) -> str:
        return self.git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}", cwd=cwd)

    def identity(self, cwd: Path) -> list[str]:
        has = sh(["git", "config", "user.email"], cwd=cwd, check=False).stdout.strip()
        return [] if has else ["-c", "user.name=agentflow", "-c", "user.email=agentflow@localhost"]

    def dirty(self, cwd: Path) -> list[str]:
        out = sh(["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"], cwd=cwd).stdout
        files, parts, i = [], out.split("\0"), 0
        while i < len(parts):
            entry = parts[i]
            i += 1
            if len(entry) < 4:
                continue
            files.append(entry[3:])
            if entry[0] in "RC":          # rename/copy: source path follows
                files.append(parts[i])
                i += 1
        return sorted({f for f in files if not f.startswith(RUN_DIR + "/")})

    def ensure_store(self) -> None:
        for d in ("tasks", "slots", "manual", "integration"):
            (self.store / d).mkdir(parents=True, exist_ok=True)
        exclude = self.common / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        text = exclude.read_text() if exclude.exists() else ""
        # Tool initialization can create project-local metadata even in a read-only
        # review. Ignore only these known local directories, never tracked edits.
        missing = [pattern for pattern in (f"{RUN_DIR}/", ".serena/")
                   if pattern not in text.splitlines()]
        if missing:
            exclude.write_text(text + ("" if text.endswith("\n") or not text else "\n")
                               + "\n".join(missing) + "\n")

    def task_ids(self) -> list[str]:
        ids = []
        for path in sorted((self.root / "agentflow" / "tasks").glob("*.toml")):
            ids.append(tomllib.loads(path.read_text()).get("id", path.stem))
        return ids


# --------------------------------------------------------------------------- tasks
class Task:
    def __init__(self, repo: Repo, tid: str):
        self.repo, self.id = repo, tid
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", tid):
            raise Fail(f"Invalid task id {tid!r}")
        rel = f"agentflow/tasks/{tid}.toml"
        self.rel = rel
        path = repo.root / rel
        if not path.exists():
            raise Fail(f"No task file {rel}")
        self.spec = tomllib.loads(path.read_text())
        if self.spec.get("id") != tid:
            raise Fail(f"{rel}: id must be {tid!r}")
        for key in ("objective", "owner", "reviewer", "wave", "allowed_paths", "acceptance", "checks"):
            if not self.spec.get(key):
                raise Fail(f"{rel}: missing required field {key!r}")
        if self.spec["owner"] == self.spec["reviewer"] and not self.spec.get("allow_same_tool_review"):
            raise Fail(f"{rel}: reviewer must differ from owner (set allow_same_tool_review=true to override)")
        for field in ("reviewers", "testers"):
            if field in self.spec and (not isinstance(self.spec[field], list) or not self.spec[field]
                                      or len(set(self.spec[field])) != len(self.spec[field])):
                raise Fail(f"{rel}: {field} must be a nonempty list of distinct agents")
        bad = [p for p in self.spec["allowed_paths"] if any(fnmatch.fnmatchcase(p, c) for c in CENTRAL)]
        if bad:
            raise Fail(f"{rel}: allowed_paths include coordinator-owned files {bad}")
        crit = {a["id"] for a in self.spec["acceptance"]}
        for c in self.spec["checks"]:
            unknown = set(c.get("covers", [])) - crit
            if unknown:
                raise Fail(f"{rel}: check {c['id']} covers unknown criteria {sorted(unknown)}")
        self.dir = repo.store / "tasks" / tid
        self.state_path = self.dir / "state.json"

    def state(self) -> dict:
        return read_json(self.state_path, {"status": "UNSTARTED", "attempts": 0, "reviews": 0,
                                           "infra_failures": 0, "history": []})

    def save(self, st: dict, event: str) -> None:
        st["history"].append({"at": now(), "status": st["status"], "event": event})
        write_json(self.state_path, st)

    def lock(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        fh = open(self.dir / ".lock", "w")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.close()
            raise Fail(f"{self.id} is being changed by another agentflow process")
        return fh

    @property
    def max_attempts(self) -> int:
        return 1 + int(self.repo.limits.get("max_repair_attempts", 2))

    def limit(self, st: dict) -> int:
        """Attempt budget for this task, including extra attempts granted by `unblock`."""
        return self.max_attempts + int(st.get("extra_attempts", 0))

    def worktree(self) -> Path:
        return self.repo.wt_root / self.id

    def branch(self) -> str:
        return f"task/{self.id}"


# --------------------------------------------------------------------------- slots / resources
class Slots:
    """Global concurrency cap across CLI runs and open manual sessions (flock-based)."""

    def __init__(self, repo: Repo):
        self.repo = repo
        self.n = int(repo.limits.get("max_parallel_runs", 2))

    def manual(self) -> list[Path]:
        return sorted((self.repo.store / "manual").glob("*"))

    def busy(self) -> int:
        busy = len(self.manual())
        for i in range(self.n):
            p = self.repo.store / "slots" / f"slot-{i}.lock"
            if not p.exists():
                continue
            with open(p, "w") as fh:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fh, fcntl.LOCK_UN)
                except BlockingIOError:
                    busy += 1
        return busy

    def acquire(self):
        free_needed = self.n - len(self.manual())
        if free_needed <= 0:
            raise Fail(f"All {self.n} run slots are held by manual sessions; collect or recover them first")
        for i in range(free_needed):
            fh = open(self.repo.store / "slots" / f"slot-{i}.lock", "w")
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fh
            except BlockingIOError:
                fh.close()
        raise Fail(f"Concurrency cap reached ({self.n} active runs). Wait, or `agentflow status`.")

    def check_capacity(self) -> None:
        if self.busy() >= self.n:
            raise Fail(f"Concurrency cap reached ({self.n} active runs incl. manual); see `agentflow status`")
        need = int(self.repo.limits.get("min_available_mb", 0))
        if need:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemAvailable:"):
                    avail = int(line.split()[1]) // 1024
                    if avail < need:
                        raise Fail(f"MemAvailable {avail} MiB < min_available_mb {need}; close something or lower it")


# --------------------------------------------------------------------------- agents
class Agent:
    def __init__(self, repo: Repo, name: str):
        conf = repo.cfg.get("agents", {}).get(name)
        if conf is None:
            raise Fail(f"Agent {name!r} is not defined in agentflow/config.toml")
        self.repo, self.name, self.conf = repo, name, conf
        self.mode = conf.get("mode", "manual")
        if self.mode not in ("cli", "manual", "disabled"):
            raise Fail(f"agents.{name}.mode must be cli, manual or disabled")
        if self.mode == "disabled":
            raise Fail(f"Agent {name!r} is disabled in config")

    def preflight(self) -> None:
        cmd = self.conf.get("auth_check")
        if self.mode != "cli":
            return
        exe = (self.conf.get("build") or ["?"])[0]
        if not shutil.which(exe):
            raise Fail(f"{self.name}: executable {exe!r} not on PATH")
        if not cmd:
            return
        proc = subprocess.run(cmd, text=True, capture_output=True, timeout=60)
        if proc.returncode != 0:     # never echo the output: it can include account details
            raise Fail(f"{self.name}: auth check `{' '.join(cmd)}` exited {proc.returncode}; log in, then retry")

    def command(self, phase: str, values: dict, lists: dict) -> list[str]:
        template = self.conf.get(phase)
        if not template:
            raise Fail(f"agents.{self.name}.{phase} command template is missing")
        out: list[str] = []
        for tok in template:
            if tok.startswith("$") and tok[1:] in lists:
                out.extend(lists[tok[1:]])
            else:
                out.append(string.Template(tok).substitute(values))
        if self.conf.get("pty"):        # optional workaround for CLIs that misbehave without a TTY
            out = ["script", "-qefc", " ".join(map(shlex.quote, out)), "/dev/null"]
        memory_max = self.repo.limits.get("cgroup_memory_max")
        if memory_max:
            out = ["systemd-run", "--user", "--scope", "--quiet", "-p", f"MemoryMax={memory_max}", "--", *out]
        return out


def extract_json(text: str):
    """Parse a JSON object from an agent's final message (plain, fenced, or embedded)."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            if isinstance(data.get("structured_output"), dict):      # claude --json-schema envelope
                return data["structured_output"]
            if isinstance(data.get("result"), str):                   # claude json envelope
                return extract_json(data["result"])
            return data
    except json.JSONDecodeError:
        pass
    for chunk in reversed(re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)):
        try:
            return json.loads(chunk)
        except json.JSONDecodeError:
            continue
    start = text.rfind("\n{")
    for idx in ([start + 1] if start >= 0 else []) + [text.find("{")]:
        if idx >= 0:
            try:
                return json.loads(text[idx:])
            except json.JSONDecodeError:
                continue
    return None


def run_process(cmd: list[str], cwd: Path, stdin_text: str, run_dir: Path, timeout_s: int, env: dict) -> dict:
    """Run one agent turn in its own process group; enforce the timeout."""
    out_f, err_f = open(run_dir / "stdout.log", "w"), open(run_dir / "stderr.log", "w")
    start = time.monotonic()
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=out_f, stderr=err_f,
                                text=True, start_new_session=True, env=env)
    except FileNotFoundError:
        out_f.close(), err_f.close()
        return {"outcome": "INFRA", "exit_code": None, "detail": f"executable not found: {cmd[0]}"}
    write_json(run_dir / "process.json", {"pid": proc.pid, "pgid": proc.pid, "exe": cmd[0], "started": now()})
    try:
        proc.stdin.write(stdin_text)
        proc.stdin.close()
    except BrokenPipeError:
        pass
    outcome = "EXITED"
    try:
        proc.wait(timeout=timeout_s)
    except KeyboardInterrupt:
        # The CLI has its own session/process group; terminal Ctrl+C will not reach it.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        out_f.close(), err_f.close()
        raise
    except subprocess.TimeoutExpired:
        outcome = "TIMEOUT"
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                break
            try:
                proc.wait(timeout=10)
                break
            except subprocess.TimeoutExpired:
                continue
    out_f.close(), err_f.close()
    code = proc.returncode
    if outcome == "EXITED" and code is not None and code < 0 and -code in (signal.SIGTERM, signal.SIGKILL):
        outcome = "CANCELLED"
    tail = ((run_dir / "stderr.log").read_text(errors="replace")[-3000:] +
            (run_dir / "stdout.log").read_text(errors="replace")[-3000:])
    if outcome == "EXITED" and code != 0 and AUTH_RE.search(tail):
        outcome = "AUTH"
    elif outcome == "EXITED" and code != 0 and INFRA_RE.search(tail):
        outcome = "INFRA"           # quota / rate limit / network: not the agent's fault, not an attempt
    return {"outcome": outcome, "exit_code": code, "duration_s": round(time.monotonic() - start, 1)}


def phase_dir(task: Task, st: dict) -> Path:
    return task.dir / (f"attempt-{st['phase_n']}" if st["phase"] == "build" else f"review-{st['phase_n']}")


# --------------------------------------------------------------------------- core operations
class Flow:
    def __init__(self, repo: Repo):
        self.repo = repo
        self.slots = Slots(repo)

    # ---------------------------------------------------------------- start
    def start(self, tid: str) -> None:
        task = Task(self.repo, tid)
        repo = self.repo
        for other in repo.task_ids():
            if other == tid:
                continue
            o = Task(repo, other)
            if o.spec["wave"] == task.spec["wave"] and o.state()["status"] in OPEN_STATES:
                clash = patterns_overlap(task.spec["allowed_paths"], o.spec["allowed_paths"])
                if clash:
                    raise Fail(f"{tid} and active {other} (same wave) share writable paths {clash}; "
                               "give each file one owner per wave")
        with task.lock():
            st = task.state()
            if st["status"] != "UNSTARTED":
                raise Fail(f"{tid} already started ({st['status']})")
            if repo.git("status", "--porcelain", "--", task.rel):
                raise Fail(f"{task.rel} has uncommitted changes; commit the task definition first")
            base_ref = task.spec.get("base") or repo.cfg.get("git", {}).get("base", "HEAD")
            base_sha = repo.sha(base_ref)
            if sh(["git", "cat-file", "-e", f"{base_sha}:{task.rel}"], cwd=repo.root, check=False).returncode:
                raise Fail(f"{task.rel} is not in base {base_ref}; the task definition must be committed in the base")
            for dep in task.spec.get("depends_on", []):
                dst = Task(repo, dep).state()
                if dst["status"] not in ("ACCEPTED", "INTEGRATED"):
                    raise Fail(f"Dependency {dep} is {dst['status']}, not ACCEPTED")
                if sh(["git", "merge-base", "--is-ancestor", dst["reviewed_sha"], base_sha],
                      cwd=repo.root, check=False).returncode:
                    raise Fail(f"Base {base_ref} does not contain accepted {dep} ({dst['reviewed_sha'][:12]}); "
                               "integrate it and use the integration branch as base")
            inputs = []
            for path in task.spec.get("inputs", []):
                blob = sh(["git", "rev-parse", f"{base_sha}:{path}"], cwd=repo.root, check=False)
                if blob.returncode:
                    raise Fail(f"Input {path} does not exist at base {base_sha[:12]}")
                inputs.append({"path": path, "blob": blob.stdout.strip()})
            wt, branch = task.worktree(), task.branch()
            if wt.exists() or wt.is_symlink():
                raise Fail(f"Refused: worktree path exists: {wt}")
            if repo.git("branch", "--list", branch):
                raise Fail(f"Refused: branch exists: {branch}")
            wt.parent.mkdir(parents=True, exist_ok=True)
            repo.git("worktree", "add", "-b", branch, str(wt), base_sha)
            index = len(list((repo.store / "tasks").glob("*/state.json")))
            st.update({"status": "READY", "base_ref": base_ref, "base_sha": base_sha, "inputs": inputs,
                       "branch": branch, "worktree": str(wt), "candidate_sha": None, "reviewed_sha": None,
                       "port": int(repo.limits.get("port_base", 4100)) + index,
                       "task_blob": sh(["git", "rev-parse", f"{base_sha}:{task.rel}"], cwd=repo.root).stdout.strip()})
            task.save(st, f"worktree {wt} on {branch} at {base_sha[:12]}")
        print(f"{tid}: READY  branch={branch}  base={base_sha[:12]}  port={st['port']}\n"
              f"  worktree: {wt}\n  open:     code -n {shlex.quote(str(wt))}")

    # ---------------------------------------------------------------- dispatch (build)
    def dispatch(self, tid: str, agent_name: str | None, background: bool) -> None:
        task = Task(self.repo, tid)
        agent = Agent(self.repo, agent_name or task.spec["owner"])
        with task.lock():
            st = task.state()
            if st["status"] not in DISPATCHABLE:
                raise Fail(f"{tid} is {st['status']}; dispatch needs READY or REVISE")
            if st["attempts"] >= task.limit(st):
                st["status"] = "BLOCKED"
                task.save(st, "attempt budget exhausted")
                raise Fail(f"{tid}: attempt budget exhausted ({task.limit(st)}); recorded BLOCKED")
            wt = Path(st["worktree"])
            leftovers = self.repo.dirty(wt)
            if leftovers:
                raise Fail(f"{tid}: worktree has uncommitted changes {leftovers[:5]}; "
                           f"inspect, then commit them yourself or `agentflow shelve {tid}`")
            agent.preflight()
            self.slots.check_capacity()
            n = st["attempts"] + 1
            run_dir = task.dir / f"attempt-{n}"
            run_dir.mkdir(parents=True, exist_ok=True)
            prompt = self.build_prompt(task, st, agent, n)
            (run_dir / "prompt.md").write_text(prompt)
            scratch = wt / RUN_DIR
            scratch.mkdir(exist_ok=True)
            (scratch / "prompt.md").write_text(prompt)
            (scratch / "result.json").unlink(missing_ok=True)
            st.update({"status": "BUILDING", "phase": "build", "phase_n": n, "agent": agent.name,
                       "prev_status": st["status"], "mode": agent.mode})
            task.save(st, f"dispatch attempt {n} to {agent.name} ({agent.mode})")
        if agent.mode == "manual":
            (self.repo.store / "manual" / f"{tid}.build").write_text(now())
            print(manual_instructions(tid, agent.name, wt, f"attempt {n}", fresh=False))
            return
        self.launch(tid, "build", run_dir, background)

    def launch(self, tid: str, phase: str, run_dir: Path, background: bool) -> None:
        if background:
            log = run_dir / "supervisor.log"
            with open(log, "w") as fh:
                subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "_supervise", tid, phase],
                                 cwd=self.repo.root, stdin=subprocess.DEVNULL, stdout=fh,
                                 stderr=subprocess.STDOUT, start_new_session=True)
            print(f"{tid}: {phase} started in background; follow with `tail -f {log}` or `agentflow status`")
            return
        self.supervise(tid, phase)

    def build_prompt(self, task: Task, st: dict, agent: Agent, n: int) -> str:
        spec = task.spec
        repair = ""
        findings = read_json(task.dir / "findings.json")
        if n > 1 and findings:
            repair = ("REPAIR ATTEMPT {} of {}. Fix only these findings from the previous candidate "
                      "{}; keep everything else unchanged:\n{}\n").format(
                n, task.limit(st), (findings.get("sha") or "")[:12], json.dumps(findings["items"], indent=2))
        values = {
            "agent": agent.name, "task_id": task.id, "objective": spec["objective"], "worktree": st["worktree"],
            "branch": st["branch"], "base_sha": st["base_sha"], "port": st["port"],
            "attempt": n, "max_attempts": task.limit(st), "result_path": f"{RUN_DIR}/result.json",
            "inputs": "\n".join(f"- {i['path']} (blob {i['blob'][:12]})" for i in st["inputs"]) or "- (none)",
            "acceptance": "\n".join(f"- {a['id']}: {a['text']}" for a in spec["acceptance"]),
            "allowed": "\n".join(f"- {p}" for p in spec["allowed_paths"]),
            "checks": "\n".join(f"- [{c['id']}] {c['cmd']}  (covers {', '.join(c.get('covers', [])) or '-'})"
                                for c in spec["checks"]),
            "repair": repair,
            "task_definition_commit": st.get("task_definition_commit", st["base_sha"]),
            "task_blob": st["task_blob"],
        }
        tpl = (self.repo.root / "agentflow" / "prompts" / "builder.md").read_text()
        return string.Template(tpl).substitute(values)

    # ---------------------------------------------------------------- supervise (runs one CLI agent turn)
    def supervise(self, tid: str, phase: str) -> None:
        task = Task(self.repo, tid)
        st = task.state()
        agent = Agent(self.repo, st["agent"])
        run_dir = phase_dir(task, st)
        cwd = Path(st["worktree"] if phase == "build" else st["review_worktree"])
        try:
            slot = self.slots.acquire()
        except Fail as exc:
            with task.lock():
                st = task.state()
                if phase == "review":
                    st["agent"] = st.pop("builder_agent", st["agent"])
                st["status"] = st.pop("prev_status")
                task.save(st, f"run refused: {exc}")
            raise
        timeout = 60 * float(self.repo.limits.get("run_timeout_min" if phase == "build" else "review_timeout_min", 30))
        schema = self.repo.root / "agentflow" / "schemas" / ("handoff.schema.json" if phase == "build"
                                                              else "review.schema.json")
        prompt = (run_dir / "prompt.md").read_text()
        values = {"cwd": str(cwd), "last_message": str(run_dir / "last_message.txt"), "prompt": prompt,
                  "schema_file": str(schema), "schema_json": schema.read_text(), "port": str(st["port"])}
        bash = [f"Bash({c['cmd']})" for c in task.spec["checks"]] if phase == "build" or st.get("gate_kind") == "test" else []
        lists = {"allowed_tools": bash + list(agent.conf.get("extra_allowed_tools", []))}
        command_phase = "test" if phase == "review" and st.get("gate_kind") == "test" else phase
        cmd = agent.command(command_phase, values, lists)
        write_json(run_dir / "command.json",
                   {"argv": [a if len(a) < 300 else a[:60] + "...<truncated>" for a in cmd]})
        env = dict(os.environ, AGENTFLOW_TASK=tid, AGENTFLOW_PORT=str(st["port"]), PORT=str(st["port"]))
        print(f"{tid}: running {agent.name} {command_phase} #{st['phase_n']} (timeout {timeout / 60:g} min) ...", flush=True)
        try:
            result = run_process(cmd, cwd, prompt if agent.conf.get("stdin", True) else "", run_dir,
                                 int(timeout), env)
        finally:
            slot.close()
        write_json(run_dir / "process_result.json", result)
        print(f"{tid}: {agent.name} {command_phase} #{st['phase_n']} -> {result['outcome']} (exit {result['exit_code']})",
              flush=True)
        if phase == "build":
            self.collect_build(tid, result)
        else:
            self.collect_review(tid, result)

    # ---------------------------------------------------------------- collect
    def collect(self, tid: str, report: str | None) -> None:
        task = Task(self.repo, tid)
        st = task.state()
        if st["status"] not in ("BUILDING", "REVIEWING") or st.get("mode") != "manual":
            raise Fail(f"{tid} is {st['status']} ({st.get('mode')}); nothing manual to collect")
        if report:
            text = sys.stdin.read() if report == "-" else Path(report).read_text()
            if not isinstance(extract_json(text), dict):
                raise Fail("--report does not contain a JSON object")
            (phase_dir(task, st) / "last_message.txt").write_text(text)
        manual = {"outcome": "EXITED", "exit_code": 0, "manual": True}
        if st["status"] == "BUILDING":
            self.collect_build(tid, manual)
        else:
            self.collect_review(tid, manual)
        (self.repo.store / "manual" / f"{tid}.{st['phase']}").unlink(missing_ok=True)

    def _result(self, scratch: Path, run_dir: Path) -> dict | None:
        for source in (scratch / "result.json", run_dir / "last_message.txt", run_dir / "stdout.log"):
            if source.exists():
                data = extract_json(source.read_text(errors="replace"))
                if isinstance(data, dict):
                    data["_source"] = source.name
                    return data
        return None

    def run_checks(self, specs: list[dict], st: dict, cwd: Path, out_dir: Path) -> list[dict]:
        results = []
        limit = int(60 * float(self.repo.limits.get("check_timeout_min", 10)))
        env = dict(os.environ, AGENTFLOW_PORT=str(st.get("port", "")), PORT=str(st.get("port", "")))
        for check in specs:
            log = out_dir / f"check-{check['id']}.log"
            start = time.monotonic()
            try:
                proc = subprocess.run(["bash", "-c", check["cmd"]], cwd=cwd, text=True, capture_output=True,
                                      timeout=limit, env=env)
                code, text = proc.returncode, proc.stdout + proc.stderr
            except subprocess.TimeoutExpired as exc:
                code, text = "TIMEOUT", f"timed out after {limit}s\n{exc.stdout or ''}"
            log.write_text(text)
            results.append({"id": check["id"], "cmd": check["cmd"], "covers": check.get("covers", []),
                            "exit_code": code, "passed": code == 0, "duration_s": round(time.monotonic() - start, 1),
                            "log": str(log), "executed_by": "agentflow", "tail": text[-600:]})
        return results

    def baseline_characterization(self, task: Task, st: dict, out_dir: Path) -> list[dict]:
        """Execute exact candidate characterization tests on unchanged baseline source."""
        candidate = st.get("candidate_sha")
        if not candidate:
            return []
        paths = self.repo.git("diff", "--name-only", st["base_sha"], candidate, "--", "tests").splitlines()
        required = any("baseline" in a["text"].lower() and "candidate" in a["text"].lower()
                       for a in task.spec["acceptance"])
        tests = [p for p in paths if p.startswith("tests/test_") and p.endswith(".py")
                 and (required or p.endswith("_characterization.py"))]
        if not tests:
            if required:
                raise Fail("Baseline/candidate acceptance requires changed characterization tests")
            return []
        baseline = self.repo.wt_root / f"baseline-{task.id}-{candidate[:10]}"
        if not baseline.exists():
            self.repo.git("worktree", "add", "--detach", str(baseline), st["base_sha"])
        if self.repo.sha("HEAD", cwd=baseline) != st["base_sha"]:
            raise Fail("Baseline characterization checkout moved")
        unexpected = set(self.repo.dirty(baseline)) - set(tests)
        if unexpected:
            raise Fail(f"Baseline checkout contains unexpected edits: {sorted(unexpected)}")
        blobs = {}
        for relative in tests:
            blob = self.repo.git("rev-parse", f"{candidate}:{relative}")
            content = subprocess.check_output(["git", "cat-file", "blob", blob], cwd=self.repo.root)
            target = baseline / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            blobs[relative] = blob
        python = self.repo.root / ".venv/bin/python"
        executable = str(python) if python.exists() else sys.executable
        command = ("SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy " + shlex.quote(executable)
                   + " -m pytest -q " + " ".join(map(shlex.quote, tests)))
        checks = self.run_checks([{"id": "baseline-characterization", "cmd": command, "covers": []}],
                                 st, baseline, out_dir)
        for check in checks:
            check.update(baseline_sha=st["base_sha"], candidate_sha=candidate,
                         test_blobs=blobs, worktree=str(baseline), executed_by="agentflow")
        if set(self.repo.dirty(baseline)) - set(tests) or self.repo.sha("HEAD", cwd=baseline) != st["base_sha"]:
            raise Fail("Baseline characterization checks mutated baseline source")
        for relative, blob in blobs.items():
            if self.repo.git("hash-object", relative, cwd=baseline) != blob:
                raise Fail(f"Baseline check modified candidate test {relative}")
        write_json(out_dir / "baseline-checks.json", checks)
        return checks

    def candidate_checks(self, task: Task, st: dict, cwd: Path, out_dir: Path) -> list[dict]:
        return (self.run_checks(task.spec["checks"], st, cwd, out_dir)
                + self.baseline_characterization(task, st, out_dir))

    def collect_build(self, tid: str, result: dict) -> None:
        task = Task(self.repo, tid)
        repo = self.repo
        with task.lock():
            st = task.state()
            if st["status"] != "BUILDING":
                raise Fail(f"{tid} is {st['status']}, not BUILDING")
            n, wt = st["phase_n"], Path(st["worktree"])
            run_dir = task.dir / f"attempt-{n}"
            outcome = result["outcome"]
            if outcome in ("AUTH", "INFRA", "CANCELLED"):
                st["status"] = st.pop("prev_status")
                if outcome != "CANCELLED":
                    st["infra_failures"] += 1
                    if st["infra_failures"] > int(repo.limits.get("max_infra_failures", 2)):
                        st["status"] = "BLOCKED"
                task.save(st, f"attempt {n} {outcome}: not counted as a repair attempt; worktree left as-is")
                print(f"{tid}: {outcome}. Status {st['status']}. Inspect {run_dir}/stderr.log and "
                      f"`git -C {shlex.quote(str(wt))} status`; `agentflow shelve {tid}` parks partial edits.")
                return
            st["attempts"] = n
            report = self._result(wt / RUN_DIR, run_dir)
            expected = st.get("candidate_sha") or st["base_sha"]
            head = repo.sha("HEAD", cwd=wt)
            committed: list[str] = []
            rewritten = False
            if head != expected:     # agent committed despite instructions: account for it, don't lose it
                if sh(["git", "merge-base", "--is-ancestor", expected, head], cwd=wt, check=False).returncode:
                    rewritten = True
                else:
                    committed = repo.git("diff", "--name-only", f"{expected}..{head}", cwd=wt).splitlines()
            changed = sorted(set(repo.dirty(wt)) | set(committed))
            allowed = task.spec["allowed_paths"]
            outside = [f for f in changed if not any(fnmatch.fnmatchcase(f, p) for p in allowed)]
            central = [f for f in changed if any(fnmatch.fnmatchcase(f, p) for p in CENTRAL)]
            findings: list[dict] = []
            candidate = None
            checks: list[dict] = []
            if rewritten:
                st["status"] = "BLOCKED"
                findings.append({"id": "HISTORY", "severity": "critical",
                                 "evidence": f"branch no longer descends from {expected[:12]} (history rewritten)",
                                 "fix": "inspect `git reflog` in the worktree; restore, then unblock"})
            elif outside or central:
                st["status"] = "BLOCKED"
                findings.append({"id": "SURFACE", "severity": "critical",
                                 "evidence": f"edits outside allowed surface: {sorted(set(outside + central))}",
                                 "fix": "revert those files (or `agentflow shelve`), or widen allowed_paths "
                                        "in a committed task change, then unblock"})
            elif not changed and not (st.get("candidate_sha") and report
                                      and report.get("status") == "done" and not report.get("blockers")):
                findings.append({"id": "NO_CHANGE", "severity": "major",
                                 "evidence": "no file changes in the worktree" +
                                 (f"; agent status {report.get('status')}: {report.get('blockers')}" if report else ""),
                                 "fix": "see agent report/blockers"})
            else:
                dirty_now = repo.dirty(wt)
                if dirty_now:
                    repo.git(*repo.identity(wt), "add", "-A", "--", *dirty_now, cwd=wt)
                    msg = (f"{tid}: {task.spec['objective'][:60]}\n\nAgentflow-Task: {tid}\nAgentflow-Attempt: {n}\n"
                           f"Agentflow-Agent: {st['agent']}\nAgentflow-Outcome: {outcome}\n")
                    repo.git(*repo.identity(wt), "commit", "-q", "--no-verify", "-m", msg, cwd=wt)
                candidate = repo.sha("HEAD", cwd=wt)
                changed = repo.git("diff", "--name-only", st["base_sha"], candidate).splitlines()
                checks = self.candidate_checks(task, dict(st, candidate_sha=candidate), wt, run_dir)
                if repo.dirty(wt):
                    st["status"] = "BLOCKED"
                    findings.append({"id": "CHECK_SIDE_EFFECT", "severity": "critical",
                                     "evidence": f"checks changed source files: {repo.dirty(wt)}",
                                     "fix": "isolate generated data; inspect the worktree before retrying"})
                for c in checks:
                    if not c["passed"]:
                        findings.append({"id": f"CHECK-{c['id']}", "severity": "major",
                                         "evidence": f"`{c['cmd']}` exit {c['exit_code']}: {c['tail'][-300:]}",
                                         "fix": "make the check pass without weakening it"})
            if outcome == "EXITED" and result.get("exit_code") != 0:
                findings.append({"id": "BUILD_EXIT", "severity": "major",
                                 "evidence": f"builder exited {result.get('exit_code')}",
                                 "fix": "resolve the builder failure before approval"})
            if outcome == "TIMEOUT" and not rewritten:
                findings.append({"id": "TIMEOUT", "severity": "major",
                                 "evidence": "agent run hit run_timeout_min; partial work (if any) committed as WIP",
                                 "fix": "finish the remaining work, or narrow the task"})
            passed_cov = {cid for c in checks if c["passed"] for cid in c["covers"]}
            unverified = [f"{a['id']}: no passing check covers it" for a in task.spec["acceptance"]
                          if a["id"] not in passed_cov]
            if report:
                unverified += [f"agent: {u}" for u in report.get("unverified", [])]
            if st["status"] != "BLOCKED":
                if findings:
                    st["status"] = "REVISE" if n < task.limit(st) else "BLOCKED"
                else:
                    st["status"] = "READY_FOR_REVIEW"
            if candidate:
                st["candidate_sha"] = candidate
                st["approvals"] = []
                st["reviewed_sha"] = None
            if findings:
                write_json(task.dir / "findings.json", {"source": "agentflow", "sha": candidate, "items": findings})
            handoff = {
                "schema": "agentflow.handoff/1", "task_id": tid, "objective": task.spec["objective"],
                "attempt": n, "max_attempts": task.limit(st), "agent": st["agent"], "mode": st["mode"],
                "process": result, "recorded_at": now(),
                "inputs": {"task_file": {"path": task.rel, "blob": st["task_blob"]}, "base_sha": st["base_sha"],
                           "artifacts": st["inputs"]},
                "allowed_paths": allowed, "depends_on": task.spec.get("depends_on", []),
                "acceptance": task.spec["acceptance"],
                "output": {"branch": st["branch"], "worktree": st["worktree"], "candidate_sha": candidate,
                           "changed_files": changed, "artifacts": task.spec.get("outputs", [])},
                "checks": checks, "agent_report": report, "unverified": unverified,
                "blockers": [f["evidence"] for f in findings if f["severity"] == "critical"] +
                            (report.get("blockers", []) if report else []),
                "findings": findings, "status": st["status"],
                "next_action": {"READY_FOR_REVIEW": f"agentflow review {tid}",
                                "REVISE": f"agentflow dispatch {tid}  (attempt {n + 1}/{task.limit(st)})",
                                "BLOCKED": "human decision required; see findings"}[st["status"]],
            }
            write_json(run_dir / "handoff.json", handoff)
            (run_dir / "handoff.md").write_text(render_handoff(handoff))
            st.pop("prev_status", None)
            task.save(st, f"attempt {n} collected: {st['status']}" + (f" at {candidate[:12]}" if candidate else ""))
        print(f"{tid}: attempt {n} -> {st['status']}" + (f"  candidate {candidate[:12]}" if candidate else ""))
        for c in checks:
            print(f"  check {c['id']}: {'PASS' if c['passed'] else 'FAIL'} (exit {c['exit_code']})")
        for f in findings:
            print(f"  finding {f['id']}: {f['evidence'][:160]}")
        print(f"  handoff: {run_dir / 'handoff.md'}\n  next:    {handoff['next_action']}")

    def required_gates(self, task: Task) -> list[tuple[str, str]]:
        reviewers = task.spec.get("reviewers", [task.spec["reviewer"]])
        testers = task.spec.get("testers", [])
        return [("review", a) for a in reviewers] + [("test", a) for a in testers]

    def missing_gates(self, task: Task, st: dict) -> list[tuple[str, str]]:
        approvals = {(r["kind"], r["agent"]) for r in st.get("approvals", [])
                     if r.get("candidate_sha") == st.get("candidate_sha")}
        return [g for g in self.required_gates(task) if g not in approvals]

    # ---------------------------------------------------------------- review / independent testing
    def review(self, tid: str, agent_name: str | None, background: bool,
               gate_kind: str = "review") -> None:
        task = Task(self.repo, tid)
        repo = self.repo
        pending = [a for k, a in self.missing_gates(task, task.state()) if k == gate_kind]
        if not pending:
            raise Fail(f"{tid}: no pending {gate_kind} gates")
        agent = Agent(repo, agent_name or pending[0])
        if agent.name not in pending:
            raise Fail(f"{tid}: {agent.name} is not a pending required {gate_kind}")
        with task.lock():
            st = task.state()
            if st["status"] != "READY_FOR_REVIEW":
                raise Fail(f"{tid} is {st['status']}; review needs READY_FOR_REVIEW")
            if agent.name == st["agent"] and not task.spec.get("allow_same_tool_review"):
                raise Fail(f"{tid}: reviewer {agent.name} built the candidate; choose a different tool")
            if gate_kind == "test" and any(k == "review" for k, _ in self.missing_gates(task, st)):
                raise Fail(f"{tid}: complete both code reviews before testing")
            cand = st["candidate_sha"]
            if repo.sha(st["branch"]) != cand:
                raise Fail(f"{tid}: branch moved after freeze ({cand[:12]} expected); re-dispatch to re-freeze")
            agent.preflight()
            self.slots.check_capacity()
            n = st["reviews"] + 1
            run_dir = task.dir / f"review-{n}"
            run_dir.mkdir(parents=True, exist_ok=True)
            rwt = repo.wt_root / f"{gate_kind}-{tid}-{agent.name}-{cand[:10]}"
            if not rwt.exists():
                repo.git("worktree", "add", "--detach", str(rwt), cand)
            elif repo.sha("HEAD", cwd=rwt) != cand or repo.dirty(rwt):
                raise Fail(f"Review worktree {rwt} is not a clean checkout of {cand[:12]}; inspect it")
            ctx = rwt / RUN_DIR / "context"
            ctx.mkdir(parents=True, exist_ok=True)
            (rwt / RUN_DIR / "result.json").unlink(missing_ok=True)
            handoff = read_json(task.dir / f"attempt-{st['attempts']}" / "handoff.json")
            if gate_kind == "test":
                fresh_checks = self.candidate_checks(task, st, rwt, run_dir)
                write_json(run_dir / "test-checks.json", fresh_checks)
                handoff = dict(handoff, checks=fresh_checks)
            (ctx / "diff.patch").write_text(repo.git("diff", f"{st['base_sha']}..{cand}"))
            write_json(ctx / "checks.json", handoff["checks"])
            write_json(ctx / "baseline-checks.json", [c for c in handoff["checks"] if "baseline_sha" in c])
            write_json(ctx / "task.json", task.spec)
            write_json(ctx / "author_report.json", handoff.get("agent_report") or {})
            values = {"agent": agent.name, "task_id": tid, "objective": task.spec["objective"],
                      "base_sha": st["base_sha"], "candidate_sha": cand, "worktree": str(rwt),
                      "builder": st["agent"], "result_path": f"{RUN_DIR}/result.json",
                      "task_definition_commit": st.get("task_definition_commit", st["base_sha"]),
                      "task_blob": st["task_blob"],
                      "acceptance": "\n".join(f"- {a['id']}: {a['text']}" for a in task.spec["acceptance"]),
                      "checks": "\n".join(f"- [{c['id']}] {'PASS' if c['passed'] else 'FAIL'} exit={c['exit_code']}: "
                                          f"{c['cmd']}" for c in handoff["checks"]),
                      "changed": "\n".join(f"- {f}" for f in handoff["output"]["changed_files"])}
            prompt_file = "tester.md" if gate_kind == "test" else "reviewer.md"
            prompt = string.Template((repo.root / "agentflow" / "prompts" / prompt_file).read_text()).substitute(values)
            (run_dir / "prompt.md").write_text(prompt)
            (rwt / RUN_DIR / "prompt.md").write_text(prompt)
            st.update({"status": "REVIEWING", "phase": "review", "phase_n": n, "review_worktree": str(rwt),
                       "review_agent": agent.name, "gate_kind": gate_kind, "prev_status": "READY_FOR_REVIEW", "mode": agent.mode,
                       "builder_agent": st["agent"], "agent": agent.name})
            task.save(st, f"{gate_kind} {n} of {cand[:12]} by {agent.name} ({agent.mode})")
        if agent.mode == "manual":
            (repo.store / "manual" / f"{tid}.review").write_text(now())
            print(manual_instructions(tid, agent.name, rwt, f"review {n}", fresh=True))
            return
        self.launch(tid, "review", run_dir, background)

    def collect_review(self, tid: str, result: dict) -> None:
        task = Task(self.repo, tid)
        repo = self.repo
        with task.lock():
            st = task.state()
            if st["status"] != "REVIEWING":
                raise Fail(f"{tid} is {st['status']}, not REVIEWING")
            n, rwt, cand = st["phase_n"], Path(st["review_worktree"]), st["candidate_sha"]
            run_dir = task.dir / f"review-{n}"
            st["agent"] = st.pop("builder_agent")
            if result["outcome"] in ("AUTH", "INFRA", "CANCELLED", "TIMEOUT"):
                st["status"] = st.pop("prev_status")
                task.save(st, f"review {n} {result['outcome']}; candidate unchanged, review not counted")
                print(f"{tid}: review {result['outcome']}; still READY_FOR_REVIEW. See {run_dir}/stderr.log")
                return
            st["reviews"] = n
            tampered = repo.dirty(rwt)
            moved = repo.sha("HEAD", cwd=rwt) != cand
            data = self._result(rwt / RUN_DIR, run_dir) or {}
            verdict = str(data.get("verdict", "")).upper()
            notes = []
            shape_ok = (isinstance(data.get("criteria"), list) and isinstance(data.get("findings"), list)
                        and all(isinstance(c, dict) and isinstance(c.get("evidence"), str)
                                for c in data.get("criteria", []))
                        and all(isinstance(f, dict) for f in data.get("findings", [])))
            if not shape_ok:
                notes.append("malformed review report")
                verdict = "INVALID"
                data = dict(data, criteria=[], findings=[])
            elif result.get("exit_code") != 0 or result.get("outcome") != "EXITED":
                notes.append("review process did not complete successfully")
                verdict = "INVALID"
            elif data.get("task_id") != tid:
                notes.append("review report names a different or missing task")
                verdict = "INVALID"
            elif tampered or moved:
                notes.append(f"review invalid: reviewer changed the checkout ({tampered[:5]}, head moved={moved})")
                verdict = "INVALID"
            elif data.get("candidate_sha") != cand:
                notes.append(f"review invalid: reviewed {data.get('candidate_sha')} not {cand[:12]}")
                verdict = "INVALID"
            elif verdict not in ("APPROVED", "REVISE", "BLOCKED"):
                notes.append("review invalid: no parsable verdict")
                verdict = "INVALID"
            handoff = read_json(task.dir / f"attempt-{st['attempts']}" / "handoff.json")
            checks = read_json(run_dir / "test-checks.json", handoff["checks"])
            failed_checks = [c["id"] for c in checks if not c["passed"]]
            criteria = {c.get("id"): c for c in data.get("criteria", []) if isinstance(c, dict)}
            gaps = [a["id"] for a in task.spec["acceptance"]
                    if criteria.get(a["id"], {}).get("outcome") != "verified"
                    or not criteria.get(a["id"], {}).get("evidence", "").strip()]
            blocking = [f for f in data.get("findings", []) if f.get("severity") in ("critical", "major")]
            if verdict == "APPROVED" and (gaps or blocking):
                notes.append(f"APPROVED overridden: unverified criteria {gaps} or blocking findings")
                verdict = "REVISE"
            if verdict == "APPROVED" and failed_checks:
                notes.append(f"APPROVED overridden: deterministic checks failed {failed_checks}")
                verdict = "REVISE"
            if verdict == "APPROVED":
                receipt = {"kind": st.get("gate_kind", "review"), "agent": st["review_agent"],
                           "candidate_sha": cand, "review": n, "report": str(run_dir / "review.json")}
                st.setdefault("approvals", []).append(receipt)
                if self.missing_gates(task, st):
                    st["status"] = "READY_FOR_REVIEW"
                else:
                    st["status"], st["reviewed_sha"] = "ACCEPTED", cand
            elif verdict == "REVISE":
                st["status"] = "REVISE" if st["attempts"] < task.limit(st) else "BLOCKED"
                items = [f for f in data.get("findings", []) if f.get("severity") != "info"] or \
                        [{"id": "REVIEW", "severity": "major", "evidence": "; ".join(notes) or "reviewer requested changes",
                          "fix": "see review"}]
                items += [{"id": f"CHECK-{c['id']}", "severity": "major",
                           "evidence": f"`{c['cmd']}` exit {c['exit_code']}: {c['tail'][-300:]}",
                           "fix": "make this independent test check pass without weakening it"}
                          for c in checks if not c["passed"]]
                write_json(task.dir / "findings.json", {"source": f"review-{n}", "sha": cand, "items": items})
            elif verdict == "BLOCKED":
                st["status"] = "BLOCKED"
            else:
                st["status"] = "READY_FOR_REVIEW"
            record = {"schema": "agentflow.review/1", "task_id": tid, "review": n, "reviewer": st["review_agent"], "kind": st.get("gate_kind", "review"),
                      "builder": st["agent"], "mode": st["mode"], "base_sha": st["base_sha"],
                      "candidate_sha": cand, "process": result, "recorded_at": now(), "verdict": verdict,
                      "coordinator_notes": notes, "reviewer_report": data, "resulting_status": st["status"]}
            write_json(run_dir / "review.json", record)
            (run_dir / "review.md").write_text(render_review(record))
            st.pop("prev_status", None)
            task.save(st, f"review {n}: {verdict} -> {st['status']}")
        print(f"{tid}: {record['kind']} {n} by {record['reviewer']} -> {verdict}; status {st['status']}")
        for note in notes:
            print(f"  note: {note}")
        for f in data.get("findings", [])[:10]:
            print(f"  finding {f.get('id')} [{f.get('severity')}]: {str(f.get('evidence'))[:160]}")
        print(f"  review: {run_dir / 'review.md'}")

    # ---------------------------------------------------------------- integrate
    def integrate(self, wave: str, record: bool) -> None:
        repo = self.repo
        tasks = [Task(repo, tid) for tid in repo.task_ids() if Task(repo, tid).spec.get("wave") == wave]
        if not tasks:
            raise Fail(f"No tasks in wave {wave}")
        states = {t.id: t.state() for t in tasks}
        not_ready = {t: s["status"] for t, s in states.items() if s["status"] not in ("ACCEPTED", "INTEGRATED")}
        if not_ready:
            raise Fail(f"Wave {wave} not ready to integrate: {not_ready}")
        for t in tasks:
            st = states[t.id]
            if (t.spec.get("reviewers") or t.spec.get("testers")) and self.missing_gates(t, st):
                raise Fail(f"{t.id}: required review/test approvals are missing or stale")
            for receipt in st.get("approvals", []):
                report = read_json(t.dir / f"review-{receipt['review']}" / "review.json", {})
                if (report.get("verdict") != "APPROVED" or report.get("candidate_sha") != st["candidate_sha"]
                        or report.get("reviewer") != receipt["agent"] or report.get("kind") != receipt["kind"]):
                    raise Fail(f"{t.id}: approval report is missing or does not match its receipt")
            if repo.sha(st["branch"]) != st["reviewed_sha"]:
                raise Fail(f"{t.id}: task branch moved since approval")
        branch, iwt = f"integrate/{wave}", repo.wt_root / f"integrate-{wave}"
        base_ref = repo.cfg.get("git", {}).get("base", "HEAD")
        if not iwt.exists():
            if repo.git("branch", "--list", branch):
                repo.git("worktree", "add", str(iwt), branch)
            else:
                repo.git("worktree", "add", "-b", branch, str(iwt), repo.sha(base_ref))
        if repo.dirty(iwt):
            raise Fail(f"Integration worktree {iwt} is dirty; inspect it")
        out_dir = repo.store / "integration" / wave
        out_dir.mkdir(parents=True, exist_ok=True)
        merged = []
        for t in tasks:
            sha = states[t.id]["reviewed_sha"]
            if sh(["git", "merge-base", "--is-ancestor", sha, "HEAD"], cwd=iwt, check=False).returncode == 0:
                merged.append({"task": t.id, "sha": sha, "result": "already merged"})
                continue
            proc = sh(["git", *repo.identity(iwt), "merge", "--no-ff", "--no-edit", "-m",
                       f"integrate {t.id} ({sha[:12]})", sha], cwd=iwt, check=False)
            if proc.returncode:
                sh(["git", "merge", "--abort"], cwd=iwt, check=False)
                raise Fail(f"Merge conflict integrating {t.id} at {sha[:12]}; merge aborted, nothing lost.\n"
                           f"{proc.stdout[-600:]}\nResolve via the owning task (contract mismatch) and re-review.")
            merged.append({"task": t.id, "sha": sha, "result": "merged"})
        specs, seen = [], set()
        for t in tasks:
            for c in t.spec["checks"]:
                if c["cmd"] not in seen:
                    seen.add(c["cmd"])
                    specs.append(dict(c, id=f"{t.id}-{c['id']}"))
        specs += [{"id": f"integration-{i}", "cmd": c, "covers": []}
                  for i, c in enumerate(repo.cfg.get("integration", {}).get("checks", []))]
        checks = self.run_checks(specs, {}, iwt, out_dir)
        ok = all(c["passed"] for c in checks) and not repo.dirty(iwt)
        head = repo.sha("HEAD", cwd=iwt)
        report = {"schema": "agentflow.integration/1", "wave": wave, "branch": branch, "worktree": str(iwt),
                  "integrated_sha": head, "merged": merged, "checks": checks, "recorded_at": now(),
                  "decision": "COMPLETE" if ok else "NOT COMPLETE: integrated checks failed"}
        write_json(out_dir / "report.json", report)
        if ok:
            for t in tasks:
                with t.lock():
                    st = t.state()
                    if st["status"] != "INTEGRATED":
                        st["status"], st["integrated_sha"] = "INTEGRATED", head
                        t.save(st, f"integrated in {branch} at {head[:12]}")
        if ok and record and any(m["result"] == "merged" for m in merged):
            self.write_records(wave, tasks, iwt, report)
            head = repo.sha("HEAD", cwd=iwt)
        print(f"wave {wave}: {report['decision']}\n  branch {branch} at {head[:12]}  ({iwt})")
        for c in checks:
            print(f"  check {c['id']}: {'PASS' if c['passed'] else 'FAIL'} (exit {c['exit_code']})")
        if ok:
            print(f"  Not merged into your base or pushed. When satisfied:\n"
                  f"    git -C {shlex.quote(str(repo.root))} merge --ff-only {branch}")

    def write_records(self, wave: str, tasks: list[Task], iwt: Path, report: dict) -> None:
        dest = iwt / "docs" / "agentflow" / wave
        dest.mkdir(parents=True, exist_ok=True)
        for t in tasks:
            st = t.state()
            shutil.copy(t.dir / f"attempt-{st['attempts']}" / "handoff.md", dest / f"{t.id}-handoff.md")
            if st["reviews"]:
                shutil.copy(t.dir / f"review-{st['reviews']}" / "review.md", dest / f"{t.id}-review.md")
            for approval in st.get("approvals", []):
                directory = t.dir / f"review-{approval['review']}"
                label = f"{t.id}-{approval['kind']}-{approval['agent']}"
                shutil.copy(directory / "review.md", dest / f"{label}.md")
                shutil.copy(directory / "review.json", dest / f"{label}.json")
        (dest / "integration.md").write_text(render_integration(report))
        self.repo.git("add", "--", f"docs/agentflow/{wave}", cwd=iwt)
        if self.repo.git("diff", "--cached", "--name-only", cwd=iwt):
            self.repo.git(*self.repo.identity(iwt), "commit", "-q", "--no-verify", "-m",
                          f"docs: agentflow records for {wave}", cwd=iwt)

    # ---------------------------------------------------------------- housekeeping
    def status(self) -> None:
        print(f"{'TASK':8} {'WAVE':6} {'STATUS':17} {'AGENT':12} {'TRY':5} {'CANDIDATE':12} WORKTREE")
        for tid in self.repo.task_ids():
            try:
                t = Task(self.repo, tid)
            except Fail as exc:
                print(f"{tid:8} {'':6} INVALID           {exc}")
                continue
            st = t.state()
            status = st["status"]
            if status in ("BUILDING", "REVIEWING") and st.get("mode") == "cli":
                proc = read_json(phase_dir(t, st) / "process.json", {})
                if proc and not Path(f"/proc/{proc.get('pid')}").exists():
                    status += "?STALE"
            agent = st.get("agent") or t.spec["owner"]
            wt = st.get("review_worktree") if st["status"] == "REVIEWING" else st.get("worktree", "-")
            print(f"{tid:8} {t.spec['wave']:6} {status:17} {agent:12} {st['attempts']}/{t.limit(st):<3} "
                  f"{(st.get('candidate_sha') or '-')[:12]:12} {wt}")
        print(f"run slots busy: {self.slots.busy()}/{self.slots.n}   manual sessions open: "
              f"{[p.name for p in self.slots.manual()] or 'none'}")

    def stop(self, tid: str | None) -> None:
        stopped = 0
        for state_path in sorted((self.repo.store / "tasks").glob("*/state.json")):
            st = read_json(state_path)
            name = state_path.parent.name
            if (tid and name != tid) or st["status"] not in ("BUILDING", "REVIEWING") or st.get("mode") != "cli":
                continue
            sub = f"attempt-{st['phase_n']}" if st["phase"] == "build" else f"review-{st['phase_n']}"
            proc = read_json(state_path.parent / sub / "process.json", {})
            if proc.get("pgid"):
                try:
                    os.killpg(proc["pgid"], signal.SIGTERM)
                    stopped += 1
                    print(f"{name}: sent SIGTERM to process group {proc['pgid']}")
                except ProcessLookupError:
                    print(f"{name}: process already gone; run `agentflow recover {name}`")
        print(f"stopped {stopped} run(s). Manual sessions are not processes: close them in VS Code, "
              f"then `agentflow recover <task>`.")

    def recover(self, tid: str) -> None:
        task = Task(self.repo, tid)
        with task.lock():
            st = task.state()
            if st["status"] not in ("BUILDING", "REVIEWING"):
                raise Fail(f"{tid} is {st['status']}; nothing to recover")
            proc = read_json(phase_dir(task, st) / "process.json", {})
            if proc and Path(f"/proc/{proc['pid']}").exists():
                raise Fail(f"{tid}: run still alive (pid {proc['pid']}); use `agentflow stop {tid}` first")
            if st["phase"] == "review":
                st["agent"] = st.pop("builder_agent", st["agent"])
            st["status"] = st.pop("prev_status")
            (self.repo.store / "manual" / f"{tid}.{st['phase']}").unlink(missing_ok=True)
            task.save(st, f"recovered interrupted {st['phase']} #{st['phase_n']} (not counted)")
        print(f"{tid}: back to {st['status']}. Worktree changes, if any, were left in place; inspect "
              f"`git -C {shlex.quote(st['worktree'])} status`, then commit, `agentflow shelve {tid}`, or re-dispatch.")

    def shelve(self, tid: str) -> None:
        """Park uncommitted worktree changes in a git stash (reversible, nothing deleted)."""
        task = Task(self.repo, tid)
        with task.lock():
            st = task.state()
            if st["status"] in ("BUILDING", "REVIEWING"):
                raise Fail(f"{tid} is {st['status']}; stop/recover it first")
            wt = Path(st["worktree"])
            dirty = self.repo.dirty(wt)
            if not dirty:
                print(f"{tid}: worktree already clean")
                return
            label = f"agentflow shelve {tid} {now()}"
            self.repo.git("stash", "push", "--include-untracked", "-m", label, "--", *dirty, cwd=wt)
            task.save(st, f"shelved {len(dirty)} file(s) as stash '{label}'")
        print(f"{tid}: shelved {dirty}\n  restore with: git -C {shlex.quote(str(wt))} stash list   "
              f"# then: git stash pop stash@{{N}}")

    def unblock(self, tid: str, reason: str, extra: int) -> None:
        task = Task(self.repo, tid)
        with task.lock():
            st = task.state()
            if st["status"] != "BLOCKED":
                raise Fail(f"{tid} is {st['status']}, not BLOCKED")
            st["status"] = "REVISE"
            if st["attempts"] >= task.limit(st):
                st["extra_attempts"] = int(st.get("extra_attempts", 0)) + extra
            st["infra_failures"] = 0
            task.save(st, f"UNBLOCKED by human (+{extra} attempt): {reason}")
        print(f"{tid}: REVISE; budget now {st['attempts']}/{task.limit(st)} attempts. Reason recorded.")

    def amend_task(self, tid: str, reason: str) -> None:
        """Pin a committed acceptance clarification and re-review the existing candidate."""
        repo, task = self.repo, Task(self.repo, tid)
        with task.lock():
            st = task.state()
            if st["status"] not in ("BLOCKED", "READY_FOR_REVIEW") or not st.get("candidate_sha"):
                raise Fail("Acceptance amendment requires a blocked/reviewable frozen candidate")
            if repo.git("branch", "--show-current") != "Dev":
                raise Fail("Commit the acceptance clarification on Dev")
            if repo.git("status", "--porcelain", "--", task.rel):
                raise Fail("Commit the amended task definition before pinning it")
            definition_commit = repo.sha("Dev")
            blob = repo.git("rev-parse", f"{definition_commit}:{task.rel}")
            old = tomllib.loads(repo.git("cat-file", "blob", st["task_blob"]))
            new = task.spec
            if blob == st["task_blob"]:
                raise Fail("Task definition has not changed")
            if ({k: v for k, v in old.items() if k != "acceptance"}
                    != {k: v for k, v in new.items() if k != "acceptance"}
                    or [a["id"] for a in old["acceptance"]] != [a["id"] for a in new["acceptance"]]):
                raise Fail("Only acceptance text may be clarified; writable scope, checks and roles must stay fixed")
            if repo.sha(st["branch"]) != st["candidate_sha"] or repo.dirty(Path(st["worktree"])):
                raise Fail("Candidate moved or has uncommitted edits; cannot amend its review contract")
            directory = task.dir / f"attempt-{st['attempts']}"
            handoff = read_json(directory / "handoff.json")
            revision = len(st.get("amendments", [])) + 1
            check_directory = task.dir / f"amendment-{revision}-checks"
            check_directory.mkdir(exist_ok=True)
            checks = self.run_checks(new["checks"], st, Path(st["worktree"]), check_directory)
            if not all(c["passed"] for c in checks) or repo.dirty(Path(st["worktree"])):
                raise Fail("Existing candidate no longer passes the unchanged checks")
            write_json(task.dir / f"amendment-{revision}.json", {
                "reason": reason, "at": now(), "candidate_sha": st["candidate_sha"],
                "old_task_blob": st["task_blob"], "new_task_blob": blob,
                "definition_commit": definition_commit, "old_acceptance": old["acceptance"],
                "new_acceptance": new["acceptance"], "invalidated_approvals": st.get("approvals", [])})
            write_json(directory / f"handoff-before-amendment-{revision}.json", handoff)
            handoff["inputs"]["task_file"].update(blob=blob, definition_commit=definition_commit)
            handoff.update(acceptance=new["acceptance"], checks=checks, status="READY_FOR_REVIEW",
                           next_action=f"agentflow review {tid}")
            write_json(directory / "handoff.json", handoff)
            (directory / "handoff.md").write_text(render_handoff(handoff))
            st.setdefault("amendments", []).append({"revision": revision, "reason": reason,
                                                    "definition_commit": definition_commit})
            st.update(task_blob=blob, task_definition_commit=definition_commit, approvals=[],
                      reviewed_sha=None, status="READY_FOR_REVIEW")
            task.save(st, f"Acceptance clarification {revision}: {reason}; all prior approvals invalidated")
        print(f"{tid}: READY_FOR_REVIEW; unchanged candidate {st['candidate_sha'][:12]}, all gates required again")

    def refresh_evidence(self, tid: str, reason: str, restore_attempts: int = 0) -> None:
        task, repo = Task(self.repo, tid), self.repo
        with task.lock():
            st = task.state()
            candidate = st.get("candidate_sha")
            if st["status"] not in ("BLOCKED", "REVISE", "READY_FOR_REVIEW") or not candidate:
                raise Fail("Evidence refresh requires an existing, inactive candidate")
            cwd = Path(st["worktree"])
            if repo.sha("HEAD", cwd=cwd) != candidate or repo.dirty(cwd):
                raise Fail("Candidate moved or has uncommitted edits")
            original = None
            for n in range(st["attempts"], 0, -1):
                handoff = read_json(task.dir / f"attempt-{n}/handoff.json", {})
                if handoff.get("output", {}).get("candidate_sha") == candidate:
                    original = handoff
                    break
            if not original:
                raise Fail("No original candidate handoff exists")
            directory = task.dir / f"evidence-refresh-{len(st.get('evidence_refreshes', [])) + 1}"
            directory.mkdir(exist_ok=True)
            checks = self.candidate_checks(task, st, cwd, directory)
            if not all(c["passed"] for c in checks) or repo.dirty(cwd):
                raise Fail("Refreshed checks failed; approval remains blocked")
            latest = task.dir / f"attempt-{st['attempts']}"
            write_json(directory / "previous-handoff.json", read_json(latest / "handoff.json"))
            write_json(directory / "refresh.json", {"reason": reason, "candidate_sha": candidate,
                                                    "restored_attempts": restore_attempts, "checks": checks})
            original.update(attempt=st["attempts"], acceptance=task.spec["acceptance"], checks=checks,
                            findings=[], blockers=[], status="READY_FOR_REVIEW",
                            next_action=f"agentflow review {tid}", evidence_refresh=reason)
            original["inputs"]["task_file"].update(blob=st["task_blob"],
                                                   definition_commit=st.get("task_definition_commit", st["base_sha"]))
            write_json(latest / "handoff.json", original)
            (latest / "handoff.md").write_text(render_handoff(original))
            st.setdefault("evidence_refreshes", []).append({"reason": reason, "directory": str(directory)})
            st.update(approvals=[], reviewed_sha=None, status="READY_FOR_REVIEW")
            st["extra_attempts"] = st.get("extra_attempts", 0) + restore_attempts
            task.save(st, f"Coordinator evidence refreshed: {reason}; approvals cleared; restored {restore_attempts} attempts")
        print(f"{tid}: READY_FOR_REVIEW; exact candidate retained, baseline evidence attached, all gates required")

    def prompt(self, tid: str) -> None:
        task = Task(self.repo, tid)
        st = task.state()
        if st["status"] not in ("BUILDING", "REVIEWING"):
            raise Fail(f"{tid} is {st['status']}; no active prompt")
        sys.stdout.write((phase_dir(task, st) / "prompt.md").read_text())


def manual_instructions(tid: str, agent: str, wt: Path, what: str, fresh: bool) -> str:
    q = shlex.quote(str(wt))
    return (f"{tid}: {what} is a MANUAL run for {agent}{' (start a NEW conversation)' if fresh else ''}.\n"
            f"  1. code -n {q}\n"
            f"  2. In the {agent} panel of that window, send:\n"
            f"       Read {RUN_DIR}/prompt.md in this workspace and carry it out exactly.\n"
            f"     If the agent cannot read that file (ignored-file setting), paste the prompt instead:\n"
            f"       agentflow prompt {tid} | wl-copy\n"
            f"  3. When it has finished:  agentflow collect {tid}\n"
            f"     If it could not write {RUN_DIR}/result.json, copy its final JSON reply and run:\n"
            f"       wl-paste | agentflow collect {tid} --report -")


# --------------------------------------------------------------------------- rendering
def _li(xs) -> str:
    return "\n".join(f"- {x}" for x in xs) or "- none"


def render_handoff(h: dict) -> str:
    rows = "\n".join(f"| {c['id']} | `{c['cmd']}` | {', '.join(c['covers']) or '-'} | {c['exit_code']} | "
                     f"{'PASS' if c['passed'] else 'FAIL'} |" for c in h["checks"]) or "| - | not run | - | - | - |"
    rep = h.get("agent_report") or {}
    claimed = "\n".join(f"- `{c.get('command')}` → exit {c.get('exit_code')} {c.get('notes', '')}"
                        for c in rep.get("checks_run", [])) or "- none reported"
    return f"""# Handoff {h['task_id']} — attempt {h['attempt']}/{h['max_attempts']} — {h['status']}

**Objective:** {h['objective']}
**Agent:** {h['agent']} ({h['mode']}) · process: {h['process'].get('outcome')} exit {h['process'].get('exit_code')}
**Base:** `{h['inputs']['base_sha']}` · **Task file:** `{h['inputs']['task_file']['path']}` @ blob `{h['inputs']['task_file']['blob'][:12]}`
**Candidate:** `{h['output']['candidate_sha']}` on `{h['output']['branch']}`

## Inputs (pinned at base)
{_li(f"`{a['path']}` blob `{a['blob'][:12]}`" for a in h['inputs']['artifacts'])}

## Allowed change surface
{_li(f"`{p}`" for p in h['allowed_paths'])}

## Dependencies
{_li(h['depends_on'])}

## Acceptance criteria
{_li(f"{a['id']}: {a['text']}" for a in h['acceptance'])}

## Changed files
{_li(f"`{f}`" for f in h['output']['changed_files'])}

## Checks executed by agentflow (authoritative)
| ID | Command | Covers | Exit | Result |
|---|---|---|---|---|
{rows}

## Checks the agent says it ran (claims, not evidence)
{claimed}

## Agent summary
{rep.get('summary', '(no parsable agent report)')}

## Unverified
{_li(h['unverified'])}

## Blockers
{_li(h['blockers'])}

## Next action
{h['next_action']}
"""


def render_review(r: dict) -> str:
    rep = r.get("reviewer_report") or {}
    crit = "\n".join(f"| {c.get('id')} | {c.get('outcome')} | {c.get('evidence')} |"
                     for c in rep.get("criteria", [])) or "| - | - | - |"
    finds = "\n".join(f"| {f.get('id')} | {f.get('severity')} | {f.get('location')} | {f.get('evidence')} | {f.get('fix')} |"
                      for f in rep.get("findings", [])) or "| - | - | - | none | - |"
    return f"""# Review {r['task_id']} #{r['review']} — {r['verdict']}

**Reviewer:** {r['reviewer']} ({r['mode']}) · **Builder:** {r['builder']}
**Base:** `{r['base_sha']}` · **Candidate inspected:** `{r['candidate_sha']}`
**Resulting status:** {r['resulting_status']}

## Coordinator notes
{_li(r['coordinator_notes'])}

## Criterion outcomes
| Criterion | Outcome | Evidence |
|---|---|---|
{crit}

## Findings
| ID | Severity | Location | Evidence | Proposed fix |
|---|---|---|---|---|
{finds}

## Coverage / limitations
{rep.get('coverage', '-')}
{_li(rep.get('limitations', []))}
"""


def render_integration(r: dict) -> str:
    rows = "\n".join(f"| {c['id']} | `{c['cmd']}` | {c['exit_code']} | {'PASS' if c['passed'] else 'FAIL'} |"
                     for c in r["checks"])
    merged = "\n".join(f"- {m['task']} `{m['sha'][:12]}` — {m['result']}" for m in r["merged"])
    return f"""# Integration {r['wave']} — {r['decision']}

Branch `{r['branch']}` at `{r['integrated_sha']}` · recorded {r['recorded_at']}

## Merged candidates (reviewed SHAs)
{merged}

## Checks on the integrated tree
| ID | Command | Exit | Result |
|---|---|---|---|
{rows}
"""


# --------------------------------------------------------------------------- doctor
def _version(cmd: list[str]) -> str | None:
    if not shutil.which(cmd[0]):
        return None
    try:
        p = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
    except (subprocess.TimeoutExpired, OSError):
        return "timeout"
    text = (p.stdout or p.stderr).strip()
    return text.splitlines()[0] if text else "?"


def _help_text(cmd: list[str]) -> str:
    try:
        p = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
        return p.stdout + p.stderr
    except (subprocess.TimeoutExpired, OSError):
        return ""


def doctor(repo: Repo | None, probe: str | None) -> None:
    rows: list[tuple[str, str, str]] = []
    for label, cmd in (("git", ["git", "--version"]), ("python3", ["python3", "--version"]),
                       ("VS Code CLI (code)", ["code", "--version"]), ("codex CLI", ["codex", "--version"]),
                       ("claude CLI", ["claude", "--version"]), ("agy (Antigravity CLI)", ["agy", "--version"]),
                       ("antigravity (desktop app)", ["antigravity", "--version"]),
                       ("script (pty wrapper)", ["script", "--version"]), ("wl-copy", ["wl-copy", "--version"])):
        v = _version(cmd)
        rows.append(("verified" if v else "missing", label, v or "not on PATH"))
    local_agy = Path.home() / ".local" / "bin" / "agy"
    if not shutil.which("agy") and local_agy.exists():
        rows.append(("uncertain", "agy (Antigravity CLI)", f"found at {local_agy} but ~/.local/bin is not on PATH"))
    if shutil.which("code"):
        exts = subprocess.run(["code", "--list-extensions", "--show-versions"], text=True,
                              capture_output=True, timeout=60).stdout.splitlines()
        for needle, label in (("anthropic.claude-code", "Claude Code VS Code extension"),
                              ("openai.chatgpt", "Codex VS Code extension"),
                              ("antigravity", "Antigravity extension(s)")):
            hits = [e for e in exts if needle in e.lower()]
            rows.append(("verified" if hits else "missing", label, ", ".join(hits) or "not listed by `code`"))
        if any("antigravity-for-copilot" in e.lower() for e in exts):
            rows.append(("uncertain", "Antigravity Model Bridge", "unofficial model provider for Copilot, NOT an agent"))
    for label, cmd, parse in (("codex auth", ["codex", "login", "status"], False),
                              ("claude auth", ["claude", "auth", "status"], True)):
        if not shutil.which(cmd[0]):
            continue
        p = subprocess.run(cmd, text=True, capture_output=True, timeout=60)
        detail = f"exit {p.returncode}"
        if parse:
            try:
                j = json.loads(p.stdout)
                detail += f", loggedIn={j.get('loggedIn')}, method={j.get('authMethod')}"
            except json.JSONDecodeError:
                pass
        rows.append(("verified" if p.returncode == 0 else "missing", label, detail))
    if shutil.which("agy"):
        rows.append(("uncertain", "agy auth/headless", "no documented status command; use --probe antigravity"))
    if shutil.which("systemd-run"):
        p = subprocess.run(["systemd-run", "--user", "--scope", "--quiet", "-p", "MemoryMax=256M", "true"],
                           text=True, capture_output=True, timeout=30)
        rows.append(("verified" if p.returncode == 0 else "uncertain", "systemd-run --user scope (memory cap)",
                     "works" if p.returncode == 0 else f"exit {p.returncode}: {p.stderr.strip()[:80]}"))
    mem = {l.split(":")[0]: int(l.split()[1]) // 1024 for l in Path("/proc/meminfo").read_text().splitlines()
           if l.split(":")[0] in ("MemTotal", "MemAvailable")}
    rows.append(("verified", "memory", f"{mem.get('MemAvailable')} MiB available of {mem.get('MemTotal')} MiB"))
    if repo:
        dirty = repo.dirty(repo.root)
        rows.append(("verified" if not dirty else "uncertain", "repo baseline",
                     f"{repo.root} {'clean' if not dirty else f'DIRTY ({len(dirty)} files)'}"))
        for name, conf in repo.cfg.get("agents", {}).items():
            mode = conf.get("mode")
            rows.append(("uncertain" if mode == "cli" else "verified", f"agent {name}",
                         f"mode={mode}" + (" (unproven until --probe passes)" if mode == "cli" else "")))
            help_cmd = conf.get("help")
            exe = (conf.get("build") or ["?"])[0]
            if help_cmd and shutil.which(exe):
                text = _help_text(help_cmd)
                flags = sorted({t for ph in ("build", "review", "test", "plan") for t in conf.get(ph, [])
                                if re.fullmatch(r"--?[A-Za-z][\w-]*", t)})
                missing = [f for f in flags if not re.search(rf"(?<![\w-]){re.escape(f)}(?![\w-])", text)]
                rows.append(("missing" if missing else "verified", f"  {name} flags vs `{' '.join(help_cmd)}`",
                             f"not in help: {missing}" if missing else f"all {len(flags)} flags present"))
    width = max(len(r[1]) for r in rows)
    for status, label, detail in rows:
        print(f"{status:9}  {label:{width}}  {detail}")
    if probe:
        run_probe(repo, probe)


def run_probe(repo: Repo | None, name: str) -> None:
    if not repo:
        raise Fail("--probe needs a repository with agentflow/config.toml")
    agent = Agent(repo, name)
    if agent.mode != "cli":
        raise Fail(f"{name} is {agent.mode}; set mode=\"cli\" in config to probe it")
    agent.preflight()
    tmp = repo.store / "probe" / f"{name}-{int(time.time())}"
    tmp.mkdir(parents=True)
    schema = repo.root / "agentflow" / "schemas" / "probe.schema.json"
    text = 'Do not use tools. Reply with only this JSON: {"probe": "AGENTFLOW_OK"}'
    values = {"cwd": str(repo.root), "last_message": str(tmp / "last_message.txt"), "schema_file": str(schema),
              "schema_json": schema.read_text(), "port": "0", "prompt": text}
    cmd = agent.command("review", values, {"allowed_tools": []})
    print(f"\nPROBE {name}: one real model call (uses quota). Read-only review template, 180 s timeout.")
    res = run_process(cmd, repo.root, text if agent.conf.get("stdin", True) else "", tmp, 180, dict(os.environ))
    data = None
    for src in ("last_message.txt", "stdout.log"):
        if (tmp / src).exists():
            data = extract_json((tmp / src).read_text(errors="replace"))
            if data:
                break
    ok = res["outcome"] == "EXITED" and res["exit_code"] == 0 and (data or {}).get("probe") == "AGENTFLOW_OK"
    print(f"PROBE {name}: {'PASS' if ok else 'FAIL'}  outcome={res['outcome']} exit={res['exit_code']} "
          f"duration={res.get('duration_s')}s parsed={bool(data)}  logs: {tmp}")
    if not ok:
        raise Fail(f"Model probe failed for {name}; see {tmp}")


# --------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="agentflow", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("doctor", help="read-only inventory (verified/missing/uncertain)")
    p.add_argument("--probe", metavar="AGENT", help="ALSO make one real, quota-using headless call to AGENT")
    sub.add_parser("init", help="create the shared run store and git-exclude .agentflow-run/")
    sub.add_parser("status", help="task table, run slots, stale runs")
    for name, hlp in (("start", "create the task's branch+worktree from its pinned base"),
                      ("recover", "reset an interrupted run (not counted against the budget)"),
                      ("shelve", "park uncommitted worktree changes in a git stash (reversible)"),
                      ("prompt", "print the active prompt (for pasting into a manual agent)"),
                      ("open", "open the task's active worktree in a new VS Code window")):
        sub.add_parser(name, help=hlp).add_argument("task")
    p = sub.add_parser("collect", help="collect a MANUAL build/review result")
    p.add_argument("task")
    p.add_argument("--report", metavar="FILE|-", help="agent's final JSON reply, if it could not write result.json")
    for name in ("dispatch", "review", "test"):
        p = sub.add_parser(name, help=("run the builder" if name == "dispatch" else "run an independent reviewer"))
        p.add_argument("task")
        p.add_argument("--agent", help="override the agent named in the task file")
        p.add_argument("--bg", action="store_true", help="run detached; check with `status`")
    p = sub.add_parser("integrate", help="merge accepted reviewed SHAs of a wave and run integrated checks")
    p.add_argument("wave")
    p.add_argument("--no-record", action="store_true", help="do not commit docs/agentflow/<wave>/ records")
    p = sub.add_parser("stop", help="SIGTERM running CLI agent process groups")
    p.add_argument("task", nargs="?")
    p = sub.add_parser("unblock", help="human override: grant extra attempts with a recorded reason")
    p.add_argument("task")
    p.add_argument("--reason", required=True)
    p.add_argument("--extra-attempts", type=int, default=1, choices=(1, 2))
    p = sub.add_parser("amend-task", help="pin committed acceptance clarification and repeat all gates")
    p.add_argument("task")
    p.add_argument("--reason", required=True)
    p = sub.add_parser("refresh-evidence", help="rerun candidate/baseline checks without unnecessary code repair")
    p.add_argument("task")
    p.add_argument("--reason", required=True)
    p.add_argument("--restore-attempts", type=int, default=0, choices=(0, 1, 2))
    p = sub.add_parser("_supervise")
    p.add_argument("task")
    p.add_argument("phase", choices=("build", "review"))
    args = ap.parse_args(argv)
    try:
        if args.cmd == "doctor":
            try:
                repo = Repo(Path.cwd())
            except Fail:
                repo = None
            doctor(repo, args.probe)
            return 0
        repo = Repo(Path.cwd())
        repo.ensure_store()
        flow = Flow(repo)
        if args.cmd == "init":
            print(f"store: {repo.store}\nworktrees: {repo.wt_root}\nexcluded: {RUN_DIR}/ (info/exclude)")
        elif args.cmd == "status":
            flow.status()
        elif args.cmd == "start":
            flow.start(args.task)
        elif args.cmd == "dispatch":
            flow.dispatch(args.task, args.agent, args.bg)
        elif args.cmd in ("review", "test"):
            flow.review(args.task, args.agent, args.bg, gate_kind=args.cmd)
        elif args.cmd == "collect":
            flow.collect(args.task, args.report)
        elif args.cmd == "integrate":
            flow.integrate(args.wave, not args.no_record)
        elif args.cmd == "stop":
            flow.stop(args.task)
        elif args.cmd == "recover":
            flow.recover(args.task)
        elif args.cmd == "shelve":
            flow.shelve(args.task)
        elif args.cmd == "unblock":
            flow.unblock(args.task, args.reason, args.extra_attempts)
        elif args.cmd == "amend-task":
            flow.amend_task(args.task, args.reason)
        elif args.cmd == "refresh-evidence":
            flow.refresh_evidence(args.task, args.reason, args.restore_attempts)
        elif args.cmd == "prompt":
            flow.prompt(args.task)
        elif args.cmd == "open":
            st = Task(repo, args.task).state()
            wt = st.get("review_worktree") if st["status"] == "REVIEWING" else st.get("worktree")
            if not wt:
                raise Fail(f"{args.task} has no worktree yet; run start first")
            if not shutil.which("code"):
                raise Fail(f"`code` not on PATH; open {wt} manually")
            subprocess.Popen(["code", "-n", wt], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print(f"opened {wt}")
        elif args.cmd == "_supervise":
            flow.supervise(args.task, args.phase)
        return 0
    except Fail as exc:
        print(f"agentflow: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
