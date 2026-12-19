"""Warm the configured demo Ollama on the host before starting the capture matrix."""
import json
from pathlib import Path
import sys
from urllib.request import Request, urlopen


def warmup():
    config = json.loads(Path(__file__).with_name("llm-config.json").read_text())
    model = next(row["model"] for row in config["mouths"] if row["id"] == config["default"])
    request = Request("http://localhost:11434/api/generate", data=json.dumps({
        "model": model, "prompt": "Reply OK.", "stream": False, "keep_alive": "30m",
    }).encode(), headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=300) as response:
            result = json.load(response)
    except (OSError, ValueError) as error:
        raise SystemExit(f"Ollama warmup failed for {model} at localhost:11434: {error}") from None
    if result.get("error") or result.get("done") is not True:
        raise SystemExit(f"Ollama did not finish warmup for {model}; check the local server and model.")
    print(f"Ollama warmed: {model}", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] != ["warmup"]:
        raise SystemExit("Usage: python3 demo/check-ai.py warmup")
    warmup()
