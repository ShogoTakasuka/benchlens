"""Exercise the frontend category helpers through their real ESM exports."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "frontend" / "src" / "utils" / "categories.js"


@pytest.fixture(scope="module")
def node():
    executable = shutil.which("node")
    if executable is None:
        pytest.skip("Node.js is not installed; category ESM tests require node")
    return executable


@pytest.mark.parametrize(
    "expression, expected",
    [
        ("matchesCategory({category: 7}, 7, categories)", "true"),
        ("matchesCategory({category: 7}, '7', categories)", "true"),
        ("matchesCategory({category: '7'}, 7, categories)", "true"),
        ("matchesCategory({category: '7'}, '7', categories)", "true"),
        ("matchesCategory({category: 8}, 7, categories)", "false"),
        ("matchesCategory({category: null}, 7, categories)", "false"),
        ("matchesCategory({category: null}, 0, categories)", "false"),
        ("matchesCategory({status_id: 7}, 7, categories)", "false"),
        ("matchesCategory({status_id: '7'}, 7, categories)", "false"),
        ("matchesCategory({status: 7}, 7, categories)", "false"),
        ("matchesCategory({status: '7'}, 7, categories)", "false"),
        ("matchesCategory({category_title: 'sYnThEsIs'}, 7, categories)", "true"),
        ("matchesCategory({category: 'SYNTHESIS'}, 7, categories)", "true"),
        ("matchesCategory({status: 'synthesis'}, 7, categories)", "false"),
        ("matchesCategory({category: 2, status: 'Synthesis'}, 1, [{id: 1, title: 'Synthesis'}, {id: 2, title: 'Measurement'}])", "false"),
        ("matchesCategory({category: 7}, 7, [])", "true"),
        ("matchesCategory({category: 7}, 7, undefined)", "true"),
        ("matchesCategory({category: 'synthesis'}, 7, [{id: '7', title: 'Synthesis'}])", "true"),
        ("categoryDisplayName({category: 7, category_title: 'Custom'}, categories)", "'Custom'"),
        ("categoryDisplayName({category_title: 'Custom'}, [])", "'Custom'"),
        ("categoryDisplayName({category: 7}, categories)", "'Synthesis'"),
        ("categoryDisplayName({category: '7'}, categories)", "'Synthesis'"),
        ("categoryDisplayName({category: 7, category_title: ''}, categories)", "'Synthesis'"),
        ("categoryDisplayName({category: 7}, [{id: '7', title: 'Synthesis', color: '#fff'}])", "'Synthesis'"),
        ("categoryDisplayName({category: 7}, [])", "''"),
        ("categoryDisplayName({category: '7'}, [])", "''"),
        ("categoryDisplayName({category: 'Legacy name'}, [])", "''"),
        ("categoryDisplayName({category: 7, category_title: 7}, [{id: 7, title: 7}])", "''"),
        ("categoryDisplayName({category: null}, categories)", "''"),
    ],
)
def test_category_examples(node, expression, expected):
    run_node(node, f"assert.equal({expression}, {expected});")


def test_unknown_shapes(node):
    run_node(
        node,
        """
        var unknown = [undefined, null, {}, [], [7], 7, true, '7'];
        unknown.forEach(function (exp) {
            assert.equal(matchesCategory(exp, 7, categories), false);
            assert.equal(categoryDisplayName(exp, categories), '');
        });
        [undefined, null, {}, [], [7], true, false].forEach(function (value) {
            var exp = {category: value, category_title: value, status: value};
            assert.equal(matchesCategory(exp, 7, categories), false);
            assert.equal(categoryDisplayName(exp, categories), '');
        });
        [undefined, null, {}, [], true, '', '7oops', NaN, Infinity].forEach(function (id) {
            assert.equal(matchesCategory({category: 7}, id, categories), false);
        });
        [undefined, null, {}, [null, {}, [], {id: 7, title: {}}]].forEach(function (list) {
            assert.equal(matchesCategory({category: 'Synthesis'}, 7, list), false);
            assert.equal(categoryDisplayName({category: 7}, list), '');
        });
        """,
    )


def run_node(node, assertions):
    script = f"""
        import assert from 'node:assert/strict';
        import {{matchesCategory, categoryDisplayName}} from {MODULE.as_uri()!r};
        var categories = [{{id: 7, title: 'Synthesis', color: '#fff'}}];
        {assertions}
    """
    result = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
