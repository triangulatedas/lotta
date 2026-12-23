# Lotta — German Tutor App

A local, single-user German conversation tutor. You speak German (push-to-talk);
Lotta replies in German, corrects severe errors vocally ("Oh, du meinst: …") and
minor errors as inline highlighted notes. See `SPEC.md` for the full specification.

## Requirements

- Linux with an NVIDIA GPU + driver ≥ 550 (`nvidia-smi` to verify)
- Node **20.19+ / 22.12+** (Vite requirement). The system Node may be older;
  use [`nvm`](https://github.com/nvm-sh/nvm) (`nvm install 22`) — `start.sh`
  loads it automatically, and `frontend/.nvmrc` pins the version.
- Chrome/Chromium (Web Speech API STT) with an internet connection
  (Google servers do the speech recognition — accepted for v1)
- `uv` (used to provide Python 3.12; 3.14 also works)

## Current host: Threadripper + RTX 3090 (24 GB) + RTX 5080 (16 GB)

The model runs on the 3090 alone (`backend/restart.sh` pins it by UUID; override
with `LOTTA_GPU`); the 5080 drives the desktop.

The default model is **Gemma-4-31B**, Google's own 4-bit QAT checkpoint
`google/gemma-4-31B-it-qat-w4a16-ct` (~22 GB download, not gated). It catches
noticeably more German mistakes than Gemma-3-27B, at about 1 s more per reply.

It only just fits: weights take ~19.8 GB, so `backend/llm.py` caps the context
at **2816** tokens and sets the KV cache size explicitly (`LOTTA_KV_GIB=2.45`).
About 0.9 GB stays free, so run nothing else on the 3090. Long conversations
drop their oldest turns to stay within the context. If engine init fails with a
KV cache or out-of-memory error, go back to Gemma 3:

```bash
LOTTA_MODEL="gaunernst/gemma-3-27b-it-int4-awq" ./backend/restart.sh
```

## Swapping the model

The model is pure configuration — prompts use the model's own chat template,
so any instruct model works (the photo feature needs a multimodal one).

`LOTTA_MODEL` (HF repo id), `LOTTA_MAX_LEN` (context cap, default 4096 for other
models), `LOTTA_KV_GIB` (KV cache size) and `LOTTA_GPU_UTIL` (memory fraction,
used when `LOTTA_KV_GIB` is unset) are read by `backend/llm.py`. First run of a
new model downloads its weights. The frontend expects the backend on the same
host that serves the page, port 8000 (`BASE` in `frontend/src/api.js`).

## Setup

```bash
cd backend
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

Frontend (with Node 20.19+/22.12+ active — e.g. `nvm use`):

```bash
cd frontend
npm install
```

## Run (two terminals)

```bash
# Terminal 1 — backend (single worker, NO --reload: reload would double-load the model)
./backend/restart.sh   # also cleans up any lingering vLLM process holding VRAM

# Terminal 2 — frontend
cd frontend && npm run dev
```

Open http://localhost:5173 in Chrome. The UI shows "Modell lädt …" and polls
`/health` until vLLM finishes loading (~30–60 s; first ever run also downloads
~15 GB of weights), then Lotta greets you and asks for a topic.

## Quick backend check

```bash
curl http://localhost:8000/health
curl -X POST http://localhost:8000/session/start
curl -X POST http://localhost:8000/session/respond \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"<ID from start>","user_text":"Das smecker godt"}'
```
