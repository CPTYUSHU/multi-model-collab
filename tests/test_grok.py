"""grok 执行者（grok_research.py）的测试：用本机的假 Webhook 冒充 Grok Bot 例程，不调用真的 Grok。

    python3 tests/test_grok.py
"""
from __future__ import annotations

import base64
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "multi-model-collab" / "scripts"
COLLAB = SCRIPTS / "collab.py"
GROK = SCRIPTS / "grok_research.py"
PY = sys.executable
KEY = "test-key-0123456789"
ANSWER = "## 结论\nX 上的讨论集中在三点。[来源](https://example.com/a)"


class FakeGrok:
    """假的 Grok 例程 Webhook。behavior：
    write：受理，稍后像 Grok 一样把回答写进 reply_to；silent：受理但不回答；
    整数：直接回这个 HTTP 状态码；redirect：302 跳到 /elsewhere。"""

    def __init__(self):
        self.behavior = "write"
        self.requests: list = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.requests.append({"path": self.path, "headers": dict(self.headers),
                                      "body": json.loads(body.decode("utf-8"))})
                b = fake.behavior
                if b == "redirect" and self.path != "/elsewhere":
                    self.send_response(302)
                    self.send_header("Location", "/elsewhere")
                    self.end_headers()
                    return
                if isinstance(b, int):
                    self.send_response(b)
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                if b == "write":
                    target = Path(fake.requests[-1]["body"]["reply_to"])
                    threading.Timer(0.3, fake.write_answer, args=(target,)).start()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/hook"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def write_answer(target: Path) -> None:
        tmp = target.with_suffix(".tmp")
        tmp.write_text(ANSWER, encoding="utf-8")
        tmp.replace(target)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def cache_blob(cache: Path, key: str, value: dict) -> None:
    """按 Grok Bot 桌面端的缓存规矩存一份：文件名是去掉补位的小写 base32 键名。"""
    name = base64.b32encode(key.encode("utf-8")).decode("ascii").rstrip("=").lower() + ".blob"
    (cache / name).write_text(json.dumps({"value": value}, ensure_ascii=False), encoding="utf-8")


def load_grok(home: Path):
    """按给定的 COLLAB_HOME 载入 grok_research 模块（模块载入时读这个环境变量）。"""
    with mock.patch.dict(os.environ, {"COLLAB_HOME": str(home)}):
        spec = importlib.util.spec_from_file_location("grok_research_under_test", GROK)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
    return m


class GrokTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="grok-test-"))
        self.home = self.tmp / "home"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        self.grok = FakeGrok()
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("COLLAB_", "FAKE_")) and k not in ("XAI_API_KEY",)}
        env.update({"COLLAB_HOME": str(self.home), "COLLAB_GROK_URL": self.grok.url, "COLLAB_GROK_KEY": KEY,
                    "COLLAB_GROK_POLL": "0.1", "COLLAB_GROK_SETTLE": "0", "COLLAB_GROK_WAIT": "10",
                    # 指向一个空目录，测试时不去读这台电脑上真的 Grok Bot 缓存
                    "COLLAB_GROK_CACHE_DIR": str(self.tmp / "cache"),
                    # 故意设一个不通的代理：发往本机回环的明文请求必须绕开它，否则测试全挂
                    "HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9"})
        for k in ("NO_PROXY", "no_proxy"):
            env.pop(k, None)
        self.env = env

    def tearDown(self):
        self.grok.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_py(self, script: Path, *args, extra_env=None, drop=()):
        env = {k: v for k, v in {**self.env, **(extra_env or {})}.items() if k not in drop}
        p = subprocess.run([PY, str(script), *args], env=env, capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr

    def all_records(self) -> str:
        runs = self.home / "runs"
        if not runs.exists():
            return ""
        return "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in runs.rglob("*") if f.is_file())

    # ---- 经 collab.py 派单

    def test_run_grok_end_to_end(self):
        rc, out, err = self.run_py(COLLAB, "run", "grok", "X 上这周怎么评价某工具？要 5 条", "--cd", str(self.repo))
        self.assertEqual(rc, 0, out + err)
        self.assertIn("[grok] grok", out)
        self.assertIn("完成", out)
        self.assertIn("X 上的讨论集中在三点", out)
        self.assertIn("Grok 写回了本机文件", out)
        self.assertEqual(len(self.grok.requests), 1)
        req = self.grok.requests[0]
        self.assertEqual(req["headers"]["Authorization"], "Bearer " + KEY)
        self.assertTrue(req["headers"]["Content-Type"].startswith("application/json"))
        body = req["body"]
        self.assertEqual(set(body), {"task_id", "title", "text", "reply_to"})
        self.assertRegex(body["task_id"], r"^grok-\d{8}-\d{6}-[0-9a-f]{4}$")
        self.assertEqual(body["title"], "X 上这周怎么评价某工具？要 5 条")       # 标题取【任务】后面那一行
        self.assertIn("【协同任务说明】", body["text"])
        self.assertIn("唯一的例外：按后面的【调研规矩】", body["text"])            # 只读说明里给回答文件开了口子
        self.assertIn("【调研规矩】", body["text"])
        self.assertIn("X 上这周怎么评价某工具", body["text"])
        reply = Path(body["reply_to"])
        self.assertEqual(reply, self.home / "grok" / (body["task_id"] + ".md"))
        self.assertEqual((self.home / "grok").stat().st_mode & 0o777, 0o700)
        # 地址和 key 不出现在输出和记录目录里
        for text in (out, err, self.all_records()):
            self.assertNotIn(KEY, text)
            self.assertNotIn(self.grok.url, text)

    def test_english_rules(self):
        rc, out, err = self.run_py(COLLAB, "--lang", "en", "run", "grok", "What is X saying about it?",
                                   "--cd", str(self.repo))
        self.assertEqual(rc, 0, out + err)
        text = self.grok.requests[0]["body"]["text"]
        self.assertIn("[Collaboration brief]", text)
        self.assertIn("[Research rules]", text)
        self.assertEqual(self.grok.requests[0]["body"]["title"], "What is X saying about it?")

    def test_not_configured(self):
        rc, out, err = self.run_py(COLLAB, "run", "grok", "查一下", "--cd", str(self.repo),
                                   drop=("COLLAB_GROK_URL", "COLLAB_GROK_KEY"))
        self.assertEqual(rc, 1)
        self.assertIn("失败", out)
        self.assertIn("setup", out)
        self.assertEqual(self.grok.requests, [])
        rc, out, err = self.run_py(COLLAB, "doctor", drop=("COLLAB_GROK_URL", "COLLAB_GROK_KEY"))
        self.assertEqual(rc, 0, err)
        self.assertIn("Grok 调研通道还不能用", out)

    def test_doctor_does_not_print_secrets(self):
        rc, out, err = self.run_py(COLLAB, "doctor")
        self.assertEqual(rc, 0, err)
        self.assertIn("Grok 调研通道已配置（Webhook 地址和 key 来自环境变量）", out)
        self.assertNotIn(KEY, out + err)
        self.assertNotIn(self.grok.url, out + err)
        self.assertEqual(self.grok.requests, [])                                # 查状态不发题

    def test_grok_is_read_only_and_text_only(self):
        rc, _o, err = self.run_py(COLLAB, "run", "grok", "改文件", "--edit", "--cd", str(self.repo))
        self.assertEqual(rc, 2)
        self.assertIn("只能做只读任务", err)
        rc, _o, err = self.run_py(COLLAB, "run", "grok", "长" * 30000, "--cd", str(self.repo))
        self.assertEqual(rc, 2)
        self.assertIn("不能自己读文件", err)
        self.assertEqual(self.grok.requests, [])

    def test_bad_key_gives_setup_hint(self):
        self.grok.behavior = 401
        rc, out, err = self.run_py(COLLAB, "run", "grok", "查一下", "--cd", str(self.repo))
        self.assertEqual(rc, 1)
        self.assertIn("不认这个 Webhook key", out)
        self.assertIn("setup", out)
        self.assertNotIn(KEY, out + err)

    # ---- 直接用 grok_research.py

    def test_rate_limit_and_redirect(self):
        self.grok.behavior = 429
        rc, _o, err = self.run_py(GROK, "ask", "查一下")
        self.assertEqual(rc, 5)
        self.assertIn("每小时", err)
        self.grok.behavior = "redirect"
        rc, _o, err = self.run_py(GROK, "ask", "查一下")
        self.assertEqual(rc, 5)
        self.assertIn("没有跟过去", err)
        self.assertEqual([r["path"] for r in self.grok.requests], ["/hook", "/hook"])   # 没有带着 key 跟去别处

    def test_pending_then_collect(self):
        self.grok.behavior = "silent"
        rc, out, err = self.run_py(GROK, "ask", "查一下", extra_env={"COLLAB_GROK_WAIT": "0.5"})
        self.assertEqual(rc, 3)
        task_id = self.grok.requests[0]["body"]["task_id"]
        self.assertIn(f"collect {task_id}", out)
        self.assertIn(f"调研单号 {task_id}", err)            # 被外层超时停掉时，标准错误里也留着单号
        rc, out, _e = self.run_py(GROK, "collect", task_id)
        self.assertEqual(rc, 3)
        FakeGrok.write_answer(self.home / "grok" / f"{task_id}.md")
        rc, out, err = self.run_py(GROK, "collect", task_id)
        self.assertEqual(rc, 0, err)
        self.assertIn(ANSWER, out)
        rc, _o, err = self.run_py(GROK, "collect", "../../etc/passwd")
        self.assertEqual(rc, 2)

    def test_chat_cache_fallback(self):
        cache = self.tmp / "cache"
        cache.mkdir()
        task_id = "grok-20261211-120000-abcd"
        cache_blob(cache, "bots.roster.last-roster", {"rows": []})
        cache_blob(cache, "x.transcript.replicas.bot-1", {"entries": [
            {"requestId": "r0", "message": {"type": "text", "content": "别的对话"}},
            {"requestId": "r1", "message": {"type": "text", "content": "聊天里的回答，附了文件"}},
            {"requestId": "r1", "message": {"type": "file", "file_name": f"{task_id}.md"}},
        ]})
        cache_blob(cache, "x.transcript.replicas.bot-2", {"entries": [
            {"requestId": "r9", "message": {"type": "text", "content": f"只提到 {task_id}，没附文件"}}]})
        rc, out, err = self.run_py(GROK, "collect", task_id)
        self.assertEqual(rc, 0, err)
        self.assertIn("从本机 Grok Bot 聊天缓存里收回", out)
        self.assertIn("聊天里的回答，附了文件", out)
        self.assertNotIn("别的对话", out)
        self.assertNotIn("没附文件", out)

    def test_config_file(self):
        drop = ("COLLAB_GROK_URL", "COLLAB_GROK_KEY")
        self.home.mkdir()
        cfg = self.home / "grok.json"
        cfg.write_text(json.dumps({"url": self.grok.url, "key": KEY}), encoding="utf-8")
        cfg.chmod(0o644)
        rc, _o, err = self.run_py(GROK, "ask", "查一下", drop=drop)
        self.assertEqual(rc, 2)
        self.assertIn("chmod 600", err)
        cfg.chmod(0o600)
        rc, out, err = self.run_py(GROK, "ask", "查一下", drop=drop)
        self.assertEqual(rc, 0, err)
        self.assertIn(ANSWER, out)
        rc, out, _e = self.run_py(GROK, "check", drop=drop)
        self.assertIn(f"来自{cfg}", out)
        rc, _o, err = self.run_py(GROK, "ask", "查一下", drop=("COLLAB_GROK_KEY",))     # 环境变量只设了一半
        self.assertEqual(rc, 2)
        self.assertIn("要一起设", err)

    def test_url_must_be_https_unless_loopback(self):
        rc, _o, err = self.run_py(GROK, "ask", "查一下", extra_env={"COLLAB_GROK_URL": "http://example.com/hook"})
        self.assertEqual(rc, 2)
        self.assertIn("https", err)
        rc, _o, err = self.run_py(GROK, "ask", "查一下", extra_env={"COLLAB_GROK_KEY": "short"})
        self.assertEqual(rc, 2)
        self.assertEqual(self.grok.requests, [])

    def test_setup_refuses_without_terminal(self):
        rc, _o, err = self.run_py(GROK, "setup", drop=("COLLAB_GROK_URL", "COLLAB_GROK_KEY"))
        self.assertEqual(rc, 2)
        self.assertIn("自己的终端", err)
        self.assertFalse((self.home / "grok.json").exists())

    def test_secrets_stay_with_grok(self):
        """Grok 的地址和 key 只给 grok 执行者，别家执行者的环境里没有。"""
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        log = self.tmp / "env.json"
        for name in ("agy", "claude"):
            fake = bin_dir / name
            fake.write_text(f"#!{PY}\nimport json, os\n"
                            "keys = ('COLLAB_GROK_URL', 'COLLAB_GROK_KEY', 'COLLAB_LANG', 'COLLAB_TIMEOUT')\n"
                            f"json.dump({{k: os.environ.get(k) for k in keys}}, open({str(log)!r}, 'w'))\n"
                            "print(json.dumps({'status': 'SUCCESS', 'response': 'ok', 'conversation_id': 'c',\n"
                            "                  'result': 'ok', 'session_id': 's', 'is_error': False}))\n",
                            encoding="utf-8")
            fake.chmod(0o755)
        path_env = {"PATH": f"{bin_dir}{os.pathsep}{self.env.get('PATH', '')}"}
        for name in ("agy", "claude"):
            rc, out, err = self.run_py(COLLAB, "run", name, "看看", "--timeout", "77", "--cd", str(self.repo),
                                       extra_env=path_env)
            self.assertEqual(rc, 0, out + err)
            seen = json.loads(log.read_text())
            self.assertIsNone(seen["COLLAB_GROK_URL"], name)
            self.assertIsNone(seen["COLLAB_GROK_KEY"], name)
            self.assertEqual(seen["COLLAB_LANG"], "zh")
            self.assertEqual(seen["COLLAB_TIMEOUT"], "77")


    # ---- 审查后补的边界

    def test_collab_pending_and_killed_keep_collect_command(self):
        self.grok.behavior = "silent"
        # 外层 --timeout 31 秒：脚本赶在超时前 30 秒自己收手（只等 1 秒），交回 collect 命令
        rc, out, err = self.run_py(COLLAB, "run", "grok", "查一下", "--timeout", "31", "--cd", str(self.repo),
                                   drop=("COLLAB_GROK_WAIT",))
        self.assertEqual(rc, 1)
        self.assertIn("Grok 还在查，题已经发出去了", out)
        self.assertIn("不要重发", out)
        self.assertRegex(out, r"collect grok-\d{8}-\d{6}-[0-9a-f]{4}")
        # 外层先把它停掉：提示里也要说题已发出，并带出 collect 命令
        rc, out, err = self.run_py(COLLAB, "run", "grok", "查一下", "--timeout", "2", "--cd", str(self.repo),
                                   extra_env={"COLLAB_GROK_WAIT": "30"})
        self.assertEqual(rc, 1)
        self.assertIn("等太久被停掉了。题已经发给 Grok", out)
        self.assertRegex(out, r"collect grok-\d{8}-\d{6}-[0-9a-f]{4}")
        self.assertEqual(len(self.grok.requests), 2)

    def test_403_gives_setup_hint(self):
        self.grok.behavior = 403
        rc, out, err = self.run_py(COLLAB, "run", "grok", "查一下", "--cd", str(self.repo))
        self.assertEqual(rc, 1)
        self.assertIn("不认这个 Webhook key", out)

    def test_symlinked_reply_is_not_read(self):
        task_id = "grok-20261211-120000-abcd"
        secret = self.tmp / "secret.txt"
        secret.write_text("SECRET-CONTENT", encoding="utf-8")
        (self.home / "grok").mkdir(parents=True)
        (self.home / "grok" / f"{task_id}.md").symlink_to(secret)
        rc, out, err = self.run_py(GROK, "collect", task_id)
        self.assertEqual(rc, 3)
        self.assertNotIn("SECRET-CONTENT", out + err)

    def test_settle_and_no_cache_while_file_is_being_written(self):
        task_id = "grok-20261211-120000-abcd"
        cache = self.tmp / "cache"
        cache.mkdir()
        cache_blob(cache, "x.transcript.replicas.bot-1", {"entries": [
            {"requestId": "r1", "message": {"type": "text", "content": "缓存里的半截"}},
            {"requestId": "r1", "message": {"type": "file", "file_name": f"{task_id}.md"}}]})
        (self.home / "grok").mkdir(parents=True)
        FakeGrok.write_answer(self.home / "grok" / f"{task_id}.md")
        rc, out, _e = self.run_py(GROK, "collect", task_id, extra_env={"COLLAB_GROK_SETTLE": "5"})
        self.assertEqual(rc, 3)                              # 文件刚写，还没落定：不读，也不去缓存里抢
        self.assertNotIn("缓存里的半截", out)
        old = time.time() - 10
        os.utime(self.home / "grok" / f"{task_id}.md", (old, old))
        rc, out, err = self.run_py(GROK, "collect", task_id, extra_env={"COLLAB_GROK_SETTLE": "5"})
        self.assertEqual(rc, 0, err)
        self.assertIn(ANSWER, out)

    def test_cache_needs_exact_file_name_and_request_id(self):
        cache = self.tmp / "cache"
        cache.mkdir()
        task_id = "grok-20261211-120000-abcd"
        cache_blob(cache, "x.transcript.replicas.bot-1", {"entries": [
            {"message": {"type": "text", "content": "没有 requestId 的话"}},
            {"message": {"type": "file", "file_name": f"{task_id}.md"}},
            {"requestId": "r2", "message": {"type": "text", "content": "别的单子的回答"}},
            {"requestId": "r2", "message": {"type": "file", "file_name": f"{task_id}-old.md"}},
        ]})
        rc, out, _e = self.run_py(GROK, "collect", task_id)
        self.assertEqual(rc, 3)
        self.assertNotIn("没有 requestId 的话", out)
        self.assertNotIn("别的单子的回答", out)
        rc, _o, err = self.run_py(GROK, "collect", "grok")             # 半截单号不收
        self.assertEqual(rc, 2)

    def test_bad_characters_in_url_and_key(self):
        rc, _o, err = self.run_py(GROK, "ask", "查一下",
                                  extra_env={"COLLAB_GROK_URL": "https://example.com/secret-path\x7f"})
        self.assertEqual(rc, 2)
        self.assertNotIn("secret-path", err)
        rc, _o, err = self.run_py(GROK, "ask", "查一下", extra_env={"COLLAB_GROK_URL": "https://example.com:bad/x"})
        self.assertEqual(rc, 2)
        rc, _o, err = self.run_py(GROK, "ask", "查一下", extra_env={"COLLAB_GROK_KEY": "“key-0123456789”"})
        self.assertEqual(rc, 2)
        self.assertIn("中文标点", err)
        rc, _o, err = self.run_py(GROK, "ask", "查一下", "--wait", "nan")
        self.assertEqual(rc, 2)
        self.assertEqual(self.grok.requests, [])

    def test_helpers_redact_and_save_config(self):
        m = load_grok(self.home)
        url = "https://example.com/hooks/abc123secret"
        text = m.redact(f"InvalidURL: {url} /hooks/abc123secret key-xyz-123456", url, "key-xyz-123456")
        for leaked in ("abc123secret", "key-xyz-123456"):
            self.assertNotIn(leaked, text)
        m.save_config(url, KEY)
        cfg = self.home / "grok.json"
        self.assertEqual(cfg.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(cfg.read_text(encoding="utf-8")), {"url": url, "key": KEY})
        self.assertEqual([x.name for x in self.home.iterdir() if x.name.endswith(".tmp")], [])
        self.assertEqual(m.task_title("说明\n\n【任务】\n第一行\n【任务】\n后面的"), "第一行")


if __name__ == "__main__":
    unittest.main(verbosity=2)
