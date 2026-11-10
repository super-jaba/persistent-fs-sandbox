"""Print a GitHub Actions matrix of uv workspace members changed between two commits.

Usage: changed_uv_workspaces.py <base> <head>

Each matrix entry is ``{"workspace": <root dir>, "package": <name>, "path": <dir>}``
with ``path`` relative to the workspace root. A change inside a member schedules that
member; a change elsewhere in the workspace root (``pyproject.toml``, ``uv.lock``,
shared code) schedules the whole workspace as ``path: "."``. Changes to this script or
the workflow that runs it schedule every workspace.
"""

import json
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath

CI_FILES = {
    ".github/scripts/changed_uv_workspaces.py",
    ".github/workflows/python-lint.yml",
}
WHOLE = "(all)"


def _git(*args: str) -> list[str]:
    out = subprocess.run(["git", *args], check=True, capture_output=True, text=True)
    return [line for line in out.stdout.splitlines() if line]


def _workspaces() -> dict[PurePosixPath, dict[PurePosixPath, str]]:
    """Map each uv workspace root to its members' directories and project names."""
    workspaces = {}
    for pyproject in _git("ls-files", "pyproject.toml", "**/pyproject.toml"):
        config = tomllib.loads(Path(pyproject).read_text())
        workspace = config.get("tool", {}).get("uv", {}).get("workspace")
        if workspace is None:
            continue
        root = Path(pyproject).parent
        excluded = {
            path
            for pattern in workspace.get("exclude", [])
            for path in root.glob(pattern)
        }
        members = {}
        for pattern in workspace.get("members", []):
            for member in sorted(root.glob(pattern)):
                member_pyproject = member / "pyproject.toml"
                if member in excluded or not member_pyproject.is_file():
                    continue
                name = tomllib.loads(member_pyproject.read_text())["project"]["name"]
                members[PurePosixPath(member.relative_to(root).as_posix())] = name
        workspaces[PurePosixPath(root.as_posix())] = members
    return workspaces


def main() -> None:
    base, head = sys.argv[1:3]
    diff = _git("diff", "--name-only", f"{base}...{head}")
    changed = [PurePosixPath(f) for f in diff]
    ci_changed = any(str(f) in CI_FILES for f in changed)

    include = []
    for root, members in sorted(_workspaces().items()):
        targets: dict[PurePosixPath, str] = {}
        if ci_changed:
            targets[PurePosixPath(".")] = WHOLE
        for file in changed:
            if root != PurePosixPath(".") and not file.is_relative_to(root):
                continue
            relative = file.relative_to(root)
            member = next((m for m in members if relative.is_relative_to(m)), None)
            if member is None:
                targets[PurePosixPath(".")] = WHOLE
            else:
                targets[member] = members[member]
        if PurePosixPath(".") in targets:
            targets = {PurePosixPath("."): WHOLE}
        include += [
            {"workspace": str(root), "package": name, "path": str(path)}
            for path, name in sorted(targets.items())
        ]

    print(json.dumps({"include": include}))


if __name__ == "__main__":
    main()
