"""Optional rule sets come as plugins (#87, #81): a folder under codelens/standards/plugins, or a
package installed alongside CodeLens that names its rule folder in the ``codelens.standards``
entry point group. MISRA C and ISO/IEC TS 17961 are licensed, so they ship in such a package
(codelens-misra) and not with CodeLens."""

import sys

import pytest

from codelens.config import StandardSelection, StandardsConfig
from codelens.standards import RuleFileError, select_rules
from codelens.standards import rules as rules_module
from codelens.standards.rules import BUILTIN_DIR, PLUGINS_DIR, load_standards, plugin_dirs

STD = """schema_version: 1
standard:
  id: {id}
  name: Demo
  revision: "1"
  language: c
  guideline_text: user-supplied
  categories: [rule]
  undeviable_categories: []
  severity_map: {{ rule: warning }}
rules:
  - id: "R1"
    kind: rule
    title: "Avoid goto"
    category: rule
    decidable: true
    scope: single-tu
    check: {{ type: "native", engine: "ast", match: {{ cursor: "GOTO_STMT" }} }}
"""


def install_plugin(root, monkeypatch, name="demo", module="demo_rules", std_id="demo-std", broken=False):
    """A plugin package on sys.path, found the way pip-installed ones are: through its dist-info."""
    pkg = root / module
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / f"{std_id}.yaml").write_text(STD.format(id=std_id))
    info = root / f"{module}-0.1.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {module}\nVersion: 0.1\n")
    target = "no_such_module_here" if broken else module
    (info / "entry_points.txt").write_text(f"[codelens.standards]\n{name} = {target}\n")
    monkeypatch.syspath_prepend(str(root))
    for mod in [m for m in sys.modules if m == module]:
        del sys.modules[mod]


def test_no_licensed_rule_set_ships_with_codelens():
    shipped = [p.name for p in BUILTIN_DIR.glob("*.yaml")] + [p.name for p in PLUGINS_DIR.glob("*/*.yaml")]
    assert not [n for n in shipped if n.startswith(("misra", "iso-ts-17961"))]
    assert {"cert-c", "power-of-10", "barr-c-2018", "codelens"} <= set(load_standards([], disabled_plugins=["misra"]))


def test_an_installed_plugin_package_is_found(tmp_path, monkeypatch):
    install_plugin(tmp_path, monkeypatch)
    assert "demo-std" in load_standards([])
    assert (tmp_path / "demo_rules").resolve() in [d.resolve() for d in plugin_dirs()]


def test_a_disabled_plugin_package_leaves_everything_else_working(tmp_path, monkeypatch):
    install_plugin(tmp_path, monkeypatch)
    standards = load_standards([], disabled_plugins=["demo"])
    assert "demo-std" not in standards and {"cert-c", "power-of-10"} <= set(standards)


def test_a_plugin_folder_is_still_found(tmp_path, monkeypatch):
    (tmp_path / "plugins" / "local").mkdir(parents=True)
    (tmp_path / "plugins" / "local" / "local-std.yaml").write_text(STD.format(id="local-std"))
    monkeypatch.setattr(rules_module, "PLUGINS_DIR", tmp_path / "plugins")
    assert "local-std" in load_standards([])
    assert "local-std" not in load_standards([], disabled_plugins=["local"])


def test_a_plugin_that_does_not_load_is_named(tmp_path, monkeypatch):
    install_plugin(tmp_path, monkeypatch, name="broken", broken=True)
    with pytest.raises(RuleFileError, match="standards plugin 'broken'"):
        load_standards([])
    assert "cert-c" in load_standards([], disabled_plugins=["broken"])


@pytest.mark.parametrize("std", ["misra-c-2023", "iso-ts-17961"])
def test_asking_for_a_licensed_standard_without_its_plugin_says_why(std):
    standards = load_standards([], disabled_plugins=["misra", "iso-ts-17961"])
    cfg = StandardsConfig(enabled=[StandardSelection(std)])
    with pytest.raises(RuleFileError, match="codelens-misra from its private GitHub repository") as err:
        select_rules(standards, cfg.enabled)
    assert "pip install codelens-misra" not in str(err.value)  # not on PyPI


def test_a_project_file_can_still_supply_its_own_rule_set(tmp_path):
    (tmp_path / "misra-c-2012.yaml").write_text(STD.format(id="misra-c-2012"))
    standards = load_standards([tmp_path], disabled_plugins=["misra"])
    assert "misra-c-2012" in standards and "misra-c-2023" not in standards
