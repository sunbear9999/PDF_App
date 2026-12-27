"""Post-download model transforms run by the installer (``spec.transform``).

``quantize_embeddings``: some published int8 exports are unusable (the
GLiNER multilingual int8/uint8 graphs score nothing above 0.15 where the fp32
graph scores 0.99), because quantising the attention MatMuls of DeBERTa-style
encoders destroys them. Most of such a model's size is the word-embedding
table, so only that table (the Gather op) is quantised, which keeps scores
within 0.01 of fp32 and halves the file. Weights are then stored as external
data, which onnxruntime memory-maps instead of copying (about 0.7 GB resident
instead of 1.2 GB). The pinned fp32 download is verified first; the output is
deterministic for a given onnx/onnxruntime and its hashes are recorded in the
install marker.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict

from core.models.model_dependency_models import ModelDependencySpec
from core.services.system.memory_sampling import sample_system

EXTERNAL_DATA = "model.onnx.data"
MEMORY_PER_MODEL_BYTE = 2       # measured: 1.7 to 2.4 GB for a 1.16 GB model


def apply_transform(spec: ModelDependencySpec, staging: Path, log: Callable[[str], None]) -> Dict[str, Any]:
    transform = TRANSFORMS.get(spec.transform)
    if transform is None:
        return {"ok": False, "error": f"Unknown model transform '{spec.transform}'."}
    needed = MEMORY_PER_MODEL_BYTE * (staging / "model.onnx").stat().st_size
    free = sample_system()["available"]
    if free < needed:
        return {"ok": False, "error": f"Preparing this model needs about {needed / 1e9:.1f} GB of free memory and "
                                      f"{free / 1e9:.1f} GB are free. Close other programs and try again. "
                                      "The download is kept."}
    try:
        return transform(staging, log)
    except Exception as exc:
        return {"ok": False, "error": f"Model transform failed: {exc}"}


def _quantize_embeddings(staging: Path, log) -> Dict[str, Any]:
    """ONNX Runtime's converter changes a copy with a two-row table, then its own rounding function
    fills in the real table slice by slice. The result is byte for byte what it makes from the whole
    model, which needs over 3.7 GB of memory: more than many 8 GB computers have free."""
    import numpy as np
    import onnx  # type: ignore
    from onnxruntime.quantization import QuantType, quantize_dynamic  # type: ignore
    from core.services.intelligence.model_validation import sha256
    from core.services.intelligence.onnx_big_tensor import replace_largest
    source, small, quantized = staging / "model.onnx", staging / ".small.onnx", staging / ".quantized.onnx"
    log("Preparing the model: storing its word table in a smaller form")

    def range_only(table):
        ends = [(float(part.min()), float(part.max())) for part in table.slices(source)]
        rows = np.zeros((2, *table.dims[1:]), dtype=np.float32)     # the converter needs only the range
        rows[0], rows[1] = min(low for low, _ in ends), max(high for _, high in ends)
        return rows

    table = replace_largest(source, small, range_only)
    quantize_dynamic(str(small), str(quantized), op_types_to_quantize=["Gather"], weight_type=QuantType.QUInt8)
    small.unlink()
    model = onnx.load(str(quantized))
    quantized.unlink()
    _fill_table(model, table, source)
    source.unlink()
    onnx.save_model(model, str(source), save_as_external_data=True, all_tensors_to_one_file=True,
                    location=EXTERNAL_DATA, size_threshold=1024)
    return {"ok": True, "file_sha256": {name: sha256(staging / name) for name in ("model.onnx", EXTERNAL_DATA)}}


def _fill_table(model, table, source: Path) -> None:
    from onnx import numpy_helper  # type: ignore
    from onnxruntime.quantization.quant_utils import quantize_nparray  # type: ignore
    stored = {item.name: item for item in model.graph.initializer}
    if f"{table.name}_quantized" not in stored:
        raise ValueError("the converter did not change the word table")
    target = stored[f"{table.name}_quantized"]
    scale = numpy_helper.to_array(stored[f"{table.name}_scale"])
    zero = numpy_helper.to_array(stored[f"{table.name}_zero_point"])
    target.raw_data = b"".join(quantize_nparray(target.data_type, part, scale, zero).tobytes()
                               for part in table.slices(source))
    target.dims[:] = table.dims


TRANSFORMS: Dict[str, Callable[[Path, Callable[[str], None]], Dict[str, Any]]] = {
    "quantize_embeddings": _quantize_embeddings,
}
