"""vLLM AsyncLLMEngine wrapper.

Host: Threadripper rig, RTX 3090 (24 GB) for the model, RTX 5080 for the
desktop. The model is pure configuration - see below.
"""

import asyncio
import os
import uuid

# This host has only the NVIDIA driver, no CUDA toolkit — flashinfer's
# sampler JIT-compiles with nvcc and crashes the engine without it. The
# torch-native sampler needs no compilation. Must be set before the vLLM
# EngineCore process spawns (it inherits our environment).
os.environ.setdefault("VLLM_USE_FLASHINFER_SAMPLER", "0")
# Less fragmentation: the default model leaves only a few hundred MB free.
os.environ.setdefault("PYTORCH_ALLOC_CONF", "expandable_segments:True")

# Overridable per-host without code changes, e.g. to go back to Gemma 3:
#   LOTTA_MODEL="gaunernst/gemma-3-27b-it-int4-awq" ./restart.sh
#
# Gemma-4-31B (Google's own 4-bit QAT checkpoint) only just fits: ~19.8 GB of
# the 3090's 24 GB is weights. vLLM's automatic sizing keeps a further 1 GB
# safety margin that leaves too little for a conversation, so the KV cache is
# set explicitly, for exactly one 2816-token request. That covers the prompt
# (~1400 tokens), 10 history turns and a 500-token reply; main.py drops the
# oldest turns if a conversation runs longer. The 3090 must run nothing else.
DEFAULT_MODEL = "google/gemma-4-31B-it-qat-w4a16-ct"
MODEL = os.environ.get("LOTTA_MODEL", DEFAULT_MODEL)
_is_default = MODEL == DEFAULT_MODEL
MAX_MODEL_LEN = int(os.environ.get("LOTTA_MAX_LEN", "2816" if _is_default else "4096"))
KV_GIB = os.environ.get("LOTTA_KV_GIB", "2.45" if _is_default else "")
# Only used when KV_GIB is empty. Unset: vLLM uses all free memory, less margin.
GPU_UTIL = os.environ.get("LOTTA_GPU_UTIL")
MAX_REPLY_TOKENS = 500
# Upper bound for one photo plus chat-template tokens.
IMAGE_TOKENS = 320

# One photo per turn. Gemma 4 also accepts video, for which vLLM would reserve
# memory at startup; Gemma 3 rejects the "video" key, so only send it for 4.
MM_LIMITS = {"image": 1, "video": 0} if "gemma-4" in MODEL.lower() else {"image": 1}

# Guided decoding (xgrammar) constrains generation to this schema — the
# model *cannot* emit prose, markdown fences, or malformed JSON. The parse
# fallback chain in parsing.py remains as belt-and-braces (e.g. truncation
# at max_tokens can still cut a string short).
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "severity": {"type": "string", "enum": ["severe", "minor", "none"]},
        "corrected": {"type": ["string", "null"]},
        "errors": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "wrong": {"type": "string"},
                    "right": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["wrong", "right", "note"],
            },
        },
        "spoken_correction": {"type": ["string", "null"]},
        "reply": {"type": "string"},
    },
    "required": ["severity", "corrected", "errors", "spoken_correction", "reply"],
}

_engine = None
_tokenizer = None
_load_error: str | None = None


def is_loaded() -> bool:
    return _engine is not None


def load_error() -> str | None:
    return _load_error


def _build_engine():
    from transformers import AutoTokenizer
    from vllm import AsyncEngineArgs
    from vllm.engine.async_llm_engine import AsyncLLMEngine

    args = AsyncEngineArgs(
        model=MODEL,
        gpu_memory_utilization=float(GPU_UTIL) if GPU_UTIL else None,
        kv_cache_memory_bytes=int(float(KV_GIB) * 2**30) if KV_GIB else None,
        max_model_len=MAX_MODEL_LEN,
        # Single-user app: few slots and small prefill chunks keep the working
        # memory on top of weights + KV cache low.
        max_num_seqs=2,
        max_num_batched_tokens=1024,
        # The vision tower is already loaded; allow one image per turn so
        # the /session/vision path can attach a photo. Bounding this to 1 also
        # caps vLLM's startup memory-profiling run (which sizes for a dummy
        # max-image) to a single image — important on the 24 GB card.
        limit_mm_per_prompt=MM_LIMITS,
        # vLLM would pick FlashInfer here, which JIT-compiles with nvcc (not on
        # this host, see top of file). Triton needs no compiler and supports
        # Gemma's bidirectional attention over image tokens.
        attention_backend="TRITON_ATTN",
    )
    # The tokenizer's chat template formats prompts correctly for whatever
    # model is configured ([INST] for Mistral, ChatML for Qwen, ...)
    tokenizer = AutoTokenizer.from_pretrained(MODEL)
    return AsyncLLMEngine.from_engine_args(args), tokenizer


async def init_engine() -> None:
    """Load the model and run a warmup generation (first generation after
    load is slow due to CUDA graph capture; the warmup keeps real turns
    inside the latency budget)."""
    global _engine, _tokenizer, _load_error
    try:
        _engine, _tokenizer = await asyncio.get_running_loop().run_in_executor(
            None, _build_engine
        )
        await generate("Sag hallo.", max_tokens=8, structured=False)
        print("[llm] engine loaded and warmed up", flush=True)
    except Exception as e:  # surfaced via /health, server stays up
        _load_error = f"{type(e).__name__}: {e}"
        print(f"[llm] engine load failed: {_load_error}", flush=True)


def fits(content: str, image: bool = False) -> bool:
    """Whether this prompt leaves room for a full reply in the context."""
    used = len(_tokenizer(content).input_ids) + 32 + (IMAGE_TOKENS if image else 0)
    return used + MAX_REPLY_TOKENS <= MAX_MODEL_LEN


async def generate(
    content: str, max_tokens: int = MAX_REPLY_TOKENS, structured: bool = True, image=None
) -> str:
    from vllm import SamplingParams
    from vllm.sampling_params import StructuredOutputsParams

    if _engine is None:
        raise RuntimeError("engine not loaded")

    # The model's own chat template formats the turn and places the image
    # placeholder, so this works for whatever multimodal model is configured
    # (vLLM expands the placeholder into image tokens). Thinking is off: it
    # would add seconds of latency to a spoken reply.
    message = content
    if image is not None:
        message = [{"type": "image"}, {"type": "text", "text": content}]
    text = _tokenizer.apply_chat_template(
        [{"role": "user", "content": message}],
        tokenize=False,
        add_generation_prompt=True,
        enable_thinking=False,
    )
    # The template already emits BOS and vLLM's tokenization adds another.
    bos = _tokenizer.bos_token
    if bos and _tokenizer("").input_ids[:1] == [_tokenizer.bos_token_id]:
        text = text.removeprefix(bos)
    prompt = {"prompt": text}
    if image is not None:
        prompt["multi_modal_data"] = {"image": image}

    params = SamplingParams(
        max_tokens=max_tokens,
        temperature=0.4,
        structured_outputs=StructuredOutputsParams(json=RESPONSE_SCHEMA) if structured else None,
    )
    final = None
    async for output in _engine.generate(prompt, params, request_id=str(uuid.uuid4())):
        final = output
    return final.outputs[0].text if final and final.outputs else ""
