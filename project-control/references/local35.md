# RC35 local inference and compact read-only work

Optional local inference uses Qwen2.5 0.5B Instruct Q4_K_M with llama.cpp b13358 on CPU. It starts a local process without a server, port, Ollama or system service. Check the pinned SHA-256 values in scripts/local35.json. Missing files trigger keyword fallback.

## Retrieval

Follow [Current session](current.md) and retain per-round approval. For RC34 verify snapshot and inherit in a separate directory. Never overwrite the old database or reuse signatures. Replace the example path with an initialized project.

~~~powershell
.\control.ps1 --root D:\demo digest "*" --query "pagination totals"
.\control.ps1 --root D:\demo digest orders --query "pagination totals" --model gguf
.\control.ps1 --root D:\demo digest "*" --query "pagination totals" --model off
~~~

Filter by project, module and merged notes. Avoid inference when there is no query, no match, one candidate, a unique best match or an unchanged cursor. For ties, send the query and up to eight sanitized notes to the local process. Output is restricted to one option letter. Explicit gguf helps diagnose multiple candidates. Exact file IDs, text and term coverage take precedence. The model cannot establish facts or decide risk, acceptance or preferences. off disables inference. Engine values are gguf, tf-idf and tf-idf-fallback. localUsage.protected indicates an exact match overrode the model. Cold starts take seconds. Avoid polling.

## Legacy read-only transport

Earlier builds accepted transport=readonly and compactWorker=true for isolated text candidates. Review after prepare and sign the full round. RC37 temporarily restricted the tool catalog for this path, retaining accounting, isolation and external acceptance. It did not persist host configuration or change native agents. Verify actual isolation and receipts. Resolve planning-only instructions that conflict with writes before signing. Trial permission does not authorize production automation. Follow the current version's transport restrictions.

## Optional files

Keep RC35-local beside the distribution. Download [the Qwen weights](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/main) as RC35-local/qwen.gguf using qwen2.5-0.5b-instruct-q4_k_m.gguf. Extract [llama-b13358-bin-win-cpu-x64.zip](https://github.com/ggml-org/llama.cpp/releases/tag/b13358) to RC35-local/bin. Archive SHA-256 is ac4bc027dd63c53e43baf0f9eedaeeedafc0e4abe71e482c0443bbc22fc500c6. Binaries are excluded. No changes to personal Codex configuration are required.
