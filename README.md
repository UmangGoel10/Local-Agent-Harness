# 🦙 Local Agent Harness

*A tiny coding helper that lives on your laptop.* No cloud, no API keys, no dependencies.
Just Python's standard library, a local model in [Ollama](https://ollama.com), and a test suite to keep everyone honest.

Built for 7B–14B models on an M3 Pro with 18 GB of RAM.

## 🔁 How it works

```
🧪 run tests → 🔍 find the right files → ✏️ edit → 🧪 test again → 🔁 retry (up to 3×)
```

- **Small prompts.** Every token is re-read on every call, so prompts stay short.
- **Repo map.** A ranked outline of files and functions, so the model looks in the right place.
- **SEARCH/REPLACE edits.** The model writes small edit blocks, and the harness applies them carefully.
- **Undo.** Each run keeps backups in `.harness/runs/<id>/`, so nothing is lost.

## 🚀 Quick start

```bash
ollama serve &                      # start the model server
ollama pull qwen2.5-coder:7b        # or :14b if you have the RAM

python3 -m venv .venv && source .venv/bin/activate
pip install pytest
pytest                              # run the harness's own tests

python -m harness.evalrun --model qwen2.5-coder:7b --label my-run
```

The eval gives the model 14 small tasks (bugs and features) in `minishop`, a small shop app in `evals/fixture/`.
A task only counts as solved if the full test suite passes **and** no test file was touched. 🙅

## 🧠 Models & context

| Model | Max context | Harness uses |
|---|---|---|
| `qwen2.5-coder:7b` | 32K | 16K |
| `qwen2.5-coder:14b` | 32K | 16K |
| `qwen3.5:9b` | 256K | 16K |

16K leaves room for the model and its memory (KV cache) in 18 GB.
Change it with `--ctx`.

## 🗂️ What's inside

```
harness/   pipeline · edits · repomap · prompts · llm · runner · journal · telemetry · evalrun
evals/     minishop fixture + task definitions
tests/     tests for the harness itself
results/   eval summaries (raw logs are git-ignored)
```

## 🚧 Status

Early days. In the latest runs, the model found the right file every time.
Turning that into passing fixes is what we're working on now. 🌱
