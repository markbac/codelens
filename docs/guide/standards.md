# Coding standards

[Back to the guide contents](../../CODELENS_GUIDE.md)

## Coding standards (MISRA C, CERT C, BARR-C, Power of 10)

Optional and **off by default**: nothing changes unless `standards.enabled` is set. CodeLens
reports what it checked or imported. It never states that a project is compliant: a MISRA
Compliance claim also needs a guideline enforcement plan, any recategorization and deviation
records, which are process documents outside this tool.

```yaml
standards:
  enabled:
    - standard: misra-c-2012                      # needs the codelens-misra package, see Plugins
      include_categories: [mandatory, required]   # optional filters
      exclude_rules: ["D4.1"]
    - standard: cert-c
      include_ids: [ENV33-C, MSC30-C]
    - standard: power-of-10                       # NASA/JPL, ids P10-1 to P10-10
    - standard: misra-c-2023                      # or misra-c-2012
    - standard: barr-c-2018                       # Barr Group Embedded C, ids such as 6.1.e
    - standard: autosar-cpp14                     # AUTOSAR C++14 guidelines that apply to C
    - standard: iso-ts-17961                      # ISO/IEC TS 17961, also in codelens-misra
    - standard: codelens                            # secrets, dead code, interrupt safety
    - standard: codelens-hides                      # MISRA findings hidden rather than fixed
    - standard: codelens-cstd                       # configurable C coding standards (cstdcheck)
      options:                                    # optional per-rule parameter overrides (codelens-cstd)
        line-length: { max: 100 }
        brace-style: { style: kr }
  extra_rule_dirs: [./standards]                  # your own *.yaml rule files
  deviations_file: ./standards/deviations.yaml
  imports:                                        # results from other analysers
    - { tool: cppcheck,   path: build/cppcheck.xml }
    - { tool: clang-tidy, path: build/tidy.txt }
    - { tool: clang-tidy-yaml, path: build/tidy-fixes.yaml }   # clang-tidy --export-fixes
    - { tool: clang-analyzer,  path: build/report.plist }      # scan-build -plist
    - { tool: sarif,      path: build/gcc.sarif }              # gcc -fanalyzer -fdiagnostics-format=sarif
```

Findings join the normal breach list, so baseline gating (`--baseline`, `--fail-on-breach`),
the PR/MR comment, SARIF and the GitLab Code Quality report all include them. SARIF uses the
standard's own id (`misra-c-2012:15.1`) with levels from the category (mandatory is an error,
required a warning, advisory a note; for `codelens-hides`, high is an error, medium a warning and
low a note; for `codelens-cstd`, error is an error and warning a warning). GitLab severities follow the same
categories.

### Rules are YAML, not Python

Each standard is one file in `codelens/standards/builtin/`, in a plugin directory under `codelens/standards/plugins/`, or in your `extra_rule_dirs`. A rule has
metadata (id, kind, category, decidable, scope, CWE) and a `check` block:

| `check.type` | Meaning |
|---|---|
| `native` | CodeLens checks it itself with an engine named in `check.engine` |
| `import` | covered by results imported from another tool |
| `manual` | needs human review, listed in the matrix as such |

`check` may also be a list, for a guideline that needs more than one kind of check. A rule can
add `coverage: partial` to say its native checks find some violations but not all. The matrix
then shows `native (partial)` and "no findings" for it is not evidence of compliance.

```yaml
- id: "HEAP-1"
  kind: rule
  title: No heap allocation after start-up
  category: required
  decidable: true
  scope: single-tu
  check:
    type: native
    engine: ast
    match: { cursor: CALL_EXPR, callee_in: [malloc, calloc, realloc, free] }
```

Engines:

| Engine | What it does | `match` |
|---|---|---|
| `ast` | a libclang cursor kind, optionally restricted to named callees | `cursor`, `callee_in`, `callee_prefix` |
| `compound_body` | selection and iteration statements without a compound body | none |
| `callgraph` | call cycles, for recursion | `cycle: true` |
| `detector` | a named check over the syntax tree and types (essential type model, expressions, declarations, control flow, library use) | `name`, plus the detector's own parameters, for example `limit` |
| `source` | a named check, or a regular expression, over the source text and preprocessor directives | `name` or `pattern` (and `target`) |
| `diagnostic` | warnings libclang reports while parsing | `option` (the `-W` name, or a list) and/or `pattern`, with `flags` to switch warnings on |
| `system` | whole-project checks over every first-party translation unit (identifier uniqueness, linkage, unused declarations) | `name` |

Adding a rule that fits an engine is a YAML edit only. Files are
validated on load with errors that name the file, rule and field, and
`codelens standards validate [FILES...]` checks rule and deviation files. `codelens standards list`
shows every rule, how it is checked and which are enabled; `--rule-dir DIR` adds a rule directory
for that call.

A rule may carry a `help` line (how to fix it). It is shown as the rule's help in SARIF
(`help.text`) and in the report's SARIF tab. The CodeLens rules have one, and you can add one to
your own rules.

A `tool_map` section maps another tool's check ids onto rule ids. Common cppcheck MISRA and
CERT ids and clang-tidy `cert-*` ids are recognised without it.

### Deviations

`deviations_file` is a separate YAML file so deviations are reviewed and expire on their own:

```yaml
deviations:
  - id: DEV-001
    standard: misra-c-2012
    rule: "21.3"
    type: specific              # project | specific
    justification: Single start-up allocation, reviewed by the architecture board
    approved_by: architecture-board
    scope: { paths: ["src/platform/*.c"], functions: [alloc_init] }
    expires: 2027-03-31
```

A deviation can also be applied where it is needed, with a comment on the line of the finding or
the line above it:

```c
/* codelens-deviation: Rule 11.4 DEV-007 */
ptr = (uint32_t *)0x40021000u;
```

The register entry still holds the justification, approval and expiry. Give it
`scope: { inline: true }` to make it apply only through such comments. A comment that names an
unknown entry or a different rule covers nothing, so the finding stays visible.

A covered finding is moved out of the gate and shown as deviated in the matrix. A deviation
against a mandatory guideline, or one past its `expires` date, does not apply and becomes a
finding of its own, so it fails the gate.

### Triage and recategorisation

Two optional YAML files record decisions that MISRA Compliance expects as process documents. They are read like the
deviation register, and neither is a compliance claim.

`standards.triage_file` records the outcome of investigating a finding, keyed by the finding's stable `id` (as in
`--findings-json`):

```yaml
triage:
  - id: src/app.c:run:misra-c-2012:15.1
    outcome: false_positive      # true_positive | false_positive | accepted
    reason: The goto leaves a nested loop and is covered by the design note.
    owner: A. Developer
    date: 2026-10-08
```

A `false_positive` is removed from the gate and listed as triaged. `true_positive` and `accepted` still count, since
a finding that should stop failing needs a deviation; they are recorded so the decision can be reviewed. An entry
whose id matches no finding is listed as stale.

`standards.recategorisation_file` moves a guideline to another category the standard defines:

```yaml
recategorisations:
  - standard: misra-c-2012
    rule: "11.4"
    category: required
    reason: Pointer-to-integer conversions are errors on this product.
    approved_by: Safety lead
    date: 2026-10-08
```

The finding's category and severity follow the new category, and a category the standard marks as not deviable
applies from then on. A mandatory guideline cannot be moved to a weaker category. The matrix, `standards.csv` and the
Standards tab show the original category next to the new one, and list both files' entries.

### Compliance matrix

```bash
codelens standards report --config config.yaml --output matrix.md      # or --format json
codelens standards report --config config.yaml --fail-on-violation      # exit 1 on any active finding or deviation problem
```

One row per selected guideline: its language (C or Python), category, decidability and scope,
status (violated, deviated, no findings, manual review, not assessed), how it is checked and its
deviations. Guidelines no configured source covers say `not assessed`, and so do guidelines of a
language the project has no files in (`no Python files`, `no C files`). `codelens standards list`
shows each standard's language.

The same table is written to `standards.csv` by `export` and `report`, and appears as a
**Standards** tab in the HTML report. Both exist only when `standards.enabled` is set, and both
carry the same note: the table reports what CodeLens checked, not compliance.

### What is bundled

The built-in and plugin files carry guideline **ids**, the published category, decidability and scope, and
short CodeLens-written descriptions of what each check detects. They contain no MISRA or CERT
guideline text. Point your own tooling at your licensed copy for the official wording.

| Standard | Guidelines | Native | Of which partial | Import only | Manual |
|---|---|---|---|---|---|
| BARR-C:2018 (`barr-c-2018`) | 155 | 89 | 38 | 0 | 66 |
| SEI CERT C (`cert-c`) | 276 | 96 | 67 | 8 | 172 |
| NASA/JPL Power of 10 (`power-of-10`) | 10 | 9 | 6 | 0 | 1 |
| AUTOSAR C++14, C subset (`autosar-cpp14`) | 81 | 79 | 26 | 1 | 1 |
| CodeLens checks (`codelens`) | 24 | 21 | 13 | 3 | 0 |
| Hidden MISRA findings (`codelens-hides`) | 29 | 29 | 29 | 0 | 0 |
| C Coding Standards (`codelens-cstd`) | 48 | 48 | 48 | 0 | 0 |

MISRA C:2012, MISRA C:2023 and ISO/IEC TS 17961 are licensed standards, so their rule sets are not
part of CodeLens: they come in the separate `codelens-misra` package (see Plugins below), which
documents them. BARR-C ids follow the standard's own numbering (`6.1.e`, `7.1.j`);
layout rules (white space, indentation, brace placement) read the text of the file and are
approximate, so they are partial. Barr's categories ("shall" and "should") are read from the
wording, so check them against your copy. Every CERT C rule is listed, with a selection of the
recommendations. A guideline is `native` when CodeLens checks it, `import` when it relies on results
from another analyser, and `manual` when only review can settle it. **Partial** means the native
check finds a clear subset of the violations (an essential type model that stays silent when it is
unsure, direct calls only, first-party code only). Such a guideline never reads as compliant:
"no findings" for it means nothing was found, not that the code complies. Use `codelens standards
list` to see how each guideline is checked.

**AUTOSAR.** The AUTOSAR guidelines are written for C++14. `autosar-cpp14` holds only those that
mean something in C (loops, `switch`, `goto`, the preprocessor, pointers, unused code, the
library functions C has). Each reuses the check of the MISRA C or CERT C rule it matches. Rule
A2-11-1 (no `volatile`) is real but embedded code cannot follow it: use `exclude_rules`. Like the
other C standards it checks C files only, see [C++](cpp.md#coding-standards).

**CodeLens checks.** The `codelens` standard holds checks that are not in a published standard:

- `SEC-1` to `SEC-6`: hard-coded passwords and keys, private key blocks, known token formats
  (AWS, GitHub, Slack, Google, JWT), credentials in URLs, MD5, SHA-1, DES and RC4 calls, and
  hard-coded IPv4 addresses. Pattern based: it finds common shapes, not every secret, and does
  not replace a scanner over the repository history.
- `DEAD-1` to `DEAD-10`: unreachable code, unused static functions, parameters, locals, objects,
  macros, types and labels, locals that are assigned and never read, commented-out code.
- `ISR-1` to `ISR-5`: interrupt handlers are found by name (`SysTick_Handler`,
  `TIM2_IRQHandler`, `ISR_uart`) or by an attribute on the declaration (`__interrupt`, `__irq`,
  `__attribute__((interrupt))`). The checks report a shared variable written in a handler without
  `volatile`, a blocking call, an RTOS call that is not the `FromISR` variant, dynamic memory or
  stdio, and a handler over 40 lines. Only the handler's own body is read, so a hazard reached
  through another function is not seen. The call lists are defaults: copy the rule into your own
  rule file to change them.
- `IMP-1` to `IMP-3`: where imported clang-tidy, clang static analyser, cppcheck and SARIF findings
  land when no enabled standard maps them to a rule. A standard's own `tool_map` entry wins, and
  `tool_map` keys may end in `*` (`"clang-analyzer-*": IMP-1`).

**Hidden MISRA findings.** The `codelens-hides` standard looks for code where a MISRA C finding was
probably silenced rather than fixed: the edit made the checker go quiet but left the hazard in
place. Run it next to a MISRA rule set, not instead of one. The MISRA checks report the original
violation; these report the edit that cleared it, which the MISRA checks pass by design (a `(void)`
cast satisfies 17.7). Examples:

- `(uint8_t)(a + b)`: the cast silences 10.3 but the sum is still truncated
- `(void)Flash_Write(...)`, or `rc = Nvm_Write(...);` with `rc` never read: the failure is still ignored
- `ret = Step_A(); ret = Step_B();`: the first error is lost
- `*(uint32_t *)(void *)&rx[1]`: the misaligned, punned read is unchanged
- `default: break;`, `if (err) { }`, `x = x;`, `volatile` on a local, `while (1) { if (ok) break; }`
- `Str_ToInt()` wrapping `atoi`, `App_Alloc()` standing in for `malloc`
- `/* cppcheck-suppress ... */` or `#pragma GCC diagnostic ignored` with no deviation reference

Ordinary uses of the same features are not reported: `(void)param;`, `(void)memcpy(...)`,
`(uint8_t)(v >> 8U)`, a superloop with no `break`, a `default` that reports the value. The
categories are confidence that a hazard is hidden, not the MISRA category: `high` almost always
means the hazard is there, `medium` needs judgement, `low` is for a deliberate sweep. Use
`include_categories: [high]` to start with the ones worth reading every time. Each rule's notes
name the check and the MISRA guidelines it relates to.

The checks read source text with comments and literals blanked, so they have no type information,
do not expand macros and scan inactive `#if` branches; every rule is partial. Integer-to-pointer
casts, banned-function wrappers and suppressions are not reported when a deviation reference
(`DEV-011`, `Deviation 4`, `deviation record`) is on the line or within 15 lines above; set
`deviation_pattern` in a rule's `match` (in your own copy of the rule) for another format.
Findings can also be deviated through `standards.deviations_file` like any other rule.

With `codelens-hides` enabled, the HTML report has a **Hidden Findings** tab: one section per kind of
issue, most severe first, each explaining the issue once and listing every file, line, function,
finding and source line.

### Configurable C coding standards (codelens-cstd)

The `codelens-cstd` standard checks 48 C coding
standard rules across six areas:

- **File organisation**: lowercase `.c`/`.h` names (`file-name`), Doxygen file header and required
  tags with matching `@file` (`file-header`, `file-header-tags`, `group-close`), section banner
  order (`section-order`), public-before-static function order (`function-order`), `#ifndef`/`#define X 1`/`#endif /* X */`
  include guards (`include-guard`, `guard-name`) and no `#include <...>` in headers (`system-include`).
- **Layout and formatting**: no tabs (`tabs`), line length (`line-length`), indentation and brace
  alignment (`indent`), Allman / K&R / attach brace placement (`brace-style`, `brace-style-type`),
  mandatory braces (`missing-braces`), operator/comma/cast/`for` spacing (`spacing`), and blank
  lines before comments, after declarations and between functions (`comment-blank-line`, `decl-blank-line`).
- **Statements and declarations**: one statement and one declaration per line (`one-statement`,
  `one-declaration`), separate literal initialisation (`init-separate`), declarations at block start
  (`mixed-declarations`), variable shadowing (`shadowing`), and `switch` default/fallthrough/break
  discipline (`switch-default`, `switch-fallthrough`, `switch-default-break`).
- **Comments and documentation**: Doxygen function comments and `@brief`/`@param[in|out]`/`@return`
  tags (`doc-comment`, `doc-tags`), and issue tracker links on `@todo`/`@bug`/`@warning` (`issue-link`).
- **Naming**: configurable patterns for macros, typedefs, public/static functions and variables
  (`name-macro`, `name-type`, `name-function`, `name-variable`).
- **Programming practices**: `typedef` over `#define` types (`define-type`), `true`/`false` for
  `bool` (`bool-literal`), justified `union`/`goto`/`do-while` (`union-use`, `goto-use`, `do-while`),
  magic numbers (`magic-number`), file-scope data linkage (`file-scope-data`), non-static functions
  declared in scanned headers (`non-static-function`), assignment discipline (`assign-condition`,
  `chained-assignment`, `embedded-assignment`), explicit parentheses (`parentheses`,
  `ternary-parentheses`), single-return limit (`multiple-returns`) and pointer parameter validity
  checks (`pointer-check`).

Categories are `error` and `warning` (mapped to SARIF `error`/`warning`, GitLab SAST `High`/`Medium`,
and Code Quality `critical`/`major`). Use `include_categories: [error]` to gate only on errors,
`exclude_rules` to disable individual rules, and `options` under `standards.enabled` to tune
per-rule parameters (for example `line-length: { max: 100 }`, `indent: { width: 2 }`,
`brace-style: { style: kr }`).

`options` is accepted only on the `codelens-cstd` entry; on any other standard it is a configuration
error. It sets rule parameters only. `enabled`, `severity`, `name` and `rule` are rejected: use
`exclude_rules` or `include_ids` to turn rules off or on, and `include_categories` or
`standards.recategorisation_file` to change severity.

**Waivers.** Individual findings can be waived inline with a justification comment:

```c
/* cstd-allow: goto-use -- single cleanup exit */
/* cstd-allow: goto-use, multiple-returns -- error unwinding, see DES-12 */
```

- Several rule ids can be given before `--`, separated by commas or spaces. Everything after `--`
  is the justification.
- Without `--`, only the leading run of known rule ids is waived and the rest is read as the
  justification, so words in the prose cannot waive other rules
  (`/* cstd-allow: goto-use, single cleanup exit */` waives `goto-use` only).
- A waiver covers the lines of the comment itself and the line after it.
- An unknown rule id is reported as a `cstd-allow` warning by `codelens standards cstd`. In a full
  standards run it is ignored without a message, so check new waivers with `codelens standards cstd`.

Findings can also be recorded in `standards.deviations_file` like any other standard.

Source files with a UTF-8 byte order mark are accepted.

You can also run the checker directly on C files or directories without a full `config.yaml` or
libclang parse using `codelens standards cstd`:

```bash
codelens standards cstd --print-config > .cstdcheck.yml
codelens standards cstd src/ include/
codelens standards cstd --config .cstdcheck.yml --strict src/
```

If `--config` is omitted, `.cstdcheck.yml` in the current working directory is loaded automatically
when present. Exit status is `0` when there is nothing to report, `1` on any error (or on any warning
as well when `--strict` is set), and `2` when the configuration file is invalid.

`exclude` in `.cstdcheck.yml` lists glob patterns of files to skip (for example
`['third_party/*', '*_gen.c']`; `\` is treated as `/`):

- For a directory argument, a pattern matches the file's path relative to that directory, or any
  trailing part of it, so `gen/*` also skips `src/gen/x.c`. When the directory was given as a
  relative path, the pattern is also matched against the path as given (`src/gen/x.c`). The
  folders above an absolute directory are never matched, so a pattern cannot skip everything by
  matching a folder above the one being scanned.
- For a file argument, the pattern is matched against the path as given, and for a relative path
  against any trailing part of it.

**CWE.** Rules carry CWE ids (`cwe-map.yaml` for CERT, Barr, Power of 10 and AUTOSAR, a plugin's own rule files for its standards, the
rule files themselves for TS 17961, `codelens`, `codelens-hides` and `codelens-cstd`). SARIF writes them as rule tags
(`external/cwe/cwe-476`), a `CWE` taxonomy, and a summary in `run.properties.codelens.cwe` that says
which of the CWE Top 25 (2024) have a rule that checks for them, which have findings, and the
findings per CWE. The HTML SARIF tab shows the same. A guideline can relate to several CWEs: use
them to group findings, not as a statement that a finding is that weakness.

Limits to know about:

- Native checks match call names, so a project function that shares a name with a library
  function is a false positive.
- Statements written by a macro, such as the `if (e) ; else` inside glibc's `assert`, are not
  reported.
- Code in headers is analysed through the translation units that include it. The `system` checks
  only see first-party translation units, so something used only from SDK or third-party code
  looks unused. Those rules are marked partial.
- Recursion follows direct calls only.
- The `format` and `format-security` checks (CERT FIO30-C and FIO47-C) switch on libclang's
  built-in knowledge of `printf`, which CodeLens normally turns off.

Findings can also be written as a GitLab SAST report, see [GitLab SAST report](gating-and-ci.md#gitlab-sast-report).

### Licensing of the rule data

This is a record of the position, not legal advice, and the question is **not settled**.

- **Bundled:** for the freely published standards (CERT C, BARR-C, Power of 10, AUTOSAR), guideline
  ids, the published category, decidability and scope, CWE mappings (`data/cwe-map.yaml`), and short
  descriptions written for CodeLens. No guideline text is included.
- **Not bundled:** the rule sets for the licensed standards, MISRA C and ISO/IEC TS 17961. They are
  in the separate `codelens-misra` package (see Plugins), which is not distributed with CodeLens.
- **User-supplied:** the official guideline wording and any tables from the standards. Point your
  own tooling at your licensed copy.
- **Open:** what the CERT and CWE terms allow has not been confirmed with the owners. BARR-C is
  published by Barr Group, who release the standard for free download. Because rules are plain YAML, a project can also keep them in its own
  `standards.extra_rule_dirs`.

### Plugins

A plugin is an optional set of rule files, found in either of two places:

- a package installed next to CodeLens that names a module in the `codelens.standards` entry point group; the
  module's folder holds the rule files. In its `pyproject.toml`:

  ```toml
  [project.entry-points."codelens.standards"]
  my-rules = "my_rules_package.rules"
  ```

- a subdirectory of `codelens/standards/plugins/` in the installation, one per plugin (a folder wins if both
  give the same name).

The licensed rule sets come this way, in the `codelens-misra` package: plugins `misra` (MISRA C:2012 and C:2023) and
`iso-ts-17961`. It is not distributed with CodeLens and is not on PyPI; if you are licensed and have access, install it
from its private GitHub repository into the same environment.
`standards.disable_plugins: [misra]` leaves an installed plugin out, and CodeLens runs the other standards as before.

Enabling a standard whose plugin is missing or disabled stops with a message that says how to install it. A plugin
that fails to load stops with its name rather than passing for an absent one. Your own rule file in
`standards.extra_rule_dirs` still works while a plugin is disabled. Plugin files are checked by
`codelens standards validate` like the built-in ones. Plugins hold rule data only; the engines that run the checks
are shared with the other standards.


## Python coding standards (PEP 8, PEP 257, PEP 484, security, Google)

Python standards are checked by ruff and pylint (see [`python`](reference.md#python)). Each
guideline lists the tool codes behind it; enabling a standard adds those codes to the ruff and
pylint runs and reports their findings under the guideline. Like the C standards, they apply only
to files of their language: a C standard never reports a Python file and a Python standard never
reports a C file.

```yaml
standards:
  enabled:
    - standard: pep8
      exclude_rules: [line-length]
    - standard: pep257
    - standard: python-security
    - standard: python-hides
```

| Standard | What it checks | Line length | Docstring convention |
|---|---|---|---|
| `pep8` | naming, imports, line length, whitespace, indentation, statements, comparisons, exceptions, lambdas, ambiguous names, escapes | 79 | |
| `pep257` | docstrings present, quotes, summary line, blank lines, indentation, empty docstrings | | pep257 |
| `pep484` | annotations on public and private functions, `Any`, implicit `Optional`, modern syntax; checking the types themselves is a manual rule (run mypy or pyright) | | |
| `python-security` | SQL and command injection, `eval`/`exec`, unsafe deserialisation, weak crypto and randomness, secrets in source, TLS, temporary files, XML, archives, permissions, templates, debug servers, timeouts; each with its CWE | | |
| `google-python` | the checkable parts of the Google Python style guide: naming, imports, docstrings and their sections, mutable defaults, exceptions, global state, iterators, lambdas, logging format, annotations | 80 | google |
| `python-hides` | suppression comments that may hide a finding (below) | | |

**The standard wins.** A selected guideline's codes are passed on the command line
(`ruff --extend-select`, `pylint --enable`), so they are checked even when the project's own
ruff or pylint config ignores or disables them. The project's per-file ignores still apply. Codes
the installed tool does not know are left out with one warning line, and the run goes on.

**Line length and docstring convention.** With CodeLens's default rules, `pep8` sets line length
79 and `google-python` 80; with the project's own config its line length is kept. The docstring
convention (`pep257` or `google`) is always passed. `pep257` and `google-python` need different
conventions, so enabling both is an error.

**Old names keep working.** A finding reported as `pep8:naming` keeps its tool code
(`ruff:N802`, shown as `toolCode` in SARIF and `tool_code` in JSON). Its id is the one it had as
`ruff:N802`, so turning a standard on or off does not make findings new or fixed in a baseline
or a PR check. A deviation may name either the guideline (`standard: pep8`, `rule: naming`) or
the tool code (`standard: ruff`, `rule: N802`), and triage entries keep matching by id. A finding
no selected guideline covers stays a `ruff:` or `pylint:` finding. When two enabled standards
cover a code, the first one in `standards.enabled` reports it.

In the compliance matrix, a Python guideline shows the tools that checked it (`ruff`, `pylint`,
`ruff+pylint`), `not assessed` with `<tool> not run` when none of its tools ran, and `not assessed`
with `no Python files` in a project without Python.

### Hidden Python findings (`python-hides`)

| Id | Category | Reports |
|---|---|---|
| `PYHIDE-1` | high | `# noqa` with no codes |
| `PYHIDE-2` | medium | `# noqa: CODE` with no deviation reference nearby |
| `PYHIDE-3` | medium | `# pylint: disable=` or `disable-next=` with no deviation reference nearby |
| `PYHIDE-4` | high | whole-file suppressions: `# ruff: noqa`, `# flake8: noqa`, `# pylint: skip-file`, a module-level `# pylint: disable` before any code |
| `PYHIDE-5` | low | `# type: ignore` or `# pyright: ignore` with no error code |

Comments are read with Python's tokenizer, so text in strings and docstrings is never taken for a
suppression. A deviation reference (`DEV-012`, `deviation record 7`) on the line or within 15
lines above stops `PYHIDE-2` and `PYHIDE-3` being reported, as in `codelens-hides`; set
`deviation_pattern` in a rule's options for your own format.
