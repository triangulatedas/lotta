#!/bin/bash
# Cleanly (re)start the Lotta backend.
#
# Two pitfalls this script exists to avoid:
# - killing uvicorn does not always take down its vLLM EngineCore child,
#   which then sits holding ~10 GB of VRAM and blocks the next start
# - inline `pkill -f "uvicorn main:app" ... && uvicorn main:app` kills its
#   own shell (the pattern matches the shell's argv); from a script file
#   the patterns are not in argv, so this is safe
cd "$(dirname "$0")"

pkill -f "uvicorn main:app" 2>/dev/null
sleep 3
pkill -9 -f "VLLM::EngineCore" 2>/dev/null
sleep 2

# Pin to the RTX 3090 by UUID. CUDA's default order puts the fastest card first,
# which here is the 16 GB RTX 5080 - too small for the model. Override with
# LOTTA_GPU (index or UUID from `nvidia-smi -L`).
export CUDA_DEVICE_ORDER=PCI_BUS_ID
export CUDA_VISIBLE_DEVICES="${LOTTA_GPU:-GPU-36fea02e-911d-4bb6-56bf-2bb6141473b0}"

# Listen on all interfaces: the LAN address comes from DHCP and can change.
exec .venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000
