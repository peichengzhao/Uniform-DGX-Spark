from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import psutil

KNOWN_VLLM_ARCHITECTURES = {
    "AquilaForCausalLM",
    "BaichuanForCausalLM",
    "BloomForCausalLM",
    "ChatGLMModel",
    "CohereForCausalLM",
    "DeepseekForCausalLM",
    "DeepseekV2ForCausalLM",
    "DeepseekV3ForCausalLM",
    "FalconForCausalLM",
    "GemmaForCausalLM",
    "Gemma2ForCausalLM",
    "Gemma3ForConditionalGeneration",
    "GPTBigCodeForCausalLM",
    "GPTJForCausalLM",
    "GPTNeoXForCausalLM",
    "InternLMForCausalLM",
    "InternLM2ForCausalLM",
    "LlamaForCausalLM",
    "MistralForCausalLM",
    "MixtralForCausalLM",
    "MPTForCausalLM",
    "PhiForCausalLM",
    "Phi3ForCausalLM",
    "Qwen2ForCausalLM",
    "Qwen2MoeForCausalLM",
    "Qwen2VLForConditionalGeneration",
    "Qwen3ForCausalLM",
    "Qwen3MoeForCausalLM",
    "Starcoder2ForCausalLM",
}


class CompatibilityError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CompatibilityResult:
    architecture: str
    weight_bytes: int
    estimated_peak_bytes: int
    available_memory_bytes: int
    confidence: str
    quantization: str | None
    gpu_memory_utilization: float | None = None


_MEMORY_RESERVE_MIN_BYTES = 4 * 1024**3


def memory_headroom_bytes(total: int) -> int:
    """CPU-side memory a managed vLLM container needs beyond its GPU budget."""
    return max(_MEMORY_RESERVE_MIN_BYTES, int(total * 0.08))


def clamp_gpu_memory_utilization(
    requested: float,
    *,
    memory: object | None = None,
) -> float:
    """Lower ``gpu_memory_utilization`` so a deployment cannot exhaust the host.

    DGX Spark has a single unified memory pool: vLLM's
    ``--gpu-memory-utilization`` is a fraction of *total* host memory, so the
    default 0.9 reserves ~109 GiB on a 121 GiB box even for a tiny model. When
    several tenants share the machine that triggers a host-wide OOM which also
    kills this control plane. Clamp the fraction to what currently fits while
    keeping headroom for the service, the desktop session and other containers.
    """
    sample = memory if memory is not None else psutil.virtual_memory()
    total = int(getattr(sample, "total", 0) or 0)
    available = int(getattr(sample, "available", 0) or 0)
    if total <= 0 or available <= 0:
        return requested
    reserve = max(_MEMORY_RESERVE_MIN_BYTES, int(total * 0.05))
    usable = available - memory_headroom_bytes(total) - reserve
    floor = int(total * 0.05)
    if usable < floor:
        usable = floor
    return min(requested, usable / total)


def analyze_model_directory(
    path: Path,
    *,
    gpu_memory_utilization: float | None = None,
) -> CompatibilityResult:
    try:
        config = json.loads((path / "config.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise CompatibilityError(f"cannot read model config.json: {error}") from error

    architectures = config.get("architectures") or []
    architecture = architectures[0] if architectures else config.get("model_type", "unknown")
    model_type = str(config.get("model_type", "")).lower()
    clearly_unsupported = any(
        keyword in str(architecture).lower()
        for keyword in ("diffusion", "classification", "segmentation", "detection")
    )
    if clearly_unsupported:
        raise CompatibilityError(f"architecture {architecture} is not a vLLM model")

    confidence = (
        "verified-architecture"
        if architecture in KNOWN_VLLM_ARCHITECTURES
        else "experimental-architecture"
    )
    weight_files = [*path.glob("*.safetensors"), *path.glob("*.bin")]
    weight_bytes = sum(file.stat().st_size for file in weight_files if file.is_file())
    if weight_bytes <= 0:
        raise CompatibilityError("no supported model weight files were found")

    quantization_config = config.get("quantization_config") or {}
    quantization = quantization_config.get("quant_method")
    estimated_peak = int(weight_bytes * 1.35) + (2 * 1024**3)
    memory = psutil.virtual_memory()
    available = int(getattr(memory, "available", 0) or 0)
    total = int(getattr(memory, "total", 0) or 0)
    reserve = max(_MEMORY_RESERVE_MIN_BYTES, int(total * 0.05))
    resolved_utilization: float | None = None
    declared_budget = 0
    if gpu_memory_utilization and gpu_memory_utilization > 0:
        resolved_utilization = clamp_gpu_memory_utilization(
            gpu_memory_utilization, memory=memory
        )
        declared_budget = int(total * resolved_utilization)
    # The weights themselves must fit: that is a hard failure. A high declared
    # ``gpu_memory_utilization`` is *not* fatal, because it is clamped at launch
    # time (see clamp_gpu_memory_utilization), so the 0.9 default still deploys.
    if estimated_peak + reserve > available:
        raise CompatibilityError(
            "estimated model peak memory exceeds available unified memory: "
            f"required={estimated_peak} reserve={reserve} available={available}"
        )
    return CompatibilityResult(
        architecture=str(architecture or model_type or "unknown"),
        weight_bytes=weight_bytes,
        estimated_peak_bytes=max(estimated_peak, declared_budget),
        available_memory_bytes=available,
        confidence=confidence,
        quantization=str(quantization) if quantization else None,
        gpu_memory_utilization=resolved_utilization,
    )
