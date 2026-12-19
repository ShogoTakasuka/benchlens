"""Render YAML using JSON flow syntax (valid YAML); stdlib only.

Schema checked against official sources at 6.0.9 (historical verification):
https://github.com/elabftw/elabftw/blob/6.0.9/src/tools/populate-config.yml.dist
https://github.com/elabftw/elabftw/blob/6.0.9/src/Services/Populate.php
No example prose, Faker users, experiments, resources, or templates are used.
"""
from html import escape
import json
import os
from pathlib import Path
import sys


def main():
    if len(sys.argv) != 4 or sys.argv[3] not in ("en", "ja"):
        raise SystemExit("Usage: render.py ENV OUTPUT en|ja")
    env = dict(line.split("=", 1) for line in Path(sys.argv[1]).read_text().splitlines()
               if line and not line.startswith("#"))
    lang = sys.argv[3]
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "capture"))
    from notes import load_notes, text_for, split_notebook
    from strings import STRINGS
    notes, _ = load_notes(lang)
    text = text_for(lang, notes)
    categories = STRINGS[lang]["categories"]
    note_p1 = text["note_p1"]
    procedure, results = text["headings"]
    volume, time, count = text["table_labels"]
    table = (f"<table><tbody><tr><th>{volume}</th><th>{time}</th></tr>"
             "<tr><td>1</td><td>10</td></tr></tbody></table>")
    result_table = (f"<table><tbody><tr><th>{count}</th></tr>"
                    "<tr><td>3</td></tr></tbody></table>")
    body = f"<h2>{procedure}</h2>{table}<h2>{results}</h2>{result_table}"
    procedure_lines, result_lines = split_notebook(note_p1)
    notebook_body = (f"<h2>{procedure}</h2>"
                     + "".join(f"<p>{escape(line)}</p>" for line in procedure_lines)
                     + table + f"<h2>{results}</h2>"
                     + "".join(f"<p>{escape(line)}</p>" for line in result_lines)
                     + result_table)
    # TinyMCE accordion as eLabFTW stores it: its sanitizer keeps <details class="mce-accordion">
    # and <summary> but drops the class of a body wrapper div, so children sit directly in <details>.
    placement_body = (f"<h2>{procedure}</h2>{table}<h2>{results}</h2>"
                      f'<details class="mce-accordion"><summary>{results}</summary>'
                      f'{result_table}</details>')
    team = {"name": "Demo", "random_users": 0, "users": [
        {"firstname": "Demo", "lastname": "User", "email": "demo@example.org",
         "password": env["DEMO_ELAB_PASSWORD"], "api_key": env["DEMO_API_KEY"],
         "usergroup": 2, "create_experiments": False},
        {"firstname": text["second_user"].split(" ", 1)[0],
         "lastname": text["second_user"].split(" ", 1)[1], "email": "demo-b@example.org",
         "password": env["DEMO_SAMPLE_PASSWORD"], "create_experiments": False}],
        "experiments_categories": [{"name": categories[0], "color": "28794e"},
                                   {"name": categories[1], "color": "536b82"}],
        "experiments_status": [{"name": "Demo", "color": "28794e"}],
        "experiments": []}
    for n, tags, category in [(1, ["demo"], categories[0]), (2, ["sample"], categories[1]),
                               (3, ["demo"], categories[0]), (4, ["sample"], categories[1])]:
        team["experiments"].append({"title": text["experiments"][n - 1], "tags": tags,
                                    "category": category, "body": placement_body if n == 1 else notebook_body if n == 2 else body,
                                    "date": f"2026010{n}", "status": 1})
    config = {"skip_confirm": True, "generate_random_experiments": False,
              "generate_random_resources": False, "config": {"admin_validate": 0},
              "teams": [team]}
    target = Path(sys.argv[2])
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
        f.write("\n")


if __name__ == "__main__":
    main()
