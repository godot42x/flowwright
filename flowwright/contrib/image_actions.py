from __future__ import annotations

from typing import Any

from flowwright.actions import ActionContext, ActionRegistry
from flowwright.errors import ActionError, AssertionFailure
from flowwright.image import ImageError, diff, read_png, write_heatmap

from ._common import RESULT_OBJECT, artifact_output_path, resolve_path


def _read(value: str, label: str):
    path = resolve_path(value)
    try:
        return path, read_png(path)
    except ImageError as error:
        raise ActionError("environment", f"{label}: {error}") from error


def assert_baseline(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    actual_path, actual = _read(args["actual"], "actual image")
    baseline_path, baseline = _read(args["baseline"], "baseline image")
    threshold = float(args.get("threshold", 1.0))
    try:
        result = diff(actual, baseline, threshold)
    except ImageError as error:
        raise AssertionFailure(str(error)) from error
    heatmap_path = None
    if args.get("heatmap"):
        heatmap_path = artifact_output_path(context, str(args["heatmap"]))
        heatmap_path.parent.mkdir(parents=True, exist_ok=True)
        write_heatmap(heatmap_path, actual, baseline, threshold)
    summary = {
        "actual": str(actual_path),
        "baseline": str(baseline_path),
        "width": result.width,
        "height": result.height,
        "changed": result.changed,
        "total": result.total,
        "ratio": result.ratio,
        "max_delta": result.max_delta,
        "box": None if result.box is None else [
            result.box.left, result.box.top, result.box.right, result.box.bottom
        ],
        "left_mean": round(result.left.mean, 3),
        "right_mean": round(result.right.mean, 3),
        "heatmap": None if heatmap_path is None else str(heatmap_path),
    }
    max_ratio = args.get("max_ratio")
    max_delta = args.get("max_delta")
    failures: list[str] = []
    if max_ratio is None and max_delta is None:
        if result.changed:
            failures.append(f"{result.changed} pixel(s) changed ({100 * result.ratio:.3f}%)")
    else:
        if max_ratio is not None and result.ratio > float(max_ratio):
            failures.append(
                f"{100 * result.ratio:.3f}% of pixels changed, budget {100 * float(max_ratio):.3f}%"
            )
        if max_delta is not None and result.max_delta > float(max_delta):
            failures.append(
                f"worst pixel delta {result.max_delta:.1f} over budget {float(max_delta):.1f}"
            )
    if failures:
        raise AssertionFailure("image comparison failed: " + "; ".join(failures))
    return summary


def register(registry: ActionRegistry) -> None:
    registry.register(
        "image.assert_baseline",
        assert_baseline,
        description='Compare a PNG against a baseline image within tolerance, optionally writing a diff heatmap.',
        args_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["actual", "baseline"],
            "properties": {
                "actual": {"type": "string", "minLength": 1},
                "baseline": {"type": "string", "minLength": 1},
                "max_ratio": {"type": "number", "minimum": 0, "maximum": 1},
                "max_delta": {"type": "number", "minimum": 0},
                "threshold": {"type": "number", "minimum": 0},
                "heatmap": {"type": "string", "minLength": 1},
            },
        },
        result_schema=RESULT_OBJECT,
        effects=("read",),
    )
