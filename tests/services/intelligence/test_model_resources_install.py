import json
from pathlib import Path

import pytest

from core.models.model_dependency_models import ModelDependencySpec
from core.services.intelligence import model_transforms
from core.services.intelligence.model_dependency_service import ModelDependencyService
from core.services.intelligence.model_readiness_service import ModelReadinessService
from tests.services.intelligence.test_entity_evidence_sources import _geonames

NEW_RESOURCES = {"gliner_multi": "gliner", "sentence_encoder": "encoder", "language_id": "glotlid"}


def test_new_model_entries_pin_every_file_and_name_their_validator(tmp_path):
    service = ModelDependencyService(str(tmp_path))
    for dep_id, validator in NEW_RESOURCES.items():
        spec = service.get(dep_id)
        assert spec.validator == validator and spec.hf_revision and spec.license
        assert set(spec.file_sha256) == set(spec.hf_files) == set(spec.file_sizes)
    assert {d["id"]: d["setting_key"] for d in service.list_dependencies(probe=False)
            if d["setting_key"]} == {"gliner_multi": "use_gliner", "language_id": "use_language_model",
                                     "geonames_gazetteer": "use_gazetteer"}


def test_dataset_install_builds_index_records_digest_and_removes(tmp_path, file_server):
    _geonames(tmp_path)    # writes cities.zip, admin1.txt, countries.txt fixtures
    service = ModelDependencyService(str(tmp_path / "models"))
    spec = service.get("geonames_gazetteer")
    spec.dataset_urls = {name: file_server.add(file, (tmp_path / file).read_bytes()) for name, file in
                         (("cities", "cities.zip"), ("admin1", "admin1.txt"), ("countries", "countries.txt"))}
    assert service.status("geonames_gazetteer") == "missing"
    result = service.install("geonames_gazetteer")
    assert result["ok"], result
    assert service.status("geonames_gazetteer") == "ready"
    marker = json.loads((Path(spec.dest_dir) / ".papyrus-dataset.json").read_text())
    assert marker["rows"] == 1008 and set(marker["source_sha256"]) == {"cities", "admin1", "countries"}
    assert service.model_digest("geonames_gazetteer") == marker["index_sha256"]
    assert service.remove("geonames_gazetteer")["ok"] and service.status("geonames_gazetteer") == "missing"


def test_dataset_with_too_few_rows_is_rejected(tmp_path, file_server):
    (tmp_path / "admin1.txt").write_text("", encoding="utf-8")
    (tmp_path / "countries.txt").write_text("", encoding="utf-8")
    import zipfile
    with zipfile.ZipFile(tmp_path / "cities.zip", "w") as handle:
        handle.writestr("cities500.txt", "")
    service = ModelDependencyService(str(tmp_path / "models"))
    service.get("geonames_gazetteer").dataset_urls = {
        "cities": file_server.add("cities.zip", (tmp_path / "cities.zip").read_bytes()), "admin1": file_server.add("admin1.txt", (tmp_path / "admin1.txt").read_bytes()),
        "countries": file_server.add("countries.txt", (tmp_path / "countries.txt").read_bytes())}
    result = service.install("geonames_gazetteer")
    assert not result["ok"] and "only 0 places" in result["error"]


def test_transformed_models_verify_the_pinned_download_then_pin_their_output(tmp_path, monkeypatch):
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "model.onnx").write_bytes(b"fp32")
    from core.services.intelligence.model_validation import sha256
    spec = ModelDependencySpec(id="m", label="m", description="", kind="onnx_hf", hf_files={"model.onnx": ["x"]},
                               file_sha256={"model.onnx": sha256(staging / "model.onnx")}, dest_dir=str(staging),
                               transform="fake")

    def fake(path, log):
        (path / "model.onnx").write_bytes(b"int8")
        return {"ok": True, "file_sha256": {"model.onnx": sha256(path / "model.onnx")}}

    monkeypatch.setitem(model_transforms.TRANSFORMS, "fake", fake)
    service = ModelDependencyService(str(tmp_path))
    staged, error = service._transform(spec, staging, lambda _m: None)
    assert error == "" and staged.file_sha256["model.onnx"] == sha256(staging / "model.onnx")
    (staging / "model.onnx").write_bytes(b"tampered")
    spec.file_sha256["model.onnx"] = "0" * 64
    assert service._transform(spec, staging, lambda _m: None)[0] is None   # pinned source must match first


def test_only_catalog_settings_can_be_switched_from_ai_setup(tmp_path):
    class Policy:
        settings = {}

        def get_project_settings(self):
            return dict(self.settings)

        def set_project_settings(self, values):
            self.settings.update(values)

    readiness = ModelReadinessService(None, ModelDependencyService(str(tmp_path)), None, Policy())
    assert readiness.set_resource_enabled("use_gazetteer", True) is True
    with pytest.raises(ValueError):
        readiness.set_resource_enabled("background_processing_enabled", False)
