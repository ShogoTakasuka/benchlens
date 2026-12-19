"""Check the contents and provenance of the bundled llm-mouths release."""

from hashlib import sha256
from pathlib import Path
import re

import llm_mouths

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "llm_mouths"
VERSION = "1.0.0.dev21"


def test_vendored_files_match_manifest():
    manifest = (ROOT / "llm_mouths.sha256").read_text(encoding="utf-8")
    checksums = {}
    for line in manifest.splitlines():
        entry = re.fullmatch(r"([0-9a-fA-F]{64})  (llm_mouths/[^\s].*)", line)
        assert entry, f"Invalid manifest line: {line!r}"
        checksum, path = entry.groups()
        assert path not in checksums, f"Duplicate manifest path: {path}"
        checksums[path] = checksum.lower()
    assert list(checksums) == sorted(checksums), "Manifest paths must be sorted"

    files = {
        path.relative_to(ROOT).as_posix()
        for path in PACKAGE.rglob("*")
        if "__pycache__" not in path.relative_to(PACKAGE).parts
        and path.suffix != ".pyc"
        and (path.is_file() or path.is_symlink())
    }
    listed = set(checksums)
    assert files == listed, f"Missing: {sorted(listed - files)}; extra: {sorted(files - listed)}"
    for path, checksum in checksums.items():
        assert sha256((ROOT / path).read_bytes()).hexdigest() == checksum, path


def test_import_uses_vendored_release():
    assert Path(llm_mouths.__file__).resolve().is_relative_to(PACKAGE)
    assert llm_mouths.__version__ == VERSION


def test_provenance_records_release_identifiers():
    provenance = (ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8")
    for identifier in (
        VERSION,
        "70d354e487ddf56a8a1d2fcf12555b3588431342",
        "23d9be7d2c68b59b9a23c01a371c2445c80fb8f9",
        "78429f7349da139ce663a3885d7eb73478ff58761871a97dc07062807671c40f",
    ):
        assert identifier in provenance
