from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

# Matches any ``{{name}}`` occurrence, optionally with inner whitespace.
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")

# Matches a string that is *exactly* one placeholder — enables typed
# substitution (int/float/bool) rather than string interpolation.
_FULL_PLACEHOLDER_RE = re.compile(r"^\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}$")


class WorkflowValidationError(ValueError):
    """Raised when a workflow template or generated workflow is invalid."""


@dataclass(frozen=True, slots=True)
class PlaceholderSpec:
    """Declared placeholder: name, expected type, default, required flag."""

    name: str
    type: str = "string"
    default: Any = None
    required: bool = False


@dataclass(frozen=True, slots=True)
class WorkflowTemplate:
    """Parsed ComfyUI workflow template: node graph + placeholder specs."""

    name: str
    schema_version: str = "1.0"
    graph: dict[str, Any] = field(default_factory=dict)
    placeholders: dict[str, PlaceholderSpec] = field(default_factory=dict)

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        *,
        source: str = "<dict>",
    ) -> WorkflowTemplate:
        """Parse a template dict into a validated :class:`WorkflowTemplate`.

        The dict format is::

            {
              "name": "wan_2.1_t2v",
              "schema_version": "1.0",
              "placeholders": {
                 "prompt": {"type": "string", "default": ""},
                 ...
              },
              "graph": { "<node_id>": {"class_type": "...", "inputs": {...}} }
            }
        """
        if not isinstance(data, dict):
            raise WorkflowValidationError(
                f"Template {source} must be a dict, got {type(data).__name__}"
            )

        graph = data.get("graph")
        if graph is None:
            raise WorkflowValidationError(
                f"Template {source} is missing the 'graph' section"
            )
        if not isinstance(graph, dict):
            raise WorkflowValidationError(
                f"Template {source} 'graph' must be a dict, got {type(graph).__name__}"
            )

        name = str(data.get("name") or Path(str(source)).stem or "workflow")
        schema_version = str(data.get("schema_version") or "1.0")

        raw_placeholders = data.get("placeholders") or {}
        if not isinstance(raw_placeholders, dict):
            raise WorkflowValidationError(
                f"Template {name!r} 'placeholders' must be a dict"
            )
        placeholders: dict[str, PlaceholderSpec] = {}
        for placeholder_name, raw_spec in raw_placeholders.items():
            if isinstance(raw_spec, str):
                raw_spec = {"type": raw_spec}
            if not isinstance(raw_spec, dict):
                raise WorkflowValidationError(
                    f"Template {name!r} placeholder {placeholder_name!r} "
                    f"must be a dict, got {type(raw_spec).__name__}"
                )
            placeholders[str(placeholder_name)] = PlaceholderSpec(
                name=str(placeholder_name),
                type=str(raw_spec.get("type") or "string"),
                default=raw_spec.get("default"),
                required=bool(raw_spec.get("required", False)),
            )

        return cls(
            name=name,
            schema_version=schema_version,
            graph=copy.deepcopy(dict(graph)),
            placeholders=placeholders,
        )

    @classmethod
    def from_file(cls, path: str | Path) -> WorkflowTemplate:
        """Load and parse a template from a JSON file."""
        p = Path(path)
        if not p.is_file():
            raise WorkflowValidationError(f"Template file not found: {p}")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise WorkflowValidationError(f"Invalid JSON in template {p}: {exc}") from exc
        return cls.from_dict(data, source=str(p))


class WorkflowBuilder:
    """Builds executable ComfyUI workflow dicts from a JSON template.

    Responsibilities
    ----------------
    * Load a :class:`WorkflowTemplate` from a file or dict.
    * Validate the template structure (nodes, ``class_type``, ``inputs``,
      connection integrity, declared placeholders) once at construction.
    * Resolve ``{{placeholder}}`` references in a deep copy of the graph,
      coercing values to the declared placeholder types.
    * Validate the generated workflow before returning it (no leftover
      placeholders, intact node structure).

    Provider-specific graph surgery (e.g. conditionally removing an
    unused LoRA node) belongs in a provider-specific builder layered on
    top of this one.
    """

    def __init__(self, template: WorkflowTemplate) -> None:
        self._template = template
        self.validate_template()

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        *,
        source: str = "<dict>",
    ) -> WorkflowBuilder:
        return cls(WorkflowTemplate.from_dict(data, source=source))

    @classmethod
    def from_file(cls, path: str | Path) -> WorkflowBuilder:
        return cls(WorkflowTemplate.from_file(path))

    @property
    def template(self) -> WorkflowTemplate:
        return self._template

    # ── Template validation ─────────────────────────────────────────────

    def validate_template(self) -> None:
        """Structural validation of the underlying template.

        Raises
        ------
        WorkflowValidationError
            If the template is structurally invalid: missing/empty graph,
            nodes without ``class_type`` or ``inputs``, connections to
            unknown nodes, or placeholders not declared in the template.
        """
        graph = self._template.graph
        if not graph:
            raise WorkflowValidationError("Workflow template graph is empty")

        declared = set(self._template.placeholders)

        for node_id, node in graph.items():
            if not isinstance(node, dict):
                raise WorkflowValidationError(
                    f"Node {node_id!r} must be a dict, got {type(node).__name__}"
                )
            class_type = node.get("class_type")
            if not isinstance(class_type, str) or not class_type:
                raise WorkflowValidationError(
                    f"Node {node_id!r} missing valid 'class_type'"
                )
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                raise WorkflowValidationError(
                    f"Node {node_id!r} missing valid 'inputs' dict"
                )

            for key, value in inputs.items():
                if _is_link(value):
                    target = value[0]
                    if target not in graph:
                        raise WorkflowValidationError(
                            f"Node {node_id!r} input {key!r} links to "
                            f"missing node {target!r}"
                        )
                elif isinstance(value, str):
                    for placeholder_name in _PLACEHOLDER_RE.findall(value):
                        if placeholder_name not in declared:
                            raise WorkflowValidationError(
                                f"Node {node_id!r} input {key!r} references "
                                f"undeclared placeholder {placeholder_name!r}"
                            )

    # ── Workflow generation ─────────────────────────────────────────────

    def build(
        self,
        values: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Return a resolved deep copy of the template graph.

        Parameters
        ----------
        values
            Placeholder name → value overrides.  Unknown names raise.
        **kwargs
            Additional placeholder overrides (merged with ``values``).

        Returns
        -------
        dict[str, Any]
            The workflow graph with every ``{{placeholder}}`` replaced by
            its typed value and validated via :meth:`validate_workflow`.
        """
        resolved = self._resolve_values(values, kwargs)
        workflow = copy.deepcopy(self._template.graph)
        workflow = self._substitute(workflow, resolved)
        self.validate_workflow(workflow)
        return workflow

    def validate_workflow(self, workflow: dict[str, Any]) -> None:
        """Validate a generated workflow before submission.

        Raises
        ------
        WorkflowValidationError
            If the graph is not a non-empty dict of well-formed nodes, or
            if any placeholder remains unresolved.
        """
        if not isinstance(workflow, dict) or not workflow:
            raise WorkflowValidationError(
                "Generated workflow must be a non-empty dict"
            )
        for node_id, node in workflow.items():
            if not isinstance(node, dict):
                raise WorkflowValidationError(
                    f"Node {node_id!r} must be a dict, got {type(node).__name__}"
                )
            if not isinstance(node.get("class_type"), str) or not node.get("class_type"):
                raise WorkflowValidationError(
                    f"Node {node_id!r} missing valid 'class_type'"
                )
            if not isinstance(node.get("inputs"), dict):
                raise WorkflowValidationError(
                    f"Node {node_id!r} missing valid 'inputs' dict"
                )
        leftover = self._find_placeholders(workflow)
        if leftover:
            names = ", ".join(sorted(leftover))
            raise WorkflowValidationError(
                f"Unresolved placeholder(s) in generated workflow: {names}"
            )

    # ── Internals ───────────────────────────────────────────────────────

    def _resolve_values(
        self,
        values: Mapping[str, Any] | None,
        kwargs: Mapping[str, Any],
    ) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        if values:
            for name in values:
                self._check_placeholder_name(name)
            merged.update(values)
        for name in kwargs:
            self._check_placeholder_name(name)
            merged[name] = kwargs[name]

        resolved: dict[str, Any] = {}
        for name, spec in self._template.placeholders.items():
            raw = merged.get(name, spec.default)
            if raw is None or raw == "":
                raw = spec.default
            if raw is None and spec.required:
                raise WorkflowValidationError(
                    f"Required placeholder {name!r} not provided"
                )
            resolved[name] = _coerce_value(raw, spec) if raw is not None else None
        return resolved

    def _check_placeholder_name(self, name: str) -> None:
        if name not in self._template.placeholders:
            raise WorkflowValidationError(f"Unknown placeholder {name!r}")

    def _substitute(
        self,
        node: Any,
        resolved: Mapping[str, Any],
    ) -> Any:
        if isinstance(node, dict):
            return {
                key: self._substitute(value, resolved)
                for key, value in node.items()
            }
        if isinstance(node, list):
            return [self._substitute(value, resolved) for value in node]
        if isinstance(node, str):
            full = _FULL_PLACEHOLDER_RE.match(node)
            if full:
                name = full.group(1)
                return resolved[name]
            if "{{" in node:
                def _replace(match: re.Match[str]) -> str:
                    name = match.group(1)
                    return str(resolved[name])

                return _PLACEHOLDER_RE.sub(_replace, node)
        return node

    def _find_placeholders(self, node: Any) -> set[str]:
        found: set[str] = set()
        if isinstance(node, dict):
            for value in node.values():
                found |= self._find_placeholders(value)
        elif isinstance(node, list):
            for value in node:
                found |= self._find_placeholders(value)
        elif isinstance(node, str):
            found |= set(_PLACEHOLDER_RE.findall(node))
        return found


# ── Module-level helpers ──────────────────────────────────────────────────


def _is_link(value: Any) -> bool:
    """Return True when ``value`` looks like a ComfyUI ``[node_id, slot]`` link."""
    return (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], int)
    )


def _coerce_value(value: Any, spec: PlaceholderSpec) -> Any:
    """Coerce a resolved value to the placeholder's declared type."""
    try:
        if spec.type == "int":
            return int(value)
        if spec.type == "float":
            return float(value)
        if spec.type == "bool":
            if isinstance(value, bool):
                return value
            return str(value).strip().lower() in ("1", "true", "yes", "on")
        return str(value)
    except (TypeError, ValueError) as exc:
        raise WorkflowValidationError(
            f"Invalid value {value!r} for placeholder {spec.name!r} "
            f"(type {spec.type!r})"
        ) from exc
