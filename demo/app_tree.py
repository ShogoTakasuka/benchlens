"""Check app-only dirt and print a real Git tree for HEAD (host stdlib only)."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
APP_PATHS = ("frontend/", ":(glob)*.py", "Dockerfile", "requirements.txt", "llm_mouths/")


def git(*args, **kwargs):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], **kwargs)


def dirty_paths():
    tracked = git("diff", "--name-only", "-z", "--", *APP_PATHS)
    staged = git("diff", "--cached", "HEAD", "--name-only", "-z", "--", *APP_PATHS)
    untracked = git("ls-files", "--others", "--exclude-standard", "-z", "--", *APP_PATHS)
    return sorted({os.fsdecode(p) for p in (tracked + staged + untracked).split(b"\0") if p})


def app_tree():
    # A private, initially empty index; never read or write the working index.
    scratch = ROOT / "demo" / "out"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="app-tree-", dir=scratch) as directory:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(directory) / "index"))
        git("read-tree", "--empty", env=env)
        # ls-tree does not support :(glob) pathspec magic. Resolve the exact
        # equivalent of :(glob)*.py from HEAD's immediate children first.
        top_python = []
        for entry in git("ls-tree", "-z", "HEAD").split(b"\0"):
            if entry:
                metadata, name = entry.split(b"\t", 1)
                if metadata.split()[1] == b"blob" and name.endswith(b".py"):
                    top_python.append(os.fsdecode(name))
        entries = git("ls-tree", "-rz", "HEAD", "--", "frontend/",
                      "Dockerfile", "requirements.txt", "llm_mouths/", *top_python)
        subprocess.run(["git", "-C", str(ROOT), "update-index", "-z", "--index-info"],
                       input=entries, env=env, check=True)
        return git("write-tree", env=env).decode().strip()


def main():
    paths = dirty_paths()
    if paths:
        print("アプリ部分に未コミットの変更があります:", file=sys.stderr)
        for path in paths:
            print(path, file=sys.stderr)
        return 1
    print(app_tree())
    return 0


if __name__ == "__main__":
    sys.exit(main())
