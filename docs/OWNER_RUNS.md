# Holdout-Läufe (nur vom Eigentümer der Holdout-Daten auszuführen)

Die Holdout-Dateien liegen außerhalb des Repos und werden von Agenten nie geöffnet. Der Eigentümer misst sie mit einem eigenen
Skript, das ebenfalls außerhalb des Repos liegt. Die Berichte nennen nur Summen (keine Fragetexte, keine Antworten).

## Serverbedingungen

Alle Läufe über einen eigenen Ollama-Server auf Port 11435; die Ollama-App bleibt unberührt und teilt nur den Modellspeicher.

```bash
OLLAMA_HOST=127.0.0.1:11435 OLLAMA_NUM_PARALLEL=1 LLAMA_ARG_CACHE_RAM=0 ollama serve
```

`LLAMA_ARG_CACHE_RAM=0` schaltet den Prompt-Cache des Servers ab: Mit ihm kann derselbe Prompt zwei verschiedene Ausgaben
liefern, je nachdem, ob er aus dem Cache kommt (gemessen 2026-12-13, comp_2 D2-34). Ohne die Variable gelten die
Bedingungen der Messungen vor dem 2026-12-13.

Der Berichtskopf muss das eingestellte Modell mit Digest und `OLLAMA_NUM_PARALLEL 1` zeigen; fehlt ein Modell, bricht der Lauf
vor der ersten Frage ab.
