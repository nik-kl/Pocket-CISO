# Holdout-Läufe (nur vom Eigentümer der Holdout-Daten auszuführen)

Die Holdout-Dateien liegen außerhalb des Repos und werden von Agenten nie geöffnet. Die Berichte nennen nur Summen
(keine Fragetexte, keine Antworten). Alle Läufe über einen eigenen Ollama-Server auf Port 11435; die Ollama-App bleibt
unberührt und teilt nur den Modellspeicher.

## 1. Server starten (Terminal 1)

```bash
OLLAMA_HOST=127.0.0.1:11435 OLLAMA_NUM_PARALLEL=1 LLAMA_ARG_CACHE_RAM=0 ollama serve
```

`LLAMA_ARG_CACHE_RAM=0` schaltet den Prompt-Cache des Servers ab: Mit ihm kann derselbe Prompt zwei verschiedene Ausgaben
liefern, je nachdem, ob er aus dem Cache kommt (gemessen 2026-12-13, comp_2 D2-34). Ohne die Variable gelten die
Bedingungen der Messungen vor dem 2026-12-13.

## 2. Läufe (Terminal 2)

```bash
cd ~/Downloads/Pocket-CISO
export OLLAMA_BASE_URL=http://127.0.0.1:11435 EMBED_BASE_URL=http://127.0.0.1:11435
H=~/Documents/pocket-ciso-holdout
PY=engine/.venv/bin/python

# 30B (Standard)
caffeinate -i $PY eval/eval.py --label v3-h50-30b  --modes ollama --passes 2 --holdout $H/eval_holdout.jsonl
caffeinate -i $PY eval/eval.py --label v3-chem-30b --modes ollama --passes 2 --corpus $H/chemalp/docs --holdout $H/chemalp/eval_corpus_holdout.jsonl
caffeinate -i $PY eval/eval.py --label v3-parn-30b --modes ollama --passes 2 --corpus $H/comp_3_parndorf/docs --holdout $H/comp_3_parndorf/questions.jsonl

# 7B (Ausweichprofil)
export LLM_MODEL=qwen2.5:7b
caffeinate -i $PY eval/eval.py --label v3-h50-7b  --modes ollama --passes 2 --holdout $H/eval_holdout.jsonl
caffeinate -i $PY eval/eval.py --label v3-chem-7b --modes ollama --passes 2 --corpus $H/chemalp/docs --holdout $H/chemalp/eval_corpus_holdout.jsonl
caffeinate -i $PY eval/eval.py --label v3-parn-7b --modes ollama --passes 2 --corpus $H/comp_3_parndorf/docs --holdout $H/comp_3_parndorf/questions.jsonl
unset LLM_MODEL
```

Ergebnisse: `/tmp/pocket-ciso-rag/results/holdout-<label>/summary.md` (H50) und `holdout-corpus-<label>/summary.md`
(eigene Korpora). Der Berichtskopf muss das eingestellte Modell mit Digest und `OLLAMA_NUM_PARALLEL 1` zeigen; fehlt ein
Modell, bricht der Lauf vor der ersten Frage ab. `doc_roles.json` und `forbidden_markers.txt` werden aus dem Elternordner
von `--corpus` gelesen.

## 3. Gepaarter Vergleich gegen v2 (optional)

```bash
git worktree add --detach /tmp/pocket-ciso-v2 e9a454b && cp eval/eval.py /tmp/pocket-ciso-v2/eval/eval.py
(cd /tmp/pocket-ciso-v2 && caffeinate -i ~/Downloads/Pocket-CISO/$PY eval/eval.py --label v2-h50-30b --modes ollama --passes 2 --holdout $H/eval_holdout.jsonl)
$PY eval/eval.py --compare holdout-v2-h50-30b holdout-v3-h50-30b --modes ollama   # bei Holdout-Läufen nur Anzahlen, keine Frage-IDs
git worktree remove --force /tmp/pocket-ciso-v2
```

Die anderen Läufe entsprechend (gleiche Argumente, Label `v2-…`).

## 4. Server beenden

`Ctrl-C` in Terminal 1, oder:

```bash
kill "$(lsof -ti tcp:11435 -sTCP:LISTEN)"
```
