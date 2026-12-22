# -*- coding: utf-8 -*-
"""herdr 插件快捷动作：启动总管 tab / 结束 task。"""
import json
import locale
import os
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.environ.get("HERDR_PLUGIN_ROOT") or BASE
CONFIG_DIR = os.environ.get("HERDR_PLUGIN_CONFIG_DIR") or BASE
STATE_DIR = os.environ.get("HERDR_PLUGIN_STATE_DIR") or BASE
HERDR = os.environ.get("HERDR_BIN_PATH") or "herdr"


def _output_dir():
    try:
        with open(os.path.join(PLUGIN_ROOT, "config.json"), encoding="utf-8") as f:
            out = json.load(f).get("output_dir")
        if isinstance(out, str) and out.strip():
            return os.path.expanduser(out.strip())
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return os.path.expanduser("~/herdr-tasks")


TASKS_DIR = _output_dir()
CURRENT_TASK = os.path.join(TASKS_DIR, ".current-task")


def _manager_prompt_path():
    lang = os.environ.get("TASKFLOW_LANG", "").lower()
    if not lang:
        for key in ("LANG", "LC_ALL", "LC_MESSAGES"):
            lang = os.environ.get(key, "").lower()
            if lang:
                break
    if not lang:
        try:
            lang = " ".join(locale.getlocale()).lower()
        except Exception:
            lang = ""
    zh = lang.startswith("zh") or "chinese" in lang
    zh_path = os.path.join(PLUGIN_ROOT, "manager.md")
    en_path = os.path.join(PLUGIN_ROOT, "manager.en.md")
    order = (zh_path, en_path) if zh else (en_path, zh_path)
    for p in order:
        if os.path.exists(p):
            return p
    return zh_path


def herdr(*args, timeout=60):
    p = subprocess.run([HERDR, *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def _find_existing_manager():
    rc, out, err = herdr("agent", "list")
    if rc != 0:
        return None
    try:
        agents = json.loads(out)["result"]["agents"]
    except (ValueError, KeyError, TypeError):
        return None
    for a in agents:
        name = a.get("name") or ""
        if name == "manager" or name.startswith("manager-"):
            return a
    return None


def start_manager():
    existing = _find_existing_manager()
    if existing:
        name = existing.get("name") or "manager"
        print(f"当前 session 已有 Manager: {name} ({existing.get('pane_id')})")
        herdr("agent", "focus", name)
        return 0
    rc, out, err = herdr("pane", "current")
    if rc != 0:
        print(f"获取当前 pane 失败: {err or out}", file=sys.stderr)
        return 1
    pane = json.loads(out)["result"]["pane"]
    ws, cwd = pane["workspace_id"], pane["cwd"]

    rc, out, err = herdr("tab", "create", "--workspace", ws, "--cwd", cwd,
                         "--label", "Manager", "--focus",
                         "--env", f"HERDR_PLUGIN_STATE_DIR={STATE_DIR}",
                         "--env", f"HERDR_PLUGIN_CONFIG_DIR={CONFIG_DIR}")
    if rc != 0:
        print(f"创建总管 tab 失败: {err or out}", file=sys.stderr)
        return 1
    new_pane = json.loads(out)["result"]["root_pane"]["pane_id"]

    name = "manager"
    for _ in range(40):
        rc, out, err = herdr("agent", "start", name, "--kind", "pi",
                             "--pane", new_pane, "--timeout", "60000", timeout=90)
        if rc == 0:
            break
        msg = err or out
        if "agent_pane_busy" in msg:
            time.sleep(0.3)
            continue
        if "agent_name_taken" in msg:
            print("当前 session 已有 Manager")
            return 0
        print(f"启动总管 agent 失败: {msg}", file=sys.stderr)
        return 1
    else:
        print("总管 pane 一直未就绪", file=sys.stderr)
        return 1

    manager_md = _manager_prompt_path()
    with open(manager_md, encoding="utf-8") as f:
        body = f.read()
    prompt = (
        "【运行环境】\n"
        f"插件目录: {PLUGIN_ROOT}\n"
        f"状态目录: {STATE_DIR}\n"
        f"任务目录: {TASKS_DIR}\n"
        f"workspace: {ws}\n"
        f"当前目录: {cwd}\n"
        f"操作 task 命令: python \"{os.path.join(PLUGIN_ROOT, 'groupchat.py')}\" ...\n\n"
        + body
    )
    rc, out, err = herdr("agent", "prompt", name, prompt)
    if rc != 0:
        print(f"发送开场提示失败: {err or out}", file=sys.stderr)
        return 1
    print(f"已启动总管 tab: {name} ({new_pane})")
    return 0


def _find_current_task():
    if os.path.exists(CURRENT_TASK):
        name = open(CURRENT_TASK, encoding="utf-8").read().strip()
        tdir = os.path.join(TASKS_DIR, name)
        if name and os.path.isdir(tdir):
            return tdir
    if not os.path.isdir(TASKS_DIR):
        return None
    dirs = [d for d in os.listdir(TASKS_DIR)
            if os.path.exists(os.path.join(TASKS_DIR, d, "meta.json"))]
    dirs.sort(key=lambda d: os.path.getmtime(os.path.join(TASKS_DIR, d)), reverse=True)
    for d in dirs:
        meta = json.load(open(os.path.join(TASKS_DIR, d, "meta.json"), encoding="utf-8"))
        if meta.get("status", "active") == "active":
            return os.path.join(TASKS_DIR, d)
    return None


def end_task():
    tdir = _find_current_task()
    if not tdir:
        print("没有找到进行中的 task")
        return 0
    tid = os.path.basename(tdir)
    meta_path = os.path.join(tdir, "meta.json")
    if not os.path.exists(meta_path):
        print(f"task {tid} 没有 meta.json，无法知道要关哪些 tab")
        return 1
    meta = json.load(open(meta_path, encoding="utf-8"))
    closed = 0
    for worker, info in (meta.get("workers") or {}).items():
        tab_id = info.get("tab_id")
        if not tab_id:
            continue
        rc, out, err = herdr("tab", "close", tab_id)
        print(f"关闭 {worker} ({tab_id}): {'ok' if rc == 0 else (err or out)}")
        closed += rc == 0
    meta["status"] = "closed"
    meta["closed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    if os.path.exists(CURRENT_TASK):
        os.remove(CURRENT_TASK)
    print(f"已结束 task: {tid}，关闭 {closed} 个 worker tab")
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "start-manager":
        return start_manager()
    if cmd == "end-task":
        return end_task()
    print("usage: plugin_actions.py start-manager|end-task", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
