"""The low-memory conversion gives exactly what ONNX Runtime's converter gives for the whole model."""
import numpy as np
import pytest
from types import SimpleNamespace

onnx = pytest.importorskip("onnx")
from onnx import TensorProto, helper, numpy_helper                                    # noqa: E402

from core.services.intelligence import model_transforms                               # noqa: E402
from core.services.intelligence.onnx_big_tensor import replace_largest                # noqa: E402


def _model(path):
    rng = np.random.default_rng(3)
    table = rng.normal(0, 0.4, (9001, 24)).astype(np.float32)       # not a multiple of the slice size
    weight = rng.normal(0, 1, (24, 8)).astype(np.float32)
    graph = helper.make_graph(
        [helper.make_node("Gather", ["words", "ids"], ["x"]), helper.make_node("MatMul", ["x", "w"], ["y"])], "g",
        [helper.make_tensor_value_info("ids", TensorProto.INT64, [None])],
        [helper.make_tensor_value_info("y", TensorProto.FLOAT, [None, 8])],
        [numpy_helper.from_array(weight, "w"), numpy_helper.from_array(table, "words")])
    onnx.save(helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=9), str(path))
    return table


def _whole_model_conversion(source, folder):
    from onnxruntime.quantization import QuantType, quantize_dynamic
    quantize_dynamic(str(source), str(folder / "q.onnx"), op_types_to_quantize=["Gather"], weight_type=QuantType.QUInt8)
    onnx.save_model(onnx.load(str(folder / "q.onnx")), str(folder / "model.onnx"), save_as_external_data=True,
                    all_tensors_to_one_file=True, location=model_transforms.EXTERNAL_DATA, size_threshold=1024)


def test_the_result_is_byte_for_byte_the_same(tmp_path):
    ours, theirs = tmp_path / "ours", tmp_path / "theirs"
    ours.mkdir(), theirs.mkdir()
    _model(ours / "model.onnx")
    _whole_model_conversion(ours / "model.onnx", theirs)
    result = model_transforms.apply_transform(SimpleNamespace(transform="quantize_embeddings"), ours, lambda _m: None)
    assert result["ok"], result
    for name in ("model.onnx", model_transforms.EXTERNAL_DATA):
        assert (ours / name).read_bytes() == (theirs / name).read_bytes()
    assert sorted(p.name for p in ours.iterdir()) == ["model.onnx", model_transforms.EXTERNAL_DATA]


def test_the_large_table_is_found_and_read_in_slices(tmp_path):
    table = _model(tmp_path / "m.onnx")
    found = replace_largest(tmp_path / "m.onnx", tmp_path / "s.onnx", lambda t: np.zeros((2, 24), np.float32))
    assert found.name == "words" and found.dims == table.shape
    assert np.array_equal(np.concatenate(list(found.slices(tmp_path / "m.onnx", rows=1000))), table)
    onnx.checker.check_model(onnx.load(str(tmp_path / "s.onnx")))


def test_a_damaged_file_or_too_little_memory_is_explained(tmp_path, monkeypatch):
    _model(tmp_path / "model.onnx")
    spec = SimpleNamespace(transform="quantize_embeddings")
    monkeypatch.setattr(model_transforms, "sample_system", lambda: {"available": 1000})
    assert "Close other programs" in model_transforms.apply_transform(spec, tmp_path, print)["error"]
    monkeypatch.undo()
    data = (tmp_path / "model.onnx").read_bytes()
    (tmp_path / "model.onnx").write_bytes(data[:len(data) // 2])
    assert not model_transforms.apply_transform(spec, tmp_path, lambda _m: None)["ok"]
