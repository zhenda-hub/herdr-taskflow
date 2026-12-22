# -*- coding: utf-8 -*-
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import groupchat  # noqa: E402


class GroupChatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="taskflow-test-")
        self.cfg_path = os.path.join(self.tmp, "config.json")
        self.out_dir = os.path.join(self.tmp, "out")
        self._orig_cfg = groupchat.CONFIG_FILE
        groupchat.CONFIG_FILE = self.cfg_path
        self._write_config({"rounds": 3, "output_dir": self.out_dir})

    def tearDown(self):
        groupchat.CONFIG_FILE = self._orig_cfg
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_config(self, data):
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def _run(self, **kwargs):
        buf = io.StringIO()
        with redirect_stdout(buf):
            groupchat.cmd_task(SimpleNamespace(**kwargs))
        return buf.getvalue()

    def _task_dirs(self):
        return [n for n in os.listdir(self.out_dir)
                if os.path.isdir(os.path.join(self.out_dir, n))]

    def test_load_config_defaults_and_custom(self):
        os.remove(self.cfg_path)
        cfg = groupchat.load_config()
        self.assertEqual(cfg["rounds"], 3)
        self.assertEqual(cfg["output_dir"], "~/herdr-tasks")

        os.remove(self.cfg_path) if os.path.exists(self.cfg_path) else None
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            f.write("{broken")
        self.assertEqual(groupchat.load_config()["rounds"], 3)

        self._write_config({"rounds": 5, "output_dir": self.out_dir})
        cfg = groupchat.load_config()
        self.assertEqual(cfg["rounds"], 5)
        self.assertEqual(cfg["output_dir"], self.out_dir)

    def test_make_task_name(self):
        tid = groupchat.make_task_name("saas review / 架构?")
        self.assertRegex(tid, r"-\d{12}$")
        self.assertTrue(tid.startswith("saas-review-架构"))
        self.assertNotIn("/", tid)
        self.assertNotIn("?", tid)

    def test_task_new_creates_skeleton(self):
        out = self._run(task_cmd="new", name="测试任务")
        self.assertIn("已创建", out)
        tdir = os.path.join(self.out_dir, self._task_dirs()[0])
        self.assertTrue(os.path.isfile(os.path.join(tdir, "task.md")))
        self.assertTrue(os.path.isdir(os.path.join(tdir, "workers")))
        self.assertEqual(os.listdir(os.path.join(tdir, "workers")), [])
        meta = json.load(open(os.path.join(tdir, "meta.json"), encoding="utf-8"))
        self.assertEqual(meta["status"], "active")
        self.assertEqual(meta["title"], "测试任务")
        cur = open(groupchat.current_task_file(), encoding="utf-8").read()
        self.assertEqual(cur, os.path.basename(tdir))

    def test_task_bind_creates_worker_dir(self):
        self._run(task_cmd="new", name="bind-test")
        tid = self._task_dirs()[0]
        out = self._run(task_cmd="bind", name=tid, worker="w-pi",
                        tab_id="w1:t1", pane_id="w1:p1", agent="pi")
        self.assertIn("w-pi", out)
        tdir = os.path.join(self.out_dir, tid)
        self.assertTrue(os.path.isdir(os.path.join(tdir, "workers", "w-pi", ".taskflow")))
        meta = json.load(open(os.path.join(tdir, "meta.json"), encoding="utf-8"))
        self.assertEqual(meta["workers"]["w-pi"]["tab_id"], "w1:t1")

    def test_task_list_and_rm(self):
        self._run(task_cmd="new", name="list-test")
        tid = self._task_dirs()[0]
        self._run(task_cmd="bind", name=tid, worker="w-pi",
                  tab_id="w1:t1", pane_id="w1:p1", agent="pi")
        out = self._run(task_cmd="list")
        self.assertIn(tid, out)

        out = self._run(task_cmd="rm", name=tid)
        self.assertIn("task.md", out)
        self.assertFalse(os.path.exists(os.path.join(self.out_dir, tid)))
        self.assertFalse(os.path.exists(groupchat.current_task_file()))

    def _git(self, repo, *args):
        p = subprocess.run(["git", "-C", repo, *args], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        if p.returncode != 0:
            raise AssertionError(p.stderr or p.stdout)
        return p.stdout.strip()

    def test_worktree_task_create_bind_rm(self):
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(repo)
        self._git(repo, "init", "-q")
        with open(os.path.join(repo, "README.md"), "w", encoding="utf-8") as f:
            f.write("hello\n")
        self._git(repo, "add", "README.md")
        self._git(repo, "-c", "user.name=test", "-c", "user.email=test@example.com",
                  "commit", "-q", "-m", "init")
        base = self._git(repo, "rev-parse", "HEAD")

        out = self._run(task_cmd="new", name="wt-test", isolation="worktree", repo=repo, base="HEAD")
        self.assertIn("worktree", out)
        tid = self._task_dirs()[0]
        tdir = os.path.join(self.out_dir, tid)
        meta = json.load(open(os.path.join(tdir, "meta.json"), encoding="utf-8"))
        self.assertEqual(meta["isolation"], "worktree")
        self.assertEqual(meta["base_ref"], "HEAD")
        self.assertEqual(os.path.normcase(meta["base_commit"]), os.path.normcase(base))
        self.assertTrue(os.path.isdir(meta["repo"]))

        wpath = self._run(task_cmd="worktree", name=tid, worker="w-pi").strip()
        self.assertEqual(os.path.normcase(wpath), os.path.normcase(os.path.join(tdir, "workers", "w-pi")))
        self.assertTrue(os.path.isdir(wpath))
        self.assertTrue(os.path.isfile(os.path.join(wpath, "README.md")))
        self.assertTrue(os.path.isdir(os.path.join(wpath, ".taskflow")))
        with open(os.path.join(wpath, ".taskflow", "plan.md"), "w", encoding="utf-8") as f:
            f.write("plan\n")
        self.assertEqual(self._git(wpath, "status", "--porcelain"), "")
        meta = json.load(open(os.path.join(tdir, "meta.json"), encoding="utf-8"))
        info = meta["workers"]["w-pi"]
        self.assertEqual(info["worktree"], wpath)
        branch = info["branch"]
        self.assertIn(branch, self._git(repo, "branch", "--list"))

        self._run(task_cmd="bind", name=tid, worker="w-pi",
                  tab_id="w1:t1", pane_id="w1:p1", agent="pi")
        meta = json.load(open(os.path.join(tdir, "meta.json"), encoding="utf-8"))
        self.assertEqual(meta["workers"]["w-pi"]["tab_id"], "w1:t1")
        relinked = self._run(task_cmd="worktree", name=tid, worker="w-pi").strip()
        self.assertEqual(relinked, wpath)

        out = self._run(task_cmd="rm", name=tid)
        self.assertIn("删除 worktree", out)
        self.assertIn("删除分支", out)
        self.assertFalse(os.path.exists(tdir))
        self.assertFalse(os.path.exists(wpath))
        self.assertNotIn(branch, self._git(repo, "branch", "--list"))

    def test_worktree_requires_repo(self):
        buf = io.StringIO()
        with redirect_stderr(buf), self.assertRaises(SystemExit):
            groupchat.cmd_task(SimpleNamespace(task_cmd="new", name="wt-no-repo",
                                               isolation="worktree", repo=None, base="HEAD"))
        self.assertIn("--repo", buf.getvalue())

    def test_worktree_requires_base(self):
        repo = os.path.join(self.tmp, "repo2")
        os.makedirs(repo)
        self._git(repo, "init", "-q")
        buf = io.StringIO()
        with redirect_stderr(buf), self.assertRaises(SystemExit):
            groupchat.cmd_task(SimpleNamespace(task_cmd="new", name="wt-no-base",
                                               isolation="worktree", repo=repo, base=None))
        self.assertIn("--base", buf.getvalue())

    def test_cmd_round_uses_config_rounds(self):
        self._write_config({"rounds": 2, "output_dir": self.out_dir})
        calls = []
        orig = (groupchat.load_roster, groupchat.load_room,
                groupchat.run_round, groupchat.load_config)
        groupchat.load_roster = lambda: {"speakers": [], "observers": []}
        groupchat.load_room = lambda: [{"seq": 1, "from": "user", "text": "hi"}]
        groupchat.run_round = lambda roster, msgs, timeout: calls.append(1) or 0
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                groupchat.cmd_round(SimpleNamespace(rounds=None, timeout=1.0))
            self.assertEqual(len(calls), 2)
        finally:
            (groupchat.load_roster, groupchat.load_room,
             groupchat.run_round, groupchat.load_config) = orig


if __name__ == "__main__":
    unittest.main()
