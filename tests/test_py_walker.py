"""Python front end (#142): per-function metrics from ast."""

from pathlib import Path

import pytest

from codelens.parser.py_walker import walk_python_file

PKG = Path(__file__).parent / "fixtures" / "python_pkg" / "src" / "shapes"

# name: (cyclomatic, cognitive, block_depth, params, returns, documented, is_public)
# Counted as the C walker counts: each branch +1 to cyclomatic and 1 + nesting to cognitive, each
# extra and/or operand +1 to both; block depth counts the function body as 1; returns are explicit
# return statements. Cyclomatic follows radon's rules for if/elif, loops, boolean operators,
# except handlers, conditional expressions and match cases (radon was not run in CI).
EXPECTED = {
    "area":                   (1, 0, 1, 1, 1, True, True),
    "classify":               (6, 7, 3, 2, 4, True, True),    # if + or, elif, for, nested if
    "Shape.__init__":         (1, 0, 1, 2, 0, True, True),    # self not counted, default counted
    "Shape._scale":           (2, 1, 2, 1, 1, False, False),
    "Shape.__repr__":         (1, 0, 1, 0, 1, False, False),  # dunders other than __init__ are not public
    "Shape.describe":         (1, 0, 1, 0, 1, False, True),
    "parse.<locals>.convert": (3, 3, 2, 1, 2, False, False),  # except + conditional inside it; nested = not public
    "parse":                  (4, 4, 2, 2, 1, True, True),    # comprehension if, if, lambda's conditional
    "Reader.Inner.read_all":  (4, 5, 3, 1, 1, True, True),    # async for, two cases (not case _)
    "make":                   (1, 0, 1, 1, 1, True, True),
}


def functions():
    out = {}
    for name in ("geometry.py", "io/reader.py"):
        for f in walk_python_file(PKG / name).functions:
            assert f.name not in out, f"duplicate function name {f.name}"
            out[f.name] = f
    return out


def test_function_metrics_match_expected():
    got = functions()
    assert set(got) == set(EXPECTED)
    for name, want in EXPECTED.items():
        f = got[name]
        have = (f.cyclomatic_complexity, f.cognitive_complexity, f.block_depth, f.parameter_count,
                f.return_path_count, f.documented, f.is_public)
        assert have == want, name


def test_every_function_is_python_with_lines_and_length():
    for f in functions().values():
        assert f.language == "python" and f.line > 0 and f.end_line >= f.line
        assert 0 < f.loc <= f.end_line - f.line + 1      # physical lines, less nested functions
        assert isinstance(f.file, Path)


def test_lines_and_docstring_lengths():
    got = functions()
    assert (got["area"].line, got["area"].end_line, got["area"].doc_lines) == (8, 10, 1)
    assert got["Shape._scale"].doc_lines == 0


def test_lambdas_fold_into_parent_and_nested_functions_do_not():
    got = functions()
    assert not [n for n in got if "lambda" in n]
    assert got["parse"].cyclomatic_complexity == 4      # convert's try/except is not counted in parse


def test_star_args_and_keyword_only_parameters(tmp_path):
    path = tmp_path / "params.py"
    path.write_text("def f(a, /, b, *args, c, d=1, **kw):\n    pass\n\n\n"
                    "class K:\n    @classmethod\n    def m(cls, x):\n        pass\n", encoding="utf-8")
    got = {f.name: f.parameter_count for f in walk_python_file(path).functions}
    assert got == {"f": 6, "K.m": 1}


def test_module_docstring_and_imports():
    result = walk_python_file(PKG / "io" / "reader.py")
    assert result.module_documented is True
    assert result.imports == ["shapes.geometry", "shapes.geometry.Shape"]
    assert walk_python_file(PKG / "geometry.py").imports == ["math"]


def test_file_without_module_docstring(tmp_path):
    path = tmp_path / "m.py"
    path.write_text("x = 1\n", encoding="utf-8")
    result = walk_python_file(path)
    assert result.module_documented is False and result.functions == []


def test_syntax_error_raises():
    with pytest.raises(SyntaxError) as err:
        walk_python_file(PKG / "broken.py")
    assert err.value.lineno == 1


def test_method_inside_a_conditional_block_is_still_a_method(tmp_path):
    path = tmp_path / "cond.py"
    path.write_text("import sys\n\n\nclass K:\n    if sys.version_info >= (3, 11):\n"
                    "        def m(self, x):\n            pass\n", encoding="utf-8")
    assert [(f.name, f.parameter_count) for f in walk_python_file(path).functions] == [("K.m", 1)]


def one(tmp_path, text):
    path = tmp_path / "one.py"
    path.write_text(text, encoding="utf-8")
    (f,) = walk_python_file(path).functions
    return f


def test_halstead_counts_for_a_small_function(tmp_path):
    import math
    f = one(tmp_path, "def f(a, b):\n    return a + b * 2\n")
    # body tokens only: operators {return, +, *}, operands {a, b, 2}
    assert (f.halstead_vocabulary, f.halstead_length) == (6, 6)
    assert f.halstead_volume == pytest.approx(6 * math.log2(6))
    assert f.halstead_difficulty == pytest.approx((3 / 2) * (3 / 3))
    assert 0 < f.mi_woc <= 100


def test_docstring_is_not_counted_in_halstead(tmp_path):
    with_doc = one(tmp_path, 'def f(a):\n    """Doc."""\n    return a\n')
    without = one(tmp_path, "def f(a):\n    return a\n")
    assert with_doc.halstead_length == without.halstead_length == 2


def test_magic_numbers_ignore_defaults_constants_and_range(tmp_path):
    f = one(tmp_path, "def f(x=42):\n    for i in range(10):\n        x = x * 7 + 3.5 - 2 + 1 + 0 - -1\n"
                      "    return x\n")
    assert f.magic_numbers == ["7", "3.5"]
    assert f.magic_number_count == 2 and f.magic_number_density == pytest.approx(2 / f.loc)


def test_module_level_constants_are_not_magic(tmp_path):
    path = tmp_path / "c.py"
    path.write_text("LIMIT = 300\n\n\ndef f(x):\n    return x > LIMIT\n", encoding="utf-8")
    (f,) = walk_python_file(path).functions
    assert f.magic_numbers == []


def test_callees_and_fan_out(tmp_path):
    f = one(tmp_path, "import os\n\n\ndef f(self):\n    foo()\n    self.bar()\n    cls.bar()\n"
                      "    os.path.join('a', 'b')\n    foo()\n    assert foo\n")
    assert f.callees == ["foo", "bar", "os.path.join"]
    assert f.fan_out == 3 and f.assert_count == 1
