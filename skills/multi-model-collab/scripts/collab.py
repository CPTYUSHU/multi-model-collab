#!/usr/bin/env python3
"""多模型协同调度脚本（multi-model-collab）。

主控 AI（Claude Code、Codex、Antigravity……）用它把任务书派给本机装好的其他 AI 命令行，
可以单派、几单并行、或让几家背靠背独立复核。结果都回到主控，执行者之间不互相传递。
只用 Python 标准库，3.8 及以上。

  python3 collab.py doctor [--quota]
  python3 collab.py run agy "任务书" [--edit] [--model M] [--effort E] [--cd 目录]
  python3 collab.py fanout plan.json [--max-parallel 3]
  python3 collab.py review "审阅任务书" --workers agy,codex [--cd 目录]
  python3 collab.py run grok "调研题"      # 实时信息调研，经 Grok Bot 例程的 Webhook（要先配置，见 grok_research.py）

任务书可以写成 @文件路径（从文件读）或 -（从标准输入读）。
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

VERSION = "0.2.0"
COLLAB_HOME = Path(os.environ.get("COLLAB_HOME") or "~/.multi-model-collab").expanduser()
DEFAULT_TIMEOUT = 1800
ARG_LIMIT = 24000          # 任务书再长就落盘让执行者自己读（Windows 命令行上限约 32K 字符）
MAX_DEPTH = 1              # 执行者不能再往下派单，防止层层转包
BIG_FILE = 20 * 1024 * 1024  # 比这大的未提交文件用 大小+修改时间 代替内容指纹

MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\-\[\]]{0,79}")
EFFORT_RE = re.compile(r"[a-z]{1,12}")
LEVEL_SUFFIX = re.compile(r"-(none|minimal|low|medium|high|xhigh|max)$")
UUID_RE = re.compile(r"session id:\s*([0-9a-fA-F-]{36})")
CMD_META = re.compile(r'[&|<>^%!"\r\n]')   # Windows cmd.exe 会再解析的字符

TEXT = {
    "zh": {
        "ask": "只读：不要修改、新建或删除任何文件，不要运行会改动文件的命令。",
        "edit": ("可以修改任务书允许范围内的文件；不要运行命令或测试（验证由主控负责），"
                 "不要提交、推送或删除文件，不要碰范围以外的东西。"),
        "review": ("你是几位独立审阅者之一，其他模型也在同时审同一份材料，你看不到它们的意见，它们也看不到你的。"
                   "只根据你自己读到的材料下结论；每条问题写明位置（文件:行号或段落）、为什么是问题、有多确定。"
                   "只读：不要修改任何文件。"),
        "preamble": ("【协同任务说明】你是多模型协同里的一名执行者。任务书由主控 AI 写给你，结果交回主控汇总审核。"
                     "模式：{mode}。{rule}没有人能回答你的提问，需要拍板的事写清楚停在哪、需要谁决定。"
                     "不对外发送任何东西，不改全局配置、密钥和账号。不要读 .git 这类版本库内部目录。"
                     "某个文件或操作被拒绝，就跳过它、在回答里注明，继续完成其余部分。先给结论。"
                     "改了文件的，最后列出改动清单（文件路径和一句话说明）。\n\n【任务】\n"),
        "longbrief": "完整任务书在这个文件里，先完整读取它，再照做：{path}",
    },
    "en": {
        "ask": "Read-only: do not modify, create or delete any file, and do not run commands that change files.",
        "edit": ("You may edit files within the scope the brief allows. Do not run commands or tests (the orchestrator "
                 "verifies), do not commit, push or delete files, and touch nothing outside that scope."),
        "review": ("You are one of several independent reviewers. Other models are reviewing the same material at the same "
                   "time; you cannot see their opinions and they cannot see yours. Base every conclusion on what you read "
                   "yourself; for each issue give the location (file:line or section), why it is a problem and how sure "
                   "you are. Read-only: do not modify any file."),
        "preamble": ("[Collaboration brief] You are one worker in a multi-model collaboration. The orchestrator AI wrote "
                     "this brief and will review and merge your result. Mode: {mode}. {rule} Nobody can answer questions; "
                     "if something needs a decision, say where you stopped and who must decide. Send nothing externally; "
                     "do not change global config, keys or accounts. Do not read version-control internals such as .git. "
                     "If a file or action is denied, skip it, say so in your answer and finish the rest. Lead with the "
                     "conclusion. If you changed files, end with a list of changes (path and one line each).\n\n[Task]\n"),
        "longbrief": "The full brief is in this file. Read all of it first, then do what it says: {path}",
    },
}

# 随附的 Grok 调研脚本；路径里的花括号要转义，免得被当成模板占位符
GROK_SCRIPT = str(Path(__file__).resolve().with_name("grok_research.py")).replace("{", "{{").replace("}", "}}")

# 内置执行者。模板里的 {bin} {prompt} {model} {effort} {session} {out_file} {cd} {dir} 会被替换。
PRESETS: dict = {
    "agy": {
        "bin": "agy",
        "family": "gemini",
        "about": "Google Antigravity 命令行（Gemini 4 Neon / Carbon / Hydrogen，也能选 Claude）",
        "cmd": ["{bin}", "-p", "{prompt}", "--output-format", "json"],
        # 不加 --mode 时 agy 会自动执行终端命令（实测能建文件），只读必须用 plan 模式
        "ask_args": ["--mode", "plan"],
        # 计划模式下 agy 只有 read_file：不能列目录、不能搜索，终端命令一跑就被拒、整轮作废（1.5.28 实测）
        "ask_note": {
            "zh": "你现在处在只读的计划模式，只能用 read_file 读文件；终端命令一律会被拒绝，而且一被拒绝整轮就作废，"
                  "所以不要运行任何终端命令。按任务书和后面附的文件清单里的路径读；还需要别的文件，就在回答里写明要哪些。",
            "en": "You are in read-only plan mode and can only read files with read_file. Every terminal command is "
                  "denied, and a denial ends the whole turn, so do not run terminal commands. Read the paths given in "
                  "the brief and in the file list below; if you need other files, say which ones in your answer. ",
        },
        "file_list": True,
        "edit_args": ["--mode", "accept-edits"],
        "model_args": ["--model", "{model}"],
        "effort_args": ["--effort", "{effort}"],
        "resume_args": ["--conversation", "{session}"],
        "add_dir_args": ["--add-dir", "{dir}"],
        "level_suffix_conflict": True,
        "reads_files": True,
        "parse": "agy",
        "version_cmd": ["{bin}", "--version"],
        "quota_cmd": ["{bin}", "usage"],
    },
    "claude": {
        "bin": "claude",
        "family": "claude",
        "about": "Claude Code 命令行（Opus / Fable / Sonnet / Haiku）",
        "cmd": ["{bin}", "-p", "{prompt}", "--output-format", "json", "--permission-mode", "dontAsk",
                "--disallowedTools", "Bash", "NotebookEdit", "WebFetch", "WebSearch"],
        "ask_args": ["--allowedTools", "Read", "Glob", "Grep"],
        "edit_args": ["--allowedTools", "Read", "Glob", "Grep", "Edit", "Write"],
        "model_args": ["--model", "{model}"],
        "effort_args": ["--effort", "{effort}"],
        "resume_args": ["--resume", "{session}"],
        "add_dir_args": ["--add-dir", "{dir}"],
        "efforts": ["low", "medium", "high", "xhigh", "max"],
        "env": "claude",
        "reads_files": True,
        "parse": "claude",
        "version_cmd": ["{bin}", "--version"],
    },
    "codex": {
        "bin": "codex",
        "family": "openai",
        "about": "OpenAI Codex 命令行（codex exec）",
        "cmd": ["{bin}", "exec", "--skip-git-repo-check", "--color", "never", "-C", "{cd}", "-o", "{out_file}"],
        "ask_args": ["-s", "read-only"],
        "edit_args": ["-s", "workspace-write"],
        "model_args": ["-m", "{model}"],
        "effort_args": ["-c", "model_reasoning_effort=\"{effort}\""],
        "resume_args": ["resume", "{session}"],
        "tail": ["{prompt}"],
        "reads_files": True,
        "parse": "file",
        "version_cmd": ["{bin}", "--version"],
    },
    # Grok 没有通用的官方命令行，用随附的 grok_research.py：经 Grok Bot 例程的 Webhook 发题，等 Grok 把回答写回本机
    "grok": {
        "bin": sys.executable or "python3",
        "family": "xai",
        "about": "Grok 实时信息调研（经 Grok Bot 例程的 Webhook 发题、自动收回答案；要先配置，见 references/workers.md）",
        "cmd": ["{bin}", GROK_SCRIPT, "ask", "{prompt}"],
        "ask_note": {
            "zh": "你的活是查公开的实时信息（X、新闻、政策、舆情等），不读也不改这台电脑上的项目文件。"
                  "唯一的例外：按后面的【调研规矩】把回答写进指定的回答文件。",
            "en": "Your job is to research public, real-time information (X, news, policy, public sentiment). Do not "
                  "read or change project files on this computer. The one exception: write your answer to the reply "
                  "file named in the research rules below. ",
        },
        "env": "grok",
        "parse": "text",
        "version_cmd": ["{bin}", GROK_SCRIPT, "check"],
    },
}
FILE_LIST_LIMIT = 300
TEMPLATE_KEYS = ("cmd", "ask_args", "edit_args", "model_args", "effort_args", "resume_args", "add_dir_args",
                 "tail", "version_cmd", "quota_cmd")
PLACEHOLDERS = ("bin", "prompt", "model", "effort", "session", "out_file", "cd", "dir")

# 嵌套在 Claude Code 里调用 claude 时要清掉的宿主变量（不清会被当成同一个会话的子进程）
HOST_ENV_PREFIXES = ("CLAUDECODE", "CLAUDE_CODE_", "CLAUDE_SSH_", "CLAUDE_AGENT_SDK_", "CLAUDE_PREVIEW_")
HOST_ENV_NAMES = {"CLAUDE_PID", "CLAUDE_EFFORT"}
KEEP_ENV = {"CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"}
CLAUDE_SECRETS = ("CLAUDE_CODE_OAUTH_TOKEN", "COLLAB_CLAUDE_TOKEN_FILE")
GROK_SECRETS = ("COLLAB_GROK_URL", "COLLAB_GROK_KEY")

ACTIVE: set = set()
ACTIVE_LOCK = threading.Lock()
PRINT_LOCK = threading.Lock()


class UsageError(Exception):
    pass


# ---------------------------------------------------------------- 执行者

def load_workers(extra_file: str | None) -> dict:
    workers = {k: dict(v) for k, v in PRESETS.items()}
    for f in (COLLAB_HOME / "workers.json", Path(extra_file).expanduser() if extra_file else None):
        if not f or not f.exists():
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise UsageError(f"读不了执行者配置 {f}：{e}")
        if not isinstance(data, dict):
            raise UsageError(f"{f} 的最外层要是一个 JSON 对象")
        raw = data["workers"] if "workers" in data else data
        if not isinstance(raw, dict):
            raise UsageError(f"{f} 里的 workers 要是一个 JSON 对象")
        for name, spec in raw.items():
            if name.startswith("_"):
                continue
            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name) or not isinstance(spec, dict):
                raise UsageError(f"{f} 里的执行者 {name!r} 写法不对（名字小写字母开头，只用 a-z 0-9 - _；内容要是对象）")
            # 写了 cmd 就是整体替换，不继承内置的参数；只改个别字段（比如 bin 的路径）时逐字段合并
            merged = dict(spec) if "cmd" in spec else {**workers.get(name, {}), **spec}
            merged = {k: v for k, v in merged.items() if v is not None}     # 写 null 表示删掉这个字段
            for key in ("bin", "cmd", "parse"):
                if key not in merged:
                    raise UsageError(f"{f} 里的执行者 {name} 缺少 {key}")
            if merged["parse"] not in ("agy", "claude", "file", "text"):
                raise UsageError(f"{f} 里的执行者 {name} 的 parse 只能是 agy / claude / file / text")
            note = merged.get("ask_note", "")
            if not (isinstance(note, str) or (isinstance(note, dict)
                                              and all(isinstance(v, str) for v in note.values()))):
                raise UsageError(f"{f} 里的执行者 {name} 的 ask_note 要是字符串，或 {{\"zh\": …, \"en\": …}}")
            for key in TEMPLATE_KEYS:
                parts = merged.get(key, [])
                if not isinstance(parts, list) or not all(isinstance(x, str) for x in parts):
                    raise UsageError(f"{f} 里的执行者 {name} 的 {key} 要是字符串列表")
                try:
                    for part in parts:
                        part.format(**{k: "x" for k in PLACEHOLDERS})
                except (KeyError, IndexError, ValueError) as e:
                    raise UsageError(f"{f} 里的执行者 {name} 的参数模板写错了（{e!r}）；占位符只能用 "
                                     f"{', '.join('{' + k + '}' for k in PLACEHOLDERS)}，字面的花括号要写成 {{{{ }}}}")
            workers[name] = merged
    return workers


def which(w: dict) -> str | None:
    return shutil.which(os.path.expanduser(w["bin"]))


def is_batch(path: str) -> bool:
    return os.name == "nt" and path.lower().endswith((".cmd", ".bat"))


def worker_env(w: dict) -> dict:
    env = dict(os.environ)
    env["COLLAB_DEPTH"] = str(int(env.get("COLLAB_DEPTH", "0") or 0) + 1)
    token_file = env.pop("COLLAB_CLAUDE_TOKEN_FILE", None)
    if w.get("env") == "claude":
        for k in list(env):
            if (k.startswith(HOST_ENV_PREFIXES) or k in HOST_ENV_NAMES) and k not in KEEP_ENV:
                env.pop(k)
        if token_file and not env.get("CLAUDE_CODE_OAUTH_TOKEN"):
            try:
                env["CLAUDE_CODE_OAUTH_TOKEN"] = Path(token_file).expanduser().read_text(encoding="utf-8").strip()
            except OSError:
                pass
    else:
        for k in CLAUDE_SECRETS:         # Claude 的长期令牌不给别家执行者
            env.pop(k, None)
    if w.get("env") != "grok":
        for k in GROK_SECRETS:           # Grok 例程的 Webhook 地址和 key 只给 grok 执行者
            env.pop(k, None)
    return env


# ---------------------------------------------------------------- 单子

class Job:
    def __init__(self, worker: str, task: str, mode: str = "ask", model: str | None = None,
                 effort: str | None = None, cd: str | None = None, timeout: int = DEFAULT_TIMEOUT,
                 resume: str | None = None, raw: bool = False, jid: str | None = None):
        self.worker, self.task, self.mode = worker, task, mode
        self.model, self.effort, self.resume, self.raw = model, effort, resume, raw
        self.cd = Path(cd or os.getcwd()).expanduser().resolve()
        self.timeout = timeout
        self.id = jid or worker
        self.check_changes = True
        self.check_note = ""


def check_job(job: Job, workers: dict) -> None:
    if job.worker not in workers:
        raise UsageError(f"不认识执行者 {job.worker!r}；可用：{', '.join(sorted(workers))}（自定义见 workers.example.json）")
    w = workers[job.worker]
    if job.mode not in ("ask", "edit", "review"):
        raise UsageError(f"[{job.id}] 模式只能是 ask / edit / review，收到 {job.mode!r}")
    if not job.task.strip():
        raise UsageError(f"[{job.id}] 任务书是空的")
    if not isinstance(job.timeout, int) or job.timeout <= 0:
        raise UsageError(f"[{job.id}] 超时要是正整数秒，收到 {job.timeout!r}")
    if not job.cd.is_dir():
        raise UsageError(f"[{job.id}] 工作目录不存在：{job.cd}")
    if job.mode == "edit" and "edit_args" not in w:
        raise UsageError(f"执行者 {job.worker} 没配置改文件模式（edit_args），只能做只读任务")
    if job.model is not None and not MODEL_RE.fullmatch(job.model):
        raise UsageError(f"模型名 {job.model!r} 不合规（字母数字开头，只用字母数字和 . _ : / - [ ]）")
    if job.model and "model_args" not in w:
        raise UsageError(f"执行者 {job.worker} 没配置模型参数（model_args）")
    uses_model = any("{model}" in p for key in ("cmd", "tail") for p in w.get(key, []))
    if uses_model and not job.model:
        raise UsageError(f"执行者 {job.worker} 的命令里要填模型，派单时加 --model")
    if job.effort is not None:
        if not EFFORT_RE.fullmatch(job.effort):
            raise UsageError(f"力度 {job.effort!r} 不合规（小写英文单词，如 low / medium / high / xhigh）")
        if w.get("efforts") and job.effort not in w["efforts"]:
            raise UsageError(f"{job.worker} 的力度只能是 {' / '.join(w['efforts'])}，收到 {job.effort}")
        if "effort_args" not in w:
            raise UsageError(f"执行者 {job.worker} 没配置力度参数（effort_args）")
    if w.get("level_suffix_conflict") and job.model and job.effort and LEVEL_SUFFIX.search(job.model):
        base = LEVEL_SUFFIX.sub("", job.model)
        raise UsageError(f"{job.model} 的名字里已经带了档位，不能再加 --effort。二选一："
                         f"只写 --model {job.model}，或写 --model {base} --effort {job.effort}")
    if job.resume is not None:
        if "resume_args" not in w:
            raise UsageError(f"执行者 {job.worker} 不支持续接会话")
        if not re.fullmatch(r"[A-Za-z0-9._:\-]{1,128}", job.resume):
            raise UsageError(f"会话号 {job.resume!r} 不合规")


def read_task(text: str, base: Path | None = None) -> str:
    if text == "-":
        return sys.stdin.read()
    if text.startswith("@"):
        p = Path(text[1:]).expanduser()
        if base is not None and not p.is_absolute():
            p = base / p
        try:
            return p.read_text(encoding="utf-8")
        except OSError as e:
            raise UsageError(f"读不了任务书文件 {p}：{e}")
    return text


# ---------------------------------------------------------------- 运行

def git_root(cd: Path) -> Path | None:
    try:
        p = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=str(cd), capture_output=True,
                           text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(p.stdout.strip()) if p.returncode == 0 and p.stdout.strip() else None


def fingerprint(f: Path) -> str:
    try:
        if f.is_symlink():
            return "link:" + os.readlink(f)
        if not f.is_file():
            return "dir-or-missing"
        st = f.stat()
        if st.st_size > BIG_FILE:
            return f"size:{st.st_size}:{st.st_mtime_ns}"
        return hashlib.sha1(f.read_bytes()).hexdigest()
    except OSError:
        return "unreadable"


def snapshot(root: Path | None) -> dict | None:
    """仓库里所有未提交改动的文件 -> 状态和内容指纹。不是 git 仓库返回 None。
    被 .gitignore 忽略的文件不在检查范围内。"""
    if root is None:
        return None
    try:
        p = subprocess.run(["git", "status", "--porcelain", "-uall", "-z"], cwd=str(root),
                           capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    out: dict = {}
    entries = p.stdout.decode("utf-8", "replace").split("\0")
    i = 0
    while i < len(entries):
        e = entries[i]
        i += 1
        if len(e) < 4:
            continue
        status, path = e[:2], e[3:]
        out[path] = (status, fingerprint(root / path))
        if status[0] in "RC" and i < len(entries):      # 改名：下一项是旧路径，也记下来
            old = entries[i]
            i += 1
            out[old] = ("R-from", fingerprint(root / old))
    return out


def changed_files(before: dict | None, after: dict | None) -> list | None:
    if before is None or after is None:
        return None
    paths = set(before) | set(after)
    return sorted(p for p in paths if before.get(p) != after.get(p))


class RepoLock:
    """同一个仓库同一时间只让一个改文件的单子跑。POSIX 上跨进程（文件锁）；Windows 上只在同一次调用内有效。"""
    _local: dict = {}
    _guard = threading.Lock()

    def __init__(self, key: Path):
        self.key = str(key)
        with RepoLock._guard:
            self.tlock = RepoLock._local.setdefault(self.key, threading.Lock())
        self.fh = None

    def __enter__(self):
        self.tlock.acquire()
        try:
            import fcntl
        except ImportError:
            return self
        d = COLLAB_HOME / "locks"
        d.mkdir(parents=True, exist_ok=True)
        self.fh = open(d / (hashlib.sha1(self.key.encode()).hexdigest()[:16] + ".lock"), "w")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self.fh:
            import fcntl
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
        self.tlock.release()


def kill_tree(proc: subprocess.Popen) -> None:
    """停掉执行者和它拉起的所有子进程。"""
    if os.name != "posix":
        # Windows 上 npm 装的命令是 .cmd 包装，真正干活的是它拉起的 node 进程，要连根停
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        return
    for sig, wait in ((signal.SIGTERM, 15), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def run_proc(cmd: list, cwd: Path, rec: Path, timeout: int, env: dict) -> tuple:
    so_path, se_path = rec / "stdout.txt", rec / "stderr.txt"
    kw: dict = {"start_new_session": True} if os.name == "posix" else {
        "creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    with so_path.open("w", encoding="utf-8") as so, se_path.open("w", encoding="utf-8") as se:
        proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=so, stderr=se, stdin=subprocess.DEVNULL, env=env, **kw)
        with ACTIVE_LOCK:
            ACTIVE.add(proc)
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            rc = None
        except BaseException:              # Ctrl+C 等：执行者在独立的进程组里收不到，要主动停掉
            kill_tree(proc)
            raise
        finally:
            with ACTIVE_LOCK:
                ACTIVE.discard(proc)
    return (rc, so_path.read_text(encoding="utf-8", errors="replace"),
            se_path.read_text(encoding="utf-8", errors="replace"))


def last_json(text: str) -> dict:
    """取输出里最后一个 JSON 对象（允许前面有提示行、JSON 跨多行）。"""
    text = (text or "").strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        pass
    dec = json.JSONDecoder()
    pos = len(text)
    while True:
        pos = text.rfind("{", 0, pos)
        if pos < 0:
            return {}
        try:
            data, end = dec.raw_decode(text, pos)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and not text[end:].strip():
            return data


def parse_output(kind: str, rc, so: str, se: str, out_file: Path) -> tuple:
    """返回 (是否成功, 回答, 会话号)。"""
    if kind == "agy":
        d = last_json(so)
        ans = str(d.get("response") or d.get("result") or "").strip()
        ok = rc == 0 and str(d.get("status", "SUCCESS")).upper() == "SUCCESS" and bool(ans)
        return ok, ans, d.get("conversation_id")
    if kind == "claude":
        d = last_json(so)
        ans = str(d.get("result") or "").strip()
        return rc == 0 and not d.get("is_error") and bool(ans), ans, d.get("session_id")
    if kind == "file":
        try:
            ans = out_file.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            ans = ""
        m = UUID_RE.search(se) or UUID_RE.search(so)
        return rc == 0 and bool(ans), ans, m.group(1) if m else None
    ans = so.strip()
    return rc == 0 and bool(ans), ans, None


def failure_hint(worker: str, rc, so: str, se: str) -> str:
    low = (so + "\n" + se).lower()
    if worker == "grok":
        return grok_hint(rc, so + "\n" + se)
    if rc is None:
        return "超时，已停掉。活太大就拆小，或用 --timeout 放宽。"
    if "headless mode cannot prompt" in low or "no output produced" in low or '"denied_actions"' in low:
        return (f"{worker} 有一步需要权限（常见是在只读模式下跑终端命令或想改文件，或读 .git 这类受保护路径），"
                "无头模式没法询问，被自动拒绝，整轮没有交回结果。用 --resume 接着这个会话，让它别再做那一步、"
                "直接交付，不用从头再读一遍。不要照原话加 --dangerously-skip-permissions，那会放开所有权限。")
    if any(s in low for s in ("quota", "rate limit", "usage limit", "resets at", "too many requests")):
        return f"{worker} 像是额度用完或被限速了。换一个执行者，或等额度恢复。"
    if re.search(r"\b401\b", low) or any(s in low for s in ("not logged in", "please run /login", "unauthorized",
                                                            "invalid api key", "sign in", "login required")):
        extra = ("经 SSH 或后台调用时读不到钥匙串：先运行 claude setup-token 拿长期令牌，"
                 "再把它放进环境变量 CLAUDE_CODE_OAUTH_TOKEN（或 COLLAB_CLAUDE_TOKEN_FILE 指向的文件）。"
                 if worker == "claude" else "在终端里运行一次它的登录命令。")
        return f"{worker} 没登录或登录失效。{extra}"
    if "model" in low and ("not supported" in low or "not found" in low or "does not exist" in low):
        return f"{worker} 不支持这个模型，或你的账号用不了它。用 --model 换一个你账号能用的模型。"
    return ""


def grok_hint(rc, text: str) -> str:
    """grok 的题发出去以后 Grok 在云端照样查，停掉本地进程不会撤回；提醒主控按单号收，别重发、白占每小时次数。"""
    sent = "调研单号" in text
    if rc is None:
        return ("等太久被停掉了。" + ("题已经发给 Grok，它可能还在查：按下面原话里的 collect 命令过一会儿再收，不要重发。"
                                 if sent else "题可能没发出去，看下面的原话。"))
    if rc == 3:
        return "Grok 还在查，题已经发出去了：过一会儿按下面的 collect 命令收，不要重发。"
    if re.search(r"\bHTTP 40[13]\b", text):
        return ("Grok 例程不认这个 Webhook key（可能换过了）。请你本人在自己的终端里重新运行 "
                "grok_research.py setup，或更新环境变量 COLLAB_GROK_KEY；key 不要贴进对话。")
    return ""


def last_error_line(so: str, se: str) -> str:
    """优先取以 ERROR/Error/错误 开头的最后一行，没有就取最后一行。"""
    lines = [x.strip() for x in (se or so or "").splitlines() if x.strip()]
    errs = [x for x in lines if re.match(r"(ERROR|Error|error|错误)[:：]", x)]
    return (errs or lines or [""])[-1][:500]


def must_spill(path: str, prompt: str) -> bool:
    """任务书要不要落盘：太长，或 Windows 上经 .cmd/.bat 包装调用且含 cmd.exe 会再解析的字符。"""
    return len(prompt) > ARG_LIMIT or (is_batch(path) and bool(CMD_META.search(prompt)))


def build_command(w: dict, job: Job, path: str, prompt: str, out_file: Path, brief_dir: Path | None) -> list:
    sub = {"bin": path, "prompt": prompt, "model": job.model or "", "effort": job.effort or "",
           "session": job.resume or "", "out_file": str(out_file), "cd": str(job.cd),
           "dir": str(brief_dir or "")}

    def fill(parts):
        return [str(p).format(**sub) for p in parts]

    mode_key = "edit_args" if job.mode == "edit" else "ask_args"
    cmd = fill(w["cmd"]) + fill(w.get(mode_key, []))
    if job.model:
        cmd += fill(w["model_args"])
    if job.effort:
        cmd += fill(w["effort_args"])
    if brief_dir is not None:
        cmd += fill(w.get("add_dir_args", []))
    if job.resume:
        cmd += fill(w["resume_args"])
    cmd += fill(w.get("tail", []))
    return cmd


def file_list(root: Path, lang: str, limit: int = FILE_LIST_LIMIT) -> str:
    """给不能自己列目录的执行者附一份文件清单（git 仓库用 git ls-files，否则遍历，跳过隐藏目录）。"""
    files: list = []
    try:
        p = subprocess.run(["git", "-c", "core.quotepath=off", "ls-files"], cwd=str(root), capture_output=True,
                           text=True, timeout=30)
        if p.returncode == 0:
            files = [x for x in p.stdout.splitlines() if x.strip()]
    except (OSError, subprocess.TimeoutExpired):
        files = []
    if not files:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "__pycache__"))
            files += [os.path.relpath(os.path.join(dirpath, f), root) for f in sorted(filenames) if not f.startswith(".")]
            if len(files) > limit:
                break
    if not files:
        return ""
    if lang == "en":
        head = f"\n\n[File list] Root: {root} (relative paths; join them with the root to read)\n"
        more = "\n... more files not listed; name the folders you need in your answer" if len(files) > limit else ""
    else:
        head = f"\n\n【文件清单】根目录：{root}（下面是相对路径，读的时候拼成绝对路径）\n"
        more = "\n……还有文件没列出，需要时在回答里写明要看哪个目录" if len(files) > limit else ""
    return head + "\n".join(files[:limit]) + more


def private_dir(d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(d, 0o700)


def new_record(job: Job) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    rec = COLLAB_HOME / "runs" / f"{stamp}-{re.sub(r'[^A-Za-z0-9_-]', '_', job.id)[:24]}-{secrets.token_hex(2)}"
    try:
        private_dir(COLLAB_HOME)                 # 任务书和输出只给自己看
        private_dir(COLLAB_HOME / "runs")
        rec.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise UsageError(f"记录目录写不进去：{rec}（{e.strerror}）。在 Codex 等沙箱里运行时，批准在沙箱外运行，"
                         "或把环境变量 COLLAB_HOME 设到一个可写的目录。")
    return rec


def run_job(job: Job, workers: dict, lang: str) -> dict:
    w = workers[job.worker]
    base = {"id": job.id, "worker": job.worker, "mode": job.mode, "model": job.model, "effort": job.effort,
            "cd": str(job.cd), "session": None, "changed": None, "warning": "", "note": "", "record": None}
    path = which(w)
    if not path:
        return {**base, "status": "失败", "seconds": 0,
                "answer": f"找不到 {w['bin']} 命令。先安装并登录它（见 references/workers.md），或换一个执行者。"}
    t = TEXT[lang]
    rule = t[job.mode]
    note = w.get("ask_note") if job.mode != "edit" else ""
    if isinstance(note, dict):
        note = note.get(lang) or note.get("zh") or ""
    if note:
        rule += note
    prompt = job.task if job.raw else t["preamble"].format(mode=job.mode, rule=rule) + job.task
    if w.get("file_list") and job.mode != "edit" and not job.resume and not job.raw:
        prompt += file_list(job.cd, lang)
    if prompt.startswith("-"):           # 以减号开头会被当成命令行选项
        prompt = " " + prompt
    rec = new_record(job)
    (rec / "task.md").write_text(prompt, encoding="utf-8")
    brief_dir = None
    if must_spill(path, prompt):
        if not w.get("reads_files"):
            raise UsageError(f"[{job.id}] 任务书太长（或在 Windows 上含 & | < > ^ % ! \" 这类字符），"
                             f"而 {job.worker} 不能自己读文件。缩短任务书或去掉这些字符再派。")
        brief_dir = rec
        prompt = t["longbrief"].format(path=rec / "task.md")
    out_file = rec / "answer.raw.txt"
    cmd = build_command(w, job, path, prompt, out_file, brief_dir)
    if is_batch(path):
        bad = [a for a in cmd[1:] if CMD_META.search(a)]
        if bad:
            raise UsageError(f"{job.worker} 在 Windows 上经 .cmd 包装调用，参数会被 cmd.exe 再解析一遍。"
                             f"这些参数里有特殊字符，不安全，没有派出：{bad[:3]}。"
                             "把项目目录或 COLLAB_HOME 换到不含 & | < > ^ % ! \" 的路径再试。")
    (rec / "command.json").write_text(json.dumps(
        {"argv": ["<任务书>" if a == prompt else a for a in cmd], "cwd": str(job.cd)}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    root = git_root(job.cd)
    note = job.check_note
    if job.mode != "edit" and not note:
        if root is None:
            note = "这个目录不是 git 仓库，没有检查执行者有没有改动文件。"
        elif not job.check_changes:
            note = "同一仓库里有改文件的单子在跑，这一单没做只读检查。"
    lock = RepoLock(root or job.cd) if job.mode == "edit" else None
    if lock:
        lock.__enter__()
    try:
        before = snapshot(root) if job.check_changes else None
        start = time.time()
        env = worker_env(w)
        env["COLLAB_LANG"] = lang                    # 随附脚本（如 grok_research.py）按它选说明的语言
        env["COLLAB_TIMEOUT"] = str(job.timeout)     # 让它赶在超时前自己收手、交回进度
        rc, so, se = run_proc(cmd, job.cd, rec, job.timeout, env)
        after = snapshot(root) if job.check_changes else None
    finally:
        if lock:
            lock.__exit__(None, None, None)
    secs = round(time.time() - start)
    ok, ans, session = parse_output(w["parse"], rc, so, se, out_file)
    changed = changed_files(before, after)
    status = "完成" if ok else ("超时" if rc is None else "失败")
    if not ok:
        hint = failure_hint(job.worker, rc, so, se)
        last = last_error_line(so, se)
        detail = ans or (f"原话：{last}" if last else "") or f"退出码 {rc}，没有回答。"
        ans = "\n".join(x for x in (hint, detail, "完整输出见记录目录里的 stdout.txt / stderr.txt。") if x)
    warning = ""
    if job.mode != "edit" and changed:
        warning = "只读任务期间仓库里有文件变了（执行者越权，或有别的程序同时在改），请逐个核对：" + "、".join(changed)
    res = {**base, "status": status, "seconds": secs, "answer": ans, "session": session or job.resume,
           "changed": changed, "warning": warning, "note": note, "record": str(rec)}
    (rec / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def run_many(jobs: list, workers: dict, lang: str, max_parallel: int) -> list:
    edit_roots = {str(git_root(j.cd) or j.cd) for j in jobs if j.mode == "edit"}
    for j in jobs:          # 同一仓库里有改文件的单子时，只读单子的越权检查会误报，关掉并在结果里注明
        if j.mode != "edit" and str(git_root(j.cd) or j.cd) in edit_roots:
            j.check_changes = False
    results: list = [None] * len(jobs)
    pool = cf.ThreadPoolExecutor(max_workers=max(1, min(max_parallel, len(jobs))))
    try:
        futs = {pool.submit(run_job, j, workers, lang): i for i, j in enumerate(jobs)}
        for f in cf.as_completed(futs):
            i = futs[f]
            try:
                results[i] = f.result()
            except Exception as e:  # noqa: BLE001  单子出错不拖垮其他单子
                j = jobs[i]
                results[i] = {"id": j.id, "worker": j.worker, "mode": j.mode, "model": j.model,
                              "effort": j.effort, "cd": str(j.cd), "status": "失败", "seconds": 0,
                              "answer": f"没有派出：{e}" if isinstance(e, UsageError)
                              else f"调度出错：{e.__class__.__name__}: {e}",
                              "session": None, "changed": None, "warning": "", "note": "", "record": None}
            with PRINT_LOCK:
                r = results[i]
                print(f"  [{r['id']}] {r['worker']} {r['status']}（{r['seconds']} 秒）", file=sys.stderr, flush=True)
    except KeyboardInterrupt:
        with ACTIVE_LOCK:
            for p in list(ACTIVE):
                kill_tree(p)
        pool.shutdown(wait=False)
        raise
    pool.shutdown(wait=True)
    return results


# ---------------------------------------------------------------- 输出

def render(results: list, title: str, review: bool = False) -> str:
    me = Path(__file__).resolve()
    lines = [f"## {title}", ""]
    for r in results:
        label = r["model"] or "默认模型"
        if r.get("effort"):
            label += f" · {r['effort']}"
        lines.append(f"### [{r['id']}] {r['worker']} · {label} · {r['status']} · {r['seconds']} 秒")
        lines.append("")
        lines.append(r["answer"] or "（没有回答）")
        lines.append("")
        if r.get("warning"):
            lines.append(f"**注意：** {r['warning']}")
        if r.get("note"):
            lines.append(f"说明：{r['note']}")
        if r["mode"] == "edit":
            ch = r.get("changed")
            lines.append("改动的文件：" + ("不是 git 仓库，没法自动列出，请自己核对" if ch is None
                                         else ("无" if not ch else "、".join(ch))))
        if r.get("record"):
            lines.append(f"记录：{r['record']}")
        if r.get("session"):
            lines.append(f"返工/追问接着这个会话：python3 \"{me}\" run {r['worker']} \"<意见>\" --resume {r['session']}"
                         + (" --edit" if r["mode"] == "edit" else "") + f" --cd \"{r['cd']}\"")
        lines.append("")
    if review:
        lines += ["---", "汇总提示（给主控）：先写下你自己的判断，再对照各家意见。几家都提到的算共识，直接改；"
                  "只有一家提到的，回原文核实后再定；互相矛盾或涉及取舍的，列出来交给用户拍板。"
                  "数字、法规、引用以原始出处为准，不以任何一家的说法为准。", ""]
    return "\n".join(lines)


def emit(results: list, title: str, as_json: bool, review: bool = False) -> int:
    if as_json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    else:
        print(render(results, title, review))
    return 0 if all(r["status"] == "完成" for r in results) else 1


# ---------------------------------------------------------------- 命令

def first_line(p: subprocess.CompletedProcess) -> str:
    text = (p.stdout or "").strip() or (p.stderr or "").strip()
    return text.splitlines()[0] if text else ""


def cmd_doctor(args, workers: dict) -> int:
    print(f"multi-model-collab {VERSION}；记录目录 {COLLAB_HOME}")
    for name, w in workers.items():
        path = which(w)
        if not path:
            print(f"- {name}：未安装（{w.get('about', w['bin'])}）")
            continue
        ver = ""
        if w.get("version_cmd"):     # 自定义执行者没配就不问版本，免得把 --version 当成问题发出去
            try:
                p = subprocess.run([x.format(bin=path) for x in w["version_cmd"]], capture_output=True, text=True,
                                   timeout=30, env=worker_env(w), stdin=subprocess.DEVNULL)
                ver = first_line(p)
            except (OSError, subprocess.TimeoutExpired):
                ver = "（取版本超时）"
        print(f"- {name}：{path} {ver}".rstrip())
        if args.quota and w.get("quota_cmd"):
            try:
                q = subprocess.run([x.format(bin=path) for x in w["quota_cmd"]], capture_output=True, text=True,
                                   timeout=90, env=worker_env(w), stdin=subprocess.DEVNULL)
                body = (q.stdout or "").strip() or (q.stderr or "").strip()
                print("  额度：\n    " + "\n    ".join(body.splitlines()))
            except (OSError, subprocess.TimeoutExpired):
                print("  额度：查询超时")
    if args.quota:
        print("Claude / Codex 的额度在各自宿主里看（Claude Code 输入 /usage，Codex 输入 /status；以你的版本为准）。")
    return 0


def cmd_run(args, workers: dict) -> int:
    job = Job(args.worker, read_task(args.task), "edit" if args.edit else "ask", args.model, args.effort,
              args.cd, args.timeout, args.resume, args.raw)
    check_job(job, workers)
    return emit([run_job(job, workers, args.lang)], "派单结果", args.json)


def cmd_fanout(args, workers: dict) -> int:
    plan_path = Path(args.plan).expanduser().resolve()
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise UsageError(f"读不了分派计划 {plan_path}：{e}")
    items = plan.get("jobs") if isinstance(plan, dict) else plan
    if not isinstance(items, list) or not items:
        raise UsageError("分派计划里没有 jobs 列表")
    base = plan_path.parent
    plan_cd = plan.get("cd") if isinstance(plan, dict) else None
    jobs, seen = [], set()
    for n, it in enumerate(items, 1):
        if not isinstance(it, dict):
            raise UsageError(f"第 {n} 单不是对象")
        jid = str(it.get("id") or f"{it.get('worker', '?')}-{n}")
        if jid in seen:
            raise UsageError(f"单号 {jid} 重复")
        seen.add(jid)
        if it.get("task_file"):
            task = read_task("@" + str(it["task_file"]), base)
        else:
            text = str(it.get("task") or "")
            task = "" if text == "-" else read_task(text, base)      # 计划里不支持从标准输入读
        # 计划里写的相对路径按计划文件所在目录算；命令行的 --cd 按当前目录算
        cd = it.get("cd") or plan_cd
        if cd:
            p = Path(cd).expanduser()
            cd = str(p if p.is_absolute() else base / p)
        else:
            cd = args.cd
        timeout = it.get("timeout", args.timeout)
        if isinstance(timeout, bool) or not isinstance(timeout, int):
            raise UsageError(f"[{jid}] timeout 要写秒数（整数），收到 {timeout!r}")
        job = Job(str(it.get("worker", "")), task, str(it.get("mode", "ask")), it.get("model"), it.get("effort"),
                  cd, timeout, it.get("resume"), bool(it.get("raw", False)), jid)
        check_job(job, workers)
        jobs.append(job)
    t0 = time.time()
    print(f"并行派出 {len(jobs)} 单（同时最多 {args.max_parallel} 单）……", file=sys.stderr, flush=True)
    results = run_many(jobs, workers, args.lang, args.max_parallel)
    return emit(results, f"分派结果（{len(jobs)} 单，总用时 {round(time.time() - t0)} 秒）", args.json)


def cmd_review(args, workers: dict) -> int:
    names = [x.strip() for x in args.workers.split(",") if x.strip()]
    if len(names) < 2:
        raise UsageError("背靠背复核至少要两个执行者，例如 --workers agy,codex")
    if len(set(names)) != len(names):
        raise UsageError("--workers 里有重复的执行者")
    bad = [x for x in (args.model or []) + (args.effort or []) if "=" not in x]
    if bad:
        raise UsageError(f"review 里 --model / --effort 要写成 执行者=值，例如 --model agy=gemini-4-carbon-high：{bad}")
    models = dict(x.split("=", 1) for x in args.model or [])
    efforts = dict(x.split("=", 1) for x in args.effort or [])
    stray = sorted((set(models) | set(efforts)) - set(names))
    if stray:
        raise UsageError(f"--model / --effort 里的 {', '.join(stray)} 不在 --workers 里")
    task = read_task(args.task)
    jobs = []
    for n in names:
        job = Job(n, task, "review", models.get(n), efforts.get(n), args.cd, args.timeout, None, args.raw, n)
        check_job(job, workers)
        jobs.append(job)
    fams = [workers[n].get("family") or n for n in names]
    if len(set(fams)) < len(fams):
        print("提醒：有两个执行者是同一家的模型，背靠背复核最好用不同家族。", file=sys.stderr)
    t0 = time.time()
    print(f"背靠背复核：{', '.join(names)} 同时开审……", file=sys.stderr, flush=True)
    results = run_many(jobs, workers, args.lang, len(jobs))
    return emit(results, f"背靠背复核结果（{len(jobs)} 家，总用时 {round(time.time() - t0)} 秒）", args.json, review=True)


def main(argv: list | None = None) -> int:
    lang_default = os.environ.get("COLLAB_LANG") or "zh"

    def globals_parser(suppress: bool) -> argparse.ArgumentParser:
        # 这两个选项放在子命令前后都认
        p = argparse.ArgumentParser(add_help=False)
        p.add_argument("--workers-file", default=argparse.SUPPRESS if suppress else None,
                       help="额外的执行者配置（JSON），格式见 workers.example.json")
        p.add_argument("--lang", choices=["zh", "en"], default=argparse.SUPPRESS if suppress else lang_default,
                       help="给执行者的说明用中文还是英文（默认 zh，也可设环境变量 COLLAB_LANG）")
        return p

    ap = argparse.ArgumentParser(prog="collab.py", parents=[globals_parser(False)],
                                 description="多模型协同：把任务派给其他 AI 命令行，并行或背靠背复核。")
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd")
    sub.required = True
    g = globals_parser(True)

    d = sub.add_parser("doctor", parents=[g], help="看本机装了哪些执行者")
    d.add_argument("--quota", action="store_true", help="顺便查能查的额度（目前是 agy）")

    def common(p):
        p.add_argument("--cd", help="执行者的工作目录（默认当前目录）")
        p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help=f"每单超时秒数（默认 {DEFAULT_TIMEOUT}）")
        p.add_argument("--json", action="store_true", help="输出 JSON 而不是 Markdown")
        p.add_argument("--raw", action="store_true", help="不加协同任务说明，原样发任务书")

    r = sub.add_parser("run", parents=[g], help="派一单")
    r.add_argument("worker")
    r.add_argument("task", help="任务书；@文件 从文件读；- 从标准输入读")
    r.add_argument("--edit", action="store_true", help="允许改文件（默认只读）")
    r.add_argument("--model")
    r.add_argument("--effort")
    r.add_argument("--resume", help="接着之前的会话（返工、追问、半路失败后接着跑）")
    common(r)

    f = sub.add_parser("fanout", parents=[g], help="按分派计划并行派多单")
    f.add_argument("plan", help="分派计划 JSON 文件")
    f.add_argument("--max-parallel", type=int, default=3)
    common(f)

    v = sub.add_parser("review", parents=[g], help="同一份审阅任务同时派给几家，背靠背独立复核")
    v.add_argument("task")
    v.add_argument("--workers", required=True, help="逗号分隔，例如 agy,codex")
    v.add_argument("--model", action="append", help="执行者=模型，可重复")
    v.add_argument("--effort", action="append", help="执行者=力度，可重复")
    common(v)

    args = ap.parse_args(argv)
    try:
        if int(os.environ.get("COLLAB_DEPTH", "0") or 0) >= MAX_DEPTH and args.cmd != "doctor":
            raise UsageError("你是被派出来的执行者，不能再往下派单。自己完成，或在回答里说明需要主控另派。")
        workers = load_workers(args.workers_file)
        if args.cmd == "fanout" and not 1 <= args.max_parallel <= 8:
            raise UsageError("--max-parallel 取 1 到 8")
        return {"doctor": cmd_doctor, "run": cmd_run, "fanout": cmd_fanout, "review": cmd_review}[args.cmd](args, workers)
    except UsageError as e:
        print(f"没有派出：{e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("已中断，正在运行的执行者都停掉了。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
