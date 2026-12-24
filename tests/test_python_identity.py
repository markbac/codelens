"""Python fingerprints survive renames, moves, comments and reformatting (#139 PR 4)."""

import textwrap

from codelens.baseline import Breach
from codelens.identity import body_fingerprint, match_findings, statement_fingerprint

C_SRC = "static int add(int a, int b)\n{\n    /* sum */\n    return a + b; // done\n}\n"


def py(src: str) -> dict:
    return body_fingerprint(textwrap.dedent(src), "python")


BASE = """
def total(xs):
    \"\"\"Add them up.\"\"\"
    s = 0
    for x in xs:
        s += x + 1
    return s
"""


def test_c_fingerprints_are_unchanged():
    fp = body_fingerprint(C_SRC)
    assert (fp["body_hash"], fp["shape_hash"], fp["ntokens"], fp["nshingles"], sum(fp["minhash"]) % 1000003) == \
        ("908e921cd5d1e701", "5f0912ec2bc0be09", 7, 3, 706743)
    assert body_fingerprint(C_SRC, "c") == fp
    assert statement_fingerprint("x = malloc(n); /* c */") == {"body_hash": "4cb9226e6bcae79d"}
    assert statement_fingerprint("x = malloc(n); /* c */", "c") == {"body_hash": "4cb9226e6bcae79d"}


def test_rename_keeps_the_content_hash():
    assert py(BASE)["body_hash"] == py(BASE.replace("def total", "def sum_all"))["body_hash"]


def test_signature_changes_keep_the_hash():
    changed = BASE.replace("def total(xs):", "@cache\ndef total(\n    xs: list[int],\n) -> int:")
    assert py(BASE)["body_hash"] == py(changed)["body_hash"]
    assert py(BASE)["body_hash"] == py(BASE.replace("def total", "async def total"))["body_hash"]


def test_reformatting_keeps_the_hash():
    a = py("def f(x):\n    return g('a', [1, 2])\n")
    b = py('def f(x):\n\n    return g(\n        "a",\n        [\n            1,\n            2,\n        ],\n    )\n')
    assert a["body_hash"] == b["body_hash"]


def test_comments_and_docstring_do_not_count():
    edited = BASE.replace('"""Add them up."""', '"""Sum the values, plus one each."""').replace(
        "s = 0", "s = 0  # running total\n    # loop")
    assert py(BASE)["body_hash"] == py(edited)["body_hash"]


def test_body_change_changes_the_hash():
    other = py(BASE.replace("x + 1", "x + 2"))
    assert other["body_hash"] != py(BASE)["body_hash"]
    assert py(BASE.replace("s += x + 1", "t += y + 1"))["shape_hash"] == py(BASE)["shape_hash"]


def test_python_keywords_survive_abstraction():
    from codelens.identity import _python_body_tokens, abstract_tokens
    tokens = abstract_tokens(_python_body_tokens(textwrap.dedent(BASE)), "python")
    assert {"for", "in", "return"} <= set(tokens)
    assert "xs" not in tokens and "ID" in tokens


def test_docstring_only_function():
    a = py('def f():\n    """Nothing yet."""\n')
    assert a == py('def g():\n    """Something else."""\n')
    assert a["ntokens"] > 0
    assert a["body_hash"] != py("def f():\n    return 1\n")["body_hash"]


def test_method_indented_in_a_class():
    assert py("    def m(self):\n        return self.x\n")["body_hash"] == py("def m(self):\n    return self.x\n")["body_hash"]


def test_unparseable_source_falls_back():
    fp = body_fingerprint("def f(:\n    return 1\n", "python")
    assert fp["body_hash"] and fp["ntokens"] > 0


def test_statement_fingerprint_ignores_trailing_comment():
    assert statement_fingerprint("x = eval(s)  # TODO", "python") == statement_fingerprint("x = eval(s)", "python")
    assert statement_fingerprint("x = eval(s)", "python") != statement_fingerprint("x = eval(t)", "python")
    assert statement_fingerprint("s = '# not a comment'", "python") != statement_fingerprint("s = ''", "python")


def test_statement_fingerprint_survives_tokenize_error():
    assert statement_fingerprint('"""unterminated', "python")["body_hash"]
    assert statement_fingerprint("foo(a,", "python")["body_hash"]


def breach(file, function, src, metric="cyclomatic", line=2):
    return Breach("", "function", file, metric, 12.0, 10.0, line=line, function=function,
                  fingerprint=body_fingerprint(textwrap.dedent(src), "python"))


def test_moved_renamed_and_reformatted_python_function_matches_baseline():
    base = [{**breach("pkg/a.py", "total", BASE).to_dict(), "id": "pkg/a.py:total:cyclomatic"}]
    moved = breach("pkg/b.py", "sum_all", BASE.replace("def total", "def sum_all").replace("s = 0", "s = 0  # note"))
    result = match_findings([moved], base)
    assert [(m.status, m.tier) for m in result.matches] == [("moved", "content")]


def test_lint_and_function_breaches_use_python_fingerprints(tmp_path):
    from test_lint_widen import project

    from codelens.baseline import compute_breaches
    from codelens.parser.pipeline import run_pipeline
    root, config = project(tmp_path, files={"pkg/mod.py": '"""M."""\nimport os  # unused\n'})
    a = {b.metric: b.fingerprint for b in compute_breaches(run_pipeline(config), config) if b.metric == "ruff:F401"}
    (root / "pkg" / "mod.py").write_text('"""M."""\nimport os  # still unused, comment edited\n', encoding="utf-8")
    b = {b.metric: b.fingerprint for b in compute_breaches(run_pipeline(config), config) if b.metric == "ruff:F401"}
    assert a and a == b


def test_fstring_text_counts_and_is_one_token():
    a = body_fingerprint('def f(x):\n    log(f"error {x}")\n', "python")
    b = body_fingerprint('def f(x):\n    log(f"warning {x}")\n', "python")
    assert a["body_hash"] != b["body_hash"]
    assert statement_fingerprint('run(f"rm {x}", shell=True)', "python") != \
        statement_fingerprint('run(f"ls {x}", shell=True)', "python")
    # the same tokens as Python 3.10 and 3.11, which read an f-string as one STRING token
    from codelens.identity import _py_tokens
    assert _py_tokens('y = f"a {x!r:>3} b"\n') == ["y", "=", 'f"a {x!r:>3} b"', ";"]


def test_method_with_column_zero_string_keeps_hash_on_rename():
    src = '    def {name}(self):\n        """Doc."""\n        return """\ncol0\n"""\n'
    from codelens.identity import _python_body_tokens
    assert _python_body_tokens(src.format(name="f")) is not None
    assert body_fingerprint(src.format(name="f"), "python")["body_hash"] == \
        body_fingerprint(src.format(name="renamed"), "python")["body_hash"]
