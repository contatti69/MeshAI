"""Profili di piattaforma: classificazione e stime tok/s dichiarate."""

from __future__ import annotations

from meshai.platform_profile import (
    PLATFORM_CLASSES,
    classify,
    class_label,
    disk_usage,
    estimate_tok_s,
    params_b_from_bytes,
    platform_classes,
    quant_bits,
    recommend,
    representative_profile,
    usable_memory_gb,
)


def _pc_1060():
    return classify(
        cpu_model="Intel(R) Core(TM) i7-3770K CPU @ 3.50GHz",
        cpu_cores=4,
        ram_gb=30.9,
        gpus=[{
            "vendor": "nvidia",
            "name": "NVIDIA GeForce GTX 1060 6GB",
            "vram_total_gb": 6.0,
            "device": "cuda:0",
        }],
        os_name="windows",
        arch="x86_64",
    )


def test_quant_e_parametri():
    assert quant_bits("Q4_K_M") == 4.85
    assert quant_bits("q8_0") == 8.5
    assert quant_bits(None) == 4.85
    # ~2 GB a Q4_K_M = ~3.3B parametri (stima dichiarata)
    params = params_b_from_bytes(2_020_000_000, "Q4_K_M")
    assert params and 3.0 <= params <= 3.5
    assert params_b_from_bytes(None, "Q4_K_M") is None


def test_quant_iq_e_profilo_igpu():
    # le IQ non sono varianti delle Q: IQ3_XS non vale come Q3
    assert quant_bits("IQ1_S") == 1.75
    assert quant_bits("IQ2_XS") == 2.4
    assert quant_bits("IQ3_XXS") == 3.4
    assert quant_bits("IQ4_XS") == 4.25
    assert quant_bits("Q2_K_XL") == 2.6
    # il profilo rappresentativo iGPU non deve ricadere su "solo CPU"
    igpu = representative_profile("igpu")
    assert igpu.class_id == "igpu"
    assert igpu.vram_gb and igpu.vram_gb > 0


def test_classifica_gtx_1060():
    profile = _pc_1060()
    assert profile.class_id == "gpu_entry"
    assert profile.kind == "gpu"
    assert profile.bandwidth_gbs == 192.0
    assert profile.vram_gb == 6.0
    assert profile.ram_gb == 30.9
    assert profile.public()["class_id"] == "gpu_entry"


def test_classifica_solo_cpu_e_arm():
    cpu = classify(cpu_model="Intel(R) Xeon(R) E5-2670", cpu_cores=8, ram_gb=32, gpus=[])
    assert cpu.class_id == "cpu_only"
    arm = classify(cpu_model="", cpu_cores=4, ram_gb=4, gpus=[], arch="arm64")
    assert arm.class_id == "arm_box"
    assert arm.bandwidth_gbs == 10.0


def test_stima_tok_s_gtx_1060():
    profile = _pc_1060()
    estimate = estimate_tok_s(2_020_000_000, "Q4_K_M", profile)
    assert estimate["source"] == "estimate"
    assert estimate["fits_vram"] is True
    # misura reale di riferimento: ~45 tok/s per un 3B Q4 su GTX 1060
    assert 30 <= estimate["tok_s"] <= 80
    # 13B Q4 (~8 GB) non entra in 6 GB: stima più bassa e fits_vram false
    big = estimate_tok_s(8_000_000_000, "Q4_K_M", profile)
    assert big["fits_vram"] is False
    assert big["tok_s"] < estimate["tok_s"]


def test_stima_solo_cpu():
    profile = representative_profile("cpu_only")
    estimate = estimate_tok_s(2_000_000_000, "Q4_K_M", profile)
    assert estimate["tok_s"] is not None
    assert 2 <= estimate["tok_s"] <= 12


def test_suggerimenti_ordinati_per_tok_s():
    profile = _pc_1060()
    models = [
        {"id": "big", "bytes": 8_000_000_000, "quant": "Q4_K_M"},
        {"id": "small", "bytes": 2_000_000_000, "quant": "Q4_K_M"},
        {"id": "mid", "bytes": 4_900_000_000, "quant": "Q4_K_M"},
    ]
    result = recommend(models, profile, limit=3)
    assert [item["id"] for item in result] == ["small", "mid", "big"]
    assert result[0]["recommended"] is True
    assert result[-1]["recommended"] is False


def test_suggerimenti_scartano_i_modellini():
    profile = _pc_1060()
    models = [
        {"id": "tiny", "bytes": 400_000_000, "quant": "Q2_K"},
        {"id": "ok", "bytes": 2_000_000_000, "quant": "Q4_K_M"},
    ]
    result = recommend(models, profile, limit=2)
    by_id = {item["id"]: item for item in result}
    assert by_id["ok"]["recommended"] is True
    assert by_id["tiny"]["recommended"] is False
    assert "piccolo" in by_id["tiny"]["reason"]


def test_utilita_catalogo():
    assert len(PLATFORM_CLASSES) == 7
    classes = platform_classes("it")
    assert {item["id"] for item in classes} == {item["id"] for item in PLATFORM_CLASSES}
    assert class_label("gpu_mid", "en") == "Mid GPU (8-16 GB VRAM)"
    assert usable_memory_gb(_pc_1060()) > 0
    assert disk_usage() is not None
