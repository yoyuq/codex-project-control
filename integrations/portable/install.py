#!/usr/bin/env python3
"""Preview or add opt-in CPC project instructions to an existing Git root."""
import argparse
import os
from pathlib import Path
import subprocess
import sys


TEMPLATES = Path(__file__).resolve().with_name("templates")
GUIDE = "CPC-WORKFLOW.md"
HOST_FILES = {"codex": ("AGENTS.md",), "claude": ("CLAUDE.md",),
              "both": ("AGENTS.md", "CLAUDE.md"), "manual": ()}


def occupied(path):
    return os.path.lexists(path)


def run(root, host, apply):
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("目标不是目录。")
    # Git emits the root path as UTF-8. Capture bytes so decoding fails in the
    # caller (not a Windows subprocess reader thread using the system code page).
    git = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                         check=True, capture_output=True)
    reported_text = git.stdout.decode("utf-8", errors="strict").removesuffix("\n")
    if os.name == "nt":
        reported_text = reported_text.removesuffix("\r")
    reported = Path(reported_text)
    if not reported.is_absolute() or not reported.samefile(root):
        raise ValueError("请指定 Git 工作树根目录，不接受子目录。")

    entries = HOST_FILES[host]
    expected = {GUIDE: (TEMPLATES / "project-policy.md").read_bytes()}
    expected.update({name: (TEMPLATES / name).read_bytes() for name in entries})
    blockers = []
    if "AGENTS.md" in entries and occupied(root / "AGENTS.override.md"):
        blockers.append("AGENTS.override.md 已存在；请人工审阅有效入口。")
    if "CLAUDE.md" in entries and (occupied(root / ".claude" / "CLAUDE.md")
                                   or (root / ".claude").is_symlink()):
        blockers.append(".claude/CLAUDE.md 已存在或 .claude 为链接；请人工审阅有效入口。")

    pending = []
    for name, body in expected.items():
        path = root / name
        if not occupied(path):
            pending.append((path, body))
        elif path.is_symlink() or not path.is_file() or path.read_bytes() != body:
            blockers.append(f"{name} 已存在且不是当前模板；不会自动更改。")
        else:
            print(f"保留 {name}")
    if blockers:
        raise ValueError("\n".join(blockers))
    for path, body in pending:
        if apply:
            # Exclusive creation also rejects a file/link created after preflight.
            with path.open("xb") as output:
                output.write(body)
        print(f"{'已创建' if apply else '将创建'} {path.name}")


def main():
    # A redirected Windows stream otherwise inherits the ANSI code page. Keep
    # command output decodable by callers regardless of the user's locale.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("--host", choices=tuple(HOST_FILES), default="both")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        run(args.repo, args.host, args.apply)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"停止：{error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
