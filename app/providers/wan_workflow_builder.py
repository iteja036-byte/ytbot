from __future__ import annotations

from pathlib import Path
from typing import Any

from app.providers.models import VideoGenerationRequest
from app.providers.workflow import WorkflowBuilder, WorkflowTemplate

_DEFAULT_TEMPLATE_PATH = (
    Path(__file__).resolve().parent / "templates" / "wan_2.1_t2v.json"
)

# Consumer links that point into the optional LoRA node.  When no LoRA is
# requested these must be rewired straight to the checkpoint (node "1").
_LORA_CONSUMER_REWIRES = (
    ("2", "clip", 1),
    ("6", "model", 0),
)


class WanWorkflowBuilder:
    """Maps a :class:`VideoGenerationRequest` onto the Wan 2.1 T2V template.

    The base :class:`WorkflowBuilder` performs generic placeholder
    resolution.  This subclass supplies the *semantics* of the Wan graph:

    * Which request fields map to which placeholders.
    * Frame count derivation (``duration`` placeholder = seconds × fps).
    * Fallback to template placeholder defaults when a request field is
      not set.
    * Graph surgery: the template wires the sampler through an optional
      ``LoraLoader`` node; when no LoRA is requested that node is removed
      and consumers rewire straight to the checkpoint.
    """

    def __init__(self, template: WorkflowTemplate | WorkflowBuilder) -> None:
        self._builder = (
            template if isinstance(template, WorkflowBuilder)
            else WorkflowBuilder(template)
        )

    @classmethod
    def from_file(cls, path: str | Path) -> WanWorkflowBuilder:
        return cls(WorkflowBuilder.from_file(path))

    @classmethod
    def default(cls) -> WanWorkflowBuilder:
        """Build from the bundled ``wan_2.1_t2v.json`` template."""
        return cls(WorkflowBuilder.from_file(_DEFAULT_TEMPLATE_PATH))

    @property
    def workflow_builder(self) -> WorkflowBuilder:
        return self._builder

    def build(
        self,
        request: VideoGenerationRequest,
        *,
        default_model: str | None = None,
    ) -> dict[str, Any]:
        """Resolve a fully-executable Wan workflow dict for ``request``.

        Only placeholders declared by the underlying template are set;
        custom templates that declare a subset of the Wan placeholders
        still resolve correctly, falling back to their own defaults.
        """
        spec = self._builder.template.placeholders
        declared = set(spec)

        def fallback(name: str) -> Any:
            ph = spec.get(name)
            return ph.default if ph is not None else None

        def set_if_declared(name: str, value: Any) -> None:
            if name in declared:
                values[name] = value

        values: dict[str, Any] = {}
        set_if_declared("prompt", request.prompt or "")
        set_if_declared("negative_prompt", request.negative_prompt or "")
        set_if_declared(
            "model",
            request.model or default_model or fallback("model"),
        )
        set_if_declared("lora", request.lora or "")
        set_if_declared(
            "seed",
            request.seed if request.seed is not None else fallback("seed"),
        )
        set_if_declared(
            "steps",
            request.inference_steps
            if request.inference_steps is not None
            else fallback("steps"),
        )
        set_if_declared(
            "cfg",
            request.guidance_scale
            if request.guidance_scale is not None
            else fallback("cfg"),
        )
        set_if_declared("sampler", request.sampler_name or fallback("sampler"))
        set_if_declared("scheduler", request.scheduler or fallback("scheduler"))
        set_if_declared("width", request.width or fallback("width"))
        set_if_declared("height", request.height or fallback("height"))

        if "fps" in declared or "duration" in declared:
            fps = request.fps or fallback("fps") or 24
            set_if_declared("fps", fps)
            if "duration" in declared:
                duration_seconds = request.duration_seconds or 8
                set_if_declared("duration", int(round(duration_seconds * fps)))

        workflow = self._builder.build(values)

        if not values.get("lora"):
            workflow = self._remove_lora(workflow)

        return workflow

    def _remove_lora(self, workflow: dict[str, Any]) -> dict[str, Any]:
        """Remove the optional LoRA node and rewire consumers to the model."""
        if "lora" not in workflow:
            return workflow
        for node_id, key, slot in _LORA_CONSUMER_REWIRES:
            node = workflow.get(node_id)
            if node is None:
                continue
            inputs = node.get("inputs") or {}
            if _is_link(inputs.get(key)) and inputs[key][0] == "lora":
                inputs[key] = ["1", slot]
        workflow.pop("lora", None)
        return workflow


# ── Module-level helpers ──────────────────────────────────────────────────


def _is_link(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], int)
    )
