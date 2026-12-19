"""Check the runtime allocator setting in the Dockerfile."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_dockerfile_limits_glibc_malloc_arenas():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    runtime_stage = dockerfile.rsplit("\nFROM ", 1)[-1]
    assert "ENV MALLOC_ARENA_MAX=2" in runtime_stage.splitlines()
