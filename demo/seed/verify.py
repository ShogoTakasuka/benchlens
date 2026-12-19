"""Fail closed unless the dedicated demo API exposes exactly 2 own + 2 other."""
from html import unescape
import re
import ssl
import json
import os
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "capture"))
from strings import STRINGS
from notes import load_notes, text_for, split_notebook
from urllib.error import URLError
from urllib.request import Request, urlopen


def get(path):
    request = Request(os.environ["DEMO_ELAB_URL"] + "/api/v2/" + path,
                      headers={"Authorization": os.environ["DEMO_API_KEY"],
                               "Accept": "application/json"})
    with urlopen(request, timeout=10, context=ssl._create_unverified_context()) as response:
        return json.load(response)


def verify():
    lang = sys.argv[1]
    notes, _ = load_notes(lang)
    text = text_for(lang, notes)
    note_lines = list(text["note_p1"])
    me = get("users/me")
    owner = int(me.get("userid", me.get("id")))
    experiments = get("experiments?limit=100")
    titles = STRINGS[sys.argv[1]]["experiments"]
    expected = set(titles)
    if len(experiments) != 4 or {e["title"] for e in experiments} != expected:
        raise ValueError("Expected exactly four visible demo experiments")
    numbers = [int(e["title"].rsplit(" ", 1)[1]) for e in experiments]
    if numbers != [4, 3, 2, 1]:
        raise ValueError("Expected experiment list order 4, 3, 2, 1 by title suffix")
    own = {e["title"] for e in experiments if int(e["userid"]) == owner}
    if own != set(titles[:2]):
        raise ValueError("Expected exactly two experiments owned by Demo User")
    other_ids = {int(e["userid"]) for e in experiments if e["title"] in titles[2:]}
    if len(other_ids) != 1 or owner in other_ids:
        raise ValueError("Expected experiments 3 and 4 owned by one other user")
    other = get(f"users/{next(iter(other_ids))}")
    if (f"{other['firstname']} {other['lastname']}" != STRINGS[sys.argv[1]]["second_user"]
            or other["email"] != "demo-b@example.org"):
        raise ValueError("Expected Demo User B (demo-b@example.org)")
    categories = get("teams/current/experiments_categories")
    category_names = {str(c["id"]): c["title"] for c in categories}
    if set(category_names.values()) != set(STRINGS[lang]["categories"]):
        raise ValueError("Unexpected localized category names")
    for e in experiments:
        n = int(e["title"].rsplit(" ", 1)[1])
        detail = get(f"experiments/{e['id']}")
        expected_category = STRINGS[lang]["categories"][0 if n in (1, 3) else 1]
        for response in (e, detail):
            if category_names.get(str(response.get("category"))) != expected_category:
                raise ValueError("Unexpected localized experiment category")
            if response.get("category_title", expected_category) != expected_category:
                raise ValueError("Unexpected category_title")
        body = detail.get("body", "")
        for heading in STRINGS[sys.argv[1]]["headings"]:
            if heading not in body:
                raise ValueError("Missing localized body heading")
        for label in STRINGS[sys.argv[1]]["table_labels"]:
            if label not in body:
                raise ValueError("Missing localized table label")
        if n == 1 and not all(token in body for token in ("<details", "<summary", "mce-accordion")):
            raise ValueError("Missing TinyMCE placement accordion")
        paragraphs = [unescape(re.sub(r"<[^>]+>", "", value))
                      for value in re.findall(r"<p[^>]*>(.*?)</p>", body, re.S)]
        if n == 2:
            if paragraphs != note_lines:
                raise ValueError("Experiment 2 must contain verbatim language-specific notebook paragraphs in order")
            sections = re.split(r'<h2[^>]*>\s*' + re.escape(text['headings'][1]) + r'\s*</h2>', body)
            if len(sections) != 2:
                raise ValueError("Expected one Results heading")
            for section, expected_lines in zip(sections, split_notebook(note_lines)):
                actual = [unescape(re.sub(r"<[^>]+>", "", value))
                          for value in re.findall(r"<p[^>]*>(.*?)</p>", section, re.S)]
                if actual != expected_lines:
                    raise ValueError("Experiment 2 must split notebook lines at the first date-only results line")
        if n != 2 and any(line in paragraphs for line in note_lines):
            raise ValueError("Notebook text must only appear in experiment 2")
        tags = detail.get("tags", "")
        if isinstance(tags, str):
            tags = set(filter(None, tags.split("|")))
        else:
            tags = {t if isinstance(t, str) else t["tag"] for t in tags}
        if tags != ({"demo"} if n in (1, 3) else {"sample"}):
            raise ValueError("Unexpected experiment tags")
    print("Seed verified: 2 own experiments, 2 Demo User B experiments; list order 4,3,2,1; tags OK; localized categories OK.")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("en", "ja"):
        raise SystemExit("Usage: verify.py en|ja")
    for attempt in range(30):
        try:
            verify()
            break
        except (URLError, TimeoutError):
            if attempt == 29:
                raise SystemExit("Demo API did not become ready (no credentials logged)")
            time.sleep(2)
