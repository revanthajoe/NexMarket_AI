"""
ai/quantization.py
──────────────────
Builds BitsAndBytes 4-bit NF4 quantization configs for transformer models.

Rules:
  • Always NF4 + double-quant
  • Compute dtype fp16
  • Only available on CUDA; returns None on CPU/MPS (load in full precision)
  • SDXL is NEVER quantized (diffusion pipeline, fp16 only)
"""
from __future__ import annotations

import logging
from typing import Optional

import torch

logger = logging.getLogger(__name__)


def get_bnb_4bit_config(compute_dtype: Optional[torch.dtype] = None):
    """
    Return a BitsAndBytesConfig for 4-bit NF4 quantization.
    Returns None if bitsandbytes is unavailable or device is not CUDA.
    `compute_dtype` defaults to fp16; Qwen-VL passes bfloat16 (fp16 overflows in its vision tower).
    """
    compute_dtype = compute_dtype or torch.float16
    try:
        from transformers import BitsAndBytesConfig
        from ai.device_manager import device_manager

        if not device_manager.supports_4bit:
            logger.warning("bnb_4bit_unavailable — device=%s; loading full precision", device_manager.device)
            return None

        config = BitsAndBytesConfig(
            load_in_4bit              = True,
            bnb_4bit_quant_type       = "nf4",
            bnb_4bit_compute_dtype    = compute_dtype,
            bnb_4bit_use_double_quant = True,
        )
        logger.debug("bnb_4bit_config_created quant=nf4 compute=%s double_quant=True", compute_dtype)
        return config

    except ImportError:
        logger.warning("bitsandbytes_not_installed — falling back to full precision")
        return None
    except Exception as exc:
        logger.error("bnb_config_error: %s", exc)
        return None
