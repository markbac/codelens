"""
Optional coding-standard compliance: MISRA C, CERT C and any standard described in YAML
(issue #49). Off unless ``standards.enabled`` is set in the config.

    run_standards(model, config) -> StandardsResult
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

from codelens.baseline import Breach
from codelens.config import CodeLensConfig, StandardSelection
from codelens.identity import project_root, relative_posix, statement_fingerprint
from codelens.model.project import ProjectModel
from codelens.parser.ewp import is_cpp
from codelens.standards.deviations import Deviation, apply_deviations, load_deviations, scan_markers
from codelens.standards.engines import Hit, Records, run_ast_engines, run_callgraph_engine, run_system_engines
from codelens.standards.importers import map_to_rule, read_import
from codelens.standards.rules import PLUGIN_HINTS, Check, Rule, RuleFileError, Standard, load_standards
from codelens.standards.triage import apply_recategorisations, load_recategorisations, load_triage
from codelens.standards.sourcechecks import (
    diagnostic_flags,
    analysed_modules,
    first_party_files,
    run_diagnostic_engine,
    run_source_engines,
)

__all__ = ["RuleFileError", "StandardsResult", "load_standards", "run_standards", "select_rules"]

CATEGORY_LEVEL = {"mandatory": "error", "required": "warning", "advisory": "note",
                  "high": "error", "medium": "warning", "low": "note",
                  "error": "error", "warning": "warning"}


@dataclass
class StandardsResult:
    standards: dict[str, Standard]
    rules: list[Rule]                                  # the selected rules
    findings: list[Breach] = field(default_factory=list)          # active, these gate
    deviated: list[tuple] = field(default_factory=list)           # (Breach, Deviation)
    problems: list[tuple] = field(default_factory=list)           # (Deviation, message)
    sources: dict[str, set] = field(default_factory=dict)         # rule key -> {"native", "imported"}
    unmapped: dict[str, int] = field(default_factory=dict)        # tool -> findings not mapped to a rule
    deviations: list[Deviation] = field(default_factory=list)
    recategorised: dict[str, tuple] = field(default_factory=dict)  # rule key -> (original, new, Recategorisation)
    triage: list = field(default_factory=list)                    # Triage entries read from standards.triage_file
    triaged: list[tuple] = field(default_factory=list)            # (Breach, Triage), set once finding ids exist
    stale_triage: list[str] = field(default_factory=list)         # triage ids that match no finding
    languages: set | None = None                                  # languages of the analysed files; None = unknown
    lint_checked: dict = field(default_factory=dict)              # Python rule key -> tools that ran its codes


def file_language(path: str) -> str:
    return "python" if str(path).lower().endswith((".py", ".pyw")) else "c"


def guideline_for(finding, standards: list, selected: set[str]):
    """The selected guideline that covers a ruff or pylint finding: per standard in enabled order,
    an exact tool code first, then the longest prefix pattern (N8*). None when no selected one does."""
    for std in standards:
        mapping = std.tool_map.get(finding.tool, {})
        rid = mapping.get(finding.code)
        if rid is None:
            prefixes = [p for p in mapping if p.endswith("*") and finding.code.startswith(p[:-1])]
            rid = mapping[max(prefixes, key=len)] if prefixes else None
        if rid is not None:
            key = f"{std.id}:{rid}"
            if key in selected:
                return std.rules[rid]
    return None


def _python_rule_tools(std, rule_id: str, needs) -> set[str]:
    """The tools that were asked for at least one of the rule's codes."""
    asked = {"ruff": set(needs.ruff), "pylint": set(needs.pylint)}
    return {tool for tool, mapping in std.tool_map.items()
            if any(rid == rule_id and code.rstrip("*") in asked.get(tool, ()) for code, rid in mapping.items())}


def findings_for_language(findings: list, standards: dict) -> list:
    """Drop findings of a standard on a file of another language: a C standard never reports a
    Python file, nor a Python standard a C file. Findings of unknown standards are kept."""
    out = []
    for f in findings:
        std = standards.get(str(f.metric).split(":", 1)[0])
        if std is None or std.language == file_language(f.file):
            out.append(f)
    return out


def _apply_rule_options(rule: Rule, opts: dict) -> Rule:
    if not isinstance(opts, dict):
        raise RuleFileError(f"standards.enabled: options for '{rule.key}' must be a mapping")
    cstd_checks = [c for c in rule.checks if c.type == "native" and c.engine == "source"
                   and c.match.get("name") == "cstd_check"]
    if not cstd_checks:
        raise RuleFileError(
            f"standards.enabled: options are only supported for codelens-cstd rules, not '{rule.key}'")
    for reserved in ("name", "rule"):
        if reserved in opts:
            raise RuleFileError(f"standards.enabled: {rule.key}: '{reserved}' cannot be overridden in options")
    from codelens.standards.cstd import ConfigError as CstdConfigError, validate_rule_options
    checks = []
    for c in rule.checks:
        if c in cstd_checks:
            merged = {**c.match, **opts}
            try:
                validate_rule_options(merged)
            except CstdConfigError as exc:
                raise RuleFileError(f"standards.enabled: {rule.key}: {exc}") from exc
            checks.append(Check(c.type, c.engine, merged))
        else:
            checks.append(c)
    first = next((c for c in checks if c.type == "native"), checks[0])
    return replace(rule, match=dict(first.match), checks=checks)


def select_rules(standards: dict[str, Standard], selections: list[StandardSelection]) -> list[Rule]:
    rules: list[Rule] = []
    for sel in selections:
        std = standards.get(sel.standard)
        if std is None:
            hint = next((f" ({text})" for key, text in PLUGIN_HINTS.items() if sel.standard.startswith(key)), "")
            raise RuleFileError(f"standards.enabled: unknown standard '{sel.standard}'{hint}, "
                                f"known: {sorted(standards)}")
        if sel.options:
            unknown = sorted(set(sel.options) - set(std.rules))
            if unknown:
                raise RuleFileError(f"standards.enabled: unknown rule(s) in options for '{sel.standard}': "
                                    + ", ".join(unknown))
        for rid, rule in std.rules.items():
            if sel.include_categories and rule.category not in sel.include_categories:
                continue
            if sel.include_ids and rid not in sel.include_ids:
                continue
            if rid in sel.exclude_rules:
                continue
            if sel.options and rid in sel.options:
                rule = _apply_rule_options(rule, sel.options[rid])
            rules.append(rule)
    return rules


from codelens.identity import function_extent  # noqa: E402


def _enclosing_function(model: ProjectModel, file: Path, line: int) -> str | None:
    best = None
    for f in model.first_party_functions():
        if Path(f.file) == file and f.line <= line < f.line + function_extent(f):
            if best is None or f.line > best.line:
                best = f
    return best.name if best else None


def _finding(rule: Rule, root: Path, file: Path, line: int, function: str | None, text: str,
             fingerprint: dict | None = None) -> Breach:
    return Breach("", "rule", relative_posix(file, root), rule.key, 1.0, 0.0, line=line, function=function,
                  fingerprint=fingerprint or statement_fingerprint(text, file_language(file)), category=rule.category,
                  description=rule.title)


def _has_engine(rule: Rule, *engines: str) -> bool:
    return any(c.engine in engines for c in rule.native_checks)


def _native_hits(model: ProjectModel, config: CodeLensConfig, rules: list[Rule]) -> list[Hit]:
    native = [r for r in rules if r.check_type == "native"]
    if not native:
        return []
    hits: list[Hit] = []
    file_cache: dict = {}
    records = Records()
    diag_rules = [r for r in native if _has_engine(r, "diagnostic")]
    ast_rules = [r for r in native if _has_engine(r, "ast", "compound_body", "detector")]
    system_rules = [r for r in native if _has_engine(r, "system")]
    c_units = [tu for tu in model.translation_units if getattr(tu, "language", "c") == "c"]
    if (ast_rules or diag_rules or system_rules) and c_units:
        import codelens.parser.ast_walker as walker
        from codelens.parser.ast_walker import _ensure_clang, build_clang_args
        _ensure_clang(config)
        ci = walker._clang
        first_party = {Path(m.path) for m in analysed_modules(model, config)}
        fp_files = {str(p) for p in first_party_files(model, config)}
        extra = diagnostic_flags(diag_rules)
        for tu in c_units:
            if Path(tu.path) not in first_party or not Path(tu.path).exists():
                continue
            index = ci.Index.create()
            parsed = index.parse(str(tu.path), args=[*build_clang_args(tu, config), "-D__NO_CTYPE", *extra])
            if is_cpp(tu.path):          # no C rules, but what it uses from a C header is used
                if system_rules:
                    seen = Records()
                    run_ast_engines(ci, Path(tu.path), parsed, [], file_cache, seen, collect=True, first_party=fp_files)
                    for entity, units in seen.refs.items():
                        for unit in units:
                            records.add_ref(entity, unit)
                continue
            hits.extend(run_ast_engines(ci, Path(tu.path), parsed, ast_rules, file_cache, records,
                                        collect=bool(system_rules), first_party=fp_files))
            hits.extend(run_diagnostic_engine(Path(tu.path), parsed, diag_rules))
    hits.extend(run_callgraph_engine(model, native, file_cache))
    hits.extend(run_system_engines(records, system_rules))
    hits.extend(run_source_engines(model, config, [r for r in native if _has_engine(r, "source")]))
    return hits


def run_standards(model: ProjectModel, config: CodeLensConfig, today=None) -> StandardsResult:
    cached = getattr(model, "_standards_result", None)
    if cached is not None:
        return cached

    cfg = config.standards
    standards = load_standards(cfg.extra_rule_dirs, cfg.disable_plugins)
    recategorised = {}
    if cfg.recategorisation_file:
        recategorised = apply_recategorisations(standards, load_recategorisations(cfg.recategorisation_file, standards))
    rules = select_rules(standards, cfg.enabled)
    result = StandardsResult(standards, rules, recategorised=recategorised)
    if cfg.triage_file:
        result.triage = load_triage(cfg.triage_file)
    root = project_root(config)
    rule_by_key = {r.key: r for r in rules}
    raw: list[Breach] = []
    seen: set[tuple] = set()

    for hit in _native_hits(model, config, rules):
        key = (hit.rule.key, relative_posix(hit.file, root), hit.line)
        if key in seen:
            continue
        seen.add(key)
        raw.append(_finding(hit.rule, root, hit.file, hit.line, hit.function, hit.text, hit.fingerprint))
        result.sources.setdefault(hit.rule.key, set()).add("native")

    selected_standards = [standards[s.standard] for s in cfg.enabled]
    if cfg.imports:
        result.sources["_imports"] = {tool for tool, _ in cfg.imports}
    for tool, path in cfg.imports:
        for rf in read_import(tool, path):
            rule = map_to_rule(rf, selected_standards)
            if rule is None or rule.key not in rule_by_key:
                result.unmapped[tool] = result.unmapped.get(tool, 0) + 1
                continue
            file = Path(rf.file) if Path(rf.file).is_absolute() else root / rf.file
            key = (rule.key, relative_posix(file, root), rf.line)
            if key in seen:
                continue
            seen.add(key)
            text = ""
            try:
                lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
                text = lines[rf.line - 1] if 0 < rf.line <= len(lines) else ""
            except OSError:
                pass
            raw.append(_finding(rule, root, file, rf.line, _enclosing_function(model, file, rf.line), text))
            result.sources.setdefault(rule.key, set()).add("imported")

    # ruff and pylint on Python files: built-in standards whose rules come from the tool codes
    from codelens.lint import lint_breaches, lint_needs, lint_rules, lint_standards, run_linters
    needs = lint_needs(standards, rules, Path(config.output.cache_dir) / "lint")
    lint = run_linters(model, config, needs)
    standards.update(lint_standards(lint))
    python_standards = [s for s in selected_standards if s.language == "python" and s.tool_map]
    selected_keys = set(rule_by_key)
    unmapped_codes = set()
    for f, breach in zip(lint.findings, lint_breaches(model, config, lint)):
        # already de-duplicated by the lint step; two findings on one line stay two, as without standards
        rule = guideline_for(f, python_standards, selected_keys)
        if rule is not None:
            breach.tool_code, breach.metric = breach.metric, rule.key
            breach.category = rule.category
            breach.description = f"{f.code} {breach.description}"
        else:
            unmapped_codes.add(breach.metric)
        raw.append(breach)
        result.sources.setdefault(breach.metric, set()).add(f.tool)
    known = {r.key for r in result.rules}
    result.rules.extend(r for r in lint_rules(lint) if r.key not in known and r.key in unmapped_codes)
    for std in python_standards:
        for rule in std.rules.values():
            if rule.key in selected_keys and rule.check_type == "import":
                result.lint_checked[rule.key] = _python_rule_tools(std, rule.id, needs) & lint.ran

    raw = findings_for_language(raw, standards)
    result.languages = {"cpp" if is_cpp(m.path) else getattr(m, "language", "c") or "c"
                        for m in model.first_party_modules()}
    result.deviations = load_deviations(cfg.deviations_file, standards) if cfg.deviations_file else []
    markers = None
    if result.deviations:
        files = {f.file: root / f.file for f in raw}
        markers = scan_markers(files)
    outcome = apply_deviations(raw, result.deviations, standards, today, markers)
    result.findings = outcome.active
    result.deviated = outcome.deviated
    result.problems = outcome.problems
    # A broken deviation (expired, or covering a mandatory rule) is itself a finding, so it fails the gate
    for dev, message in outcome.problems:
        result.findings.append(Breach(
            f"deviation:{dev.id}", "rule", relative_posix(cfg.deviations_file, root), f"deviation:{dev.id}",
            1.0, 0.0, line=None, function=None, category="required", description=f"Deviation {dev.id}: {message}",
        ))
    model._standards_result = result
    return result
