"""
The codelens-cstd standard and `codelens standards cstd` CLI (ported from cstdcheck).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

import main as codelens_main
from codelens.baseline import Breach
from codelens.config import ConfigError as FwConfigError, StandardSelection, load_config
from codelens.output.gitlab_sast import SEVERITY as SAST_SEVERITY
from codelens.output.reporters import severity_for
from codelens.output.sarif import result_level
from codelens.standards import RuleFileError, load_standards, select_rules
from codelens.standards.cstd import (
    DEFAULTS,
    DOCS,
    SECTIONS,
    Config,
    ConfigError,
    Source,
    analyse,
    collect,
    default_config_yaml,
    header_functions,
)
from codelens.standards.deviations import MARKER_RE
from codelens.standards.sourcechecks import SourceFile

CLEAN_HEADER = """\
/**
 * @file mod_util.h
 * @brief Utility declarations.
 * @details Public interface for utility helpers.
 * @date 2026-01-01
 * @version 1.0
 * @copyright Example
 * @addtogroup mod_util
 * @{
 */
#ifndef MOD_UTIL_H
#define MOD_UTIL_H 1

/******************************************************************************
 * TYPEDEFS
 ******************************************************************************/
typedef int util_count_t;

/******************************************************************************
 * GLOBAL FUNCTION PROTOTYPES
 ******************************************************************************/
int Mod_Add(int firstVal, int secondVal);

/** @} */
#endif /* MOD_UTIL_H */
"""

CLEAN_SOURCE = """\
/**
 * @file mod_util.c
 * @brief Utility implementation.
 * @details Implements utility helpers.
 * @date 2026-01-01
 * @version 1.0
 * @copyright Example
 * @addtogroup mod_util
 * @{
 */

/******************************************************************************
 * INCLUDES
 ******************************************************************************/
#include "mod_util.h"

/******************************************************************************
 * DEFINES
 ******************************************************************************/
#define MAX_LIMIT 10

/******************************************************************************
 * LOCAL FUNCTION PROTOTYPES
 ******************************************************************************/
static int helperClamp(int inputVal);

/******************************************************************************
 * LOCAL DATA
 ******************************************************************************/
static int moduleState = 0;

/******************************************************************************
 * GLOBAL FUNCTIONS
 ******************************************************************************/

/**
 * @brief Add two integers and clamp the result.
 * @param[in] firstVal First operand.
 * @param[in] secondVal Second operand.
 * @return Clamped sum.
 */
int Mod_Add(int firstVal, int secondVal)
{
    int sumVal;

    sumVal = firstVal + secondVal;
    moduleState = helperClamp(sumVal);

    return moduleState;
}

/******************************************************************************
 * LOCAL FUNCTIONS
 ******************************************************************************/

/**
 * @brief Clamp a value to MAX_LIMIT.
 * @param[in] inputVal Input value.
 * @return Clamped value.
 */
static int helperClamp(int inputVal)
{
    int result;

    result = inputVal;
    if (result > MAX_LIMIT)
    {
        result = MAX_LIMIT;
    }

    return result;
}

/** @} */
"""


def _rules_found(name: str, text: str, cfg: Config | None = None,
                 headers: set[str] | None = None) -> set[str]:
    sf = SourceFile.from_text(Path(name), text)
    return {f.rule for f in analyse(sf, cfg, headers)}


def test_yaml_and_python_rule_tables_are_in_sync():
    std = load_standards([])["codelens-cstd"]
    assert set(std.rules) == set(DEFAULTS) == set(DOCS)
    assert {r for _, rs in SECTIONS for r in rs} == set(DEFAULTS)
    assert len(std.rules) == 48
    for rid, (sev, opts) in DEFAULTS.items():
        rule = std.rules[rid]
        assert rule.category == sev
        assert rule.match["name"] == "cstd_check"
        assert rule.match["rule"] == rid
        for k, v in opts.items():
            assert rule.match[k] == v


def test_clean_header_and_source_produce_no_findings():
    hsf = SourceFile.from_text(Path("mod_util.h"), CLEAN_HEADER)
    csf = SourceFile.from_text(Path("mod_util.c"), CLEAN_SOURCE)
    hfuncs = header_functions([hsf, csf])
    assert hfuncs is not None and "Mod_Add" in hfuncs
    assert analyse(hsf, header_funcs=hfuncs) == []
    assert analyse(csf, header_funcs=hfuncs) == []


def test_file_organisation_rules():
    bad_h = (
        "/* not doxygen */\n"
        "#include <stdint.h>\n"
        "#ifndef WRONG_NAME\n"
        "#define WRONG_NAME\n"
        "#endif\n"
    )
    got = _rules_found("BadHeader.h", bad_h)
    assert {"file-name", "file-header", "system-include", "include-guard", "guard-name"} <= got

    hdr_tags = "/** @file wrong.h @addtogroup g @{ */\n#ifndef A_H\n#define A_H 1\n#endif /* A_H */\n"
    got_tags = _rules_found("a.h", hdr_tags)
    assert {"file-header-tags", "group-close"} <= got_tags

    bad_order = (
        CLEAN_SOURCE
        .replace("* GLOBAL FUNCTIONS", "* __SWAP__")
        .replace("* LOCAL FUNCTIONS", "* GLOBAL FUNCTIONS")
        .replace("* __SWAP__", "* LOCAL FUNCTIONS")
    )
    assert "section-order" in _rules_found("mod_util.c", bad_order)

    fn_order = """\
/** @file a.c @brief b @details d @date 1 @version 1 @copyright c @addtogroup g */
static void localFn(void)
{
}

void Mod_Public(void)
{
}
"""
    assert "function-order" in _rules_found("a.c", fn_order)


def test_layout_and_brace_style_options():
    code_kr = """\
/** @file a.c @brief b @details d @date 1 @version 1 @copyright c @addtogroup g */

typedef struct Foo {
    int countVal;
} Mod_Foo;

/** @brief Run. @param[in] flagVal Flag. */
void Mod_Run(int flagVal)
{
    if (flagVal == 1) {
        flagVal = 0;
    } else {
        flagVal = 1;
    }
}
"""
    allman_rules = _rules_found("a.c", code_kr)
    assert "brace-style" in allman_rules
    assert "brace-style-type" in allman_rules

    kr_cfg = Config({"rules": {
        "brace-style": {"style": "kr"},
        "brace-style-type": {"style": "attach"},
    }})
    kr_rules = _rules_found("a.c", code_kr, kr_cfg)
    assert "brace-style" not in kr_rules
    assert "brace-style-type" not in kr_rules
    assert "indent" not in kr_rules

    bad_layout = (
        "/** @file a.c @brief b @details d @date 1 @version 1 @copyright c @addtogroup g */\n\n"
        "/** @brief Run. @param[in] val Input. */\n"
        "void Mod_Run(int val)\n"
        "{\n"
        "\tint num;\n"
        "  num = val+1;\n"
        "    if (num == 1)\n"
        "        num = (int)val;\n"
        "    // no blank line above comment\n"
        "    num = 0; /* " + "x" * 90 + " */\n"
        "}\n"
        "void Mod_Next(void)\n{\n}\n"
    )
    got = _rules_found("a.c", bad_layout)
    assert {"tabs", "line-length", "indent", "missing-braces", "spacing",
            "comment-blank-line", "decl-blank-line"} <= got

    wide_cfg = Config({"rules": {"line-length": {"max": 140}}})
    assert "line-length" not in _rules_found("a.c", bad_layout, wide_cfg)


def test_statements_declarations_docs_naming_and_practices():
    src = """\
/** @file a.c @brief b @details d @date 1 @version 1 @copyright c @addtogroup g */

#define bad_macro 1
#define UCHAR unsigned char

typedef int badtype;

int globalUnstatic;

/** @brief Bad docs. @param ptrVal Missing direction. */
int badFunc(int *ptrVal, int valA)
{
    int x = 5;
    int a, b;
    bool flagVal = 1;

    a = 1; b = 2;
    int lateDecl;
    {
        int valA;

        valA = 0;
    }
    for (int i = 0; i < 10; i++)
    {
        a = b = 3;
    }
    if (a = b)
    {
        goto cleanup;
    }
    do
    {
        a = (b = 1) + 42;
    }
    while (a == b && b == 1);
    a = a == b ? 1 : 0;
    switch (valA)
    {
        case 1:
            a = 1;
        case 2:
            a = 0;
            break;
    }
    switch (valA)
    {
        case 1:
            break;
        default:
            a = 0;
    }
    /* @todo fix without url */
cleanup:
    if (valA > 0)
    {
        return 1;
    }
    return 0;
}

union rawData
{
    int numVal;
};
"""
    got = _rules_found("a.c", src, headers=set())
    expected_rules = {
        "name-macro", "define-type", "name-type", "file-scope-data",
        "doc-tags", "name-function", "non-static-function", "pointer-check",
        "name-variable", "init-separate", "one-declaration", "bool-literal",
        "one-statement", "mixed-declarations", "shadowing",
        "chained-assignment", "assign-condition", "goto-use", "do-while",
        "embedded-assignment", "magic-number", "parentheses",
        "ternary-parentheses", "switch-default", "switch-fallthrough",
        "switch-default-break", "issue-link", "multiple-returns", "union-use",
    }
    assert expected_rules <= got


def test_inline_cstd_allow_waives_same_and_next_line():
    src = """\
/** @file a.c @brief b @details d @date 1 @version 1 @copyright c @addtogroup g */

/** @brief Cleanup example. @param[in] flagVal Flag. */
void Mod_Run(int flagVal)
{
    if (flagVal == 1)
    {
        /* cstd-allow: goto-use -- single cleanup exit */
        goto done;
    }
done:
    flagVal = 0;
}
"""
    assert "goto-use" not in _rules_found("a.c", src)


def test_config_validation_and_default_config_roundtrip():
    text = default_config_yaml()
    parsed = yaml.safe_load(text)
    cfg = Config(parsed)
    assert set(cfg.rules) == set(DEFAULTS)
    assert cfg.opt("line-length", "max") == 80
    assert cfg.opt("brace-style", "style") == "allman"

    with pytest.raises(ConfigError, match="unknown rule"):
        Config({"rules": {"no-such-rule": True}})
    with pytest.raises(ConfigError, match="unknown option"):
        Config({"rules": {"line-length": {"bogus": 1}}})
    with pytest.raises(ConfigError, match="must be one of"):
        Config({"rules": {"brace-style": {"style": "gnu"}}})
    with pytest.raises(ConfigError, match="severity"):
        Config({"rules": {"tabs": {"severity": "fatal"}}})


def test_select_rules_options_and_validation():
    standards = load_standards([])
    selected = select_rules(standards, [StandardSelection(
        "codelens-cstd",
        include_ids=["line-length", "brace-style"],
        options={"line-length": {"max": 120}, "brace-style": {"style": "kr"}},
    )])
    by_id = {r.id: r for r in selected}
    assert by_id["line-length"].match["max"] == 120
    assert by_id["brace-style"].match["style"] == "kr"
    # original standard definition is not mutated
    assert standards["codelens-cstd"].rules["line-length"].match["max"] == 80

    with pytest.raises(RuleFileError, match="unknown rule"):
        select_rules(standards, [StandardSelection("codelens-cstd", options={"nope": {"max": 1}})])
    with pytest.raises(RuleFileError, match="must be one of"):
        select_rules(standards, [StandardSelection("codelens-cstd", options={"brace-style": {"style": "bad"}})])
    with pytest.raises(RuleFileError, match="exclude_rules"):
        select_rules(standards, [StandardSelection("codelens-cstd", options={"tabs": {"enabled": False}})])
    with pytest.raises(RuleFileError, match="include_categories"):
        select_rules(standards, [StandardSelection("codelens-cstd", options={"tabs": {"severity": "warning"}})])
    with pytest.raises(RuleFileError, match="cannot be overridden"):
        select_rules(standards, [StandardSelection("codelens-cstd", options={"tabs": {"name": "other"}})])
    with pytest.raises(RuleFileError, match="only supported for codelens-cstd"):
        select_rules(standards, [StandardSelection("codelens", options={"ISR-5": {"limit": 50}})])


def test_config_yaml_loads_and_validates_standard_options(tmp_path):
    good = tmp_path / "config.yaml"
    good.write_text(
        "project:\n  source_dir: .\n"
        "standards:\n  enabled:\n    - standard: codelens-cstd\n"
        "      options:\n        line-length: { max: 100 }\n",
        encoding="utf-8",
    )
    cfg = load_config(good)
    assert cfg.standards.enabled[0].options == {"line-length": {"max": 100}}

    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "project:\n  source_dir: .\n"
        "standards:\n  enabled:\n    - standard: codelens-cstd\n"
        "      options:\n        line-length: 100\n",
        encoding="utf-8",
    )
    with pytest.raises(FwConfigError, match="options"):
        load_config(bad)


def test_codelens_cstd_runs_through_standards_engine_and_cross_file_headers(tmp_path):
    from standards_harness import analyse as run

    sources = {
        "mod_util.h": CLEAN_HEADER,
        "mod_util.c": CLEAN_SOURCE + "\n/** @brief Extra public. */\nvoid Mod_Extra(void)\n{\n}\n",
    }
    by_rule = run(tmp_path, sources, "codelens-cstd")
    assert "non-static-function" in by_rule
    assert [f.file for f in by_rule["non-static-function"]] == ["mod_util.c"]

    # Error-only filter excludes warning-level non-static-function
    errors_only = run(tmp_path, sources, "codelens-cstd", include_categories=["error"])
    assert errors_only == {}

    # Option override via StandardSelection.options works end-to-end
    long_line = CLEAN_SOURCE.replace("Clamped sum.", "Clamped sum " + ("x" * 80) + ".")
    default_hits = run(tmp_path, {"mod_util.h": CLEAN_HEADER, "mod_util.c": long_line},
                       "codelens-cstd", rule_ids=["line-length"])
    assert "line-length" in default_hits
    relaxed_hits = run(tmp_path, {"mod_util.h": CLEAN_HEADER, "mod_util.c": long_line},
                       "codelens-cstd", rule_ids=["line-length"],
                       options={"line-length": {"max": 140}})
    assert relaxed_hits == {}


def test_cli_standards_cstd_commands(tmp_path, monkeypatch):
    runner = CliRunner()

    # --print-config outputs valid default config
    printed = runner.invoke(codelens_main.cli, ["standards", "cstd", "--print-config"])
    assert printed.exit_code == 0
    assert set(Config(yaml.safe_load(printed.output)).rules) == set(DEFAULTS)

    # Clean project passes with exit 0 even with --strict
    (tmp_path / "mod_util.h").write_text(CLEAN_HEADER, encoding="utf-8")
    (tmp_path / "mod_util.c").write_text(CLEAN_SOURCE, encoding="utf-8")
    ok = runner.invoke(codelens_main.cli, ["standards", "cstd", "--strict", str(tmp_path)])
    assert ok.exit_code == 0
    assert "2 file(s) checked: 0 error(s), 0 warning(s)" in ok.output

    # Warning-only file passes without --strict, fails with --strict
    warn_file = tmp_path / "mod_util.c"
    warn_file.write_text(CLEAN_SOURCE.replace("Clamped sum.", "Clamped sum " + ("x" * 80) + "."), encoding="utf-8")
    res_warn = runner.invoke(codelens_main.cli, ["standards", "cstd", str(tmp_path)])
    assert res_warn.exit_code == 0
    assert "[line-length]" in res_warn.output
    res_strict = runner.invoke(codelens_main.cli, ["standards", "cstd", "--strict", str(tmp_path)])
    assert res_strict.exit_code == 1

    # .cstdcheck.yml auto-discovery in cwd can raise line-length limit and exclude files
    cfg_file = tmp_path / ".cstdcheck.yml"
    cfg_file.write_text("rules:\n  line-length:\n    max: 140\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    res_auto = runner.invoke(codelens_main.cli, ["standards", "cstd", "--strict", str(tmp_path)])
    assert res_auto.exit_code == 0

    # Invalid config exits 2
    bad_cfg = tmp_path / "bad.yml"
    bad_cfg.write_text("rules:\n  unknown-rule: true\n", encoding="utf-8")
    res_bad = runner.invoke(codelens_main.cli, ["standards", "cstd", "-c", str(bad_cfg), str(tmp_path)])
    assert res_bad.exit_code == 2


def test_severity_mappings_and_hyphenated_deviation_markers():
    err = Breach("", "rule", "a.c", "codelens-cstd:tabs", 1.0, 0.0, line=1, category="error")
    warn = Breach("", "rule", "a.c", "codelens-cstd:line-length", 1.0, 0.0, line=1, category="warning")
    assert result_level(err) == "error"
    assert result_level(warn) == "warning"
    assert severity_for(err) == "critical"
    assert severity_for(warn) == "major"
    assert SAST_SEVERITY["error"] == "High"
    assert SAST_SEVERITY["warning"] == "Medium"

    m = MARKER_RE.search("/* codelens-deviation: goto-use DEV-001 */")
    assert m is not None and m.group("rule") == "goto-use" and m.group("id") == "DEV-001"


def test_magic_number_handles_hex_literals_ending_in_f():
    src = """\
/** @file a.c @brief b @details d @date 1 @version 1 @copyright c @addtogroup g */

/** @brief Hex checks. @param[in] val Input. @return Masked value. */
unsigned int Mod_Mask(unsigned int val)
{
    unsigned int out;

    out = val & 0xFF;
    out = out | 0x1F;
    out = out ^ 0xAFU;

    return out;
}
"""
    sf = SourceFile.from_text(Path("a.c"), src)
    hits = [f for f in analyse(sf) if f.rule == "magic-number"]
    assert [f.line for f in hits] == [8, 9, 10]

    allowed_src = src.replace("0xFF", "0x0").replace("0x1F", "0x1").replace("0xAFU", "0x1U")
    assert "magic-number" not in _rules_found("a.c", allowed_src)


def test_exclude_globs_match_subdirectory_paths(tmp_path):
    # Checkout itself sits under a directory named "third_party" — files inside src must NOT be excluded
    src_dir = tmp_path / "third_party" / "proj" / "src"
    (src_dir / "third_party").mkdir(parents=True)
    (src_dir / "nested" / "third_party").mkdir(parents=True)
    (src_dir / "auto").mkdir(parents=True)
    keep = src_dir / "app.c"
    keep.write_text(CLEAN_SOURCE, encoding="utf-8")
    (src_dir / "third_party" / "vendor.c").write_text("int bad;\n", encoding="utf-8")
    (src_dir / "nested" / "third_party" / "lib.c").write_text("int bad;\n", encoding="utf-8")
    (src_dir / "auto" / "table_gen.c").write_text("int bad;\n", encoding="utf-8")

    found = collect([src_dir], ["third_party/*", "*_gen.c"])
    assert found == [keep]


def test_utf8_bom_files_pass_file_header(tmp_path):
    bom_c = tmp_path / "mod_util.c"
    bom_c.write_bytes(b"\xef\xbb\xbf" + CLEAN_SOURCE.encode("utf-8"))
    bom_h = tmp_path / "mod_util.h"
    bom_h.write_bytes(b"\xef\xbb\xbf" + CLEAN_HEADER.encode("utf-8"))

    # Direct file read path (codelens standards cstd)
    src = Source(bom_c, Config())
    assert src.text.startswith("/**")
    hsf = SourceFile.read(bom_h)
    csf = SourceFile.read(bom_c)
    assert hsf is not None and csf is not None
    hfuncs = header_functions([hsf, csf])
    assert analyse(hsf, header_funcs=hfuncs) == []
    assert analyse(csf, header_funcs=hfuncs) == []


def test_waiver_prose_does_not_waive_other_rules_and_reports_unknown_ids():
    src = """\
/** @file a.c @brief b @details d @date 1 @version 1 @copyright c @addtogroup g */

/** @brief Waiver checks. @param[in] flagVal Flag. */
void Mod_Run(int flagVal)
{
    if (flagVal == 1)
    {
        /* cstd-allow: goto-use, keeps indent and spacing simple */
      goto done;
    }
done:
    flagVal = flagVal+1;
}
"""
    found = _rules_found("a.c", src)
    assert "goto-use" not in found
    assert "indent" in found
    assert "spacing" in found

    bad_waiver = """\
/** @file a.c @brief b @details d @date 1 @version 1 @copyright c @addtogroup g */

/** @brief Bad waiver. @param[in] flagVal Flag. */
void Mod_Run(int flagVal)
{
    if (flagVal == 1)
    {
        /* cstd-allow: goto-use, not-a-rule -- reason */
        goto done;
    }
    if (flagVal == 0)
    {
        /* cstd-allow: goto_use */
        goto done;
    }
done:
    flagVal = 0;
}
"""
    sf = SourceFile.from_text(Path("a.c"), bad_waiver)
    findings = analyse(sf)
    unknown = [f for f in findings if f.rule == "cstd-allow"]
    assert len(unknown) == 2
    assert "not-a-rule" in unknown[0].message
    assert "goto_use" in unknown[1].message
    # Second goto was not waived because goto_use is unknown
    assert [f.line for f in findings if f.rule == "goto-use"] == [14]
