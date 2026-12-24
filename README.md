# CodeLens

> **CodeLens was called FWLens until 0.30.0.** The old names still work for now: the `fwlens` command,
> `import fwlens`, the `fwlens`, `fwlens-cstd` and `fwlens-hides` standard ids, `fwlens-deviation:` comments,
> `.fwlens.yaml` and existing baselines, deviation and triage files and run history. See
> [Renamed from FWLens](docs/guide/getting-started.md#renamed-from-fwlens).

**CodeLens** is a specialized code quality, static analysis, structural debt, and RTOS architecture inspection tool designed for C/C++ embedded systems. It parses **CMake** (`compile_commands.json`), **Make** (`bear -- make`, `compiledb`), **IAR Embedded Workbench** (`.ewp`), **Keil uVision** (`.uvprojx`), **STM32CubeIDE / Eclipse CDT** (`.cproject`), and source directories using `libclang` to generate rich metrics, dependency graphs, RTOS task maps, and interactive HTML reports.

## Key Features

- **Multi-Build System Support**: Parses **CMake** compilation databases (`compile_commands.json`), **Make** build logs, **IAR Embedded Workbench** (`.ewp`), **Keil uVision** (`.uvprojx`) and **STM32CubeIDE** (`.cproject`) project files, or directory trees.
- **Static Code Analysis**: Computes Cyclomatic Complexity, Cognitive Complexity, Halstead metrics, function length, block depth, parameter counts, and magic number density using `libclang`.
- **C++**: methods, constructors, namespaces and templates get the same per-function metrics as C, under their qualified names. The C coding standards check C files only. See [C++](docs/guide/cpp.md).
- **Python**: Python files get the same per-function metrics (complexity, Halstead, length, depth, parameters, magic numbers, calls), hotspots and documentation coverage, from Python's own `ast` module, with no libclang needed for a Python-only project. A repository with both C and Python is analysed in one run. ruff and pylint findings join the gate, PR check and SARIF (pylint with the `python` extra), and the PEP 8, PEP 257, PEP 484, Python security and Google style standards report them under their guidelines, with `python-hides` for `# noqa` and `# pylint: disable` that may hide a finding.
- **Documentation coverage**: the share of public functions with a docstring (Python) or a Doxygen comment (C), per file and overall, with an optional minimum (`thresholds.doc_coverage_min`).
- **Architecture & Layer Boundaries**: Categorizes code across SDK, ThirdParty, BSP, RTOS, Middleware, Services, and Application layers, measuring coupling and instability metrics (Zone of Pain / Zone of Uselessness).
- **RTOS Analysis**: Mappings for embOS RTOS tasks, stacks, priorities, mailboxes, semaphores, and synchronization mechanisms.
- **Git Hotspot Mining**: Correlates commit churn with structural complexity to pinpoint high-risk files.
- **Auto-Stubbing & Header Checks**: Automatic stub generation for missing include headers and missing compiler definitions.
- **Standards and Quality Gates**: CERT C, BARR-C, AUTOSAR (C subset) and NASA/JPL Power of 10 checks (MISRA C and ISO/IEC TS 17961 through the separately licensed `codelens-misra` plugin), configurable C coding standards (`codelens-cstd`: file layout, Doxygen comments, naming and programming practices), plus secrets, dead code and interrupt safety checks (over 600 guidelines checked natively, mapped to CWE) with a deviation register and compliance matrix; baselines, a pull-request check, Flash and RAM growth limits from the linker map, and run history.
- **SBOM and CBOM**: `codelens sbom` writes a CycloneDX 1.6 software bill of materials from the source tree, and `codelens cbom` a cryptography bill of materials of the algorithms, protocols, libraries, certificates and keys the code names, with keyword autodetection and your own API names from the config (detected usage only, not a complete inventory).
- **Architecture recovery**: a model of the architecture as implemented, system and subsystem patterns (layered, HAL, super-loop, RTOS, event-driven; UI and comms patterns), conformance rules, drift, variants, event flows, git activity, trust boundary paths, footprint per component, cycle-breaking advice and PlantUML and Structurizr export. Design in [`docs/ARCHITECTURE_RECOVERY.md`](docs/ARCHITECTURE_RECOVERY.md).
- **Architecture brief**: `codelens architecture brief` writes one JSON file for a reader or an LLM: files with their header comments, components, entry points, start-up order, state machines, clock and time handling, firmware update flow, interrupts, peripherals, memory regions, types, constants, log strings and every function with its signature, comment and callers.
- **Rich Reporting**: Outputs summary console tables, CSV data exports, JSON metrics, Mermaid dependency diagrams, and self-contained interactive HTML dashboards.

## Quick Start

### Prerequisites

1. **Python 3.10+**
2. **libclang**: installed automatically with CodeLens (the `libclang` wheel bundles the shared library, supported range `>=16`). To use a full LLVM install instead, set `tool.libclang_path` or the `LIBCLANG_PATH` environment variable.
3. Install CodeLens and its dependencies (`pyproject.toml` is the single source of truth):
   ```bash
   pip install -e .[dev]      # from a checkout
   pip install "git+https://github.com/markbac/codelens@v0.32.0"   # or a release; not on PyPI
   ```

   **With the other dev tools:** [devtools-installer](https://github.com/markbac/devtools-installer) installs and updates CodeLens on a Windows dev PC, in WSL or in a Windows folder, together with groma, techwright and the rest. Running it again updates everything.

libclang is located in this order: `tool.libclang_path` (an explicit path that does not exist is an error), then `LIBCLANG_PATH`, then the bundled wheel library.

For hosts without an LLVM install, CodeLens finds system headers by asking your C compiler (`arm-none-eabi-gcc` for ARM targets, `gcc`/`cc`/`clang` for `tool.target: native`). Set `tool.system_include_dirs` to override.

### Configuration Options

Copy `config.example.yaml` to `config.yaml` and choose your build system. Input paths are relative to the config file; `output.*` paths are relative to the directory you run CodeLens from.

#### Option A: CMake or Make (`compile_commands.json`)
```yaml
project:
  compile_commands: build/compile_commands.json
  mode: cmake   # or 'make'
```

#### Option B: IAR Embedded Workbench (`.ewp`)
```yaml
project:
  ewp: path/to/your/project.ewp
  configuration: Release
  toolkit_dir: C:\Program Files\IAR Systems\Embedded Workbench 9.6\arm
```

#### Option B2: Keil uVision or STM32CubeIDE
```yaml
project:
  uvprojx: MDK-ARM/project.uvprojx   # or: cproject: .cproject
  configuration: Debug               # the Keil target, or the CubeIDE build configuration
```

#### Option C: Directory Scan Mode
```yaml
project:
  source_dir: src
```

To use a full LLVM install instead of the bundled libclang, add `tool.libclang_path` (or set `LIBCLANG_PATH`).

#### Option D: Python

```yaml
project:
  source_dir: .
  languages: [python]      # leave out to detect C and Python from the files found
```

`codelens init` writes this when the folder has a `pyproject.toml` or `setup.py` and no C build file.

### Usage

Check the environment, then analyse:

```bash
codelens doctor --config config.yaml     # libclang, compiler, git, resolved paths
codelens analyze --config config.yaml    # console summary
codelens report --config config.yaml     # HTML report plus CSV and JSON exports
```

`python main.py report` does the same from a checkout, and `.\Run-CodeLens.ps1 report` wraps it for PowerShell.

`codelens serve` opens a web page on this computer for the same jobs: start runs and watch them, open each run's report, compare two runs, see the run history and edit the config. See [Web UI](docs/guide/web-ui.md).

Useful options on `analyze`, `report` and `export`: `--jobs/-j`, `--timeout` and `--no-cache` for parsing, `--auto-stub` for missing toolchain headers, and `--fail-on-parse-error`.

Other commands: `init` writes a starter config, `config-schema` prints the JSON Schema for editors, `compare` and `pr-comment` check a pull request, `standards` checks CERT C, BARR-C, AUTOSAR, Power of 10 (and MISRA C and TS 17961 with the `codelens-misra` plugin), the configurable C coding standards and the CodeLens checks (`standards cstd` runs the C coding standards on files directly), `call-graph` draws one function's neighbourhood, `diff-breach` compares two exports, and `debug`, `debug-parse` and `dump-ast` diagnose parsing. The guide's Commands section lists them all.

### Bills of materials

```bash
codelens sbom --config config.yaml   # CycloneDX 1.6 JSON: components, versions, licences, hashes
codelens cbom --config config.yaml   # CycloneDX 1.6 JSON: cryptographic algorithms, protocols, libraries
codelens architecture export --config config.yaml   # recovered architecture as PlantUML and Structurizr DSL
codelens architecture diff --config config.yaml --revision origin/main   # what changed in the architecture
codelens architecture variants --config config.yaml --configuration ProductA --configuration ProductB   # two variants side by side
codelens architecture adopt --config config.yaml    # recovered architecture as a start for architecture.intended_layers and rules
codelens architecture brief --config config.yaml    # one JSON file describing the code base for a reader or an LLM
```

Both write to `output.exports_dir`, or `output.formats: [sbom, cbom]` makes `report` write them. Versions and licences come only from the source tree and are marked unknown when absent. The CBOM is a static scan: it reports what the code names and cannot see runtime configuration, negotiated protocols or keys. See the guide for details.

### Quality gates and CI

- **Baselines**: `--baseline baseline.json` with `--fail-on-breach` fails only on new or worsened breaches; `--update-baseline` records the current state. Findings follow code that moves or is renamed; matching is heuristic, so a function that is largely rewritten shows as one resolved and one new finding, and `diff-breach` on exports without fingerprints matches by key only. Tune it with the `match:` section (see the guide, "Moved and renamed code").
- **GitHub and GitLab**: `--github-annotations`, `--gitlab-codequality`, `--findings-json`, and `codelens pr-comment` for pull and merge requests. See the guide for the GitHub Action and GitLab template.
- **Coding standards**: `codelens standards list`, `validate`, `report` and `cstd` check CERT C, BARR-C, AUTOSAR, Power of 10 and CodeLens rules (MISRA C and TS 17961 with the `codelens-misra` plugin), with CWE ids, deviations and a compliance matrix. `codelens-hides` finds MISRA findings that were hidden rather than fixed, shown in the report's Hidden Findings tab; `codelens-cstd` (and `codelens standards cstd`) checks 48 configurable C coding-standard rules covering file organisation, Doxygen headers/comments, layout, naming and practices.

Git-history metrics (hotspots, coupling, ownership) need full history; use `fetch-depth: 0` with `actions/checkout`.

### Tests

```bash
pip install -e .[dev]
pytest
```

For full documentation, see [CODELENS_GUIDE.md](CODELENS_GUIDE.md), which links to the guide by topic in [`docs/guide/`](docs/guide/).
