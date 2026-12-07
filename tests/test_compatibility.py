from pathlib import Path
from types import SimpleNamespace

import pytest

from uniform_dgxspark.services.compatibility import (
    CompatibilityError,
    analyze_model_directory,
)


def test_known_architecture_and_weight_estimate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "uniform_dgxspark.services.compatibility.psutil.virtual_memory",
        lambda: SimpleNamespace(available=16 * 1024**3),
    )
    (tmp_path / "config.json").write_text(
        '{"architectures":["Qwen2ForCausalLM"],"model_type":"qwen2"}'
    )
    (tmp_path / "model.safetensors").write_bytes(b"weights")

    result = analyze_model_directory(tmp_path)

    assert result.architecture == "Qwen2ForCausalLM"
    assert result.confidence == "verified-architecture"
    assert result.weight_bytes == 7
    assert result.estimated_peak_bytes > result.weight_bytes


def test_non_vllm_architecture_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text(
        '{"architectures":["StableDiffusionPipeline"]}'
    )
    (tmp_path / "model.safetensors").write_bytes(b"weights")

    with pytest.raises(CompatibilityError, match="not a vLLM model"):
        analyze_model_directory(tmp_path)

def test_high_declared_budget_is_clamped_to_what_fits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A 121 GiB host with only 20 GiB free cannot honour the 0.9 default, but the
    # deployment must still start with a clamped fraction instead of being
    # rejected (the default would otherwise block every deployment).
    monkeypatch.setattr(
        "uniform_dgxspark.services.compatibility.psutil.virtual_memory",
        lambda: SimpleNamespace(
            total=121 * 1024**3,
            available=20 * 1024**3,
        ),
    )
    (tmp_path / "config.json").write_text(
        '{"architectures":["Qwen2ForCausalLM"],"model_type":"qwen2"}'
    )
    (tmp_path / "model.safetensors").write_bytes(b"weights")

    result = analyze_model_directory(tmp_path, gpu_memory_utilization=0.9)

    assert result.gpu_memory_utilization is not None
    assert 0 < result.gpu_memory_utilization < 0.9
    assert result.estimated_peak_bytes <= 20 * 1024**3


def test_model_weights_larger_than_available_are_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "uniform_dgxspark.services.compatibility.psutil.virtual_memory",
        lambda: SimpleNamespace(
            total=121 * 1024**3,
            available=1 * 1024**3,
        ),
    )
    (tmp_path / "config.json").write_text(
        '{"architectures":["Qwen2ForCausalLM"],"model_type":"qwen2"}'
    )
    (tmp_path / "model.safetensors").write_bytes(b"weights")

    with pytest.raises(CompatibilityError, match="unified memory"):
        analyze_model_directory(tmp_path, gpu_memory_utilization=0.9)


def test_small_declared_budget_matches_estimated_peak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "uniform_dgxspark.services.compatibility.psutil.virtual_memory",
        lambda: SimpleNamespace(
            total=121 * 1024**3,
            available=100 * 1024**3,
        ),
    )
    (tmp_path / "config.json").write_text(
        '{"architectures":["Qwen2ForCausalLM"],"model_type":"qwen2"}'
    )
    (tmp_path / "model.safetensors").write_bytes(b"weights")

    result = analyze_model_directory(tmp_path, gpu_memory_utilization=0.05)

    assert result.estimated_peak_bytes >= result.weight_bytes
