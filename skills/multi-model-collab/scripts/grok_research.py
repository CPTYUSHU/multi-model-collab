#!/usr/bin/env python3
"""Grok 调研通道（multi-model-collab 内置的 grok 执行者就是调用它）。

把调研题经 Grok Bot 例程的 Webhook 发给 Grok，等 Grok 把回答写回本机文件，再打印到标准输出。
Grok 写不了本机文件时，尽力从本机 Grok Bot 桌面端的聊天缓存里找回（缓存格式没有公开文档，可能失效）。
只用 Python 标准库，3.8 及以上。怎么在 Grok Bot 里建例程，见 references/workers.md 的 Grok 一节。

  python3 grok_research.py ask "<调研题>"        发题，等回答（默认最多 20 分钟）
  python3 grok_research.py collect <调研单号>     过一会儿再收某道题的回答
  python3 grok_research.py check                  看通道配好没有（不打印地址和 key）
  python3 grok_research.py setup                  在你自己的终端里存 Webhook 地址和 key

退出码：0 收到回答并已打印；3 题已发出但还没收到回答（输出里有调研单号和 collect 命令）；
        5 没发出去（网络、key、地址、限额）；2 用法或配置错误。

Webhook 地址和 key 从这两处读，环境变量优先；都不进仓库，也从不打印：
  环境变量 COLLAB_GROK_URL 和 COLLAB_GROK_KEY
  文件 ~/.multi-model-collab/grok.json（{"url": "https://…", "key": "…"}，权限必须是 600；用 setup 生成）
其他环境变量：COLLAB_HOME（记录目录，默认 ~/.multi-model-collab）、COLLAB_GROK_WAIT（前台最多等几秒；
  不设时经 collab.py 派单等到派单超时 COLLAB_TIMEOUT 前 30 秒，单独用等 1200 秒）、
  COLLAB_GROK_CACHE_DIR（Grok Bot 桌面端缓存目录，默认按系统找）、COLLAB_LANG（调研规矩用 zh 还是 en）。
  COLLAB_GROK_POLL、COLLAB_GROK_SETTLE 是测试用的轮询间隔和落定时间。
"""
from __future__ import annotations

import argparse
import base64
import getpass
import ipaddress
import json
import math
import os
import re
import secrets
import ssl
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

COLLAB_HOME = Path(os.environ.get("COLLAB_HOME") or "~/.multi-model-collab").expanduser()
CONFIG_FILE = COLLAB_HOME / "grok.json"
REPLY_DIR = COLLAB_HOME / "grok"
TASK_ID_RE = re.compile(r"grok-\d{8}-\d{6}-[0-9a-f]{4}")
MAX_ANSWER = 2 * 1024 * 1024               # 回答文件最多读这么多字节


def _num(name: str, default: float, low: float = 0.0) -> float:
    """读数值环境变量；不是有限数、或小于下限时用默认值。"""
    try:
        v = float(os.environ.get(name) or default)
    except ValueError:
        return default
    return v if math.isfinite(v) and v >= low else default


def default_wait() -> float:
    # 经 collab.py 派单时，赶在派单超时前 30 秒自己收手，让主控拿到调研单号和 collect 命令，而不是被硬停掉
    job = _num("COLLAB_TIMEOUT", 0)
    return _num("COLLAB_GROK_WAIT", max(1.0, job - 30) if job else 1200)


POLL = _num("COLLAB_GROK_POLL", 5, low=0.05)
SETTLE = _num("COLLAB_GROK_SETTLE", 2)    # 回答文件最后一次改动后再等几秒才读，免得读到写了一半的

RULES = {
    "zh": ("【调研规矩】只查公开信息。每条结论给出处链接和查询日期；X（推特）上的内容给帖子链接和发帖时间；"
           "法规、标准写到条款号。拿不准的写「待确认」，不要猜，不编数字、案例和引用。"
           "把完整回答用 Markdown（UTF-8）写进 reply_to 指的本机文件，这是你唯一可以写的文件；"
           "写不了就把回答发在聊天里，并附一个以 task_id 命名的文件。"
           "不改这台电脑上的其他文件，不对外发消息，不花钱。"),
    "en": ("[Research rules] Use public information only. Give a source link and the date you checked for every "
           "finding; for posts on X give the post link and when it was posted; cite laws and standards down to the "
           "clause. Mark anything you are unsure of as 'unconfirmed'; do not guess or invent numbers, cases or quotes. "
           "Write the full answer as Markdown (UTF-8) to the local file named in reply_to; that is the only file you "
           "may write. If you cannot write it, post the answer in the chat and attach a file named after task_id. "
           "Do not change any other file on this computer, send nothing externally, spend no money."),
}


class Fail(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


# ---------------------------------------------------------------- 配置

def check_url(url: str) -> None:
    """只接受 https；http 只允许发到本机回环地址（key 不出这台电脑，测试和本地转发用）。"""
    p = urllib.parse.urlsplit(url)
    try:
        p.port                             # 端口写错时这里报 ValueError
    except ValueError:
        p = None
    # 只收可见 ASCII：控制字符会让 http.client 在报错里带出地址原文
    if p is None or not p.hostname or any(not 33 <= ord(ch) <= 126 for ch in url):
        raise Fail(2, "Webhook 地址不像一个完整的网址（含空格、控制字符或非 ASCII 字符，或端口不对）。")
    if p.scheme == "https":
        return
    if p.scheme == "http":
        host = p.hostname
        try:
            if host == "localhost" or ipaddress.ip_address(host).is_loopback:
                return
        except ValueError:
            pass
    raise Fail(2, "Webhook 地址要用 https://（http 只允许发到本机 127.0.0.1）。")


def check_key(key: str) -> None:
    # HTTP 头只能放 ASCII；零宽空格、中文引号这类字符混进来，发题时才会炸，提前拦下
    if len(key) < 8 or any(not 33 <= ord(ch) <= 126 for ch in key):
        raise Fail(2, "Webhook key 太短，或混进了空格、换行、中文标点等字符，像是没复制完整。")


def load_config() -> tuple:
    """返回 (地址, key, 来自哪里)。"""
    url = os.environ.get("COLLAB_GROK_URL", "").strip()
    key = os.environ.get("COLLAB_GROK_KEY", "").strip()
    if url or key:
        if not (url and key):
            raise Fail(2, "环境变量 COLLAB_GROK_URL 和 COLLAB_GROK_KEY 要一起设。")
        source = "环境变量"
    else:
        if not CONFIG_FILE.is_file():
            raise Fail(2, f"还没配置 Grok 通道：在你自己的终端里运行 python3 \"{Path(__file__).resolve()}\" setup，"
                          "或设环境变量 COLLAB_GROK_URL 和 COLLAB_GROK_KEY（准备步骤见 references/workers.md 的 Grok 一节）。")
        if os.name == "posix" and CONFIG_FILE.stat().st_mode & 0o077:
            raise Fail(2, f"{CONFIG_FILE} 别人也能读，先运行 chmod 600 \"{CONFIG_FILE}\"。")
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            url, key = str(data.get("url", "")).strip(), str(data.get("key", "")).strip()
        except (OSError, ValueError, AttributeError):
            raise Fail(2, f"{CONFIG_FILE} 读不了，或不是 {{\"url\": …, \"key\": …}} 格式。")
        source = str(CONFIG_FILE)
    check_url(url)
    check_key(key)
    return url, key, source


# ---------------------------------------------------------------- 发题

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟着跳转：跳到别的主机会把 key 带过去。"""

    def redirect_request(self, *_args, **_kwargs):
        return None


def redact(text: str, url: str, key: str) -> str:
    """报错原文里可能带着地址或 key，打印前抹掉。"""
    path = urllib.parse.urlsplit(url).path
    for secret, label in ((url, "<Webhook 地址>"), (key, "<key>"), (path if len(path) > 1 else "", "<地址路径>")):
        if secret:
            text = text.replace(secret, label)
    return text


def post(url: str, key: str, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "multi-model-collab-grok"})
    handlers = [_NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context())]
    if urllib.parse.urlsplit(url).scheme == "http":
        handlers.append(urllib.request.ProxyHandler({}))   # 本机回环的明文请求不走代理，免得 key 明文发给代理
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=30) as resp:
            code = resp.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:  # noqa: BLE001  网络错误一律当没发出去
        reason = redact(str(getattr(e, "reason", "") or e), url, key)
        hint = ("（证书校验失败：python.org 装的 Python 在 macOS 上要先运行一次 Install Certificates.command）"
                if "CERTIFICATE_VERIFY_FAILED" in reason else "")
        raise Fail(5, f"没发出去：{type(e).__name__}（{reason[:160]}）{hint}")
    if 200 <= code < 300:          # 官方文档：200 表示例程接了单、开始跑，不表示跑完
        return
    hint = {401: "key 不对或已经换过", 403: "key 不对或已经换过", 404: "地址不对，或例程已删除",
            429: "超过了每小时的运行次数上限，过一会儿再发"}.get(code)
    if hint is None:
        hint = "跳转了，没有跟过去（免得 key 被带到别处），请核对地址" if 300 <= code < 400 else \
            "例程可能暂停了、key 换过了，或超过了每小时的运行次数上限"
    raise Fail(5, f"Grok 例程没有受理（HTTP {code}）：{hint}。")


def task_title(text: str) -> str:
    """标题取任务正文的第一行；collab.py 加了协同说明时，取【任务】/[Task] 后面那一行。"""
    found = [(text.find(m), m) for m in ("【任务】\n", "[Task]\n") if m in text]
    if found:
        pos, mark = min(found)             # 协同说明在最前面，取最先出现的那个标记
        text = text[pos + len(mark):]
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:40]
    return "调研"


def new_task_id() -> str:
    return f"grok-{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def private_dir(d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(d, 0o700)


# ---------------------------------------------------------------- 收回答

def reply_file(task_id: str) -> Path:
    return REPLY_DIR / f"{task_id}.md"


def from_file(task_id: str) -> tuple:
    """返回 (回答, 文件在不在)。文件刚写完、还没落定时回答为空，但文件在。
    不跟符号链接、只读普通文件：Grok 读的网页和帖子不可信，万一被诱导把回答文件做成指向密钥的链接，也读不出东西。"""
    p = reply_file(task_id)
    try:
        st = os.lstat(p)
    except OSError:
        return "", False
    if not stat.S_ISREG(st.st_mode) or time.time() - st.st_mtime < SETTLE:
        return "", True
    try:
        fd = os.open(str(p), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return "", True
            return f.read(MAX_ANSWER).decode("utf-8", "replace").strip(), True
    except OSError:
        return "", True


def cache_dir() -> Path:
    env = os.environ.get("COLLAB_GROK_CACHE_DIR")
    if env:
        return Path(env).expanduser()
    if sys.platform == "darwin":
        return Path("~/Library/Application Support/Grok Bot/sand-client-persistence").expanduser()
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base, "Grok Bot", "sand-client-persistence")
    return Path("~/.config/Grok Bot/sand-client-persistence").expanduser()


def _cache_key(filename: str) -> str:
    """缓存文件名是去掉补位的小写 base32，解出来是数据键名。"""
    k = filename[: -len(".blob")].upper()
    k += "=" * ((8 - len(k) % 8) % 8)
    try:
        return base64.b32decode(k).decode("utf-8", "replace")
    except (ValueError, TypeError):
        return ""


def from_chat_cache(task_id: str) -> str:
    """Grok 写不了本机文件时，回答发在聊天里、附一个以调研单号命名的文件。
    这里只读本机 Grok Bot 桌面端的对话缓存，只取附了这个文件的那一轮里的文字回答。
    缓存格式是从 macOS 版桌面端看出来的，没有公开文档；对不上就当还没收到，不报错。"""
    d = cache_dir()
    try:
        names = [f for f in os.listdir(d) if f.endswith(".blob")]
    except OSError:
        return ""
    best = ""
    for f in names:
        if ".transcript.replicas." not in _cache_key(f):
            continue
        try:
            raw = (d / f).read_text(encoding="utf-8")
            if task_id not in raw:
                continue
            entries = json.loads(raw)["value"]["entries"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if not isinstance(entries, list):
            continue
        for i, e in enumerate(entries):
            m = e.get("message") if isinstance(e, dict) else None
            # 附件名要正好是 <调研单号> 或 <调研单号>.md，同一轮（requestId 相同且不为空）里的文字才算回答
            if (not isinstance(m, dict) or Path(str(m.get("file_name", ""))).name not in (task_id, task_id + ".md")
                    or not e.get("requestId")):
                continue
            for prior in reversed(entries[:i]):
                said = prior.get("message") if isinstance(prior, dict) else None
                if (isinstance(said, dict) and said.get("type") == "text"
                        and prior.get("requestId") == e.get("requestId")):
                    words = str(said.get("content") or said.get("text") or "").strip()
                    if len(words) > len(best):
                        best = words
                    break
    return best


def collect(task_id: str) -> tuple:
    text, exists = from_file(task_id)
    if text:
        return text, "Grok 写回了本机文件"
    if exists:                             # 文件在但还没落定，等它写完，不去缓存里抢半截
        return "", ""
    text = from_chat_cache(task_id)
    return (text, "从本机 Grok Bot 聊天缓存里收回") if text else ("", "")


def print_answer(task_id: str, how: str, text: str) -> None:
    print(f"【Grok 调研 {task_id}｜{how}｜{datetime.now():%Y-%m-%d %H:%M} 收到】\n{text}", flush=True)


# ---------------------------------------------------------------- 命令

def collect_cmd(task_id: str) -> str:
    return f"python3 \"{Path(__file__).resolve()}\" collect {task_id}"


def cmd_ask(args) -> int:
    question = args.question.strip()
    if not question:
        raise Fail(2, "调研题是空的。")
    wait = default_wait() if args.wait is None else args.wait
    if not (math.isfinite(wait) and wait >= 0):
        raise Fail(2, "--wait 要写不小于 0 的秒数。")
    url, key, _source = load_config()
    lang = "en" if (os.environ.get("COLLAB_LANG") or "zh") == "en" else "zh"
    task_id = new_task_id()
    private_dir(COLLAB_HOME)
    private_dir(REPLY_DIR)
    post(url, key, {"task_id": task_id, "title": args.title or task_title(question),
                    "text": question + "\n\n" + RULES[lang], "reply_to": str(reply_file(task_id))})
    # 先在标准错误里留下单号：外层超时把这个进程停掉时，主控还能按单号去收
    print(f"已发给 Grok，调研单号 {task_id}；没等到回答时运行：{collect_cmd(task_id)}", file=sys.stderr, flush=True)
    deadline = time.monotonic() + wait
    while True:
        text, how = collect(task_id)
        if text:
            print_answer(task_id, how, text)
            return 0
        left = deadline - time.monotonic()
        if left <= 0:
            print(f"还没收到回答，Grok 可能还在查（调研单号 {task_id}）。题已经发出去了，不要重发；"
                  f"过一会儿运行：{collect_cmd(task_id)}")
            return 3
        time.sleep(min(POLL, left))


def cmd_collect(args) -> int:
    if not TASK_ID_RE.fullmatch(args.task_id):
        raise Fail(2, f"调研单号 {args.task_id!r} 不对，应该像 grok-20261211-093000-1a2b。")
    text, how = collect(args.task_id)
    if not text:
        print(f"{args.task_id} 还没收到回答。过一会儿再运行：{collect_cmd(args.task_id)}")
        return 3
    print_answer(args.task_id, how, text)
    return 0


def cmd_check(_args) -> int:
    try:
        _url, _key, source = load_config()
    except Fail as e:
        print(f"Grok 调研通道还不能用：{e}")
        return 2
    print(f"Grok 调研通道已配置（Webhook 地址和 key 来自{source}）")
    return 0


def save_config(url: str, key: str) -> None:
    """原子地写 grok.json：先写一个只有自己能读的新临时文件，再替换过去；失败不留半截。"""
    private_dir(COLLAB_HOME)
    fd, tmp = tempfile.mkstemp(prefix=".grok.", suffix=".tmp", dir=str(COLLAB_HOME))   # 新建，权限 600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"url": url, "key": key}, f)
        os.replace(tmp, CONFIG_FILE)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    if os.name == "posix":
        os.chmod(CONFIG_FILE, 0o600)


def cmd_setup(_args) -> int:
    if not sys.stdin.isatty():
        raise Fail(2, "这一步要你本人在自己的终端里运行：地址和 key 不能经过 AI 对话或别的程序。")
    print(f"把 Grok 例程的 Webhook 地址和 key 存到 {CONFIG_FILE}（只有你自己能读）。")
    print("在 Grok Bot 桌面端打开这个例程，Webhook 一栏里有 POST 地址和 key，各有复制按钮。\n")
    url = input("第一步：粘贴 POST 地址，回车：\n").strip()
    check_url(url)
    key = getpass.getpass("第二步：粘贴 key（屏幕上不显示，这是正常的），回车：\n").strip()
    check_key(key)
    save_config(url, key)
    print(f"\n存好了。试一下：python3 \"{Path(__file__).resolve()}\" ask \"只回复 OK，不用查资料\"")
    return 0


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(prog="grok_research.py", description="经 Grok Bot 例程的 Webhook 派调研题、收回答。")
    sub = ap.add_subparsers(dest="cmd")
    sub.required = True
    a = sub.add_parser("ask", help="发题并等回答")
    a.add_argument("question", help="调研题")
    a.add_argument("--title", help="给 Grok 看的一句话标题（默认取题目第一行）")
    a.add_argument("--wait", type=float, help="前台最多等几秒（默认见文件开头的说明）")
    c = sub.add_parser("collect", help="收某道题的回答")
    c.add_argument("task_id")
    sub.add_parser("check", help="看通道配好没有")
    sub.add_parser("setup", help="存 Webhook 地址和 key（只能在你自己的终端里运行）")
    args = ap.parse_args(argv)
    try:
        return {"ask": cmd_ask, "collect": cmd_collect, "check": cmd_check, "setup": cmd_setup}[args.cmd](args)
    except Fail as e:
        print(f"错误：{e}", file=sys.stderr)
        return e.code
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
