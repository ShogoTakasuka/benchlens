"""The image must carry every backend module: a module missing from the
Dockerfile's COPY lines starts the container in a crash loop (ModuleNotFoundError)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_dockerfile_copies_every_backend_module():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    copied = set(re.findall(r"^COPY\s+(\S+\.py)\s+\.\s*$", dockerfile, re.M))
    modules = {p.name for p in ROOT.glob("*.py")}
    assert modules - copied == set(), f"not copied into the image: {sorted(modules - copied)}"


def test_dockerfile_installs_dependencies_from_requirements():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "COPY requirements.txt ." in dockerfile
    assert "RUN pip install --no-cache-dir -r requirements.txt" in dockerfile
    assert "llm-mouths" not in requirements


def test_dockerfile_copies_vendored_llm_mouths_before_checking_version():
    instructions = (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
    copy = "COPY llm_mouths ./llm_mouths"
    check = """RUN python -c 'import llm_mouths; assert llm_mouths.__version__ == "1.0.0.dev21"'"""
    assert copy in instructions
    assert check in instructions
    assert instructions.index(copy) < instructions.index(check)
    assert (ROOT / "llm_mouths").is_dir()


def test_only_mobile_app_sets_nofile_and_log_rotation():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    gpu = (ROOT / "docker-compose.gpu.yml").read_text(encoding="utf-8")
    mobile_app = re.search(r"^  mobile-app:\n(?:^ {4}[^\n]*\n)*", compose, re.M)
    assert mobile_app
    assert """    ulimits:
      nofile:
        soft: 65536
        hard: 65536
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
""" in mobile_app.group()
    other_services = compose[:mobile_app.start()] + compose[mobile_app.end():]
    for source in (other_services, gpu):
        assert not re.search(r"^\s*(?:ulimits|logging):", source, re.M)
