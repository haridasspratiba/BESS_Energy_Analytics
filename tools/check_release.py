"""Screen tracked files and reachable revisions before distribution."""

import re
import subprocess
from pathlib import Path


def git(*args):
    return subprocess.check_output(["git", *args])


def screen(name, content):
    path = Path(name)
    allowed = {".py", ".js", ".cjs", ".css", ".html", ".md"}
    exceptions = {
        "LICENSE",
        ".gitignore",
        "MANIFEST.in",
        "pyproject.toml",
        "src/bess_analytics/site.example.yaml",
        ".github/workflows/test.yml",
    }
    if (path.suffix not in allowed and name not in exceptions) or set(path.parts) & {
        "data",
        "outputs",
        "private",
        "Original_dataset",
        "config",
        "node_modules",
    }:
        raise ValueError(f"Unexpected release path: {name}")
    if len(content) > 500_000 or b"\0" in content:
        raise ValueError(f"Binary or large payload: {name}")
    text = content.decode("utf-8")
    patterns = [
        r"/(?:Users|home)/[^/\s]+/",
        r"[A-Za-z]:\\Users\\",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        r"(?:AKIA|ASIA)[A-Z0-9]{16}",
        r"(?:ghp_|github_pat_|sk-)[a-zA-Z0-9_-]{20,}",
        r"(?i)(?:password|api_key|access_token|secret_key)\s*[:=]\s*['\"][^'\"]{6,}",
        r"[A-Za-z0-9+/]{500,}",
        r"(?i)\b(?:token|password)=[^\s&]{10,}",
    ]
    if any(re.search(pattern, text) for pattern in patterns):
        raise ValueError(f"Check potentially sensitive content in {name}")


def main():
    seen = set()
    commits = git("rev-list", "--all").decode().splitlines()
    for rev in commits:
        for item in git("ls-tree", "-rz", rev).split(b"\0"):
            if not item:
                continue
            info, name = item.decode().split("\t", 1)
            mode, kind, oid = info.split()
            if mode not in {"100644", "100755"} or kind != "blob":
                raise ValueError(f"Unexpected file mode: {name}")
            if (name, oid) not in seen:
                screen(name, git("cat-file", "blob", oid))
                seen.add((name, oid))
    for item in git("ls-files", "-z").split(b"\0"):
        if item:
            screen(item.decode(), git("show", ":" + item.decode()))
    print(
        f"Screened the Git index and {len(commits)} reachable commits ({len(seen)} file versions)."
    )
    print(
        "Review commit identities, filenames, configuration and data sensitivity manually as well."
    )


if __name__ == "__main__":
    main()
