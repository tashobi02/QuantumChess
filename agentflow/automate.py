#!/usr/bin/env python3
"""Unattended, resumable cleanup planning and task execution on Dev."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from agentflow import Agent, Fail, Flow, Repo, Task, read_json, run_process, write_json

MANAGED = [".gitignore", "AGENTS.md", "CLAUDE.md", "DESIGN.md", "agentflow", "docs",
           "tests/conftest.py", ".vscode/tasks.json"]
PROTECTED = {"tests/conftest.py"}


def literal(value) -> str:
    """JSON string/list notation is also valid TOML for these fields."""
    return json.dumps(value, ensure_ascii=False)


def plan_digest(plan: dict) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


def validate_plan(plan: dict, tracked: set[str], max_tasks: int) -> None:
    """Constrain model proposals before they become runnable task definitions."""
    if not isinstance(plan, dict) or not isinstance(plan.get("tasks"), list):
        raise Fail("Planner did not return a task list")
    if not isinstance(plan.get("inventory"), list) or not plan["inventory"]:
        raise Fail("Planner must provide an inventory, including when no safe deletion exists")
    if len(plan["tasks"]) > max_tasks:
        raise Fail(f"Planner exceeded max_tasks={max_tasks}")
    used: set[str] = set()
    for task in plan["tasks"]:
        if task.get("risk") != "low" or task.get("classification") != "REMOVE":
            raise Fail("Only evidence-backed low-risk REMOVE tasks may execute automatically")
        for key in ("objective", "evidence", "retained_behavior"):
            if not isinstance(task.get(key), str) or not task[key].strip():
                raise Fail(f"Task is missing {key}")
        paths = task.get("allowed_paths")
        if not isinstance(paths, list) or not paths or len(paths) != len(set(paths)):
            raise Fail("Task must have distinct exact writable paths")
        targets = task.get("removal_targets")
        if not isinstance(targets, list) or not targets:
            raise Fail("Task must name removal targets")
        if (not set(targets) <= set(paths) or not set(targets) <= tracked
                or any(p.startswith("tests/") for p in targets)):
            raise Fail("Removal targets must be existing tracked files within the writable surface")
        acceptance = task.get("acceptance")
        if not isinstance(acceptance, list) or not acceptance or any(
                not isinstance(a, str) or not a.strip() for a in acceptance):
            raise Fail("Task needs explicit acceptance criteria")
        for path in paths:
            if not isinstance(path, str):
                raise Fail("Writable paths must be strings")
            posix = PurePosixPath(path)
            if (posix.is_absolute() or ".." in posix.parts or "\\" in path
                    or any(c in path for c in "*?[]\n\r\0") or path in PROTECTED):
                raise Fail(f"Unsafe writable path: {path!r}")
            if not (path == "main.py" or posix.parts[0] in ("backend", "frontend", "tests")):
                raise Fail(f"Cleanup surface excludes {path}")
            if not path.endswith(".py"):
                raise Fail(f"Automatic cleanup is restricted to Python files: {path}")
            if path not in tracked and not (path.startswith("tests/test_") and path.endswith(".py")):
                raise Fail(f"Only new test modules may be added: {path}")
            if path in used:
                raise Fail(f"Tasks overlap at {path}; split into separate planning runs")
            used.add(path)


def task_toml(tid: str, wave: str, proposal: dict, owner: str, cfg: dict) -> str:
    values = dict(id=tid, wave=wave,
                  objective=(proposal["objective"] + "\nRemoval evidence: " + proposal["evidence"]
                             + "\nRetain: " + proposal["retained_behavior"]
                             + "\nAdd characterization coverage before removing behavior where needed. "
                             "Do not delete or weaken tests, retire working features, or change game rules."),
                  owner=owner, reviewer=cfg["reviewers"][0], reviewers=cfg["reviewers"],
                  testers=cfg["testers"], base="Dev", depends_on=[],
                  inputs=["AGENTS.md", "docs/brief.md", "docs/non-goals.md", "docs/QUALITY_GATES.md"],
                  allowed_paths=proposal["allowed_paths"], outputs=proposal["allowed_paths"])
    text = "\n".join(f"{key} = {literal(value)}" for key, value in values.items())
    # A fresh Codex session corroborates its own implementation; Opus is always required too.
    text += "\nallow_same_tool_review = true\n"
    for i, criterion in enumerate(proposal["acceptance"], 1):
        text += f"\n[[acceptance]]\nid = \"AC{i}\"\ntext = {literal(criterion)}\n"
    for i, command in enumerate(cfg["checks"], 1):
        # Passing tests alone cannot prove dead-code removal; reviewers verify criteria.
        text += f"\n[[checks]]\nid = \"gate{i}\"\ncmd = {literal(command)}\ncovers = []\n"
    return text


class Automation:
    def __init__(self, repo: Repo, run_id: str):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", run_id):
            raise Fail("Run ID must contain 1–40 letters, digits, underscores or hyphens")
        self.repo, self.run_id = repo, run_id
        self.flow = Flow(repo)
        self.cfg = repo.cfg.get("automation", {})
        for key in ("planner", "plan_reviewer", "implementers", "reviewers", "testers", "checks"):
            if not self.cfg.get(key):
                raise Fail(f"Missing automation.{key}")
        self.directory = repo.store / "automation" / run_id
        self.directory.mkdir(parents=True, exist_ok=True)
        self.state_path = self.directory / "state.json"
        self.state = read_json(self.state_path, {"run_id": run_id, "status": "NEW", "calls": 0})

    def save(self, status: str, **values):
        if status != "BLOCKED" and "error" not in values:
            self.state.pop("error", None)
        self.state.update(status=status, **values)
        write_json(self.state_path, self.state)
        print(f"automation {self.run_id}: {status}", flush=True)

    def budget(self):
        if self.state["calls"] >= int(self.cfg.get("max_model_calls", 40)):
            raise Fail("Model-call budget exhausted; evidence and resumable state are retained")
        self.state["calls"] += 1
        write_json(self.state_path, self.state)

    def commit_paths(self, paths: list[str], message: str):
        if self.repo.git("branch", "--show-current") != "Dev":
            raise Fail("Primary checkout must be on Dev")
        if self.repo.git("diff", "--cached", "--name-only"):
            raise Fail("Existing staged changes must be committed or unstaged before automation")
        self.repo.git("add", "--", *paths)
        if self.repo.git("diff", "--cached", "--name-only"):
            self.repo.git(*self.repo.identity(self.repo.root), "commit", "-q", "-m", message)

    def role(self, name: str, phase: str, cwd: Path, prompt: str, schema: Path, label: str) -> dict:
        self.budget()
        agent = Agent(self.repo, name)
        if agent.mode != "cli":
            raise Fail(f"Unattended role {name} requires CLI mode")
        agent.preflight()
        self.flow.slots.check_capacity()
        run_dir = self.directory / f"{label}-{self.state['calls']}"
        run_dir.mkdir()
        (run_dir / "prompt.md").write_text(prompt)
        values = {"cwd": str(cwd), "last_message": str(run_dir / "last_message.txt"),
                  "schema_file": str(schema), "schema_json": schema.read_text(), "prompt": prompt, "port": ""}
        command = agent.command(phase, values, {"allowed_tools": []})
        write_json(run_dir / "command.json", {"argv": [a if len(a) < 300 else "<schema>" for a in command]})
        print(f"{label}: {name} ({agent.conf.get('model', 'scripted')})", flush=True)
        with self.flow.slots.acquire():
            result = run_process(command, cwd, prompt, run_dir,
                                 int(60 * self.cfg.get("plan_timeout_min", 30)), dict(os.environ))
        write_json(run_dir / "process_result.json", result)
        dirty = self.repo.dirty(cwd)
        head = self.repo.sha("HEAD", cwd=cwd)
        write_json(run_dir / "checkout-integrity.json", {"dirty": dirty, "head": head})
        if dirty or head != self.state["base_sha"]:
            raise Fail(f"Read-only {label} changed the planning checkout: files={dirty}, HEAD={head}")
        if result["outcome"] != "EXITED" or result["exit_code"] != 0:
            raise Fail(f"{label}: {result['outcome']} exit={result['exit_code']}; logs: {run_dir}")
        data = self.flow._result(cwd / ".agentflow-unused", run_dir)
        if not isinstance(data, dict):
            raise Fail(f"{label}: missing structured result; logs: {run_dir}")
        return data

    def plan_review_prompt(self) -> str:
        return ("Independently audit the cleanup proposal in .agentflow-run/context/plan.json. "
                "Inspect actual callers, runtime entry points, database and GUI use before trusting "
                "the planner. No source edits; use read-only inspection tools/commands. Approve only if every executable "
                "task is low risk, genuinely unused, preserves working features and has meaningful "
                "acceptance criteria. Ambiguous removals require REVISE or BLOCKED. "
                "Return a review-schema report with task_id PLAN, candidate_sha "
                + self.state["base_sha"] + ", and criterion AC1: every proposed task is safe and "
                "evidence-backed, or no safe tasks remain. Reference exact source locations.")

    def approved_plan_report(self, report: dict) -> bool:
        return (report.get("task_id") == "PLAN" and report.get("candidate_sha") == self.state["base_sha"]
                and report.get("verdict") == "APPROVED"
                and any(c.get("id") == "AC1" and c.get("outcome") == "verified"
                        and c.get("evidence", "").strip() for c in report.get("criteria", []))
                and not any(f.get("severity") in ("major", "critical") for f in report.get("findings", [])))

    def recover_plan_review(self):
        """Recover an approved report blocked solely by generated Serena metadata.

        This is deliberately explicit and limited to the old false-positive error.
        It cannot recover a rejected review, source edit, failed CLI or changed plan.
        """
        if self.state.get("error") != "Read-only plan-review changed the planning checkout":
            raise Fail("This recovery applies only to the legacy generated-metadata blocker")
        snapshot = self.repo.wt_root / f"plan-{self.run_id}"
        if self.repo.dirty(snapshot) or self.repo.sha("HEAD", cwd=snapshot) != self.state["base_sha"]:
            raise Fail("Planning source is dirty or HEAD moved; saved approval cannot be recovered")
        plan = read_json(self.directory / "plan.json")
        validate_plan(plan, set(self.repo.git("ls-files", cwd=snapshot).splitlines()), self.cfg["max_tasks"])
        if read_json(snapshot / ".agentflow-run/context/plan.json") != plan:
            raise Fail("Plan differs from the exact context the reviewer inspected")
        runs = sorted(self.directory.glob("plan-review-*"), key=lambda p: int(p.name.rsplit("-", 1)[1]),
                      reverse=True)
        if not runs:
            raise Fail("No saved plan review exists")
        run_dir = runs[0]
        result = read_json(run_dir / "process_result.json", {})
        if result.get("outcome") != "EXITED" or result.get("exit_code") != 0:
            raise Fail("Saved reviewer process did not succeed")
        if (run_dir / "prompt.md").read_text() != self.plan_review_prompt():
            raise Fail("Saved reviewer prompt differs from the expected plan audit")
        # Check the actual saved argv against the configured, pinned read-only role.
        schema = self.repo.root / "agentflow/schemas/review.schema.json"
        values = {"cwd": str(snapshot), "last_message": str(run_dir / "last_message.txt"),
                  "schema_file": str(schema), "schema_json": schema.read_text(),
                  "prompt": self.plan_review_prompt(), "port": ""}
        command = Agent(self.repo, self.cfg["plan_reviewer"]).command("plan", values, {"allowed_tools": []})
        expected = [a if len(a) < 300 else "<schema>" for a in command]
        if read_json(run_dir / "command.json", {}).get("argv") != expected:
            raise Fail("Saved reviewer command differs from the configured pinned role")
        report = self.flow._result(snapshot / ".agentflow-unused", run_dir) or {}
        if not self.approved_plan_report(report):
            raise Fail("Saved report does not approve this exact plan baseline")
        report["plan_digest"] = plan_digest(plan)
        report["recovered_from"] = str(run_dir)
        write_json(self.directory / "plan-review.json", report)
        self.state.pop("error", None)
        self.save("PLANNED", recovery="Recovered successful approval after excluding untracked Serena metadata")

    def plan(self, goal_file: Path):
        if "base_sha" not in self.state:
            self.save("PLANNING", base_sha=self.repo.sha("Dev"), goal=goal_file.read_text())
        snapshot = self.repo.wt_root / f"plan-{self.run_id}"
        if not snapshot.exists():
            self.repo.git("worktree", "add", "--detach", str(snapshot), self.state["base_sha"])
        context = snapshot / ".agentflow-run" / "context"
        context.mkdir(parents=True, exist_ok=True)
        schema = self.repo.root / "agentflow/schemas/plan.schema.json"
        plan_file = self.directory / "plan.json"
        if not plan_file.exists():
            prompt = (self.repo.root / "agentflow/prompts/planner.md").read_text()
            prompt += (f"\nRun: {self.run_id}\nBase commit: {self.state['base_sha']}\n"
                       f"Maximum executable tasks: {self.cfg['max_tasks']}\nGoal:\n{self.state['goal']}\n")
            self.state["plan_attempts"] = self.state.get("plan_attempts", 0) + 1
            write_json(self.state_path, self.state)
            previous = read_json(self.directory / "plan-findings.json")
            if previous:
                prompt += "\nRepair the independent plan review findings:\n" + json.dumps(previous, indent=2)
            plan = self.role(self.cfg["planner"], "plan", snapshot, prompt, schema, "planner")
            validate_plan(plan, set(self.repo.git("ls-files", cwd=snapshot).splitlines()), self.cfg["max_tasks"])
            write_json(plan_file, plan)
        plan = read_json(plan_file)
        validate_plan(plan, set(self.repo.git("ls-files", cwd=snapshot).splitlines()), self.cfg["max_tasks"])
        write_json(context / "plan.json", plan)
        if not (self.directory / "plan-review.json").exists():
            prompt = self.plan_review_prompt()
            report = self.role(self.cfg["plan_reviewer"], "plan", snapshot, prompt,
                               self.repo.root / "agentflow/schemas/review.schema.json", "plan-review")
            if not self.approved_plan_report(report):
                write_json(self.directory / "plan-findings.json", report)
                if (report.get("verdict") == "REVISE" and self.state.get("plan_attempts", 0)
                        <= int(self.repo.limits.get("max_repair_attempts", 2))):
                    attempt = self.state["plan_attempts"]
                    plan_file.rename(self.directory / f"plan-rejected-{attempt}.json")
                    write_json(self.directory / f"plan-review-rejected-{attempt}.json", report)
                    print("Plan revision requested; returning findings to Opus", flush=True)
                    return self.plan(goal_file)
                raise Fail("Plan not approved; no deletion tasks were created. Inspect plan-findings.json")
            report["plan_digest"] = plan_digest(plan)
            write_json(self.directory / "plan-review.json", report)
        self.save("PLANNED")

    def materialize(self):
        plan = read_json(self.directory / "plan.json")
        approval = read_json(self.directory / "plan-review.json", {})
        if approval.get("plan_digest") != plan_digest(plan):
            raise Fail("Plan changed after review; start a fresh planning run")
        wave = f"cleanup-{self.run_id}"
        ids, paths = [], []
        for i, proposal in enumerate(plan["tasks"], 1):
            tid = f"C{self.run_id[:32]}_{i:02}"
            path = self.repo.root / f"agentflow/tasks/{tid}.toml"
            content = task_toml(tid, wave, proposal,
                                self.cfg["implementers"][(i - 1) % len(self.cfg["implementers"])], self.cfg)
            if path.exists() and path.read_text() != content:
                raise Fail(f"Refusing to overwrite changed task {path}")
            path.write_text(content)
            ids.append(tid)
            paths.append(str(path.relative_to(self.repo.root)))
        if paths:
            self.commit_paths(paths, f"agentflow: approved cleanup plan {self.run_id}")
        self.save("TASKS_READY", tasks=ids, wave=wave)

    def execute_task(self, tid: str):
        task = Task(self.repo, tid)
        invalid_runs = 0
        while True:
            st = task.state()
            status = st["status"]
            if status == "UNSTARTED":
                self.flow.start(tid)
            elif status in ("READY", "REVISE"):
                self.budget()
                self.flow.dispatch(tid, None, False)
            elif status == "READY_FOR_REVIEW":
                pending = self.flow.missing_gates(task, st)
                if not pending:
                    raise Fail(f"{tid}: inconsistent approval state")
                kind, agent = pending[0]
                self.budget()
                self.flow.review(tid, agent, False, gate_kind=kind)
            elif status in ("BUILDING", "REVIEWING"):
                self.flow.recover(tid)  # refuses to recover a still-live process
            elif status in ("ACCEPTED", "INTEGRATED"):
                return
            else:
                raise Fail(f"{tid}: {status}; inspect {task.dir}")
            after = task.state()
            if (after["status"] == status and after.get("attempts") == st.get("attempts")
                    and after.get("approvals", []) == st.get("approvals", [])):
                invalid_runs += 1
                if invalid_runs > int(self.repo.limits.get("max_infra_failures", 2)):
                    raise Fail(f"{tid}: repeated infrastructure/invalid reports; automatic retry stopped")
            else:
                invalid_runs = 0

    def run(self, goal: Path, audit_only: bool):
        if self.state["status"] == "COMPLETE":
            print(f"Already complete: {self.state.get('integration_branch', 'audit only')}")
            return
        if not (self.directory / "plan-review.json").exists():
            self.plan(goal)
        if audit_only:
            self.save("AUDIT_COMPLETE")
            return
        if "tasks" not in self.state:
            self.materialize()
        self.save("EXECUTING")
        # Bounded sequential tasks give a clear repair history; owners alternate between models.
        # All role processes still share the global two-session cap with manual/CLI sessions.
        for tid in self.state["tasks"]:
            self.execute_task(tid)
        if self.state["tasks"]:
            self.flow.integrate(self.state["wave"], True)
            report = read_json(self.repo.store / "integration" / self.state["wave"] / "report.json")
            if not report or report["decision"] != "COMPLETE":
                raise Fail("Integrated checks failed; primary Dev checkout is unchanged")
            self.save("COMPLETE", integration_branch=report["branch"], integration_worktree=report["worktree"])
        else:
            self.save("COMPLETE", result="Audit found no safe automatic removal tasks")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare", help="commit only workflow setup paths on Dev, preserve application edits")
    recovery = sub.add_parser("recover-plan-review", help="recover an approved legacy metadata-blocked plan review")
    recovery.add_argument("--run-id", required=True)
    run = sub.add_parser("run", help="audit, plan, build, dual-review, dual-test, repair and integrate")
    run.add_argument("--run-id", default=datetime.now(timezone.utc).strftime("r%Y%m%d%H%M%S"))
    run.add_argument("--goal", type=Path, default=Path("agentflow/cleanup-goal.md"))
    run.add_argument("--audit-only", action="store_true")
    run.add_argument("--prepare", action="store_true", help="commit workflow setup before planning")
    status = sub.add_parser("status", help="show automation runs and task state")
    status.add_argument("--run-id")
    args = parser.parse_args(argv)
    repo = Repo(Path(__file__).resolve().parent.parent)
    repo.ensure_store()
    # Use the primary environment even when launched via VS Code or a worktree.
    env_bin = repo.root / ".venv/bin"
    if env_bin.is_dir():
        os.environ["PATH"] = str(env_bin) + os.pathsep + os.environ["PATH"]
    if args.command == "status":
        for file in sorted((repo.store / "automation").glob("*/state.json")):
            state = read_json(file)
            if not args.run_id or state["run_id"] == args.run_id:
                print(json.dumps(state, indent=2))
        Flow(repo).status()
        return 0
    with open(repo.store / "automation.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Fail("Another automation coordinator is active; use status")
        if repo.git("branch", "--show-current") != "Dev":
            raise Fail("Stay on Dev in the primary checkout before running automation")
        coordinator = Automation(repo, args.run_id if args.command in ("run", "recover-plan-review") else "setup")
        try:
            if args.command == "recover-plan-review":
                coordinator.recover_plan_review()
                return 0
            if args.command == "prepare" or args.prepare:
                existing = [p for p in MANAGED if (repo.root / p).exists()]
                coordinator.commit_paths(existing, "Set up automated Quantum Chess cleanup workflow")
            if args.command == "prepare":
                coordinator.save("PREPARED")
                return 0
            changed = repo.git("status", "--porcelain", "--", "agentflow", "docs", "AGENTS.md",
                               "CLAUDE.md", "tests/conftest.py", ".gitignore")
            if changed:
                raise Fail("Workflow setup has uncommitted changes; use run --prepare")
            goal = args.goal if args.goal.is_absolute() else repo.root / args.goal
            coordinator.run(goal, args.audit_only)
            return 0
        except (Fail, OSError, ValueError) as exc:
            coordinator.save("BLOCKED", error=str(exc))
            raise
        except KeyboardInterrupt:
            coordinator.save("INTERRUPTED", error="Stopped by user; resume the same run ID")
            raise


if __name__ == "__main__":
    def interrupted(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupted)
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("automation: interrupted; active model process stopped, evidence retained", file=sys.stderr)
        raise SystemExit(130)
    except (Fail, OSError, ValueError) as exc:
        print(f"automation: {exc}", file=sys.stderr)
        raise SystemExit(1)
