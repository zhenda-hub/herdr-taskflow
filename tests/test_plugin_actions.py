# -*- coding: utf-8 -*-
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import plugin_actions  # noqa: E402


class PluginActionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="taskflow-actions-")
        self._orig_tasks = plugin_actions.TASKS_DIR
        self._orig_cur = plugin_actions.CURRENT_TASK
        self._orig_herdr = plugin_actions.herdr
        plugin_actions.TASKS_DIR = os.path.join(self.tmp, "tasks")
        plugin_actions.CURRENT_TASK = os.path.join(self.tmp, "tasks", ".current-task")
        os.makedirs(plugin_actions.TASKS_DIR, exist_ok=True)

    def tearDown(self):
        plugin_actions.TASKS_DIR = self._orig_tasks
        plugin_actions.CURRENT_TASK = self._orig_cur
        plugin_actions.herdr = self._orig_herdr
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_task(self, tid, workers):
        tdir = os.path.join(plugin_actions.TASKS_DIR, tid)
        os.makedirs(tdir, exist_ok=True)
        meta = {"title": tid, "status": "active", "workers": workers}
        with open(os.path.join(tdir, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f)
        with open(plugin_actions.CURRENT_TASK, "w", encoding="utf-8") as f:
            f.write(tid)
        return tdir

    def test_end_task_closes_worker_tabs(self):
        calls = []
        def fake(args):
            calls.append(args)
            return 0, "", ""
        # end_task calls herdr(*args); wrap to collect positional args
        def fake_herdr(*args, timeout=60):
            calls.append(args)
            return 0, "", ""
        plugin_actions.herdr = fake_herdr
        tdir = self._make_task("demo-202601010000", {
            "w-pi": {"tab_id": "w1:t1", "pane_id": "w1:p1", "agent": "pi"},
            "w-codex": {"tab_id": "w1:t2", "pane_id": "w1:p2", "agent": "codex"},
        })
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = plugin_actions.end_task()
        self.assertEqual(rc, 0)
        self.assertIn(("tab", "close", "w1:t1"), calls)
        self.assertIn(("tab", "close", "w1:t2"), calls)
        meta = json.load(open(os.path.join(tdir, "meta.json"), encoding="utf-8"))
        self.assertEqual(meta["status"], "closed")
        self.assertIn("closed_at", meta)
        self.assertFalse(os.path.exists(plugin_actions.CURRENT_TASK))
        self.assertIn("已结束 task", buf.getvalue())

    def test_end_task_without_active_task(self):
        plugin_actions.herdr = lambda *a, **k: (0, "", "")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = plugin_actions.end_task()
        self.assertEqual(rc, 0)
        self.assertIn("没有找到", buf.getvalue())

    def test_manager_prompt_language(self):
        old = os.environ.get("TASKFLOW_LANG")
        try:
            os.environ["TASKFLOW_LANG"] = "en"
            self.assertTrue(plugin_actions._manager_prompt_path().endswith("manager.en.md"))
            os.environ["TASKFLOW_LANG"] = "zh"
            self.assertTrue(plugin_actions._manager_prompt_path().endswith("manager.md"))
        finally:
            if old is None:
                os.environ.pop("TASKFLOW_LANG", None)
            else:
                os.environ["TASKFLOW_LANG"] = old

    def test_start_manager_creates_tab_and_prompts(self):
        calls = []
        def fake_herdr(*args, timeout=60):
            calls.append(args)
            if args[:2] == ("agent", "list"):
                return 0, json.dumps({"result": {"agents": []}}), ""
            if args[:2] == ("pane", "current"):
                return 0, json.dumps({"result": {"pane": {
                    "workspace_id": "w1", "cwd": self.tmp}}}), ""
            if args[:2] == ("tab", "create"):
                return 0, json.dumps({"result": {
                    "root_pane": {"pane_id": "w1:p9"},
                    "tab": {"tab_id": "w1:t9"}}}), ""
            if args[:2] == ("agent", "start"):
                return 0, "", ""
            if args[:2] == ("agent", "prompt"):
                return 0, "", ""
            return 1, "", "unexpected"
        plugin_actions.herdr = fake_herdr
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = plugin_actions.start_manager()
        self.assertEqual(rc, 0)
        tab_call = [c for c in calls if c[:2] == ("tab", "create")][0]
        self.assertIn("Manager", tab_call)
        self.assertIn("--env", tab_call)
        self.assertTrue(any(c[:2] == ("agent", "start") and c[2] == "manager" for c in calls))
        self.assertTrue(any(c[:2] == ("agent", "prompt") and c[2] == "manager" for c in calls))

    def test_start_manager_reuses_existing_manager(self):
        calls = []
        def fake_herdr(*args, timeout=60):
            calls.append(args)
            if args[:2] == ("agent", "list"):
                return 0, json.dumps({"result": {"agents": [
                    {"name": "manager", "pane_id": "w1:p5"}]}}), ""
            if args[:2] == ("agent", "focus"):
                return 0, "", ""
            return 1, "", "unexpected"
        plugin_actions.herdr = fake_herdr
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = plugin_actions.start_manager()
        self.assertEqual(rc, 0)
        self.assertIn("已有 Manager", buf.getvalue())
        self.assertIn(("agent", "focus", "manager"), calls)
        self.assertFalse(any(c[:2] == ("tab", "create") for c in calls))
        self.assertFalse(any(c[:2] == ("agent", "start") for c in calls))


if __name__ == "__main__":
    unittest.main()
