"""C++ files are parsed as C++: methods, constructors, namespaces and templates are measured (#7)."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from codelens.config import StandardSelection
from codelens.graph.engines import run_graph_engine
from codelens.identity import function_source
from codelens.parser.ast_walker import build_clang_args
from codelens.parser.dirscan import scan_directory
from codelens.parser.ewp import parse_ewp
from codelens.parser.ide_projects import parse_cproject, parse_uvprojx
from codelens.parser.pipeline import run_pipeline
from codelens.standards import run_standards
from codelens.standards.matrix import build_matrix
from tests.cparse import make_config, parse_functions, parse_model, require_host_compiler

BRANCHES = "".join(f"  if (a == {i}) {{ a += {i}; }}\n" for i in range(20))
WIDGET = f"""int free_fn(int a) {{
{BRANCHES}  return a;
}}
class Widget {{
 public:
  Widget(int a) : x_(a ? 1 : 2) {{
{BRANCHES}  }}
  ~Widget() {{ }}
  Widget(const Widget &) = default;
  int inside(int a) {{
{BRANCHES}  return a;
  }}
  int outside(int a);
  int only_declared(int a);
 private:
  int x_;
}};
int Widget::outside(int a) {{
{BRANCHES}  return a;
}}
namespace n {{ int in_ns(int a) {{
{BRANCHES}  return a;
}} }}
template <typename T> T tmpl(T a) {{
{BRANCHES}  return a;
}}
"""
NAMES = {"free_fn", "Widget::Widget", "Widget::~Widget", "Widget::inside", "Widget::outside", "n::in_ns", "tmpl"}


def compile_db(root, *files, flags=""):
    entries = [{"directory": str(root), "file": f, "command": f"g++ {flags} -c {f}"} for f in files]
    (root / "compile_commands.json").write_text(json.dumps(entries))
    cfg = make_config(root)
    cfg.project = replace(cfg.project, mode="cmake", compile_commands=root / "compile_commands.json")
    cfg.scope.first_party = ["src"]
    (root / "src").mkdir()
    return cfg


def analysed(root, sources):
    """The model after the call-graph step, which sets fan-in, dead code and recursion."""
    model = parse_model(root, sources)
    run_graph_engine(model, make_config(root))
    return model


# --- finding and measuring ----------------------------------------------------------

@pytest.mark.parametrize("name", ["w.cpp", "w.cc", "w.cxx"])
def test_every_kind_of_function_is_measured_in_a_folder(tmp_path, name):
    model = parse_model(tmp_path, {name: WIDGET})
    functions = {f.name: f for f in model.first_party_functions()}
    assert set(functions) == NAMES
    complexity = {n: f.cyclomatic_complexity for n, f in functions.items()}
    assert complexity == {n: 21 for n in NAMES} | {"Widget::~Widget": 1, "Widget::Widget": 22}
    assert [m.parse_diagnostics for m in model.modules] == [[]]


@pytest.mark.parametrize("flags", ["", "-std=c++17"])
def test_every_kind_of_function_is_measured_from_a_compile_database(tmp_path, flags):
    cfg = compile_db(tmp_path, "src/w.cpp", flags=flags)
    (tmp_path / "src" / "w.cpp").write_text(WIDGET)
    model = run_pipeline(cfg)
    assert {f.name for f in model.first_party_functions()} == NAMES


def test_cpp_branches_count(tmp_path):
    f = parse_functions(tmp_path, {"a.cpp": """
int loop(int (&v)[3]) { int s = 0; for (int x : v) { s += x; } return s; }
int guarded(int a) { try { a = 1; } catch (int) { a = 2; } catch (...) { a = 3; } return a; }
int whole(int a) try { if (a) { return 1; } return 2; } catch (int) { return 3; }
bool words(bool a, bool b, bool c) { return a and b or c; }
"""})
    assert {n: x.cyclomatic_complexity for n, x in f.items()} == {"loop": 2, "guarded": 3, "whole": 3, "words": 3}


def test_the_standard_library_is_found(tmp_path):
    require_host_compiler()
    (tmp_path / "a.cpp").write_text("#include <string>\n#include <vector>\n"
                                    "int f(const std::vector<std::string> &v) { int n = 0;\n"
                                    "  for (const auto &s : v) { n += (int)s.size(); } return n; }\n")
    cfg = make_config(tmp_path)
    cfg.tool.target = "native"
    model = run_pipeline(cfg)
    assert model.modules[0].parse_diagnostics == []
    assert not [c for c in model.first_party_functions()[0].callees if "operator" in c]   # hidden iterator calls


def test_c_and_cpp_files_keep_their_own_language(tmp_path):
    cfg = make_config(tmp_path)
    cfg.tool.clang_args = ["-std=c11"]                         # set for the C files
    cfg.iar_compat_defines = ["static_assert=_Static_assert", "__weak="]
    (tmp_path / "a.c").write_text("static_assert(1, \"x\");\nint class(int new) { return new; }\n")
    (tmp_path / "b.cpp").write_text("static_assert(true, \"x\");\n__weak int f() { return nullptr == nullptr; }\n")
    model = run_pipeline(cfg)
    assert {f.name for f in model.first_party_functions()} == {"class", "f"}
    assert [m.parse_diagnostics for m in model.modules] == [[], []]


def test_cpp_headers_are_on_the_include_path(tmp_path):
    (tmp_path / "inc").mkdir()
    (tmp_path / "inc" / "w.hpp").write_text("struct W { int run(); };\n")
    model = parse_model(tmp_path, {"src/w.cpp": '#include "w.hpp"\nint W::run() { return 1; }\n'})
    assert [f.name for f in model.first_party_functions()] == ["W::run"]


def test_exclude_applies_to_cpp_files(tmp_path):
    (tmp_path / "a.cpp").write_text("int f() { return 1; }\n")
    cfg = make_config(tmp_path)
    cfg.scope.exclude = ["*.cpp"]
    assert scan_directory(cfg).source_files == []


def test_a_file_clang_refuses_shows_clangs_message(tmp_path):
    cfg = compile_db(tmp_path, "src/a.c", flags="-std=c++17")
    (tmp_path / "src" / "a.c").write_text("int f(void) { return 1; }\n")
    model = run_pipeline(cfg)
    assert "Error parsing translation unit" in str(model.modules[0].parse_diagnostics)


# --- names and calls ----------------------------------------------------------------

CALLS = """
extern "C" int c_api(int a) { return a; }
namespace n {
  namespace { int hidden(int a) { return a; } }
  struct Base { virtual int run(int a) { return a; } virtual ~Base() { } };
  struct W : Base {
    W() : x(hidden(1)) { }
    int run(int a) override { return a; }
    int set(int a) { return x = a; }
    int set(double d) { return set((int)d); }
    int operator+(int b) { return x + b; }
    int unused() { return 1; }
    int only_in_template() { return 2; }
    int x;
  };
  template <typename T> int call(T &t) { return t.only_in_template(); }
}
int down(int a) { return a ? down(a - 1) : 0; }
int main() { n::W w; return w.set(1.0) + n::call(w) + c_api(1) + down(3); }
"""


def test_names_and_calls_are_qualified(tmp_path):
    f = parse_functions(tmp_path, {"a.cpp": CALLS})
    assert {"c_api", "n::(anonymous)::hidden", "n::W::run", "n::Base::run", "n::W::W", "n::call"} <= set(f)
    assert {"n::W::W", "n::W::set", "n::call", "c_api", "down"} <= set(f["main"].callees)
    assert "n::(anonymous)::hidden" in f["n::W::W"].callees      # a member initialiser is a call too


def test_an_overload_calling_another_is_not_recursion(tmp_path):
    model = analysed(tmp_path, {"a.cpp": CALLS})
    estimable = {(f.name, f.line): f.stack_estimable for f in model.first_party_functions()}
    assert all(ok for (name, _), ok in estimable.items() if name == "n::W::set")
    assert [ok for (name, _), ok in estimable.items() if name == "down"] == [False]


def test_only_functions_nothing_can_call_are_dead(tmp_path):
    model = analysed(tmp_path, {"a.cpp": CALLS})
    assert [f.name for f in model.dead_candidates] == ["n::W::unused"]


def test_a_call_from_an_inline_method_in_a_header_counts(tmp_path):
    model = analysed(tmp_path, {
        "w.h": "struct W { int a(); int b(); int c(); int inl() { return a(); } };\n"
               "template <typename T> int t(T &x) { return x.b(); }\n",
        "w.cpp": '#include "w.h"\nint W::a() { return 1; }\nint W::b() { return 1; }\nint W::c() { return 1; }\n'})
    assert [f.name for f in model.dead_candidates] == ["W::c"]


def test_a_c_file_calls_an_extern_c_function(tmp_path):
    model = analysed(tmp_path, {"a.cpp": 'extern "C" int api(int a) { return a; }\n',
                                "main.c": "int api(int a);\nint main(void) { return api(1); }\n"})
    assert {f.name: f.fan_in for f in model.first_party_functions()} == {"api": 1, "main": 0}
    assert model.dead_candidates == []


def test_locals_of_methods_and_lambdas_are_not_globals(tmp_path):
    model = parse_model(tmp_path, {"a.cpp": "int g;\nstruct S { int f() { int in_method = 1; return in_method + g; } };\n"
                                            "template <typename T> T t(T a) { T in_template = a; return in_template; }\n"
                                            "auto l = [](int a) { int in_lambda = a; return in_lambda; };\n"})
    assert {g.name for g in model.globals} == {"g", "l"}


def test_public_and_documented(tmp_path):
    f = parse_functions(tmp_path, {"a.cpp": "class A {\n public:\n  /** Doc. */\n  static int open() { return 1; }\n"
                                            " private:\n  int closed() { return 1; }\n};\n"
                                            "namespace { int hidden() { return 1; } }\n"})
    assert {n: x.is_public for n, x in f.items()} == {
        "A::open": True, "A::closed": False, "(anonymous)::hidden": False}
    assert f["A::open"].documented


def test_the_source_of_a_method_is_its_own(tmp_path):
    f = parse_functions(tmp_path, {"w.cpp": WIDGET})["Widget::outside"]
    assert function_source(f, {}).startswith("int Widget::outside(int a) {")


# --- standards ----------------------------------------------------------------------

def findings(root, sources, standards, imports=()):
    for name, text in sources.items():
        (root / name).write_text(text)
    cfg = make_config(root)
    cfg.standards = replace(cfg.standards, enabled=[StandardSelection(s) for s in standards], imports=list(imports))
    result = run_standards(run_pipeline(cfg), cfg)
    return result, {(f.metric, f.file.rsplit("/", 1)[-1]) for f in result.findings}


def test_c_standards_do_not_run_on_cpp_files(tmp_path):
    rec = "int down(int a) { return a ? down(a - 1) : 0; }\n"
    result, got = findings(tmp_path, {"w.cpp": WIDGET + rec, "cpp_only.h": "#define X 1\t\nint rec(int a);\n",
                                      "b.cpp": '#include "cpp_only.h"\n', "a.c": rec.replace("down", "down_c")},
                           ["cert-c", "power-of-10", "barr-c-2018", "autosar-cpp14", "codelens-cstd", "codelens-hides"])
    assert {file for _, file in got} == {"a.c"}
    assert "power-of-10:P10-1" in {rule for rule, _ in got}


def test_secrets_are_found_in_cpp_files_and_their_headers(tmp_path):
    line = 'const char *password = "hunter2hunter2";\n'
    _, got = findings(tmp_path, {"a.cpp": '#include "keys.h"\n' + line, "keys.h": line}, ["codelens"])
    assert {("codelens:SEC-1", "a.cpp"), ("codelens:SEC-1", "keys.h")} == got


def test_a_c_type_used_only_from_cpp_is_not_unused(tmp_path):
    files = {"t.h": "typedef int speed_t_;\n", "a.c": '#include "t.h"\nint a_fn(void) { return 1; }\n'}
    _, alone = findings(tmp_path, files, ["codelens"])
    assert ("codelens:DEAD-7", "t.h") in alone
    _, used = findings(tmp_path, {**files, "b.cpp": 'extern "C" {\n#include "t.h"\n}\nspeed_t_ s() { return 1; }\n'},
                       ["codelens"])
    assert ("codelens:DEAD-7", "t.h") not in used


def test_imported_findings_on_cpp_files_are_kept(tmp_path):
    xml = tmp_path / "cppcheck.xml"
    xml.write_text('<results version="2"><errors><error id="nullPointer" severity="error" msg="m">'
                   '<location file="a.cpp" line="1"/></error></errors></results>')
    _, got = findings(tmp_path, {"a.cpp": "int f() { return 1; }\n"}, ["cert-c"], [("cppcheck", xml)])
    assert got == {("cert-c:EXP34-C", "a.cpp")}


# --- project files ------------------------------------------------------------------

def test_clang_arguments_name_the_language(tmp_path):
    for name in ("a.c", "a.cpp"):
        (tmp_path / name).write_text("")
    cfg = make_config(tmp_path)
    args = {tu.path.suffix: build_clang_args(tu, cfg)[:2] for tu in scan_directory(cfg).source_files}
    assert args == {".c": ["-x", "c"], ".cpp": ["-x", "c++"]}


def suffixes(result):
    return sorted(tu.path.name for tu in result.source_files)


def test_iar_project(tmp_path):
    (tmp_path / "p.ewp").write_text(
        "<project><configuration><name>Debug</name></configuration>"
        "<group><name>App</name><file><name>$PROJ_DIR$/a.c</name></file><file><name>$PROJ_DIR$/b.cpp</name></file>"
        "<file><name>$PROJ_DIR$/s.s</name></file></group><file><name>$PROJ_DIR$/c.cc</name></file></project>")
    cfg = make_config(tmp_path)
    cfg.project = replace(cfg.project, mode="ewp", ewp=tmp_path / "p.ewp")
    assert suffixes(parse_ewp(cfg)) == ["a.c", "b.cpp", "c.cc"]


def test_keil_project(tmp_path):
    files = "".join(f"<File><FileType>{t}</FileType><FilePath>{n}</FilePath></File>"
                    for n, t in (("a.c", 1), ("s.s", 2), ("b.cpp", 8), ("notes.cpp", 5)))      # 5 is a text file
    (tmp_path / "p.uvprojx").write_text(
        f"<Project><Targets><Target><TargetName>T</TargetName><Groups><Group><GroupName>App</GroupName>"
        f"<Files>{files}</Files></Group></Groups></Target></Targets></Project>")
    cfg = make_config(tmp_path)
    cfg.project = replace(cfg.project, mode="keil", uvprojx=tmp_path / "p.uvprojx")
    assert suffixes(parse_uvprojx(cfg)) == ["a.c", "b.cpp"]


def test_cubeide_project_uses_the_cpp_compiler_settings(tmp_path):
    def options(lang):
        return (f'<option superClass="x.{lang}.compiler.option.definedsymbols">'
                f'<listOptionValue value="FOR_{lang.upper()}"/></option>')
    (tmp_path / ".cproject").write_text(
        f'<cproject><configuration name="Debug"><toolChain>{options("c")}{options("cpp")}</toolChain></configuration></cproject>')
    for name in ("a.c", "b.cpp"):
        (tmp_path / name).write_text("")
    cfg = make_config(tmp_path)
    cfg.project = replace(cfg.project, mode="cdt", cproject=tmp_path / ".cproject")
    assert {tu.path.name: tu.defines for tu in parse_cproject(cfg).source_files} == {
        "a.c": ["FOR_C"], "b.cpp": ["FOR_CPP"]}


def test_the_matrix_says_c_rules_did_not_check_a_cpp_project(tmp_path):
    result, _ = findings(tmp_path, {"a.cpp": "int f() { return 1; }\n"}, ["power-of-10", "codelens"])
    rows = {(r["standard"], r["id"]): (r["status"], r["checked_by"]) for r in build_matrix(result)}
    assert rows["power-of-10", "P10-1"] == ("not assessed", "no C files")
    assert rows["codelens", "SEC-1"][0] == "no findings"
