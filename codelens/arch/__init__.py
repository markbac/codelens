"""Architecture recovery: typed dependencies, components, layers and patterns (docs/ARCHITECTURE_RECOVERY.md)."""

from __future__ import annotations

from codelens.arch.activity import compute as compute_activity
from codelens.arch.components import infer
from codelens.arch.domains import label, load_domains
from codelens.arch.edges import Units, build_edges
from codelens.arch.trust import compute as trust_paths
from codelens.arch.footprint import by_component as footprint_by_component
from codelens.arch.advice import cycle_suggestions, interface_catalogue
from codelens.arch.rules import evaluate as check_rules
from codelens.arch.layers import infer_layers
from codelens.arch.pubsub import map_events
from codelens.arch.patterns import detect, load_patterns
from codelens.arch.interfaces import analyse as analyse_interfaces
from codelens.arch.model import ArchModel


def build_architecture(model, config) -> ArchModel:
    """Build the architecture model from the parsed project. Stores it as `model.architecture`.
    Architecture recovery is for C and C++: Python modules are left out."""
    target = model
    model = model.for_language("c")
    cfg = config.architecture
    arch = ArchModel(weights=dict(cfg.weights))
    units = Units(model)
    arch.units, arch.edges = build_edges(model, cfg.weights, units)
    arch.interfaces, arch.leaks, arch.ops_headers = analyse_interfaces(model, units, cfg.private_headers)
    arch.components, arch.drift, arch.differences = infer(
        model, arch.units, arch.edges, cfg.components, cfg.resolution, cfg.max_component_units, cfg.drift_threshold)
    arch.subsystems = label(model, arch.components, load_domains(cfg.domains), cfg.subsystems)
    arch.layering = infer_layers(arch.components, arch.edges, [r.name for r in config.layers])
    arch.events = map_events(model, units, cfg.register_calls, cfg.publish_calls)
    arch.patterns = detect(model, arch, config, load_patterns(cfg.patterns))
    arch.violations = check_rules(arch, cfg)
    arch.cycle_suggestions = cycle_suggestions(arch)
    arch.interface_catalogue = interface_catalogue(model, arch)
    arch.footprint = footprint_by_component(model, arch)
    arch.trust_paths = trust_paths(model, arch, config)
    arch.activity = compute_activity(model, arch, units, cfg.teams)
    _compare_with_baseline(arch, config)
    target.architecture = arch
    return arch


def run_architecture(model, config) -> None:
    if config.architecture.enabled:
        build_architecture(model, config)


def _compare_with_baseline(arch: ArchModel, config) -> None:
    """Fill `arch.since_baseline` when architecture.baseline names a saved snapshot."""
    path = config.architecture.baseline
    if path is None:
        return
    from codelens.arch import drift
    from codelens.identity import project_root
    try:
        arch.since_baseline = drift.diff(drift.load(path), drift.snapshot(arch, project_root(config)))
    except ValueError as exc:
        arch.since_baseline = {"error": str(exc)}
