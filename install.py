#!/usr/bin/env python3
"""把 multi-model-collab 技能装进各个 AI 工具的技能目录。

  python3 install.py --claude            # Claude Code：~/.claude/skills/
  python3 install.py --codex             # Codex：~/.agents/skills/
  python3 install.py --antigravity       # Antigravity：~/.gemini/config/skills/
  python3 install.py --all               # 以上全部
  python3 install.py --project <目录>     # 装进某个项目（.claude/skills/ 和 .agents/skills/）
  加 --link 用软链接（git pull 后自动更新，Windows 上可能需要管理员权限）
  加 --force 覆盖已有的同名技能（旧的会先改名备份）
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

NAME = "multi-model-collab"
SRC = Path(__file__).resolve().parent / "skills" / NAME
HOME = Path.home()
TARGETS = {
    "claude": HOME / ".claude" / "skills",
    "codex": HOME / ".agents" / "skills",
    "antigravity": HOME / ".gemini" / "config" / "skills",
}


def backup_path(dest: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    for n in range(100):
        cand = dest.with_name(f"{NAME}.bak-{stamp}" + (f"-{n}" if n else ""))
        if not (cand.exists() or cand.is_symlink()):
            return cand
    raise RuntimeError(f"找不到可用的备份名：{dest}")


def install(base: Path, link: bool, force: bool) -> Path | None:
    dest = base / NAME
    if dest.is_symlink() and dest.resolve() == SRC and link:
        print(f"已是最新的软链接：{dest}")
        return dest
    if not dest.is_symlink() and dest.resolve() == SRC:
        print(f"跳过：{dest} 就是源目录本身")
        return None
    backup = None
    if dest.exists() or dest.is_symlink():
        if not force:
            print(f"跳过：{dest} 已存在（加 --force 覆盖，旧的会改名备份）")
            return None
        backup = backup_path(dest)
        dest.rename(backup)
    try:
        base.mkdir(parents=True, exist_ok=True)
        if link:
            os.symlink(SRC, dest, target_is_directory=True)
        else:
            shutil.copytree(SRC, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    except OSError as e:
        # 装失败就把半成品清掉、备份改回原名，不留一个坏掉的技能目录
        if dest.is_symlink() or dest.is_file():
            dest.unlink()
        elif dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        if backup is not None:
            backup.rename(dest)
        print(f"失败：{dest}（{e}）" + ("；已恢复原来的版本" if backup is not None else ""))
        return None
    if backup is not None:
        print(f"旧的已备份到：{backup}")
    print(f"已装好：{dest}" + ("（软链接）" if link else ""))
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description="安装 multi-model-collab 技能")
    for k in TARGETS:
        ap.add_argument(f"--{k}", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--project", help="装进某个项目目录")
    ap.add_argument("--link", action="store_true", help="用软链接代替复制")
    ap.add_argument("--force", action="store_true", help="覆盖已有的同名技能（先备份）")
    a = ap.parse_args()
    if not (SRC / "SKILL.md").is_file():
        print(f"源目录不完整：{SRC}（请在完整克隆的仓库里运行本脚本）")
        return 2
    bases = [TARGETS[k] for k in TARGETS if a.all or getattr(a, k)]
    if a.project:
        p = Path(a.project).expanduser().resolve()
        if not p.is_dir():
            print(f"项目目录不存在：{p}")
            return 2
        bases += [p / ".claude" / "skills", p / ".agents" / "skills"]
    if not bases:
        ap.print_help()
        return 2
    done = [install(b, a.link, a.force) for b in bases]
    ok = [d for d in done if d is not None]
    if ok:
        print(f"\n下一步：运行 {sys.executable} \"{ok[0] / 'scripts' / 'collab.py'}\" doctor 看看本机有哪些执行者。")
    return 0 if len(ok) == len(done) else 1


if __name__ == "__main__":
    sys.exit(main())
