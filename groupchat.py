# -*- coding: utf-8 -*-
"""极简 herdr 群聊转发器 / Minimal herdr group chat relay.

用法:
  python groupchat.py init [--force]          # 生成默认 roster.json
  python groupchat.py post "消息内容"          # 人工发一条
  python groupchat.py round [--rounds N]       # 跑 N 轮 (默认 1)
  python groupchat.py log [-n N] [--follow]    # 看最近 N 条 / 持续跟踪
  python groupchat.py status                   # 看成员角色

目录约定（作为 herdr 插件运行时自动使用插件自己的目录）:
  roster.json         -> HERDR_PLUGIN_CONFIG_DIR (回退到脚本目录)
  room.jsonl / outbox -> HERDR_PLUGIN_STATE_DIR  (回退到脚本目录)
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.environ.get("HERDR_PLUGIN_CONFIG_DIR") or BASE
STATE_DIR = os.environ.get("HERDR_PLUGIN_STATE_DIR") or BASE
ROSTER_FILE = os.path.join(CONFIG_DIR, "roster.json")
CONFIG_FILE = os.path.join(BASE, "config.json")
ROOM_FILE = os.path.join(STATE_DIR, "room.jsonl")
OUTBOX = os.path.join(STATE_DIR, "outbox")
DEFAULT_ROUNDS = 3
DEFAULT_OUTPUT_DIR = "~/herdr-tasks"
EXAMPLE_ROSTER = os.path.join(BASE, "roster.example.json")
HERDR = os.environ.get("HERDR_BIN_PATH") or shutil.which("herdr") or "herdr"
CONTEXT_MSGS = 20      # 提示词里带多少条最近记录
MAX_TEXT = 200         # 单条发言截断长度

DEFAULT_ROSTER = {
    "speakers": [
        {"name": "agent1", "pane": "w1:p1"},
        {"name": "agent2", "pane": "w1:p2"},
        {"name": "agent3", "pane": "w1:p3"},
    ],
    "observers": [
        {"name": "agent4", "pane": "w1:p4"},
        {"name": "agent5", "pane": "w1:p5"},
    ],
}


def load_roster():
    with open(ROSTER_FILE, encoding="utf-8") as f:
        return json.load(f)


def load_config():
    cfg = {"rounds": DEFAULT_ROUNDS, "output_dir": DEFAULT_OUTPUT_DIR}
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        rounds = int(raw.get("rounds", DEFAULT_ROUNDS))
        if rounds > 0:
            cfg["rounds"] = rounds
        out = raw.get("output_dir")
        if isinstance(out, str) and out.strip():
            cfg["output_dir"] = out.strip()
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return cfg


def tasks_dir():
    return os.path.expanduser(load_config()["output_dir"])


def current_task_file():
    return os.path.join(tasks_dir(), ".current-task")


def make_task_name(name):
    """简单任务名 + 年月日时分。"""
    slug = re.sub(r'[<>:"/\\|?*\s]+', "-", name.strip())
    slug = re.sub(r"-+", "-", slug).strip("-.") or "task"
    return f"{slug}-{time.strftime('%Y%m%d%H%M')}"


def load_room():
    if not os.path.exists(ROOM_FILE):
        return []
    msgs = []
    with open(ROOM_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                msgs.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return msgs


def append_msg(msgs, sender, text):
    msg = {
        "seq": (msgs[-1]["seq"] + 1) if msgs else 1,
        "from": sender,
        "text": text,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    msgs.append(msg)
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(ROOM_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(msg, ensure_ascii=False) + "\n")
    return msg


def fmt_context(msgs):
    tail = msgs[-CONTEXT_MSGS:]
    if not tail:
        return "(暂无消息)"
    return "\n".join(f"[{m['seq']}] {m['from']}: {m['text']}" for m in tail)


def herdr_prompt(pane, text, timeout_sec):
    """返回 (ok, err)。--wait 等待 agent 回到 settled 状态。"""
    cmd = [HERDR, "agent", "prompt", pane, text, "--wait",
           "--timeout", str(int(timeout_sec * 1000))]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           timeout=timeout_sec + 15)
    except subprocess.TimeoutExpired:
        return False, "timeout"
    except OSError as e:
        return False, str(e)[:120]
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "").strip()
        try:
            err = json.loads(err).get("error", {}).get("code", err)
        except Exception:
            pass
        return False, err[:120]
    return True, ""


def speaker_prompt(name, ctx, outfile):
    return (
        f"【群聊】你是群成员「{name}」。以下是群里最近的聊天记录：\n"
        f"{ctx}\n\n"
        f"请以「{name}」的身份，只说一句要在群里说的话"
        f"（中文，不超过 80 字，不要带自己的名字前缀，不要用引号包起来）。"
        f"用 write 工具把这句纯文本写入 {outfile}（覆盖写入），"
        f"不要调用其他工具，不要做别的事，写完就结束。"
    )


def observer_prompt(name, ctx):
    return (
        f"【群聊围观】你是群成员「{name}」，在群里只看不说。"
        f"以下是群里最近的聊天记录：\n{ctx}\n\n"
        f"看一遍就行，不要回复、不要调用任何工具、不要写任何文件。"
    )


def clean_outbox(name):
    os.makedirs(OUTBOX, exist_ok=True)
    path = os.path.join(OUTBOX, name + ".txt")
    if os.path.exists(path):
        os.remove(path)
    return path


def read_outbox(path, previous_text):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            raw = f.read().strip()
    except OSError:
        return None, "没写发言文件"
    if not raw:
        return None, "发言文件是空的"
    # 取第一行，只去掉可能自带的 "名字:" / "名字：" 前缀和引号
    line = raw.splitlines()[0].strip().strip('"“”')
    line = re.sub(r"^[A-Za-z0-9_\-]{1,12}\s*[:：]\s*", "", line).strip()
    line = line[:MAX_TEXT]
    if not line:
        return None, "发言被清理后为空"
    if line == previous_text:
        return None, "与上次发言重复"
    return line, ""


def run_round(roster, msgs, timeout_sec, quiet=False):
    speakers = roster.get("speakers", [])
    observers = roster.get("observers", [])
    prev = {s["name"]: None for s in speakers}
    for m in reversed(msgs):
        if m["from"] in prev and prev[m["from"]] is None:
            prev[m["from"]] = m["text"]
        if all(v is not None for v in prev.values()):
            break

    ctx = fmt_context(msgs)
    outfiles = {s["name"]: clean_outbox(s["name"]) for s in speakers}

    # 并发 prompt 发言者
    with ThreadPoolExecutor(max_workers=max(len(speakers), 1)) as ex:
        futs = {
            s["name"]: ex.submit(herdr_prompt, s["pane"],
                                 speaker_prompt(s["name"], ctx, outfiles[s["name"]]),
                                 timeout_sec)
            for s in speakers
        }
        results = {}
        for name, fut in futs.items():
            try:
                results[name] = fut.result()
            except Exception as e:
                results[name] = (False, str(e)[:100])

    said = 0
    for s in speakers:
        name = s["name"]
        ok, err = results[name]
        text, why = read_outbox(outfiles[name], prev[name])
        if text:
            append_msg(msgs, name, text)
            said += 1
            if not quiet:
                print(f"  {name}: {text}")
        else:
            reason = why if ok else f"{why} (prompt: {err})"
            if not quiet:
                print(f"  [{name} 跳过: {reason}]")
            append_msg(msgs, "system", f"{name} 未发言: {reason}")

    # 围观者：带着本轮更新后的记录读一遍，不发言
    if observers:
        ctx2 = fmt_context(msgs)

        def lurk(o):
            return herdr_prompt(o["pane"], observer_prompt(o["name"], ctx2), timeout_sec)

        with ThreadPoolExecutor(max_workers=len(observers)) as ex:
            for o, (ok, err) in zip(observers, ex.map(lurk, observers)):
                if not ok and not quiet:
                    print(f"  [{o['name']} 围观 prompt 失败: {err}]")
    return said


def cmd_init(args):
    if os.path.exists(ROSTER_FILE) and not args.force:
        print(f"已存在: {ROSTER_FILE}（要覆盖加 --force）")
        return
    os.makedirs(CONFIG_DIR, exist_ok=True)
    src = EXAMPLE_ROSTER if os.path.exists(EXAMPLE_ROSTER) else None
    if src:
        shutil.copyfile(src, ROSTER_FILE)
    else:
        with open(ROSTER_FILE, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_ROSTER, f, ensure_ascii=False, indent=2)
            f.write("\n")
    print(f"已写入: {ROSTER_FILE}")
    print("编辑它，把 pane 换成 herdr 里实际的 pane id（herdr pane list）")


def cmd_post(args):
    msgs = load_room()
    m = append_msg(msgs, "user", args.text)
    print(f"[{m['seq']}] user: {m['text']}")


def cmd_round(args):
    roster = load_roster()
    msgs = load_room()
    if not msgs:
        print("房间还是空的，先 post 一条开场消息吧", file=sys.stderr)
        sys.exit(1)
    rounds = args.rounds if args.rounds is not None else load_config()["rounds"]
    for i in range(rounds):
        print(f"===== 第 {i + 1}/{rounds} 轮 =====")
        t0 = time.time()
        said = run_round(roster, msgs, args.timeout)
        print(f"--- 本轮 {said} 人发言，耗时 {time.time() - t0:.0f}s，累计 {len(load_room())} 条 ---")


def cmd_log(args):
    if not args.follow:
        for m in load_room()[-args.n:]:
            print(f"[{m['seq']}] {m['from']}: {m['text']}")
        return
    seen = set()
    while True:
        msgs = load_room()
        for m in msgs:
            key = (m.get("seq"), m.get("ts"))
            if key not in seen:
                seen.add(key)
                print(f"[{m['seq']}] {m['from']}: {m['text']}", flush=True)
        # 只保留最近 200 个 key，避免长期运行内存增长
        if len(seen) > 400:
            seen = set(list(seen)[-200:])
        time.sleep(1.0)


def _task_path(name):
    base = os.path.abspath(tasks_dir())
    path = os.path.abspath(os.path.join(base, name))
    if os.path.dirname(path) != base:
        raise ValueError("task 目录名非法")
    return path


def _run_git(repo, *args):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip()[-300:])
    return p.stdout.strip()


def _safe_worker(worker):
    if not re.fullmatch(r"[A-Za-z0-9._-]+", worker) or worker in (".", ".."):
        raise ValueError(f"worker 名非法: {worker}")
    return worker


def _branch_name(tid, worker):
    raw = f"taskflow/{tid}/{worker}"
    raw = re.sub(r"[\s~^:?*\[\\]", "-", raw)
    raw = re.sub(r"\.{2,}", ".", raw)
    raw = re.sub(r"/{2,}", "/", raw)
    return raw.strip("/.") or f"taskflow/{worker}"


def _ensure_gitignore_taskflow(wpath):
    """让 worktree 里的 .taskflow/ 不进入 git status/diff。"""
    try:
        exclude = _run_git(wpath, "rev-parse", "--git-path", "info/exclude")
        if not os.path.isabs(exclude):
            exclude = os.path.join(wpath, exclude)
        os.makedirs(os.path.dirname(exclude), exist_ok=True)
        text = ""
        if os.path.exists(exclude):
            with open(exclude, encoding="utf-8", errors="replace") as f:
                text = f.read()
        if ".taskflow/" not in text.splitlines():
            with open(exclude, "a", encoding="utf-8") as f:
                if text and not text.endswith("\n"):
                    f.write("\n")
                f.write(".taskflow/\n")
    except Exception:
        pass


def _ensure_worktree(tdir, meta, worker):
    """为 worktree 任务准备 worker 的 worktree，返回 worker meta。"""
    if meta.get("isolation") != "worktree":
        return None
    repo = meta.get("repo")
    if not repo or not os.path.isdir(repo):
        raise RuntimeError(f"git 仓库不存在: {repo}")
    base = meta.get("base_commit") or "HEAD"
    workers = meta.setdefault("workers", {})
    info = workers.setdefault(worker, {})
    wpath = info.get("worktree") or os.path.join(tdir, "workers", worker)
    branch = info.get("branch") or _branch_name(meta.get("task_id") or os.path.basename(tdir), worker)
    os.makedirs(os.path.join(tdir, "workers"), exist_ok=True)
    if not os.path.isdir(wpath):
        _run_git(repo, "worktree", "add", "-b", branch, wpath, base)
    _ensure_gitignore_taskflow(wpath)
    os.makedirs(os.path.join(wpath, ".taskflow"), exist_ok=True)
    info["worktree"] = wpath
    info["branch"] = branch
    info["base_commit"] = base
    return info


def cmd_task(args):
    if args.task_cmd == "new":
        isolation = getattr(args, "isolation", None) or "workspace"
        repo = base = base_ref = None
        if isolation == "worktree":
            if not getattr(args, "repo", None):
                print("worktree 模式必须用 --repo 指定 Git 项目路径", file=sys.stderr)
                sys.exit(1)
            if not getattr(args, "base", None):
                print("worktree 模式必须用 --base 指定基准 commit/分支/tag", file=sys.stderr)
                sys.exit(1)
            try:
                repo = os.path.abspath(os.path.expanduser(args.repo))
                repo = os.path.abspath(_run_git(repo, "rev-parse", "--show-toplevel"))
                base_ref = args.base.strip()
                base = _run_git(repo, "rev-parse", f"{base_ref}^{{commit}}")
            except Exception as e:
                print(f"无效的 Git 仓库或 base: {e}", file=sys.stderr)
                sys.exit(1)
        tid = make_task_name(args.name)
        tdir = _task_path(tid)
        os.makedirs(os.path.join(tdir, "workers"), exist_ok=True)
        task_file = os.path.join(tdir, "task.md")
        if not os.path.exists(task_file):
            with open(task_file, "w", encoding="utf-8") as f:
                f.write(f"# {args.name}\n")
        meta_file = os.path.join(tdir, "meta.json")
        if not os.path.exists(meta_file):
            meta = {"task_id": tid, "title": args.name,
                    "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "status": "active", "isolation": isolation,
                    "workers": {}}
            if isolation == "worktree":
                meta["repo"] = repo
                meta["base_ref"] = base_ref
                meta["base_commit"] = base
            with open(meta_file, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
        with open(current_task_file(), "w", encoding="utf-8") as f:
            f.write(tid)
        if isolation == "worktree":
            print(f"已创建: {tdir} (worktree, repo={repo}, base={base_ref} -> {base[:12]})")
        else:
            print(f"已创建: {tdir}")
    elif args.task_cmd == "bind":
        try:
            tdir = _task_path(args.name)
        except ValueError as e:
            print(e, file=sys.stderr)
            sys.exit(1)
        meta_file = os.path.join(tdir, "meta.json")
        if not os.path.exists(meta_file):
            print(f"task 不存在或没有 meta.json: {tdir}", file=sys.stderr)
            sys.exit(1)
        try:
            worker = _safe_worker(args.worker)
            with open(meta_file, encoding="utf-8") as f:
                meta = json.load(f)
            try:
                if meta.get("isolation") == "worktree":
                    _ensure_worktree(tdir, meta, worker)
                else:
                    wdir = os.path.join(tdir, "workers", worker)
                    os.makedirs(os.path.join(wdir, ".taskflow"), exist_ok=True)
            except Exception as e:
                print(f"创建 worker 目录/worktree 失败: {e}", file=sys.stderr)
                sys.exit(1)
            info = meta.setdefault("workers", {}).setdefault(worker, {})
            info.update({"tab_id": args.tab_id, "pane_id": args.pane_id, "agent": args.agent})
            with open(meta_file, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
        except ValueError as e:
            print(e, file=sys.stderr)
            sys.exit(1)
        print(f"已绑定 {worker} -> {args.tab_id}")
    elif args.task_cmd == "worktree":
        try:
            tdir = _task_path(args.name)
            worker = _safe_worker(args.worker)
        except ValueError as e:
            print(e, file=sys.stderr)
            sys.exit(1)
        meta_file = os.path.join(tdir, "meta.json")
        if not os.path.exists(meta_file):
            print(f"task 不存在或没有 meta.json: {tdir}", file=sys.stderr)
            sys.exit(1)
        with open(meta_file, encoding="utf-8") as f:
            meta = json.load(f)
        if meta.get("isolation") != "worktree":
            print("该 task 不是 worktree 隔离模式", file=sys.stderr)
            sys.exit(1)
        try:
            info = _ensure_worktree(tdir, meta, worker)
        except Exception as e:
            print(f"创建 worktree 失败: {e}", file=sys.stderr)
            sys.exit(1)
        with open(meta_file, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        print(info["worktree"])
    elif args.task_cmd == "list":
        tdir_base = tasks_dir()
        if not os.path.isdir(tdir_base):
            print("暂无 task")
            return
        for name in sorted(os.listdir(tdir_base)):
            tdir = os.path.join(tdir_base, name)
            if not os.path.isdir(tdir):
                continue
            size = sum(os.path.getsize(os.path.join(r, f))
                       for r, _, fs in os.walk(tdir) for f in fs)
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(tdir)))
            print(f"{name}\t{ts}\t{size}B")
    elif args.task_cmd == "rm":
        try:
            tdir = _task_path(args.name)
        except ValueError as e:
            print(e, file=sys.stderr)
            sys.exit(1)
        if not os.path.isdir(tdir):
            print(f"不存在: {tdir}", file=sys.stderr)
            sys.exit(1)
        meta_file = os.path.join(tdir, "meta.json")
        if os.path.exists(meta_file):
            try:
                with open(meta_file, encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                meta = {}
            if meta.get("isolation") == "worktree" and meta.get("repo"):
                repo = meta["repo"]
                for worker, info in (meta.get("workers") or {}).items():
                    wpath = info.get("worktree")
                    branch = info.get("branch")
                    if wpath:
                        print(f"删除 worktree: {wpath}")
                        try:
                            _run_git(repo, "worktree", "remove", "--force", wpath)
                        except Exception as e:
                            print(f"  warning: {e}", file=sys.stderr)
                    if branch:
                        print(f"删除分支: {branch}")
                        try:
                            _run_git(repo, "branch", "-D", branch)
                        except Exception as e:
                            print(f"  warning: {e}", file=sys.stderr)
                try:
                    _run_git(repo, "worktree", "prune")
                except Exception:
                    pass
        for r, _, fs in os.walk(tdir):
            for f in fs:
                print(os.path.join(r, f))
        shutil.rmtree(tdir)
        cur = current_task_file()
        if os.path.exists(cur) and open(cur, encoding="utf-8").read().strip() == args.name:
            os.remove(cur)
        print(f"已删除: {tdir}")


def cmd_status(args):
    roster = load_roster()
    print("发言者:")
    for s in roster.get("speakers", []):
        print(f"  {s['name']:6s} {s['pane']}")
    print("围观者:")
    for o in roster.get("observers", []):
        print(f"  {o['name']:6s} {o['pane']}")
    print(f"roster: {ROSTER_FILE}")
    print(f"room:   {ROOM_FILE}")


def main():
    ap = argparse.ArgumentParser(description="herdr 极简群聊转发器 / Minimal herdr group chat relay")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="生成默认 roster.json")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_post = sub.add_parser("post", help="人工发一条消息")
    p_post.add_argument("text")
    p_post.set_defaults(func=cmd_post)

    p_round = sub.add_parser("round", help="跑一轮/多轮群聊")
    p_round.add_argument("--rounds", type=int, default=None,
                         help="轮数 (默认读 config.json，未配置为 3)")
    p_round.add_argument("--timeout", type=float, default=100.0,
                         help="单个 agent 的等待秒数 (默认 100)")
    p_round.set_defaults(func=cmd_round)

    p_log = sub.add_parser("log", help="看聊天记录")
    p_log.add_argument("-n", type=int, default=50)
    p_log.add_argument("--follow", action="store_true", help="持续跟踪新消息")
    p_log.set_defaults(func=cmd_log)

    p_status = sub.add_parser("status", help="看成员角色")
    p_status.set_defaults(func=cmd_status)

    p_task = sub.add_parser("task", help="管理 task 目录")
    task_sub = p_task.add_subparsers(dest="task_cmd", required=True)
    p_tnew = task_sub.add_parser("new", help="创建 task 目录")
    p_tnew.add_argument("name")
    p_tnew.add_argument("--isolation", choices=["workspace", "worktree"], default="workspace")
    p_tnew.add_argument("--repo", help="Git 项目路径（worktree 模式必填）")
    p_tnew.add_argument("--base", help="基准 commit / 分支 / tag（worktree 模式必填）")
    task_sub.add_parser("list", help="列出 task")
    p_twork = task_sub.add_parser("worktree", help="为 worktree 任务的 worker 创建 worktree")
    p_twork.add_argument("name")
    p_twork.add_argument("worker")
    p_trm = task_sub.add_parser("rm", help="删除整个 task 目录")
    p_trm.add_argument("name")
    p_tbind = task_sub.add_parser("bind", help="记录 worker 对应的 tab")
    p_tbind.add_argument("name")
    p_tbind.add_argument("worker")
    p_tbind.add_argument("tab_id")
    p_tbind.add_argument("pane_id")
    p_tbind.add_argument("agent")
    p_task.set_defaults(func=cmd_task)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
