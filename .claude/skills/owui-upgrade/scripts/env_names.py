"""Env vars the Open WebUI backend reads at a git tag, with their defaults.

    python3 env_names.py OWUI_CLONE TAG            -> NAME<TAB>default (first occurrence per name)

Matches os.getenv / os.environ.get / os.environ[...] calls, including ones whose
arguments are spread over several lines, which a line grep misses.
"""

import re
import subprocess
import sys

# The default is captured in a lookahead, so a nested call in it
# (getenv('NEW', getenv('OLD', 'x'))) is still matched as its own name.
CALL = re.compile(
    r"(?:getenv|environ\.get|environ\[)\(?\s*['\"]([A-Z][A-Z0-9_]+)['\"](?=\s*(?:,\s*([^\n)]{0,80}))?)",
)


def git(repo: str, *args: str) -> str:
    return subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True).stdout  # noqa: S603, S607


def main(repo: str, tag: str) -> None:
    files = git(repo, "ls-tree", "-r", "--name-only", tag, "backend/open_webui").split()
    seen: dict[str, str] = {}
    for path in files:
        if not path.endswith(".py"):
            continue
        src = git(repo, "show", f"{tag}:{path}")
        for name, default in CALL.findall(src):
            seen.setdefault(name, default.strip().rstrip(",") or "-")
    for name in sorted(seen):
        print(f"{name}\t{seen[name]}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
