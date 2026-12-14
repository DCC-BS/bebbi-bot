"""Keep seeder/content/functions/bebbi_deep_research*.py equal to pipe/ in DCC-BS/bebbi-deep-research.

Each copy is the upstream file at a pinned commit plus what the seeder needs:

* the frontmatter keys `global`, `requires_env`, `valves` and (optional) `icon_url`, after `requirements:` (or at the
  end of the frontmatter);
* a comment block after the docstring that ends with `# source: DCC-BS/bebbi-deep-research@<commit> <path>`.

    uv run python scripts/sync_deep_research.py check               # fetch the pinned commit, fail on any other difference
    uv run python scripts/sync_deep_research.py update --ref main   # rewrite both copies from a branch, tag or commit

`update` keeps the seeder keys of the current copies and pins the full commit SHA that `--ref` resolves to (default:
the pinned commit). `check` also prints a notice, without failing, when a release tag `v<major>.<minor>.<patch>` is
newer than the pinned commit. The repository is public, so no token is needed.
"""

import argparse
import difflib
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

REPO = "DCC-BS/bebbi-deep-research"
ROOT = Path(__file__).resolve().parent.parent
FUNCTIONS = ROOT / "seeder" / "content" / "functions"
# Copy in kdkp -> file in the upstream repository.
FILES = {
    "bebbi_deep_research.py": "pipe/deep_research.py",
    "bebbi_deep_research_download.py": "pipe/deep_research_download.py",
}
SEEDER_KEYS = ("global", "requires_env", "valves", "icon_url")
REQUIRED_KEYS = ("global", "requires_env", "valves")
SOURCE_RE = re.compile(r"^# source: (?P<repo>\S+)@(?P<sha>[0-9a-f]{40}) (?P<path>\S+)$", re.MULTILINE)
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
RELEASE_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
DOCSTRING = '"""\n'


def _get(url: str, accept: str | None = None) -> str:
    if not url.startswith("https://"):
        raise ValueError(url)
    headers: dict[str, str] = {}
    if accept:
        headers["Accept"] = accept
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)  # noqa: S310 (https only)
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (https only)
        return resp.read().decode("utf-8")


def fetch(sha: str, path: str) -> str:
    return _get(f"https://raw.githubusercontent.com/{REPO}/{sha}/{path}")


def resolve(ref: str) -> str:
    """Full commit SHA of a branch, tag or (short) commit."""
    if SHA_RE.match(ref):
        return ref
    sha = _get(f"https://api.github.com/repos/{REPO}/commits/{ref}", accept="application/vnd.github.sha").strip()
    if not SHA_RE.match(sha):
        raise ValueError(f"{ref} did not resolve to a commit: {sha[:200]}")
    return sha


def newest_release(tags: list[str]) -> str | None:
    """The highest `v<major>.<minor>.<patch>` tag; other tags are ignored."""
    releases = [(tuple(int(n) for n in m.groups()), tag) for tag in tags if (m := RELEASE_RE.match(tag))]
    return max(releases)[1] if releases else None


def release_notice(sha: str) -> str | None:
    """A hint to update when the newest release tag contains the pinned commit and more, else None."""
    tags = json.loads(_get(f"https://api.github.com/repos/{REPO}/tags?per_page=100"))
    tag = newest_release([t["name"] for t in tags])
    if tag is None:
        return None
    # ahead: the tag has commits after the pinned one. identical, behind or diverged: nothing to take.
    status = json.loads(_get(f"https://api.github.com/repos/{REPO}/compare/{sha}...{tag}"))["status"]
    if status != "ahead":
        return None
    return f"{REPO} {tag} is newer than the pinned {sha[:7]}: uv run python scripts/sync_deep_research.py update --ref {tag}"


def _frontmatter_end(lines: list[str], name: str) -> int:
    """Index of the line that closes the frontmatter docstring."""
    if not lines or lines[0] != DOCSTRING:
        raise ValueError(f"{name}: does not start with a frontmatter docstring")
    for i in range(1, len(lines)):
        if lines[i] == DOCSTRING:
            return i
    raise ValueError(f"{name}: frontmatter docstring is not closed")


def seeder_keys(copy: str, name: str) -> list[str]:
    """The seeder's frontmatter lines (`global`, `requires_env`, `valves`, `icon_url`) of a copy, in file order,
    keeping any indented continuation lines of multi-line YAML values attached to their key."""
    lines = copy.splitlines(keepends=True)
    end = _frontmatter_end(lines, name)
    kept: list[str] = []
    taking = False
    for line in lines[1:end]:
        if line[:1].isspace():
            if taking:
                kept.append(line)
            continue
        taking = line.split(":", 1)[0] in SEEDER_KEYS
        if taking:
            kept.append(line)
    return kept


def render(upstream: str, keys: list[str], sha: str, path: str, name: str) -> str:
    """The copy for the seeder: upstream plus the seeder's frontmatter lines and the provenance block."""
    lines = upstream.splitlines(keepends=True)
    end = _frontmatter_end(lines, name)
    clash = [line for line in lines[1:end] if line.split(":", 1)[0] in SEEDER_KEYS]
    if clash:
        raise ValueError(f"{path}@{sha[:7]}: upstream sets {''.join(clash).strip()}; resolve by hand")
    at = next((i + 1 for i in range(1, end) if lines[i].startswith("requirements:")), end)
    provenance = [
        "\n",
        f"# Copy of {path} from {REPO}, written by scripts/sync_deep_research.py.\n",
        "# Do not edit it here: change the file upstream, then run\n",
        "# `uv run python scripts/sync_deep_research.py update --ref <commit>`. The update keeps the seeder's frontmatter\n",
        "# lines: `global`, `requires_env` (seeded only once DR_SERVICE_TOKEN and DR_SERVICE_URL are set), `valves`\n",
        "# (SERVICE_URL from DR_SERVICE_URL, SERVICE_TOKEN from DR_SERVICE_TOKEN, both env of the seeder Job) and\n",
        "# `icon_url` (an image the Open WebUI image serves; a data URI rides in every chat request and trips the Airlock WAF).\n",
        f"# source: {REPO}@{sha} {path}\n",
    ]
    out = lines[:at] + keys + lines[at : end + 1] + provenance + lines[end + 1 :]
    return "".join(out)


def pinned(copy: str, name: str, path: str) -> str:
    match = SOURCE_RE.search(copy)
    if not match:
        raise ValueError(f"{name}: no `# source: {REPO}@<40-char commit> {path}` line")
    if match["repo"] != REPO or match["path"] != path:
        raise ValueError(f"{name}: source line names {match['repo']} {match['path']}, expected {REPO} {path}")
    return match["sha"]


def check() -> int:
    failed = 0
    shas = set()
    for name, path in FILES.items():
        copy = (FUNCTIONS / name).read_text(encoding="utf-8")
        sha = pinned(copy, name, path)
        shas.add(sha)
        want = render(fetch(sha, path), seeder_keys(copy, name), sha, path, name)
        if copy == want:
            print(f"ok    {name} = {path}@{sha[:7]} + seeder lines")
            continue
        failed += 1
        print(f"DIFF  {name} differs from {path}@{sha[:7]} beyond the seeder lines:")
        sys.stdout.writelines(difflib.unified_diff(want.splitlines(True), copy.splitlines(True), "expected", name, n=2))
    if failed:
        print(
            "Run `uv run python scripts/sync_deep_research.py update` to restore the pinned files, or change them upstream."
        )
    # Only informs: the lookup does not fail the check, so CI passes while GitHub is unreachable or rate-limited.
    for sha in sorted(shas):
        try:
            notice = release_notice(sha)
        except (OSError, ValueError, KeyError) as exc:  # URLError and timeouts are OSError
            print(f"skip  release lookup: {exc}")
            continue
        if notice:
            # GitHub Actions shows ::notice:: lines as an annotation on the run.
            print(
                f"::notice title=Deep Research release::{notice}"
                if os.environ.get("GITHUB_ACTIONS")
                else f"new   {notice}"
            )
    return 1 if failed else 0


def update(ref: str | None) -> int:
    resolved_sha = resolve(ref) if ref else None
    for name, path in FILES.items():
        target = FUNCTIONS / name
        copy = target.read_text(encoding="utf-8")
        sha = resolved_sha or pinned(copy, name, path)
        keys = seeder_keys(copy, name)
        found = [line.split(":", 1)[0] for line in keys if not line[:1].isspace()]
        if len(found) != len(set(found)) or not set(REQUIRED_KEYS) <= set(found):
            raise ValueError(
                f"{name}: expected the frontmatter keys {', '.join(REQUIRED_KEYS)} once each, found {keys}"
            )
        new = render(fetch(sha, path), keys, sha, path, name)
        target.write_text(new, encoding="utf-8")
        print(f"{'same ' if new == copy else 'wrote'} {name} <- {path}@{sha[:7]}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="fail when a copy differs from its pinned upstream file beyond the seeder lines")
    up = sub.add_parser("update", help="rewrite the copies from upstream and pin the commit")
    up.add_argument("--ref", help="branch, tag or commit of the upstream repository (default: the pinned commit)")
    args = parser.parse_args()
    return check() if args.cmd == "check" else update(args.ref)


if __name__ == "__main__":
    sys.exit(main())
