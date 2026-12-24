"""
The native checks against real C, one rule per check. Each case is a check (as a rule file gives it)
and a source in which every line that must be reported ends with ``/* BAD */``. These checks are the
ones only the licensed rule sets use (MISRA C, ISO/IEC TS 17961, in the codelens-misra package): the
cases keep them tested here, by what they check rather than by guideline.
"""

from __future__ import annotations

import pytest
import yaml
from standards_harness import analyse, marked_lines

# (native checks, source)
CASES: list[tuple[list[dict], str]] = [
    ([{"type": "native", "engine": "ast", "match": {"cursor": "GOTO_STMT"}}],
     "void f(int a) {\n if (a) goto end; /* BAD */\n a++;\n end: return;\n}\n"),
    ([{"type": "native", "engine": "ast", "match": {"cursor": "CALL_EXPR", "callee_in": ["malloc", "calloc", "realloc", "free", "aligned_alloc"]}}],
     "#include <stdlib.h>\nvoid f(void) { void *p = malloc(4); /* BAD */\n free(p); /* BAD */\n }\n"),
    ([{"type": "native", "engine": "ast", "match": {"cursor": "CALL_EXPR", "callee_in": ["setjmp", "longjmp"]}}, {"type": "native", "engine": "source", "match": {"pattern": "^[ \\t]*#[ \\t]*include[ \\t]*<(?:setjmp\\.h)>", "target": "text"}}],
     "#include <setjmp.h> /* BAD */\njmp_buf b;\nvoid f(void) { longjmp(b, 1); /* BAD */\n }\n"),
    ([{"type": "native", "engine": "ast", "match": {"cursor": "CALL_EXPR", "callee_in": ["printf", "fprintf", "sprintf", "snprintf", "vprintf", "vfprintf", "vsprintf", "vsnprintf", "scanf", "fscanf", "sscanf", "vscanf", "vfscanf", "vsscanf", "fopen", "freopen", "fclose", "fread", "fwrite", "fgets", "fputs", "gets", "puts", "getc", "getchar", "putc", "putchar", "fgetc", "fputc", "ungetc", "fseek", "ftell", "fgetpos", "fsetpos", "rewind", "fflush", "remove", "rename", "tmpfile", "tmpnam", "perror", "setbuf", "setvbuf", "clearerr", "feof", "ferror", "wprintf", "fwprintf", "swprintf", "vwprintf", "vfwprintf", "vswprintf", "wscanf", "fwscanf", "swscanf", "fgetwc", "fgetws", "fputwc", "fputws", "getwc", "getwchar", "putwc", "putwchar", "ungetwc"]}}],
     "#include <stdio.h>\nvoid f(void) { puts(\"x\"); /* BAD */\n }\n"),
    ([{"type": "native", "engine": "ast", "match": {"cursor": "CALL_EXPR", "callee_in": ["abort", "exit", "_Exit", "quick_exit", "getenv", "system"]}}],
     "#include <stdlib.h>\nvoid f(void) { abort(); /* BAD */\n }\n"),
    ([{"type": "native", "engine": "compound_body"}],
     "void f(int a) {\n if (a) a++; /* BAD */\n while (a) a--; /* BAD */\n if (a) { a++; }\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "else_if_without_else"}}],
     "void f(int a) {\n if (a == 1) { a++; } else if (a == 2) { a--; } /* BAD */\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "switch_default"}}],
     "void f(int a) {\n switch (a) { /* BAD */\n case 1: a++; break;\n }\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "switch_default_position"}}],
     "void f(int a) {\n switch (a) {\n case 1: a++; break;\n default: break; /* BAD */\n case 2: break;\n }\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "switch_break_terminated"}}],
     "void f(int a) {\n switch (a) {\n case 1: a++; /* BAD */\n case 2: a--; break;\n default: break;\n }\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "non_boolean_condition"}}],
     "void f(int a) {\n if (a != 1) { a++; }\n if (a != 0) { a--; }\n if (a + 1) { a--; } /* BAD */\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "assignment_result_used"}}],
     "void f(int a, int b) {\n if ((a = b)) { a++; } /* BAD */\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "comma_operator"}}],
     "int f(int a, int b) {\n return (a++, b); /* BAD */\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "void_pointer_to_object"}}],
     "void f(void *p) {\n int *q = (int *)p; /* BAD */\n (void)q;\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "cast_void_pointer_arithmetic"}}],
     "void f(void) {\n void *p = (void *)1; /* BAD */\n (void)p;\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "unused_call_result"}}],
     "int g(void);\nvoid f(void) {\n g(); /* BAD */\n (void)g();\n}\n"),
    ([{"type": "native", "engine": "source", "match": {"pattern": "^[ \\t]*#[ \\t]*include[ \\t]*<(?:stdarg\\.h)>", "target": "text"}}],
     "#include <stdarg.h> /* BAD */\nvoid f(int n) {\n va_list ap;\n (void)n;\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "variable_length_array"}}],
     "void f(int n) {\n int a[n]; /* BAD */\n a[0] = 0;\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "union_declared"}}],
     "union u { int a; char b; }; /* BAD */\n"),
    ([{"type": "native", "engine": "source", "match": {"name": "keyword_macro"}}],
     "#define int long /* BAD */\n"),
    ([{"type": "native", "engine": "diagnostic", "match": {"option": "undef", "flags": ["-Wundef"]}}],
     "#if FOO /* BAD */\n#endif\n"),
    ([{"type": "native", "engine": "source", "match": {"name": "stringise_or_paste"}}],
     "#define S(x) #x /* BAD */\n"),
    ([{"type": "native", "engine": "source", "match": {"name": "stringise_then_paste"}}],
     "#define S(x) #x ## x /* BAD */\n"),
    ([{"type": "native", "engine": "source", "match": {"name": "directive_balance"}}],
     "#if 1\n#else\nint x;\n#endif\n"),
    ([{"type": "native", "engine": "source", "match": {"name": "octal_constant"}}],
     "int a = 010; /* BAD */\n"),
    ([{"type": "native", "engine": "source", "match": {"name": "lowercase_literal_suffix"}}],
     "long a = 1l; /* BAD */\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "unsigned_literal_suffix"}}],
     "unsigned int a = 0x80000000; /* BAD */\nunsigned int b = 0x80000000u;\n"),
    ([{"type": "native", "engine": "diagnostic", "match": {"option": "implicit-int", "pattern": "defaults to 'int'"}}],
     "static x; /* BAD */\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "function_prototype_form"}}],
     "int f(); /* BAD */\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "static_in_all_declarations"}}],
     "static int a;\nextern int a; /* BAD */\n"),
    ([{"type": "native", "engine": "source", "match": {"pattern": "\\b(?:restrict|__restrict|__restrict__)\\b", "target": "code"}}],
     "int *restrict p; /* BAD */\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "bit_field_type"}}],
     "struct s { char a : 2; /* BAD */\n unsigned int b : 2; };\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "signed_single_bit_field"}}],
     "struct s { signed int a : 1; }; /* BAD */\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "partial_array_initialiser"}}],
     "int a[3] = { 1 }; /* BAD */\nint b[3] = { 1, 2, 3 };\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "essential_operand_type"}}],
     "void f(int a, unsigned b) {\n int c = a & b; /* BAD */\n (void)c;\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "assignment_category"}}],
     "void f(float x) {\n int i = x; /* BAD */\n (void)i;\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "operands_same_category"}}],
     "int f(int a, unsigned b) {\n return a + b; /* BAD */\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "composite_cast_wider"}}],
     "void f(int a) {\n unsigned short s = (unsigned short)(a + a); /* BAD */\n (void)s;\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "shift_range"}}, {"type": "native", "engine": "diagnostic", "match": {"option": ["shift-count-negative", "shift-count-overflow"]}}],
     "int f(int a) {\n return a << 40; /* BAD */\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "increment_with_side_effects"}}],
     "void f(int a) {\n int b[2];\n b[0] = a++; /* BAD */\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "invariant_condition"}}],
     "void f(void) {\n if (1) { /* BAD */\n }\n}\n"),
    ([{"type": "native", "engine": "callgraph", "match": {"cycle": True}}],
     "int f(int a) { /* BAD */\n return a ? f(a - 1) : 0;\n}\n"),
    ([{"type": "native", "engine": "source", "match": {"name": "reserved_macro_name"}}],
     "#define __FOO 1 /* BAD */\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "reserved_identifier"}}],
     "int strlen(void); /* BAD */\n"),
    ([{"type": "native", "engine": "ast", "match": {"cursor": "CALL_EXPR", "callee_in": ["clock", "time", "difftime", "mktime", "asctime", "ctime", "gmtime", "localtime", "strftime", "timespec_get", "wcsftime"]}}],
     "#include <time.h>\nvoid f(void) {\n (void)time(0); /* BAD */\n}\n"),
    ([{"type": "native", "engine": "source", "match": {"pattern": "^[ \\t]*#[ \\t]*include[ \\t]*<(?:tgmath\\.h)>", "target": "text"}}],
     "#include <tgmath.h> /* BAD */\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "unused_parameter"}}, {"type": "native", "engine": "diagnostic", "match": {"option": "unused-parameter"}}],
     "void f(int a) { /* BAD */\n}\n"),
    ([{"type": "native", "engine": "source", "match": {"name": "comment_markers"}}],
     "/* outer /* nested */ /* BAD */\nint a;\n"),
    ([{"type": "native", "engine": "source", "match": {"name": "unterminated_escape"}}],
     "const char *s = \"\\x41G\"; /* BAD */\nconst char *t = \"\\x41\" \"B\";\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "identifier_hiding"}}, {"type": "native", "engine": "diagnostic", "match": {"option": "shadow", "flags": ["-Wshadow"]}}],
     "int x;\nvoid f(void) {\n int x = 0; /* BAD */\n (void)x;\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "no_effect_statement"}}, {"type": "native", "engine": "diagnostic", "match": {"option": "unused-value"}}],
     "void f(void) {\n int a = 0;\n a + 1; /* BAD */\n (void)a;\n}\n"),
    ([{"type": "native", "engine": "compound_body"}],
     "#include <assert.h>\nint f(int *p) {\n    assert(p != 0);\n    return 1;\n}\n"),
    ([{"type": "native", "engine": "ast", "match": {"cursor": "CALL_EXPR", "callee_in": ["thrd_create", "pthread_create", "xTaskCreate", "osThreadNew", "_beginthread", "_beginthreadex"]}}],
     "typedef int thrd_t;\nint thrd_create(thrd_t *t, int (*f)(void *), void *a);\nstatic int worker(void *a) { (void)a; return 0; }\nvoid f(void) {\n thrd_t t;\n (void)thrd_create(&t, worker, 0); /* BAD */\n}\n"),
    ([{"type": "native", "engine": "ast", "match": {"cursor": "CALL_EXPR", "callee_in": ["system"]}}],
     "#include <stdlib.h>\nvoid f(void) {\n system(\"ls\"); /* BAD */\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "address_of_automatic_escapes"}}],
     "int *f(void) {\n int a = 1;\n return &a; /* BAD */\n}\n"),
    ([{"type": "native", "engine": "detector", "match": {"name": "switch_default"}}],
     "void f(int a) {\n switch (a) { /* BAD */\n case 1:\n break;\n }\n}\n"),
    ([{"type": "native", "engine": "source", "match": {"pattern": "\\b(U?INT(?:8|16|32|64|MAX)_C)\\s*\\(\\s*(?!(?:0[xX][0-9a-fA-F]+|0[0-7]*|[1-9][0-9]*)\\s*\\))[^)]*\\)", "target": "code"}}],
     "#include <stdint.h>\nint a = INT8_C(1);\nint b = INT8_C(1u); /* BAD */\nint c = INT16_C(-1); /* BAD */\nint d = INT32_C(0x10);\n"),
    ([{"type": "native", "engine": "source", "match": {"pattern": "\\b(?:_Alignas|alignas)\\s*\\(\\s*0\\s*\\)", "target": "code"}}],
     "_Alignas(0) int a; /* BAD */\n_Alignas(8) int b;\n"),
    ([{"type": "native", "engine": "source", "match": {"pattern": "\\b_Alignas\\s*\\([^)]*\\)[^;{}=]*\\b_Alignas\\s*\\(", "target": "code"}}],
     "_Alignas(8) _Alignas(16) int a; /* BAD */\n_Alignas(8) int b;\n"),
    ([{"type": "native", "engine": "source", "match": {"pattern": "\\b_Atomic\\s*(?:\\(\\s*)?void\\b(?!\\s*\\*)", "target": "code"}}],
     "_Atomic(void) *p; /* BAD */\n_Atomic(void *) q;\n"),
    ([{"type": "native", "engine": "source", "match": {"pattern": "\\b(?:_Noreturn|noreturn)\\s+(?:(?:static|extern|inline)\\s+)*(?!void\\b)\\w", "target": "code"}}],
     "#include <stdlib.h>\n_Noreturn int f(void) { abort(); } /* BAD */\n_Noreturn void g(void) { abort(); }\n"),
    ([{"type": "native", "engine": "source", "match": {"pattern": "\\b_Generic\\s*\\([^,()]*(?:\\([^()]*\\)[^,()]*)*,\\s*default\\s*:[^,()]*\\)", "target": "code"}}],
     "int f(int x) { return _Generic((x), default: 0); } /* BAD */\nint g(int x) { return _Generic((x), int: 1, default: 0); }\n"),
]

# (native checks, files, {file: lines expected})
PROJECTS: list[tuple[list[dict], dict[str, str], dict[str, list[int]]]] = [
    ([{"type": "native", "engine": "system", "match": {"name": "multiple_definitions"}}],
     {"a.c": "int g = 1;\n", "b.c": "int g = 2;\n"},
     {"b.c": [1]}),
    ([{"type": "native", "engine": "system", "match": {"name": "declared_in_several_files"}}],
     {"a.h": "extern int g;\n", "b.h": "extern int g;\n", "a.c": "#include \"a.h\"\n#include \"b.h\"\nint g = 1;\n"},
     {"b.h": [1]}),
    ([{"type": "native", "engine": "system", "match": {"name": "external_used_in_one_unit"}}],
     {"a.c": "int g = 1;\nint f(void) { return g; }\n", "b.c": "extern int g;\nextern int f(void);\nint h(void) { return f() + g; }\n"},
     {"a.c": [2]}),
    ([{"type": "native", "engine": "system", "match": {"name": "typedef_unused"}}],
     {"a.c": "typedef int unused_t;\ntypedef int used_t;\nused_t v;\n"},
     {"a.c": [1]}),
    ([{"type": "native", "engine": "system", "match": {"name": "external_identifier_unique"}}],
     {"a.c": "static int x;\n", "b.c": "static int x;\n"},
     {}),
    ([{"type": "native", "engine": "system", "match": {"name": "internal_identifier_unique"}}],
     {"a.c": "static int x;\nint f(void) { return x; }\n", "b.c": "static int x;\nint g(void) { return x; }\n"},
     {"a.c": [1], "b.c": [1]}),
]


def _name(checks) -> str:
    c = checks[0]
    m = c.get("match") or {}
    what = m.get("name") or m.get("cursor") or m.get("pattern") or m.get("option") or ""
    return f"{c['engine']}:{what}"[:60]


def one_rule(tmp_path, checks) -> tuple:
    """A standard with one rule that runs these checks."""
    rules = tmp_path / "rules"
    rules.mkdir()
    doc = {"schema_version": 1,
           "standard": {"id": "engine-case", "name": "Engine case", "language": "c", "categories": ["rule"]},
           "rules": [{"id": "R", "kind": "rule", "title": "t", "category": "rule", "decidable": True,
                      "scope": "system", "check": checks}]}
    (rules / "engine-case.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    return (rules,)


@pytest.mark.parametrize("case", CASES, ids=lambda c: _name(c[0]))
def test_check_reports_exactly_the_marked_lines(case, tmp_path):
    checks, source = case
    dirs = one_rule(tmp_path, checks)
    found = analyse(tmp_path / "src", source, "engine-case", ["R"], rule_dirs=dirs).get("R", [])
    assert sorted(f.line for f in found if f.file == "app.c") == marked_lines(source)


@pytest.mark.parametrize("project", PROJECTS, ids=lambda p: f"{_name(p[0])}-{len(p[1])}files")
def test_system_check_over_several_files(project, tmp_path):
    checks, files, expected = project
    dirs = one_rule(tmp_path, checks)
    got: dict[str, list[int]] = {}
    for f in analyse(tmp_path / "src", files, "engine-case", ["R"], rule_dirs=dirs).get("R", []):
        got.setdefault(f.file.split("/")[-1], []).append(f.line)
    assert {k: sorted(v) for k, v in got.items()} == expected
