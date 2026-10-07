"""Offline integration checks for the unattended lifecycle and approval gates."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

RUNTIME = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RUNTIME))
from agentflow import Fail, Flow, Repo, Task, write_json
from automate import Automation, validate_plan


STUB = r'''
import json, os, pathlib, subprocess, sys, time
mode, name = sys.argv[1:3]
prompt = sys.stdin.read()
cwd = pathlib.Path.cwd()
head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
log = pathlib.Path(os.environ['FAKE_LOG'])
old = log.read_text() if log.exists() else ''
with log.open('a') as f: f.write(mode + ':' + name + '\n')
if os.environ.get('FAKE_SLOW'): time.sleep(30)
if mode == 'plan' and name == 'sol' and os.environ.get('FAKE_TOOL_METADATA'):
    (cwd / '.serena').mkdir(exist_ok=True)
    (cwd / '.serena/project.yml').write_text('project_name: test\n')
    (cwd / '.serena/.gitignore').write_text('/cache\n')
if mode == 'plan' and name == 'sol' and os.environ.get('FAKE_SOURCE_EDIT'):
    (cwd / 'main.py').write_text('print("modified source")\n')
if mode == 'plan' and name == 'opus':
    task = {'objective': 'Remove the unused private helper module', 'classification': 'REMOVE',
            'risk': 'low', 'evidence': 'No callers; main.py is independent of backend/unused.py',
            'retained_behavior': 'main.py help still prints usage',
            'allowed_paths': ['backend/unused.py', 'tests/test_cleanup.py'],
            'removal_targets': ['backend/unused.py'],
            'acceptance': ['Unused module removed and help retained']}
    if os.environ.get('FAKE_BAD_PLAN'): task['allowed_paths'] = ['data/game.db']
    if os.environ.get('FAKE_CHARACTERIZATION'):
        task['allowed_paths'][1] = 'tests/test_cleanup_characterization.py'
        task['acceptance'] = ['Characterization passes on baseline and candidate; helper removed']
    data = {'summary': 'One safe deletion', 'inventory': [
        {'path': 'backend/unused.py', 'purpose': 'unused', 'consumers': [],
         'classification': 'REMOVE', 'evidence': 'no consumers', 'uncertainty': ''}],
        'tasks': [task], 'deferred': []}
elif mode == 'build':
    (cwd / 'backend/unused.py').unlink(missing_ok=True)
    n = old.count('build:') + 1
    (cwd / 'tests/test_cleanup.py').write_text(
        'import unittest\nfrom pathlib import Path\n'
        'class CleanupTest(unittest.TestCase):\n'
        '    def test_removed(self):\n'
        '        self.assertFalse(Path("backend/unused.py").exists())\n'
        + ('    def test_help_retained(self):\n'
           '        self.assertIn("usage", Path("main.py").read_text())\n' if n > 1 else ''))
    data = {'task_id': os.environ['AGENTFLOW_TASK'], 'status': 'done', 'summary': 'removed helper',
            'changed_files': ['backend/unused.py', 'tests/test_cleanup.py'], 'checks_run': [],
            'unverified': [], 'blockers': [], 'next_action': 'review'}
    if os.environ.get('FAKE_CHARACTERIZATION'):
        (cwd / 'tests/test_cleanup.py').unlink()
        assertion = ('self.assertFalse(Path("backend/unused.py").exists())'
                     if os.environ.get('FAKE_BASELINE_FAILURE') else
                     'self.assertIn("usage", Path("main.py").read_text())')
        (cwd / 'tests/test_cleanup_characterization.py').write_text(
            'import unittest\nfrom pathlib import Path\n'
            'class Behavior(unittest.TestCase):\n    def test_help(self):\n        ' + assertion + '\n')
    if os.environ.get('FAKE_NOOP_REPAIR') and n > 1:
        subprocess.check_call(['git', 'restore', 'tests/test_cleanup.py'])
else:
    task = json.loads((cwd / '.agentflow-run/context/task.json').read_text()) if mode != 'plan' else None
    tid = task['id'] if task else 'PLAN'
    criteria = [{'id': a['id'], 'outcome': 'verified', 'evidence': 'inspected source and real checks'}
                for a in task['acceptance']] if task else [
                {'id': 'AC1', 'outcome': 'verified', 'evidence': 'no callers and retained entry point'}]
    revise = mode == 'test' and name == 'opus' and os.environ.get('FAKE_REVISE') and 'test:opus' not in old
    revise = revise or (mode == 'plan' and name == 'sol' and os.environ.get('FAKE_PLAN_REVISE') and 'plan:sol' not in old)
    wrong = os.environ.get('FAKE_WRONG_SHA') and mode == 'review'
    spec_block = (mode == 'review' and name == 'sol' and os.environ.get('FAKE_SPEC_BLOCK')
                  and task['acceptance'][0]['text'] == 'Unused module removed and help retained')
    data = {'task_id': tid, 'candidate_sha': '0' * 40 if wrong else head,
            'verdict': 'BLOCKED' if spec_block else ('REVISE' if revise else 'APPROVED'), 'criteria': criteria,
            'findings': [{'id': 'F1', 'severity': 'major', 'location': 'tests/test_cleanup.py:1',
                          'evidence': 'help characterization missing', 'fix': 'add help coverage'}]
                          if revise else [], 'coverage': 'source and checks', 'limitations': []}
print(json.dumps(data))
'''


class AutomationIntegration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "project with spaces"
        self.root.mkdir()
        self.call("git", "init", "-q", "-b", "Dev")
        self.call("git", "config", "user.name", "Offline Test")
        self.call("git", "config", "user.email", "test@example.invalid")
        shutil.copytree(RUNTIME, self.root / "agentflow",
                        ignore=shutil.ignore_patterns("tests", "__pycache__"))
        for directory in ("backend", "frontend", "tests", "docs", "data"):
            (self.root / directory).mkdir()
        (self.root / ".gitignore").write_text(".local/\n.agentflow-run/\n__pycache__/\n")
        (self.root / "AGENTS.md").write_text("Test repository\n")
        (self.root / "tests/__init__.py").write_text("")
        (self.root / "frontend/__init__.py").write_text("")
        (self.root / "main.py").write_text("print('usage')\n")
        (self.root / "backend/unused.py").write_text("def unused(): return 1\n")
        (self.root / "data/game.db").write_bytes(b"original database")
        for name in ("brief.md", "non-goals.md", "QUALITY_GATES.md"):
            (self.root / "docs" / name).write_text("Keep existing behavior\n")
        (self.root / "agentflow/tasks/T001.toml").unlink()
        stub = Path(self.temp.name) / "fake.py"
        stub.write_text(STUB)
        cfg = '[git]\nbase = "Dev"\nworktree_root = ".local/worktrees"\n'
        cfg += '[limits]\nmax_parallel_runs = 2\nmin_available_mb = 0\nmax_repair_attempts = 2\n'
        cfg += '[integration]\nchecks = ["python3 -m unittest discover -s tests -q"]\n'
        for name in ("opus", "sonnet", "sol"):
            cfg += f'\n[agents.{name}]\nmode = "cli"\n'
            for phase in ("plan", "build", "review", "test"):
                cfg += f'{phase} = {json.dumps([sys.executable, str(stub), phase, name])}\n'
        cfg += ('\n[automation]\nplanner = "opus"\nplan_reviewer = "sol"\n'
                'implementers = ["sonnet", "sol"]\nreviewers = ["opus", "sol"]\n'
                'testers = ["opus", "sol"]\nmax_tasks = 4\nmax_model_calls = 30\n'
                'checks = ["python3 -m unittest discover -s tests -q", "python3 main.py --help"]\n')
        (self.root / "agentflow/config.toml").write_text(cfg)
        self.call("git", "add", ".")
        self.call("git", "commit", "-qm", "baseline")
        # This user edit must never be staged, reverted or committed by automation.
        (self.root / "data/game.db").write_bytes(b"user database edit")
        self.env = dict(os.environ, FAKE_LOG=str(Path(self.temp.name) / "calls.log"))

    def tearDown(self):
        self.temp.cleanup()

    def call(self, *args, expected=0, env=None):
        proc = subprocess.run(args, cwd=self.root, capture_output=True, text=True,
                              env=env, timeout=90)
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        return proc

    def run_auto(self, *extra, expected=0):
        return self.call(sys.executable, "agentflow/automate.py", "run", "--run-id", "offline",
                         *extra, expected=expected, env=self.env)

    def state(self):
        return json.loads((self.root / ".git/agentflow/automation/offline/state.json").read_text())

    def test_complete_lifecycle_requires_all_four_gates(self):
        self.run_auto()
        state = self.state()
        self.assertEqual(state["status"], "COMPLETE")
        task = Task(Repo(self.root), state["tasks"][0])
        approvals = task.state()["approvals"]
        self.assertEqual({(a["kind"], a["agent"]) for a in approvals},
                         {("review", "opus"), ("review", "sol"), ("test", "opus"), ("test", "sol")})
        self.assertEqual(task.state()["status"], "INTEGRATED")
        self.assertTrue((self.root / "backend/unused.py").exists())
        self.assertFalse((Path(state["integration_worktree"]) / "backend/unused.py").exists())
        self.assertEqual(self.call("git", "branch", "--show-current").stdout.strip(), "Dev")
        self.assertEqual((self.root / "data/game.db").read_bytes(), b"user database edit")
        self.assertEqual(self.call("git", "show", "HEAD:data/game.db").stdout, "original database")
        logs = Path(self.env["FAKE_LOG"]).read_text()
        self.assertEqual(logs.count("review:"), 2)
        self.assertEqual(logs.count("test:"), 2)
        self.run_auto()  # complete resume is idempotent and makes no calls
        self.assertEqual(Path(self.env["FAKE_LOG"]).read_text(), logs)

    def test_tester_findings_repair_and_invalidate_old_approvals(self):
        self.env["FAKE_REVISE"] = "1"
        self.run_auto()
        task = Task(Repo(self.root), self.state()["tasks"][0])
        state = task.state()
        self.assertEqual(state["attempts"], 2)
        self.assertEqual(len(state["approvals"]), 4)
        self.assertTrue(all(a["candidate_sha"] == state["candidate_sha"] for a in state["approvals"]))
        self.assertEqual(Path(self.env["FAKE_LOG"]).read_text().count("review:"), 4)

    def test_wrong_full_sha_never_accepts_and_retries_are_bounded(self):
        self.env["FAKE_WRONG_SHA"] = "1"
        self.run_auto(expected=1)
        self.assertEqual(self.state()["status"], "BLOCKED")
        task = Task(Repo(self.root), self.state()["tasks"][0])
        self.assertNotEqual(task.state()["status"], "ACCEPTED")
        self.assertFalse(task.state().get("approvals"))

    def test_characterization_runs_exact_tests_on_baseline(self):
        self.env['FAKE_CHARACTERIZATION'] = '1'
        self.run_auto()
        task = Task(Repo(self.root), self.state()['tasks'][0])
        handoff = json.loads((task.dir / 'attempt-1/handoff.json').read_text())
        check = next(c for c in handoff['checks'] if c['id'] == 'baseline-characterization')
        self.assertTrue(check['passed'])
        self.assertEqual(check['baseline_sha'], task.state()['base_sha'])
        self.assertEqual(check['candidate_sha'], task.state()['candidate_sha'])
        baseline = Path(check['worktree'])
        self.assertTrue((baseline / 'backend/unused.py').exists())
        self.assertEqual((baseline / 'tests/test_cleanup_characterization.py').read_bytes(),
                         (Path(task.state()['worktree']) / 'tests/test_cleanup_characterization.py').read_bytes())

    def test_baseline_failure_cannot_receive_approvals(self):
        self.env.update(FAKE_CHARACTERIZATION='1', FAKE_BASELINE_FAILURE='1')
        self.run_auto(expected=1)
        task = Task(Repo(self.root), self.state()['tasks'][0])
        self.assertEqual(task.state()['status'], 'BLOCKED')
        self.assertFalse(task.state().get('approvals'))
        check = next(c for c in json.loads((task.dir / 'attempt-3/handoff.json').read_text())['checks']
                     if c['id'] == 'baseline-characterization')
        self.assertFalse(check['passed'])

    def test_successful_noop_repair_rechecks_same_candidate(self):
        self.env.update(FAKE_REVISE='1', FAKE_NOOP_REPAIR='1')
        self.run_auto()
        task = Task(Repo(self.root), self.state()['tasks'][0])
        first = json.loads((task.dir / 'attempt-1/handoff.json').read_text())
        self.assertEqual(task.state()['candidate_sha'], first['output']['candidate_sha'])
        self.assertEqual(task.state()['attempts'], 2)
        self.assertEqual(len(task.state()['approvals']), 4)

    def test_refresh_recovers_exhausted_evidence_repairs_without_model_calls(self):
        self.env['FAKE_CHARACTERIZATION'] = '1'
        self.run_auto()
        repo = Repo(self.root)
        task = Task(repo, self.state()['tasks'][0])
        state = task.state()
        candidate = state['candidate_sha']
        state.update(status='BLOCKED', attempts=3)
        write_json(task.state_path, state)
        (task.dir / 'attempt-3').mkdir()
        write_json(task.dir / 'attempt-3/handoff.json', {'output': {'candidate_sha': None}})
        calls = Path(self.env['FAKE_LOG']).read_text()
        Flow(repo).refresh_evidence(task.id, 'Recover coordinator evidence gap', restore_attempts=2)
        self.assertEqual(Path(self.env['FAKE_LOG']).read_text(), calls)
        self.assertEqual(task.state()['candidate_sha'], candidate)
        self.assertEqual(task.state()['status'], 'READY_FOR_REVIEW')
        self.assertEqual(task.state()['approvals'], [])
        self.assertEqual(task.state()['extra_attempts'], 2)
        handoff = json.loads((task.dir / 'attempt-3/handoff.json').read_text())
        self.assertEqual(handoff['output']['candidate_sha'], candidate)
        self.assertTrue(all(c['passed'] for c in handoff['checks']))

    def test_audit_only_can_resume_into_execution(self):
        self.run_auto("--audit-only")
        self.assertEqual(self.state()["status"], "AUDIT_COMPLETE")
        self.assertNotIn("tasks", self.state())
        self.run_auto()
        self.assertEqual(self.state()["status"], "COMPLETE")

    def test_plan_review_findings_are_replanned_automatically(self):
        self.env["FAKE_PLAN_REVISE"] = "1"
        self.run_auto()
        self.assertEqual(self.state()["plan_attempts"], 2)
        self.assertEqual(self.state()["status"], "COMPLETE")
        self.assertTrue((self.root / ".git/agentflow/automation/offline/plan-rejected-1.json").exists())

    def test_plan_modified_after_audit_cannot_execute(self):
        self.run_auto("--audit-only")
        path = self.root / ".git/agentflow/automation/offline/plan.json"
        plan = json.loads(path.read_text())
        plan["tasks"][0]["objective"] = "Unreviewed altered task"
        path.write_text(json.dumps(plan))
        self.run_auto(expected=1)
        self.assertEqual(self.state()["status"], "BLOCKED")
        self.assertNotIn("tasks", self.state())

    def test_status_works_while_coordinator_lock_is_held(self):
        import fcntl
        self.run_auto("--audit-only")
        with (self.root / ".git/agentflow/automation.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            proc = self.call(sys.executable, "agentflow/automate.py", "status", env=self.env)
            self.assertIn("AUDIT_COMPLETE", proc.stdout)

    def test_termination_stops_model_process_and_can_resume(self):
        import signal
        import time
        self.env["FAKE_SLOW"] = "1"
        proc = subprocess.Popen([sys.executable, "agentflow/automate.py", "run", "--run-id", "offline"],
                                cwd=self.root, env=self.env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        try:
            metadata = self.root / ".git/agentflow/automation/offline/planner-1/process.json"
            deadline = time.monotonic() + 5
            while not metadata.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(metadata.exists(), "Planner never started")
            child_pid = json.loads(metadata.read_text())["pid"]
            proc.send_signal(signal.SIGTERM)
            stdout, stderr = proc.communicate(timeout=15)
            self.assertEqual(proc.returncode, 130, stdout + stderr)
            self.assertEqual(self.state()["status"], "INTERRUPTED")
            with self.assertRaises(ProcessLookupError):
                os.kill(child_pid, 0)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.communicate(timeout=15)
        del self.env["FAKE_SLOW"]
        self.run_auto()
        self.assertEqual(self.state()["status"], "COMPLETE")

    def test_plan_cannot_write_database_or_coordinator_paths(self):
        self.env["FAKE_BAD_PLAN"] = "1"
        self.run_auto(expected=1)
        self.assertEqual(self.state()["status"], "BLOCKED")
        self.assertNotIn("tasks", self.state())

    def test_generated_tool_metadata_does_not_block_read_only_review(self):
        self.env["FAKE_TOOL_METADATA"] = "1"
        self.run_auto("--audit-only")
        self.assertEqual(self.state()["status"], "AUDIT_COMPLETE")
        repo = Repo(self.root)
        snapshot = repo.wt_root / "plan-offline"
        self.assertTrue((snapshot / ".serena/project.yml").exists())
        self.assertEqual(repo.dirty(snapshot), [])

    def test_actual_source_edit_still_blocks_read_only_review(self):
        self.env["FAKE_SOURCE_EDIT"] = "1"
        self.run_auto("--audit-only", expected=1)
        self.assertEqual(self.state()["status"], "BLOCKED")
        self.assertIn("main.py", self.state()["error"])
        self.assertFalse((self.root / ".git/agentflow/automation/offline/plan-review.json").exists())

    def test_recover_existing_approval_without_another_model_call(self):
        self.env["FAKE_TOOL_METADATA"] = "1"
        self.run_auto("--audit-only")
        directory = self.root / ".git/agentflow/automation/offline"
        (directory / "plan-review.json").unlink()
        state = self.state()
        state.update(status="BLOCKED", error="Read-only plan-review changed the planning checkout")
        write_json(directory / "state.json", state)
        calls = Path(self.env["FAKE_LOG"]).read_text()
        self.call(sys.executable, "agentflow/automate.py", "recover-plan-review", "--run-id", "offline",
                  env=self.env)
        self.assertEqual(self.state()["status"], "PLANNED")
        self.assertEqual(Path(self.env["FAKE_LOG"]).read_text(), calls)
        self.run_auto()
        self.assertEqual(self.state()["status"], "COMPLETE")

    def test_ignored_tool_directory_cannot_hide_tracked_edits(self):
        repo = Repo(self.root)
        repo.ensure_store()
        path = self.root / ".serena/project.yml"
        path.parent.mkdir()
        path.write_text("original\n")
        self.call("git", "add", "-f", ".serena/project.yml")
        self.call("git", "commit", "-qm", "tracked metadata")
        path.write_text("modified\n")
        self.assertIn(".serena/project.yml", repo.dirty(self.root))

    def test_stale_or_missing_approvals_block_integration(self):
        self.run_auto()
        repo = Repo(self.root)
        task = Task(repo, self.state()["tasks"][0])
        state = task.state()
        state["approvals"][-1]["candidate_sha"] = "f" * 40
        write_json(task.state_path, state)
        with self.assertRaisesRegex(Fail, "missing or stale"):
            Flow(repo).integrate(task.spec["wave"], True)

    def test_acceptance_amendment_reuses_code_but_repeats_all_approvals(self):
        self.env["FAKE_SPEC_BLOCK"] = "1"
        self.run_auto(expected=1)
        repo = Repo(self.root)
        task = Task(repo, self.state()["tasks"][0])
        before = task.state()
        self.assertEqual(before["status"], "BLOCKED")
        self.assertEqual(len(before["approvals"]), 1)
        path = self.root / task.rel
        path.write_text(path.read_text().replace("Unused module removed and help retained",
                                                "Unused implementation removed; metadata excluded; help retained"))
        self.call("git", "add", task.rel)
        self.call("git", "commit", "-qm", "Clarify acceptance search scope")
        self.call(sys.executable, "agentflow/agentflow.py", "amend-task", task.id,
                  "--reason", "Exclude self-referential metadata from symbol absence", env=self.env)
        after = task.state()
        self.assertEqual(after["status"], "READY_FOR_REVIEW")
        self.assertEqual(after["candidate_sha"], before["candidate_sha"])
        self.assertEqual(after["approvals"], [])
        self.assertNotEqual(after["task_blob"], before["task_blob"])
        self.run_auto()
        self.assertEqual(task.state()["status"], "INTEGRATED")
        self.assertEqual(task.state()["attempts"], 1)
        self.assertEqual(len(task.state()["approvals"]), 4)
        self.assertEqual(Path(self.env["FAKE_LOG"]).read_text().count("build:"), 1)

    def test_acceptance_amendment_cannot_expand_writable_scope(self):
        self.env["FAKE_SPEC_BLOCK"] = "1"
        self.run_auto(expected=1)
        repo = Repo(self.root)
        task = Task(repo, self.state()["tasks"][0])
        path = self.root / task.rel
        path.write_text(path.read_text().replace('allowed_paths = [', 'allowed_paths = ["main.py", '))
        self.call("git", "add", task.rel)
        self.call("git", "commit", "-qm", "Try to expand scope")
        self.call(sys.executable, "agentflow/agentflow.py", "amend-task", task.id,
                  "--reason", "Invalid scope expansion", env=self.env, expected=1)
        self.assertEqual(task.state()["status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
