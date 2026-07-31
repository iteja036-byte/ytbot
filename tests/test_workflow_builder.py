from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from app.providers.workflow import (
    WorkflowBuilder,
    WorkflowTemplate,
    WorkflowValidationError,
)

# ── Fixtures / helpers ──────────────────────────────────────────────────

MINI_TEMPLATE: dict = {
    "name": "mini",
    "schema_version": "1.0",
    "placeholders": {
        "prompt": {"type": "string", "default": "hello"},
        "steps": {"type": "int", "default": 10},
        "cfg": {"type": "float", "default": 5.0},
        "enabled": {"type": "bool", "default": True},
    },
    "graph": {
        "a": {
            "class_type": "TextEncode",
            "inputs": {"text": "{{prompt}}"},
        },
        "b": {
            "class_type": "Sampler",
            "inputs": {
                "steps": "{{steps}}",
                "cfg": "{{cfg}}",
                "prefix": "run_{{prompt}}_v1",
                "enabled": "{{enabled}}",
            },
        },
    },
}


def _wan_template_path() -> Path:
    return (
        Path(__file__).resolve().parent.parent
        / "app" / "providers" / "templates" / "wan_2.1_t2v.json"
    )


@pytest.fixture
def mini_builder() -> WorkflowBuilder:
    return WorkflowBuilder.from_dict(MINI_TEMPLATE)


# ── Template loading ────────────────────────────────────────────────────


class TestTemplateLoading:
    def test_from_file_loads_default_wan_template(self) -> None:
        builder = WorkflowBuilder.from_file(_wan_template_path())
        template = builder.template
        assert template.name == "wan_2.1_t2v"
        assert template.schema_version == "1.0"
        assert "prompt" in template.placeholders
        assert "duration" in template.placeholders
        assert "lora" in template.placeholders
        assert len(template.graph) == 9
        assert template.graph["6"]["class_type"] == "WanVideoSampler"

    def test_placeholders_defaults_and_types(self) -> None:
        builder = WorkflowBuilder.from_dict(MINI_TEMPLATE)
        spec = builder.template.placeholders
        assert spec["steps"].type == "int"
        assert spec["steps"].default == 10
        assert spec["cfg"].type == "float"
        assert spec["enabled"].type == "bool"
        assert spec["prompt"].default == "hello"

    def test_missing_graph_section_raises(self) -> None:
        with pytest.raises(WorkflowValidationError, match="graph"):
            WorkflowTemplate.from_dict({"name": "bad", "placeholders": {}})

    def test_from_file_missing_file_raises(self) -> None:
        with pytest.raises(WorkflowValidationError, match="not found"):
            WorkflowBuilder.from_file("/nonexistent/template.json")

    def test_from_file_invalid_json_raises(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
            f.write("{ not valid json ")
            f.flush()
            with pytest.raises(WorkflowValidationError, match="Invalid JSON"):
                WorkflowBuilder.from_file(f.name)

    def test_placeholder_spec_can_be_short_type_string(self) -> None:
        template = WorkflowTemplate.from_dict({
            "graph": {"a": {"class_type": "X", "inputs": {"n": "{{n}}"}}},
            "placeholders": {"n": "int"},
        })
        assert template.placeholders["n"].type == "int"


# ── Template validation ─────────────────────────────────────────────────


class TestTemplateValidation:
    def test_empty_graph_raises(self) -> None:
        with pytest.raises(WorkflowValidationError, match="empty"):
            WorkflowBuilder.from_dict({"graph": {}})

    def test_missing_class_type_raises(self) -> None:
        with pytest.raises(WorkflowValidationError, match="class_type"):
            WorkflowBuilder.from_dict({
                "graph": {"a": {"inputs": {}}},
            })

    def test_missing_inputs_raises(self) -> None:
        with pytest.raises(WorkflowValidationError, match="inputs"):
            WorkflowBuilder.from_dict({
                "graph": {"a": {"class_type": "X"}},
            })

    def test_connection_to_missing_node_raises(self) -> None:
        with pytest.raises(WorkflowValidationError, match="missing node 'zz'"):
            WorkflowBuilder.from_dict({
                "graph": {
                    "a": {"class_type": "X", "inputs": {"clip": ["zz", 0]}},
                },
            })

    def test_undeclared_placeholder_raises(self) -> None:
        with pytest.raises(WorkflowValidationError, match="undeclared placeholder"):
            WorkflowBuilder.from_dict({
                "placeholders": {},
                "graph": {"a": {"class_type": "X", "inputs": {"text": "{{nope}}"}}},
            })


# ── Build / placeholder substitution ────────────────────────────────────


class TestBuild:
    def test_substitutes_all_placeholders(self, mini_builder: WorkflowBuilder) -> None:
        wf = mini_builder.build({"prompt": "hi", "steps": 20, "cfg": 6.5, "enabled": False})
        assert wf["a"]["inputs"]["text"] == "hi"
        assert wf["b"]["inputs"]["steps"] == 20
        assert wf["b"]["inputs"]["cfg"] == 6.5
        assert wf["b"]["inputs"]["enabled"] is False

    def test_uses_defaults_when_value_missing(self, mini_builder: WorkflowBuilder) -> None:
        wf = mini_builder.build()
        assert wf["a"]["inputs"]["text"] == "hello"
        assert wf["b"]["inputs"]["steps"] == 10
        assert wf["b"]["inputs"]["cfg"] == 5.0
        assert wf["b"]["inputs"]["enabled"] is True

    def test_kwargs_merged_with_values(self, mini_builder: WorkflowBuilder) -> None:
        wf = mini_builder.build({"prompt": "from-dict"}, steps=7)
        assert wf["a"]["inputs"]["text"] == "from-dict"
        assert wf["b"]["inputs"]["steps"] == 7

    def test_coerces_numeric_strings(self, mini_builder: WorkflowBuilder) -> None:
        wf = mini_builder.build({"steps": "20", "cfg": "6.5"})
        assert wf["b"]["inputs"]["steps"] == 20
        assert isinstance(wf["b"]["inputs"]["steps"], int)
        assert wf["b"]["inputs"]["cfg"] == 6.5
        assert isinstance(wf["b"]["inputs"]["cfg"], float)

    def test_bool_coercion_from_strings(self, mini_builder: WorkflowBuilder) -> None:
        assert mini_builder.build({"enabled": "true"})["b"]["inputs"]["enabled"] is True
        assert mini_builder.build({"enabled": "no"})["b"]["inputs"]["enabled"] is False

    def test_embedded_placeholder_in_string(self, mini_builder: WorkflowBuilder) -> None:
        wf = mini_builder.build({"prompt": "world"})
        assert wf["b"]["inputs"]["prefix"] == "run_world_v1"

    def test_unknown_value_name_raises(self, mini_builder: WorkflowBuilder) -> None:
        with pytest.raises(WorkflowValidationError, match="Unknown placeholder"):
            mini_builder.build({"prompt": "x", "nonexistent": 1})

    def test_invalid_int_value_raises(self, mini_builder: WorkflowBuilder) -> None:
        with pytest.raises(WorkflowValidationError, match="Invalid value"):
            mini_builder.build({"steps": "not-a-number"})

    def test_template_not_mutated_by_build(self, mini_builder: WorkflowBuilder) -> None:
        mini_builder.build({"prompt": "changed", "steps": 999})
        graph = mini_builder.template.graph
        assert graph["a"]["inputs"]["text"] == "{{prompt}}"
        assert graph["b"]["inputs"]["steps"] == "{{steps}}"

    def test_result_mutation_does_not_affect_later_builds(
        self, mini_builder: WorkflowBuilder
    ) -> None:
        first = mini_builder.build()
        first["a"]["inputs"]["text"] = "corrupted"
        first["b"]["inputs"]["steps"] = 12345
        second = mini_builder.build()
        assert second["a"]["inputs"]["text"] == "hello"
        assert second["b"]["inputs"]["steps"] == 10

    def test_connections_untouched_by_substitution(self) -> None:
        builder = WorkflowBuilder.from_dict({
            "placeholders": {"prompt": {"type": "string", "default": "x"}},
            "graph": {
                "a": {"class_type": "Encode", "inputs": {"text": "{{prompt}}"}},
                "b": {"class_type": "Use", "inputs": {"from": ["a", 0]}},
            },
        })
        wf = builder.build({"prompt": "hello"})
        assert wf["b"]["inputs"]["from"] == ["a", 0]


# ── Generated workflow validation ───────────────────────────────────────


class TestValidateWorkflow:
    def test_leftover_placeholder_raises(self, mini_builder: WorkflowBuilder) -> None:
        bad = {
            "9": {
                "class_type": "SomeNode",
                "inputs": {"text": "still {{prompt}}"},
            },
        }
        with pytest.raises(WorkflowValidationError, match="Unresolved placeholder"):
            mini_builder.validate_workflow(bad)

    def test_non_dict_graph_raises(self, mini_builder: WorkflowBuilder) -> None:
        with pytest.raises(WorkflowValidationError, match="non-empty dict"):
            mini_builder.validate_workflow([])

    def test_empty_graph_raises(self, mini_builder: WorkflowBuilder) -> None:
        with pytest.raises(WorkflowValidationError, match="non-empty dict"):
            mini_builder.validate_workflow({})

    def test_valid_workflow_passes(self, mini_builder: WorkflowBuilder) -> None:
        wf = mini_builder.build()
        mini_builder.validate_workflow(wf)
