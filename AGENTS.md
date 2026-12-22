# AGENTS.md

## 项目定位

`herdr-taskflow` 是 herdr 多 agent 任务编排器。核心流程是「总分总 + 同题竞争」：

1. 总管给一个总 task，招多个**不同** agent 当 worker；
2. 统一 brief 并发派发，先让每个 worker 只列计划 `workers/<worker>/.taskflow/plan.md`；用户审阅并提意见直到同意后，才执行并输出 `workers/<worker>/.taskflow/result.md`；
3. 总管收集结果、实名对比、选赢家，写 `report.md`（仅供用户参考，最终由用户定夺）。

只做「同一项工作，多个不同 agent 竞争」；隔离方式支持 **workspace**（各自目录）和 **worktree**（用户指定 Git 项目，每个 worker 一个独立 worktree + 分支 `taskflow/<task>/<worker>`）。「不同工作分给多个同类 agent」很多工具原生支持，本项目不做。

## 任务目录约定（Task）

```
<output_dir>/<简单任务名>-<YYYYMMDDHHMM>/
  task.md                 # 总管写的总任务
  meta.json               # 状态与 worker tab 绑定
  workers/
    <worker>/             # worker 工作目录；worktree 模式下就是 git worktree
      .taskflow/          # 不提交 git 的产物（plan.md / result.md / 截图 / 日志）
  report.md               # 总管汇总
```

`output_dir` 在 `config.json` 配置，默认 `~/herdr-tasks`。

- 任务目录名：简单任务名 + `-` + 年月日时分（如 `tasks/saas-review-202612182045/`）。
  - 简单任务名去掉空格和路径非法字符，保留中文。
- 两种模式下每个 worker 的工作目录都是 `workers/<worker>/`，不提交 git 的产物统一放在其 `.taskflow/` 子目录。
- 目录名用 worker 名（如 `w-pi`、`w-codex`）。
- `task new` 只建 task 目录和空的 `workers/`；`task new --isolation worktree --repo <git> --base <ref>` 会解析并记录 `repo`、`base_ref` 和 `base_commit`。
- `workers/<worker>/` 在 `task worktree` / `task bind` 时创建；worktree 模式下该目录直接是 git worktree（`.taskflow/` 自动加入 git exclude），清理随 `task rm`。

## 清理

- 删除 task = 删除整个 `tasks/<目录名>/`，worker 输出随任务目录一并清除，不残留。
- `task rm` 删除前打印将删除的文件清单。

## 配置文件

仓库根目录 `config.json`：

```json
{
  "rounds": 3,
  "output_dir": "~/herdr-tasks"
}
```

- `rounds` 默认三轮。
- `output_dir` 任务输出目录，默认 `~/herdr-tasks`。
- `groupchat.py round` 默认读取 `config.json` 的 `rounds`；命令行 `--rounds N` 可临时覆盖。
- 配置文件缺失或非法时回退默认 3 轮。

## 命令

- `groupchat.py task new "<任务名>" [--isolation workspace|worktree] [--repo <git> --base <ref>]` — 建 task 目录 + `task.md` + meta
- `groupchat.py task worktree <task> <worker>` — worktree 模式创建并打印 worker 的 worktree 路径
- `groupchat.py task bind <task> <worker> <tab_id> <pane_id> <agent>` — 绑定 worker tab（并补建 workers/<worker>/ 或 worktree）
- `groupchat.py task list` — 列出 task（名字、时间、大小）
- `groupchat.py task rm <目录名>` — 删整个 task 目录（worktree 模式同时清理 worktree 和分支）
- 查看某 worker 产物：`workers/<worker>/.taskflow/`

## 测试与 CI

- 单元测试在 `tests/`，使用 Python 标准库 `unittest`：`python -m unittest discover -s tests -v`。
- GitHub Actions 工作流 `.github/workflows/ci.yml` 在 push / PR 时运行测试与语法检查。

## 兼容

- 现有平铺的 `outbox/`、`room.jsonl` 保留不动。
