"""collab.py 的测试：用假的 agy / claude / codex 命令行，不花任何额度。

    python3 tests/test_collab.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "multi-model-collab" / "scripts" / "collab.py"
PY = sys.executable

FAKE = r'''#!{py}
import json, os, sys, time
name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
if args[:1] == ["--version"]:
    print(name + " 9.9.9"); sys.exit(0)
if name == "agy" and args[:1] == ["usage"]:
    print("Gemini weekly 50% remaining"); sys.exit(0)
start = time.time()
if os.environ.get("FAKE_PIDFILE"):
    with open(os.environ["FAKE_PIDFILE"], "w") as f:
        f.write(str(os.getpid()))
time.sleep(float(os.environ.get("FAKE_SLEEP_" + name.upper(), os.environ.get("FAKE_SLEEP", "0"))))
target = os.environ.get("FAKE_WRITE")
edit = "accept-edits" in args or "workspace-write" in args or "Edit" in args
if target and (edit or os.environ.get("FAKE_WRITE_ALWAYS")):
    with open(target, "a") as f:
        f.write(name + "\n")
end = time.time()
if os.environ.get("FAKE_LOG"):
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps({{"name": name, "args": args, "cwd": os.getcwd(), "start": start, "end": end,
                            "claudecode": os.environ.get("CLAUDECODE"),
                            "token": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"),
                            "depth": os.environ.get("COLLAB_DEPTH")}}, ensure_ascii=False) + "\n")
if name == "agy":
    if os.environ.get("FAKE_DENIED"):
        print(json.dumps({{"status": "SUCCESS", "response": "", "conversation_id": "conv-2",
                          "denied_actions": [{{"action": "write_file"}}]}}))
        sys.exit(0)
    print("loading...")
    print(json.dumps({{"status": "SUCCESS", "response": "agy答复", "conversation_id": "conv-1"}}, indent=1))
elif name == "claude":
    if os.environ.get("FAKE_401"):
        print(json.dumps({{"is_error": True, "result": "Failed to authenticate. API Error: 401 OAuth access token is invalid."}}))
        sys.exit(1)
    print(json.dumps({{"result": "claude答复", "session_id": "sess-1", "is_error": False}}))
elif name == "codex":
    out = args[args.index("-o") + 1]
    with open(out, "w") as f:
        f.write("codex答复")
    sys.stderr.write("session id: 123e4567-e89b-12d3-a456-426614174000\n")
else:
    print("自定义答复：" + args[-1][-12:])
'''


class CollabTest(unittest.TestCase):
    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="collab-test-"))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name in ("agy", "claude", "codex", "mycli"):
            f = self.bin / name
            f.write_text(FAKE.format(py=PY), encoding="utf-8")
            f.chmod(0o755)
        self.log = self.tmp / "log.jsonl"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        (self.repo / "a.txt").write_text("a\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_") and k != "COLLAB_DEPTH"}
        env.update({"PATH": f"{self.bin}{os.pathsep}{env.get('PATH', '')}", "COLLAB_HOME": str(self.tmp / "home"),
                    "FAKE_LOG": str(self.log), "CLAUDECODE": "1", "CLAUDE_CODE_OAUTH_TOKEN": "tok-123"})
        self.env = env

    def run_collab(self, *args, extra_env=None, stdin=None):
        env = {**self.env, **(extra_env or {})}
        p = subprocess.run([PY, str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60,
                           input=stdin)
        return p.returncode, p.stdout, p.stderr

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(x) for x in self.log.read_text().splitlines() if x.strip()]

    # ---- 单派

    def test_agy_ask_is_read_only_with_brief(self):
        rc, out, err = self.run_collab("run", "agy", "看一下 README", "--cd", str(self.repo))
        self.assertEqual(rc, 0, err)
        self.assertIn("agy答复", out)
        self.assertIn("完成", out)
        a = self.calls()[0]["args"]
        self.assertEqual(a[0], "-p")
        self.assertIn("【协同任务说明】", a[1])
        self.assertIn("看一下 README", a[1])
        self.assertEqual(a[a.index("--mode") + 1], "plan")          # 只读靠 agy 的计划模式
        self.assertNotIn("accept-edits", a)
        self.assertIn("--resume conv-1", out)
        self.assertIsNone(self.calls()[0]["token"])                  # Claude 令牌不给别家
        self.assertIn("不要运行任何终端命令", a[1])                    # agy 只读时的额外说明
        self.assertIn("【文件清单】", a[1])                             # 计划模式下 agy 不能自己列目录
        self.assertIn("a.txt", a[1].split("【文件清单】")[1])
        self.assertEqual(self.calls()[0]["depth"], "1")

    def test_agy_edit_lists_changed_files(self):
        rc, out, err = self.run_collab("run", "agy", "改 a.txt", "--edit", "--cd", str(self.repo),
                                       extra_env={"FAKE_WRITE": str(self.repo / "a.txt")})
        self.assertEqual(rc, 0, err)
        self.assertIn(["--mode", "accept-edits"], [self.calls()[0]["args"][i:i + 2] for i in range(10)])
        self.assertIn("改动的文件：a.txt", out)

    def test_read_only_violation_is_flagged(self):
        rc, out, err = self.run_collab("run", "agy", "只看不改", "--cd", str(self.repo),
                                       extra_env={"FAKE_WRITE": str(self.repo / "b.txt"), "FAKE_WRITE_ALWAYS": "1"})
        self.assertIn("只读任务期间仓库里有文件变了", out)
        self.assertIn("b.txt", out)

    def test_agy_level_suffix_plus_effort_refused(self):
        rc, out, err = self.run_collab("run", "agy", "x", "--model", "gemini-4-carbon-high", "--effort", "low")
        self.assertEqual(rc, 2)
        self.assertIn("--model gemini-4-carbon --effort low", err)
        self.assertEqual(self.calls(), [])

    def test_bad_model_and_effort_refused(self):
        rc, _o, err = self.run_collab("run", "agy", "x", "--model", "x; rm -rf /")
        self.assertEqual(rc, 2)
        self.assertIn("模型名", err)
        rc, _o, err = self.run_collab("run", "claude", "x", "--effort", "none")
        self.assertEqual(rc, 2)
        self.assertIn("low / medium / high / xhigh / max", err)
        self.assertEqual(self.calls(), [])

    def test_claude_ask_permissions_and_env(self):
        rc, out, err = self.run_collab("run", "claude", "审一下", "--model", "opus", "--effort", "high",
                                       "--cd", str(self.repo))
        self.assertEqual(rc, 0, err)
        c = self.calls()[0]
        a = c["args"]
        self.assertIn("dontAsk", a)
        i = a.index("--allowedTools")
        self.assertEqual(a[i + 1:i + 4], ["Read", "Glob", "Grep"])
        self.assertNotIn("Edit", a)
        self.assertIn("Bash", a[a.index("--disallowedTools"):])
        self.assertEqual(a[a.index("--model") + 1], "opus")
        self.assertEqual(a[a.index("--effort") + 1], "high")
        self.assertIsNone(c["claudecode"])          # 宿主变量清掉了
        self.assertEqual(c["token"], "tok-123")     # 长期令牌保留
        self.assertIn("claude答复", out)

    def test_claude_token_file(self):
        tf = self.tmp / "tok"
        tf.write_text("tok-file\n")
        env = {"COLLAB_CLAUDE_TOKEN_FILE": str(tf)}
        self.env.pop("CLAUDE_CODE_OAUTH_TOKEN")
        self.run_collab("run", "claude", "x", "--cd", str(self.repo), extra_env=env)
        self.assertEqual(self.calls()[0]["token"], "tok-file")

    def test_claude_401_gives_login_hint(self):
        rc, out, err = self.run_collab("run", "claude", "x", "--cd", str(self.repo), extra_env={"FAKE_401": "1"})
        self.assertEqual(rc, 1)
        self.assertIn("失败", out)
        self.assertIn("claude setup-token", out)

    def test_codex_flags_and_answer_file(self):
        rc, out, err = self.run_collab("run", "codex", "审一下", "--effort", "high", "--model", "gpt-x",
                                       "--cd", str(self.repo))
        self.assertEqual(rc, 0, err)
        a = self.calls()[0]["args"]
        self.assertEqual(a[0], "exec")
        self.assertEqual(a[a.index("-s") + 1], "read-only")
        self.assertIn('model_reasoning_effort="high"', a)
        self.assertEqual(a[a.index("-m") + 1], "gpt-x")
        self.assertIn("【协同任务说明】", a[-1])
        self.assertIn("codex答复", out)
        self.assertIn("--resume 123e4567-e89b-12d3-a456-426614174000", out)

    def test_resume_placement(self):
        self.run_collab("run", "codex", "接着改", "--edit", "--resume", "abc-1", "--cd", str(self.repo))
        a = self.calls()[0]["args"]
        self.assertEqual(a[a.index("-s") + 1], "workspace-write")
        self.assertEqual(a[-3:-1], ["resume", "abc-1"])
        self.run_collab("run", "agy", "接着看", "--resume", "conv-9", "--cd", str(self.repo))
        a = self.calls()[1]["args"]
        self.assertEqual(a[a.index("--conversation") + 1], "conv-9")

    def test_task_from_file_and_stdin(self):
        brief = self.tmp / "brief.md"
        brief.write_text("文件里的任务书", encoding="utf-8")
        self.run_collab("run", "agy", f"@{brief}", "--cd", str(self.repo))
        self.assertIn("文件里的任务书", self.calls()[0]["args"][1])
        self.run_collab("run", "agy", "-", "--cd", str(self.repo), stdin="标准输入的任务书")
        self.assertIn("标准输入的任务书", self.calls()[1]["args"][1])

    def test_long_brief_goes_to_file(self):
        rc, out, err = self.run_collab("run", "claude", "长" * 30000, "--cd", str(self.repo))
        self.assertEqual(rc, 0, err)
        a = self.calls()[0]["args"]
        self.assertIn("完整任务书在这个文件里", a[1])
        self.assertLess(len(a[1]), 500)
        d = a[a.index("--add-dir") + 1]
        self.assertTrue((Path(d) / "task.md").read_text(encoding="utf-8").endswith("长" * 10))

    def test_timeout(self):
        t0 = time.time()
        rc, out, err = self.run_collab("run", "agy", "x", "--timeout", "1", "--cd", str(self.repo),
                                       extra_env={"FAKE_SLEEP": "8"})
        self.assertEqual(rc, 1)
        self.assertIn("超时", out)
        self.assertLess(time.time() - t0, 7)

    def test_missing_binary(self):
        (self.bin / "codex").unlink()
        self.env["PATH"] = str(self.bin)
        rc, out, err = self.run_collab("run", "codex", "x", "--cd", str(self.repo))
        self.assertEqual(rc, 1)
        self.assertIn("找不到 codex 命令", out)

    def test_custom_worker_file(self):
        wf = self.tmp / "workers.json"
        wf.write_text(json.dumps({"workers": {"mine": {"bin": "mycli", "cmd": ["{bin}", "ask", "{prompt}"],
                                                       "parse": "text"}}}), encoding="utf-8")
        rc, out, err = self.run_collab("--workers-file", str(wf), "run", "mine", "你好世界", "--raw",
                                       "--cd", str(self.repo))
        self.assertEqual(rc, 0, err)
        self.assertIn("自定义答复：你好世界", out)
        self.assertEqual(self.calls()[0]["args"], ["ask", "你好世界"])
        rc, _o, err = self.run_collab("--workers-file", str(wf), "run", "mine", "x", "--edit")
        self.assertEqual(rc, 2)
        self.assertIn("只能做只读任务", err)

    def test_nested_dispatch_refused(self):
        rc, _o, err = self.run_collab("run", "agy", "x", extra_env={"COLLAB_DEPTH": "1"})
        self.assertEqual(rc, 2)
        self.assertIn("不能再往下派单", err)

    # ---- 并行和复核

    def test_fanout_runs_in_parallel(self):
        plan = self.tmp / "plan.json"
        plan.write_text(json.dumps({"cd": str(self.repo), "jobs": [
            {"id": "长文档", "worker": "agy", "task": "读资料"},
            {"id": "写方案", "worker": "claude", "task": "写方案"},
            {"id": "第三单", "worker": "codex", "task": "看测试"}]}), encoding="utf-8")
        t0 = time.time()
        rc, out, err = self.run_collab("fanout", str(plan), extra_env={"FAKE_SLEEP": "2"})
        took = time.time() - t0
        self.assertEqual(rc, 0, err)
        self.assertLess(took, 5.5)            # 串行至少 6 秒
        for x in ("[长文档] agy", "[写方案] claude", "[第三单] codex"):
            self.assertIn(x, out)

    def test_fanout_serializes_writers_in_same_repo(self):
        plan = self.tmp / "plan.json"
        plan.write_text(json.dumps({"cd": str(self.repo), "jobs": [
            {"id": "改一", "worker": "agy", "task": "改", "mode": "edit"},
            {"id": "改二", "worker": "claude", "task": "改", "mode": "edit"},
            {"id": "只读", "worker": "codex", "task": "看"}]}), encoding="utf-8")
        rc, out, err = self.run_collab("fanout", str(plan), extra_env={"FAKE_SLEEP": "1.2"})
        self.assertEqual(rc, 0, err)
        w = sorted((c for c in self.calls() if c["name"] in ("agy", "claude")), key=lambda c: c["start"])
        self.assertGreaterEqual(w[1]["start"], w[0]["end"] - 0.05)   # 两个改文件的单子没有重叠
        self.assertNotIn("越权", out)

    def test_fanout_rejects_bad_plan_before_running(self):
        plan = self.tmp / "plan.json"
        plan.write_text(json.dumps({"jobs": [{"id": "a", "worker": "agy", "task": "x"},
                                             {"id": "a", "worker": "claude", "task": "y"}]}), encoding="utf-8")
        rc, _o, err = self.run_collab("fanout", str(plan))
        self.assertEqual(rc, 2)
        self.assertIn("重复", err)
        self.assertEqual(self.calls(), [])

    def test_review_is_blind_parallel_and_read_only(self):
        t0 = time.time()
        rc, out, err = self.run_collab("review", "审这个方案", "--workers", "agy,claude,codex",
                                       "--model", "agy=gemini-4-carbon-high", "--cd", str(self.repo),
                                       extra_env={"FAKE_SLEEP": "1.5"})
        self.assertEqual(rc, 0, err)
        self.assertLess(time.time() - t0, 4.4)
        calls = {c["name"]: c["args"] for c in self.calls()}
        self.assertEqual(calls["agy"][calls["agy"].index("--mode") + 1], "plan")
        self.assertEqual(calls["agy"][calls["agy"].index("--model") + 1], "gemini-4-carbon-high")
        self.assertNotIn("Edit", calls["claude"])
        self.assertEqual(calls["codex"][calls["codex"].index("-s") + 1], "read-only")
        self.assertNotIn("终端命令", calls["codex"][-1])                # 额外说明只给 agy
        for a in (calls["agy"][1], calls["claude"][1], calls["codex"][-1]):
            self.assertIn("你看不到它们的意见", a)
        self.assertIn("汇总提示", out)

    def test_review_needs_two_workers(self):
        rc, _o, err = self.run_collab("review", "x", "--workers", "agy")
        self.assertEqual(rc, 2)
        rc, _o, err = self.run_collab("review", "x", "--workers", "agy,claude", "--model", "carbon")
        self.assertEqual(rc, 2)
        self.assertIn("执行者=值", err)

    def test_english_brief(self):
        self.run_collab("--lang", "en", "run", "agy", "check", "--cd", str(self.repo))
        self.assertIn("[Collaboration brief]", self.calls()[0]["args"][1])

    def test_review_rejects_model_for_unlisted_worker(self):
        rc, _o, err = self.run_collab("review", "x", "--workers", "agy,claude", "--model", "codex=gpt-x")
        self.assertEqual(rc, 2)
        self.assertIn("不在 --workers 里", err)

    def test_fanout_bad_timeout(self):
        plan = self.tmp / "plan.json"
        plan.write_text(json.dumps({"jobs": [{"id": "a", "worker": "agy", "task": "x", "timeout": "半小时"}]}),
                        encoding="utf-8")
        rc, _o, err = self.run_collab("fanout", str(plan))
        self.assertEqual(rc, 2)
        self.assertIn("timeout 要写秒数", err)

    def test_custom_template_with_stray_braces(self):
        wf = self.tmp / "workers.json"
        wf.write_text(json.dumps({"workers": {"bad": {"bin": "mycli", "cmd": ["{bin}", "{\"a\": 1}", "{prompt}"],
                                                      "parse": "text"}}}), encoding="utf-8")
        rc, _o, err = self.run_collab("--workers-file", str(wf), "run", "bad", "x")
        self.assertEqual(rc, 2)
        self.assertIn("参数模板写错了", err)

    def test_helpers(self):
        import importlib.util
        from unittest import mock
        spec = importlib.util.spec_from_file_location("collab", SCRIPT)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        self.assertEqual(m.failure_hint("claude", 1, "used 4011 tokens", ""), "")
        self.assertIn("没登录", m.failure_hint("claude", 1, "API Error: 401 invalid", ""))
        self.assertTrue(m.must_spill("/x/agy", "长" * (m.ARG_LIMIT + 1)))
        self.assertFalse(m.must_spill("/x/agy", "审一下 & 看看"))
        with mock.patch.object(m.os, "name", "nt"):
            self.assertTrue(m.must_spill(r"C:\npm\codex.CMD", "审一下 & 看看"))
            self.assertFalse(m.must_spill(r"C:\npm\codex.CMD", "审一下，看看"))
            self.assertFalse(m.must_spill(r"C:\bin\agy.exe", "审一下 & 看看"))
        self.assertEqual(m.last_json('提示\n{\n "a": {"b": 1}\n}'), {"a": {"b": 1}})
        self.assertEqual(m.last_json("没有 JSON"), {})

    def test_ctrl_c_stops_worker(self):
        import signal
        pidfile = self.tmp / "pid"
        env = {**self.env, "FAKE_SLEEP": "30", "FAKE_PIDFILE": str(pidfile)}
        p = subprocess.Popen([PY, str(SCRIPT), "run", "agy", "x", "--cd", str(self.repo)], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(100):
            if pidfile.exists() and pidfile.read_text().strip():
                break
            time.sleep(0.1)
        child = int(pidfile.read_text())
        p.send_signal(signal.SIGINT)
        _out, err = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 130, err)
        time.sleep(0.3)
        with self.assertRaises(OSError):
            os.kill(child, 0)

    def test_agy_denied_action_hint(self):
        rc, out, err = self.run_collab("run", "agy", "x", "--cd", str(self.repo), extra_env={"FAKE_DENIED": "1"})
        self.assertEqual(rc, 1)
        self.assertIn("被自动拒绝", out)
        self.assertIn("--resume conv-2", out)

    def test_records_are_private(self):
        self.run_collab("run", "agy", "x", "--cd", str(self.repo))
        home = self.tmp / "home"
        self.assertEqual(home.stat().st_mode & 0o777, 0o700)
        self.assertEqual((home / "runs").stat().st_mode & 0o777, 0o700)

    def test_workers_file_edge_cases(self):
        wf = self.tmp / "workers.json"
        wf.write_text(json.dumps({"_说明": "空的", "workers": {}}), encoding="utf-8")
        rc, out, err = self.run_collab("--workers-file", str(wf), "run", "agy", "x", "--cd", str(self.repo))
        self.assertEqual(rc, 0, err)
        wf.write_text("[]", encoding="utf-8")
        rc, _o, err = self.run_collab("--workers-file", str(wf), "run", "agy", "x")
        self.assertEqual(rc, 2)
        self.assertIn("JSON 对象", err)
        # 写了 cmd 的同名配置整体替换，不继承内置的 ask_args / tail
        wf.write_text(json.dumps({"workers": {"codex": {"bin": "mycli", "cmd": ["{bin}", "q", "{prompt}"],
                                                        "parse": "text"}}}), encoding="utf-8")
        rc, out, err = self.run_collab("--workers-file", str(wf), "run", "codex", "你好", "--raw",
                                       "--cd", str(self.repo))
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.calls()[-1]["args"], ["q", "你好"])
        # 只改个别字段时逐字段合并；写 null 删掉字段
        wf.write_text(json.dumps({"workers": {"agy": {"edit_args": None}}}), encoding="utf-8")
        rc, _o, err = self.run_collab("--workers-file", str(wf), "run", "agy", "x", "--edit")
        self.assertEqual(rc, 2)
        self.assertIn("只能做只读任务", err)

    def test_model_placeholder_needs_model_and_timeout_positive(self):
        wf = self.tmp / "workers.json"
        wf.write_text(json.dumps({"workers": {"local": {"bin": "mycli", "cmd": ["{bin}", "run", "{model}", "{prompt}"],
                                                        "model_args": [], "parse": "text"}}}), encoding="utf-8")
        rc, _o, err = self.run_collab("--workers-file", str(wf), "run", "local", "x")
        self.assertEqual(rc, 2)
        self.assertIn("加 --model", err)
        rc, _o, err = self.run_collab("run", "agy", "x", "--timeout", "0")
        self.assertEqual(rc, 2)
        self.assertIn("正整数", err)

    def test_fanout_paths(self):
        plans = self.tmp / "plans"
        plans.mkdir()
        (plans / "brief.md").write_text("计划旁边的任务书", encoding="utf-8")
        plan = plans / "plan.json"
        plan.write_text(json.dumps({"jobs": [{"id": "a", "worker": "agy", "task": "@brief.md"}]}), encoding="utf-8")
        p = subprocess.run([PY, str(SCRIPT), "fanout", str(plan), "--cd", "repo"], env=self.env, cwd=self.tmp,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        c = self.calls()[0]
        self.assertEqual(os.path.realpath(c["cwd"]), os.path.realpath(self.repo))   # --cd 按当前目录算
        self.assertIn("计划旁边的任务书", c["args"][1])                            # @文件 按计划所在目录算

    def test_lang_after_subcommand_and_empty_env(self):
        rc, _o, err = self.run_collab("run", "agy", "check", "--lang", "en", "--cd", str(self.repo))
        self.assertEqual(rc, 0, err)
        self.assertIn("[Collaboration brief]", self.calls()[0]["args"][1])
        rc, _o, err = self.run_collab("doctor", extra_env={"COLLAB_LANG": ""})
        self.assertEqual(rc, 0, err)

    def test_non_git_note_and_dash_prompt(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        rc, out, err = self.run_collab("run", "agy", "- 列表开头的任务书", "--raw", "--cd", str(plain))
        self.assertEqual(rc, 0, err)
        self.assertIn("不是 git 仓库，没有检查", out)
        self.assertEqual(self.calls()[0]["args"][1], " - 列表开头的任务书")

    def test_doctor_skips_version_for_custom(self):
        wf = self.tmp / "workers.json"
        wf.write_text(json.dumps({"workers": {"mine": {"bin": "mycli", "cmd": ["{bin}", "{prompt}"],
                                                       "parse": "text"}}}), encoding="utf-8")
        rc, out, err = self.run_collab("doctor", "--workers-file", str(wf))
        self.assertEqual(rc, 0, err)
        self.assertIn("- mine：", out)
        self.assertFalse(any(c["name"] == "mycli" for c in self.calls()))

    def test_install_link_then_copy(self):
        home = self.tmp / "fakehome"
        home.mkdir()
        inst = ROOT / "install.py"
        env = {**self.env, "HOME": str(home)}
        r1 = subprocess.run([PY, str(inst), "--claude", "--link"], env=env, capture_output=True, text=True)
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        dest = home / ".claude" / "skills" / "multi-model-collab"
        self.assertTrue(dest.is_symlink())
        r2 = subprocess.run([PY, str(inst), "--claude"], env=env, capture_output=True, text=True)
        self.assertEqual(r2.returncode, 1)                                  # 没加 --force 不动
        r3 = subprocess.run([PY, str(inst), "--claude", "--force"], env=env, capture_output=True, text=True)
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        self.assertFalse(dest.is_symlink())
        self.assertTrue((dest / "SKILL.md").is_file())
        self.assertIn(str(dest / "scripts" / "collab.py"), r3.stdout)
        self.assertTrue(any(x.name.startswith("multi-model-collab.bak-") for x in dest.parent.iterdir()))

    def test_doctor(self):
        rc, out, err = self.run_collab("doctor", "--quota")
        self.assertEqual(rc, 0, err)
        self.assertIn("agy 9.9.9", out)
        self.assertIn("Gemini weekly 50% remaining", out)
        self.assertIn("codex 9.9.9", out)

    def test_json_output(self):
        rc, out, err = self.run_collab("run", "agy", "x", "--json", "--cd", str(self.repo))
        data = json.loads(out)
        self.assertEqual(data[0]["status"], "完成")
        self.assertEqual(data[0]["session"], "conv-1")
        self.assertTrue(Path(data[0]["record"], "result.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
