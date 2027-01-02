# Pocket CISO – Betriebsanleitung

Kurzfassung für den Betrieb auf einem eigenen Rechner (Zielgerät: Mac Mini). Entwicklerdetails stehen in
[AGENT_INDEX.md](./AGENT_INDEX.md), der Aufbau in [ARCHITECTURE_OVERVIEW.md](./ARCHITECTURE_OVERVIEW.md), die Holdout-Läufe in
[OWNER_RUNS.md](./OWNER_RUNS.md).

## 1. Installation

```bash
npm run setup       # Pakete, Build und eine .env mit zufälligen Geheimnissen; auch nach jeder Aktualisierung, dann vorher stoppen
```

Voraussetzung: Node.js 20.9 und Python 3.12 oder neuer. Eine vorhandene `.env` bleibt unverändert. Das Secret darin getrennt verwahren (Abschnitt 8).

Ollama installieren und die Modelle laden:

```bash
ollama pull qwen3:30b-a3b-instruct-2507-q4_K_M
ollama pull bge-m3
ollama pull qwen2.5:7b      # nur für das Ausweichprofil LLM_MODEL=qwen2.5:7b
```

## 2. Modelle und Digests

| Modell | Zweck | Digest (`ollama list`) | Größe |
|---|---|---|---|
| `qwen3:30b-a3b-instruct-2507-q4_K_M` | Antwort- und Prüfmodell (Standard) | `19e422b02313` | 18 GB |
| `qwen2.5:7b` | Ausweichprofil | `845dbda0ea48` | 4,7 GB |
| `bge-m3` | Einbettungen | `790764642607` | 1,2 GB |

Alle Messwerte in `docs/AGENT_INDEX.md` gelten für diese Digests. Weicht ein Digest ab, ist das eine neue Basislinie:
vor dem Betrieb neu messen (`eval/eval.py`, der Berichtskopf nennt Modell und Digest).

## 3. Ollama: eine Anfrage gleichzeitig, kein Prompt-Cache

Zwei Einstellungen des Ollama-Servers sind Voraussetzung für reproduzierbare Antworten:

- `OLLAMA_NUM_PARALLEL=1`: genau eine Anfrage gleichzeitig.
- `LLAMA_ARG_CACHE_RAM=0`: kein Prompt-Cache im Arbeitsspeicher. Mit Cache kann dieselbe Frage zwei verschiedene
  Antworten bekommen, je nachdem, ob der Prompt aus dem Cache kommt (gemessen 2026-12-13: 1 von 40 Fragen).
  Kosten an Latenz (MacBook M3 Pro, p50/p95): 30B comp_1 4,0/6,7 → 4,9/7,7 s, comp_2 4,1/6,8 → 4,6/7,3 s;
  7B comp_2 3,1/7,6 → 6,1/10,0 s. Die Antworten blieben sonst je Frage gleich.
- Determinismus-Test (14.12.2026, 30B, beide Einstellungen gesetzt, eigener Server): 20 Fragen (je 10 aus comp_2 und
  comp_1; 10 Antworten, 6 Fundstellen-Listen, 4 Ablehnungen; Rollen L1–L3) dreimal in gleicher und einmal in umgekehrter
  Reihenfolge, jeder Durchgang in einem neuen Prozess. Antworttext, Textbausteine, Quellen und Zitate waren in allen vier
  Durchgängen bytegleich. Nicht geprüft: die Ollama-App statt des eigenen Servers, 7B, gleichzeitige Anfragen.
- Ab welcher Version: Die Variable wirkt nur, wenn Ollama das Modell über den mitgelieferten `llama-server` startet
  (Serverlog: `using llama-server for model`); `llama-server` liest alle `LLAMA_ARG_*`-Variablen. Geprüft mit
  Ollama 0.40.21 (llama-server-Build 59b716523), ältere Versionen nicht. Nachweis nach jedem Ollama-Update über das
  Serverlog: `prompt cache is disabled` statt `prompt cache is enabled, size limit: 8192 MiB`.

So setzen:

- Ollama als Dienst im Terminal: `OLLAMA_NUM_PARALLEL=1 LLAMA_ARG_CACHE_RAM=0 ollama serve` (so gemessen).
- Ollama als App (Mac): `launchctl setenv OLLAMA_NUM_PARALLEL 1` und `launchctl setenv LLAMA_ARG_CACHE_RAM 0`, danach
  die App beenden und neu starten. Die Werte gelten bis zum nächsten Neustart des Rechners. Mit der App ist
  `LLAMA_ARG_CACHE_RAM` nicht gemessen: nach dem Start muss in `~/.ollama/logs/server.log` beim ersten Laden eines
  Modells die Zeile `prompt cache is disabled` stehen
  (`grep -E 'prompt cache is (dis|en)abled' ~/.ollama/logs/server.log | tail -1`).
- Mac Mini (Dauerbetrieb): dieselben zwei Werte bei jedem Anmelden setzen, z. B. als LaunchAgent
  `~/Library/LaunchAgents/local.ollama-env.plist` mit `ProgramArguments`
  `/bin/sh -c "launchctl setenv OLLAMA_NUM_PARALLEL 1; launchctl setenv LLAMA_ARG_CACHE_RAM 0"` und
  `RunAtLoad` = true; die Ollama-App danach starten (Anmeldeobjekt). Alternativ `ollama serve` als LaunchAgent mit
  beiden Werten unter `EnvironmentVariables`. Danach die Logzeile oben prüfen.
- Prüfen: `ps eww -o command= -p "$(lsof -ti tcp:11434 -sTCP:LISTEN | head -1)" | tr ' ' '\n' | grep -E 'OLLAMA_NUM_PARALLEL|LLAMA_ARG'`.
  Der Kopf jedes Eval-Berichts zeigt `OLLAMA_NUM_PARALLEL` des Servers und warnt, wenn der Wert nicht 1 ist.

## 4. GPU-Speichergrenze (macOS)

macOS gibt der GPU standardmäßig nur einen Teil des Arbeitsspeichers. Das 30B-Modell braucht mit `bge-m3` rund 19 GB.
Reicht die Grenze nicht, rechnet Ollama teilweise auf der CPU (`ollama ps` zeigt dann nicht `100% GPU`) und wird langsam.

```bash
sysctl iogpu.wired_limit_mb                 # 0 = Systemstandard
sudo sysctl iogpu.wired_limit_mb=26000      # Beispiel für einen Rechner mit 32 GB: 26 GB für die GPU
```

Der Wert wird bei jedem Neustart zurückgesetzt und muss dann neu gesetzt werden. Vor der Inbetriebnahme einmal
`engine/.venv/bin/python eval/bench_hw.py` laufen lassen: Die Tabelle zeigt Prefill- und Generierungszeit, Tokens/s und den
geladenen Speicher je Modell.

Vergleichswerte vom Entwicklungsrechner (MacBook M3 Pro, 36 GB, am Netzteil, Grenze 0, 2026-12-13), Prompt mit rund
1430 Tokens: 30B Prefill 2,8 s, 49 Tokens/s, 18,9 GB geladen (vollständig auf der GPU); 7B Prefill 4,8 s, 29 Tokens/s,
4,8 GB geladen.

## 5. Anderer LLM-Server (OpenAI-kompatibel), eigener Einbettungsserver

- `LLM_API=openai` und `OLLAMA_BASE_URL=http://127.0.0.1:1234/v1` für LM Studio, vLLM oder llama.cpp. Das JSON-Schema der
  Antwort wird als `response_format` gesendet; lehnt der Server das ab, steht einmal eine Warnung im Log und der Aufruf
  läuft ohne Schema weiter.
- `EMBED_BASE_URL` (Standard: `OLLAMA_BASE_URL`) für Einbettungen von einem anderen Server. Ein Wechsel des
  Einbettungsmodells baut `data/vectors.json` neu auf.

## 6. Start

```bash
npm run serve    # Engine und Gateway zusammen, Werte aus .env, Produktionsmodus
```

Danach steht im Terminal, unter welcher Adresse das System läuft und ob das Sprachmodell da ist. Strg-C beendet beide Prozesse.
Mit Ollama lädt die Engine das Sprachmodell nach dem Start im Hintergrund, damit nicht die erste Frage darauf wartet. Bis es geladen ist, kann
eine Frage nur Fundstellen zeigen. Der Speicher ist dadurch schon ab dem Start belegt; nach 30 Minuten ohne Frage (`LLM_KEEP_ALIVE`) gibt
Ollama ihn frei, und die nächste Frage lädt das Modell neu.
Endet einer von selbst, wird auch der andere gestoppt. Ist ein Port belegt, startet nichts; andere Ports setzen `PORT` (Gateway,
Standard 3000) und `ENGINE_PORT` (Engine, Standard 8000) in der `.env`. Eine andere Datei als `.env`: `POCKET_CISO_ENV_FILE`.

Einzeln, z. B. zur Fehlersuche, in beiden Terminals zuerst `set -a; source .env; set +a; export POCKET_CISO_ENV=production`, dann
`npm run engine` und `npm run start`.

**Der erste Tag:**

1. `npm run accounts -- add ciso@firma.at L3` und dasselbe mit `L2` für die IT, während das System läuft. Das ersetzt die gemeinsamen
   Passwörter, die `npm run setup` nur als Platzhalter erzeugt hat.
2. Die Richtlinien nach `data/inbox/` kopieren und in der Oberfläche unter „Freigabe“ auf *Eingangsordner lesen* klicken.
   Oder als L2 bzw. L3 unter „Dokument einreichen“ mehrere Dateien auf einmal auswählen; die gewählte Leserolle gilt für alle.
3. Als CISO jedes Dokument prüfen, die Leserolle wählen und freigeben. Der Eingangsordner schlägt L2 vor; was alle lesen sollen, auf L1 stellen.
4. Als L1 (ohne Anmeldung) eine Frage stellen. Gibt man sie an das CISO-Office weiter, erscheint die Rückmeldung in demselben Browser unter „Fragen“; auf gemeinsam genutzten
   Geräten „Nicht merken“ wählen. Als CISO die Aufgabe unter „Bestand“, „Aufgaben“ mit „Frage beantworten“ öffnen: Die Suche schlägt passende Abschnitte als Quelle vor, deren Text sich übernehmen und ändern lässt. Erst „Freigeben“ macht daraus eine Antwort: Wer danach genau diese Frage stellt, bekommt die Antwort sofort. Ändert sich ein
   Quelldokument, steht sie unter „Freigegebene Antworten“ zum Prüfen und wird bis dahin nicht gezeigt. Ein neues, anderes Dokument beendet sie nicht: Bei der Freigabe stehen deshalb die Antworten zum selben Thema daneben. Gesucht wird nach Stichwörtern, es können welche fehlen. Nach einem Wechsel von `POCKET_CISO_SECRET` müssen alle neu freigegeben werden. Danach die tägliche Sicherung einrichten (Abschnitt 8).

Im Produktionsmodus werden Demo-Passwörter abgelehnt (503 `AUTH_CONFIG_MISSING`), die Datenbank startet leer.

Ein neues Rollenpasswort gilt nach dem Neustart des Gateways und beendet alle laufenden Sitzungen dieser Rolle.

### Autostart (macOS)

Vorlage, noch nicht auf einem Mac erprobt. Erst `npm run serve` von Hand prüfen, dann als
`~/Library/LaunchAgents/local.pocket-ciso.plist` speichern und die drei Pfade anpassen (`which node` nennt den Ordner für `PATH`):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.pocket-ciso</string>
  <key>ProgramArguments</key><array><string>/bin/sh</string><string>/PFAD/Pocket-CISO/scripts/env.sh</string><string>/bin/sh</string><string>scripts/serve.sh</string></array>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/PFAD/pocket-ciso.log</string>
  <key>StandardErrorPath</key><string>/PFAD/pocket-ciso.log</string>
</dict></plist>
```

- Einschalten: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.pocket-ciso.plist`
- Ausschalten: `launchctl bootout gui/$(id -u)/local.pocket-ciso`. Ein `kill` reicht nicht, `KeepAlive` startet neu.
- Der Dienst startet, wenn sich der Benutzer anmeldet, nicht schon beim Einschalten des Rechners.
- Keine Passwörter in die plist schreiben, sie bleiben in der `.env` (`chmod 600 .env`).
- Die Logdatei wächst unbegrenzt, gelegentlich leeren.

### Zugriff aus dem Firmennetz

Das Gateway lauscht nur auf `127.0.0.1`. Andere Rechner greifen über einen Reverse Proxy mit TLS auf demselben Rechner zu,
z. B. Caddy mit diesem `Caddyfile`:

```
https://pocket-ciso.firma.intern {
	tls /pfad/zertifikat.pem /pfad/schluessel.pem
	reverse_proxy 127.0.0.1:3000
}
```

1. DNS-Namen auf den Rechner zeigen lassen und ein Zertifikat der Firmen-CA einsetzen. Ohne Firmen-CA: `tls internal`; dann
   muss das Stammzertifikat von Caddy auf jedem Arbeitsplatz als vertrauenswürdig eingetragen werden.
2. `TRUST_PROXY=1` in die `.env`, sonst teilen sich alle Nutzer ein Limit für Anfragen und Fehlversuche. Der Proxy muss
   `X-Forwarded-For` überschreiben; Caddy tut das ohne weitere Einstellung.
3. In der Firewall nur den TLS-Port öffnen, nur für das interne Netz. Die Ports 3000 (Gateway), 8000 (Engine) und der des
   LLM-Servers bleiben zu.
4. Ruhezustand des Rechners abschalten.

Andere Proxys brauchen eine Anfragegröße von mindestens 11 MB und eine Wartezeit von 900 s (Importe). Läuft der Proxy auf einem
anderen Rechner: `npm run start -- -H <interne Adresse>` und den Port 3000 per Firewall nur für den Proxy öffnen; diese Strecke
ist unverschlüsselt.

L1 hat keine Anmeldung: Wer die Adresse erreicht, liest alle L1-Dokumente. Für L2 und L3 vor dem ersten Zugriff von anderen
Rechnern persönliche Konten anlegen.

### Persönliche Konten für L2 und L3

Ohne Konten hat jede Rolle **ein** gemeinsames Passwort aus der `.env`, und das Audit-Log nennt die Rolle statt der Person. Konten
verwaltet man auf dem Server im laufenden Betrieb:

```bash
npm run accounts -- add anna.berger@firma.at L3    # zeigt einmal ein Startpasswort, 7 Tage gültig
npm run accounts -- list
npm run accounts -- lock anna.berger@firma.at      # sofort; unlock hebt die Sperre auf
npm run accounts -- role anna.berger@firma.at L2
npm run accounts -- reset anna.berger@firma.at     # Passwort vergessen: neues Startpasswort
```

- Das Startpasswort nur der Person geben. Beim ersten Anmelden legt sie ein eigenes fest (mindestens 14 Zeichen); später geht das im
  Anmeldefenster über „Passwort ändern“.
- **Umstieg:** Mit dem ersten Konto einer Rolle endet deren gemeinsames Passwort samt laufender Sitzungen, dauerhaft. Danach kann
  `POCKET_CISO_L2_PASSWORD` bzw. `POCKET_CISO_L3_PASSWORD` aus der `.env` entfernt werden (empfohlen). Deshalb alle Personen einer Rolle direkt nacheinander anlegen.
- Das einzige Konto einer Rolle lässt sich nicht in die andere Rolle verschieben, sonst gälte das gemeinsame Passwort wieder.
- `accept` lehnt Listen mit doppelten, fehlenden oder ungültig signierten Konten ab. Dann hilft nur die Sicherung.
- Sperre, Rollenwechsel und neues Passwort beenden die Sitzungen der Person. Konten werden nicht gelöscht, damit eine Adresse im
  Audit-Log eindeutig bleibt.
- Jeder Befehl steht im Audit-Log mit dem Benutzer des Betriebssystems (`server:<name>`). Eigene Benutzer auf dem Server verwenden.
- `ACCOUNTS_ALTERED` (vor `accept` jede Zeile von `list` mit den letzten Kontoeinträgen im Audit-Log vergleichen, danach fragliche
  Konten sofort mit `lock` oder `reset` behandeln; im Zweifel zuerst die Sicherung einspielen): Die Kontenliste passt nicht zum Audit-Log, etwa weil die Datei von Hand geändert wurde. Alle L2- und
  L3-Anmeldungen sind dann gesperrt. Sicherung einspielen oder mit `list` prüfen und mit `accept` bestätigen. Dasselbe gilt, wenn das
  Audit-Log seit der letzten Kontoänderung verändert wurde; passt der Anker nicht, zuerst Abschnitt 8.
- Nach einem neuen `POCKET_CISO_SECRET` den Audit-Anker neu setzen (Abschnitt 8) und jedes Konto mit `reset` versehen.
- Nach dem Einspielen einer Sicherung `list` prüfen: Seither gesperrte Konten sind dort wieder aktiv, alte Passwörter gelten wieder.

## 7. Health-Check

```bash
curl -s http://127.0.0.1:8000/health
```

- `"status": "ok"`: Engine läuft; `ollama.connected`, `ollama.llmModel` und `ollama.embedModel` zeigen den Modellstand.
- `"status": "config_error"` mit `error` und `ollama.missingModels`: Ein eingestelltes Modell (`LLM_MODEL`, `JUDGE_MODEL`,
  `EMBED_MODEL`) ist auf dem Server nicht installiert. Abfragen und Importe antworten dann mit 503
  `MODEL_NOT_INSTALLED`; es wird nie ersatzweise ein anderes Modell verwendet. Abhilfe: Modellnamen prüfen oder das
  Modell laden.
- `"status": "db_error"` mit `error`: Die Datenbank fehlt, obwohl der Datenordner schon benutzt wurde (`DB_MISSING`), oder sie
  ist nicht lesbar (`DB_CORRUPT`). Gateway und Engine antworten dann mit einem Fehler und legen **keine** neue Datenbank
  an. Abhilfe: Datenordner prüfen, sonst Sicherung einspielen (Abschnitt 8). Erkannt wird das an `.db-initialized` oder
  `vectors.json` im Datenordner. Zeigt `POCKET_CISO_DATA_DIR` auf einen ganz leeren Ordner, sieht das wie ein erster Start
  aus: Dann steht nur `Neue leere Datenbank angelegt: <Pfad>` im Log des Gateways.
- `queue`: `running` und `waiting` zeigen, wie viele Modellaufrufe laufen und warten (Abschnitt 13).
- `ollama.connected: false`: Der LLM-Server ist nicht erreichbar. Die Engine liefert dann nur gekennzeichnete Fundstellen.

## 8. Sicherung

Der gesamte Zustand liegt im Datenordner (`POCKET_CISO_DATA_DIR`, Standard `./data`): Datenbank mit Audit-Kette
(`pocket-ciso-db.json`), alte Fassungen (`history/`), Vektoren (`vectors.json`), die Urteile der Injection-Prüfung (`injection-cache.json`, lässt
sich neu berechnen) und der Eingangsordner. Sichern im laufenden Betrieb:

```bash
npm run backup -- /Volumes/Sicherung/pocket-ciso --keep 14
```

Der Befehl schreibt ein Archiv mit Prüfsumme, entpackt es wieder und prüft die Kopie wie unten in Schritt 3 (ohne Frage). Erst danach
löscht er geprüfte Archive über `--keep` hinaus. Rückgabewert 1 und `SICHERUNG FEHLGESCHLAGEN`: Die alten Sicherungen bleiben, ein
Archiv mit Befund endet auf `.fehlerhaft`. Verknüpfungen (Symlinks) und ein Eingangsordner außerhalb des Datenordners sind nicht
enthalten. Täglich um 2 Uhr, als Zeile in `crontab -e` (auf macOS nicht ausprobiert, `cron` braucht dort vermutlich Festplattenvollzugriff):

```
0 2 * * * cd /pfad/Pocket-CISO && npm run backup -- /Volumes/Sicherung/pocket-ciso >> "$HOME/pocket-ciso-backup.log" 2>&1
```

Von Hand, nur bei gestoppter Engine und gestopptem Gateway oder über einen Dateisystem-Snapshot:

```bash
tar -czf pocket-ciso-data-$(date +%F).tgz -C "$(dirname "$POCKET_CISO_DATA_DIR")" "$(basename "$POCKET_CISO_DATA_DIR")"
shasum -a 256 pocket-ciso-data-$(date +%F).tgz > pocket-ciso-data-$(date +%F).tgz.sha256   # gehört zur Sicherung
```

Das Secret (`POCKET_CISO_SECRET`) steht nicht im Datenordner und muss getrennt verwahrt werden: Ohne dasselbe Secret
lässt sich der Audit-Anker nach einer Wiederherstellung nicht prüfen. Sicherungen enthalten Richtlinientexte aller
Rollen und gehören nur an Orte, die für L3 freigegeben sind.

Audit-Anker: Passt der Anker nicht zum Kopf der Audit-Kette (Ende abgeschnitten, Anker gelöscht, Sicherung mit anderem
Secret, Datenbank aus der Zeit vor dem Anker), schreiben Gateway und Engine einmal `ANCHOR_BROKEN` ins Log und
signieren den Anker nicht neu; der Integritätsbericht zeigt `brokenAt: "ANCHOR"`, bis jemand mit Zugriff auf Secret und
Datenordner nach Prüfung bewusst neu verankert (Engine und Gateway gestoppt):

```bash
engine/.venv/bin/python - <<'PY'
from engine.store import GENESIS, audit_anchor, locked_db
with locked_db() as db:
    logs = db["audit_logs"]
    db["meta"]["auditAnchor"] = audit_anchor(len(logs), logs[-1]["hash"] if logs else GENESIS)
    db["meta"].pop("anchorBroken", None)
PY
```

### Wiederherstellung (geprobt am 14.12.2026 mit dem comp_2-Bestand)

1. Prüfsumme des Archivs prüfen – **vor** dem Entpacken. `tar` auf macOS entpackt ein beschädigtes Archiv ohne
   Fehlermeldung und mit Rückgabewert 0 (in der Probe: 64 überschriebene Bytes, `vectors.json` danach still verändert):
   ```bash
   shasum -a 256 -c pocket-ciso-data-2026-12-14.tgz.sha256      # muss „OK“ melden
   ```
2. In einen leeren Ordner entpacken (nie über den laufenden Datenordner): `mkdir kopie && tar -xzf <archiv> -C kopie`.
3. Zustand prüfen, mit demselben Secret wie das Quellsystem; die Frage ist frei wählbar und muss Fundstellen liefern:
   ```bash
   POCKET_CISO_DATA_DIR=$PWD/kopie/data POCKET_CISO_SECRET=… engine/.venv/bin/python eval/restore_check.py "Wie viele Zeichen muss ein Passwort haben?"
   ```
   `BESTANDEN` (Rückgabewert 0) heißt: Datenbank lesbar, Audit-Kette lückenlos, Anker passt, jeder Abschnitt hat seinen
   Inhalts-Hash, `vectors.json` lesbar, die Frage findet Stellen. Sonst `NICHT BESTANDEN: <Grund>` und Rückgabewert 1.
4. Engine und Gateway stoppen, Datenordner ersetzen, starten, Health-Check (Abschnitt 7).
5. Dokumente, die nach der Sicherung zurückgezogen wurden, sind wieder in Kraft: im Audit-Log des alten Stands nach
   `DOCUMENT_WITHDRAWN` sehen und erneut zurückziehen.

Ergebnis der Probe: gute Sicherung → BESTANDEN (33 Audit-Einträge, 248 Abschnitte, Frage mit Fundstellen). Laut
gescheitert sind: beschädigtes Archiv (Prüfsumme `FAILED`; trotzdem entpackt: „vectors.json ist beschädigt“), anderes
Secret („Audit-Anker passt nicht“), ein veränderter Audit-Eintrag („Audit-Kette gebrochen bei AUD-0006“), ein veränderter
Richtliniensatz („Abschnitt mit falschem Inhalts-Hash“). Nicht erkennbar ohne Prüfsumme: veränderte Zahlen in einer
weiterhin lesbaren `vectors.json` – im Zweifel die Datei löschen, sie wird beim Start neu berechnet. Die Frage in der
Probe lief ohne Sprachmodell (Stufe 1).

### Alte Fassungen und Zurückziehen

Bei jeder Freigabe, die ein Dokument ändert, legt das System die bisherige Fassung vollständig unter `history/` ab. Der Eintrag im
Audit-Log nennt den Hash der Datei, die Wiederherstellungsprüfung und die Sicherung prüfen ihn. Fehlt der Platz zum Ablegen, wird nicht
freigegeben. Fassungen von vor dieser Version sind nicht vorhanden. Es wird nichts automatisch gelöscht.

Alte Fassungen liest nur L3, auch wenn der Text früher für L1 galt. Zurückziehen kann nur L3, mit Begründung (mindestens 10 Zeichen).
Das Dokument ist danach sofort in keiner Antwort mehr. Wieder in Kraft setzen: neu einreichen und freigeben. Liegt die Datei
unverändert im Eingangsordner, wird sie nicht erneut eingereicht; eine geänderte Datei schon, dann als neues Dokument.

Automatisch ersetzt nur derselbe Dateiname die alte Fassung. Ist ein ähnlich benanntes oder weitgehend textgleiches Dokument in Kraft, entscheidet L3 vor der Freigabe: „Ja, es ist die neue Fassung“ oder „Nein, es ist ein eigenes Dokument“.

Ein Dokument mit gleichem oder ähnlichem Namen behält die letzte Leserolle als Untergrenze: Darunter gibt L3 es nur mit Begründung frei.

**Regelmäßige Prüfung:** Ein Dokument, das seit 12 Monaten weder neu freigegeben noch bestätigt wurde, steht unter „Bestand“ oben bei „Bitte prüfen“ (sichtbar ab L2). L3 öffnet es und wählt „Geprüft, gilt weiter“, zieht es zurück oder gibt eine neue Fassung frei. Die Bestätigung steht mit Name und Zeit im Audit-Log. Das Dokument gilt auch mit dem Hinweis weiter.

In der Oberfläche unter „Bestand“ im geöffneten Dokument, zurückgezogene unter der Liste. Über die Schnittstelle, mit dem Token aus `authenticate`:

```bash
api() { curl -s http://127.0.0.1:3000/api/v1 -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d "$1"; }
api '{"action":"history"}'                       # Liste, neueste zuerst
api '{"action":"history","id":"<id aus der Liste>"}'   # mit Text
api '{"action":"withdraw","docName":"Fuhrpark 2025.md","reason":"Ersatzlos gestrichen, Beschluss vom 12.1."}'
api '{"action":"review","docName":"Fuhrpark 2025.md"}'   # geprüft, gilt weiter
```

## 9. Importdauer

Beim Import prüft das Modell jeden Satz neuer oder geänderter Textstellen auf versteckte Anweisungen. Das kostet Zeit
(14 Dokumente mit 248 Textstellen: rund 6 Minuten statt 3). Die Urteile bleiben in `injection-cache.json` erhalten; ein
erneuter Import derselben Sätze fragt nichts doppelt (rund 3 Minuten). Das Gateway wartet bei Upload und Inbox-Sync
`POCKET_CISO_IMPORT_TIMEOUT_S` Sekunden (Standard 900, mehr als das Doppelte des gemessenen Erstimports). Arbeitet die
Engine danach noch, antwortet das Gateway mit 202 `STILL_RUNNING` statt mit einem Fehler; das Ergebnis erscheint in der
Freigabeliste, erneutes Auslösen ist sicher. Stand prüfen mit dem Health-Check (`liveChunks`, `pendingDiffs`).
Nachgemessen am 14.12.2026 mit dem echten Gateway und der echten Engine, deren Import künstlich 320 s dauert (länger als
die 301 s, nach denen `fetch` früher abbrach): Mit dem Standard von 900 s kommt nach 320 s eine Antwort 200, ein Diff,
ein Import. Mit `POCKET_CISO_IMPORT_TIMEOUT_S=60` antwortet jedes erneute Auslösen mit 202, bis die Engine fertig ist,
danach 200 („unverändert seit dem letzten Lesen“); auch dann genau ein Diff und ein Import. Die Oberfläche zeigt 202 als Hinweis und lädt die Freigabeliste alle 15 s nach.
Überschriften werden seit Runde 2 ebenfalls geprüft (ein Urteil je neuer Überschrift). Nachgemessen am 14.12.2026 mit
comp_2 (14 Dokumente, 248 Textstellen, 210 Abschnitte, 30B, MacBook M3 Pro): Erstimport 431 s, erneuter Import mit
vorhandener `injection-cache.json` 180 s. Der Standard von 900 s liegt damit knapp über dem Doppelten des Erstimports;
bei größeren Beständen `POCKET_CISO_IMPORT_TIMEOUT_S` anheben. Seit dem 26.12.2026 fragt der Import das Modell seltener nach Widersprüchen;
mit echtem Modell sind diese Zeiten seither nicht neu gemessen.

Eingescannte Seiten kann das System nicht lesen. Sind nur einzelne Seiten eines PDFs Bilder, nennt der Entwurf ihre Nummern vor der
Freigabe und im Audit-Log; ein ganz eingescanntes PDF wird abgelehnt. Abhilfe: das PDF vorher mit einer Texterkennung (OCR) behandeln.
Manche PDFs verraten nicht, welche Buchstaben ihre Schrift zeigt. Dafür steht im Text „�“, und der Entwurf nennt die Seiten ebenso.
Bilder in Word-Dateien meldet das System nicht.

Eine Datei im Inbox-Ordner, die sich nicht lesen lässt (defektes oder verschlüsseltes PDF, zu viele Seiten, zu groß), wird einmal
verarbeitet, einmal als `INBOX_FAILED` ins Audit-Log geschrieben und erst nach einer Änderung der Datei erneut versucht;
im Sync-Bericht steht sie weiter unter „failed“. Vorübergehende Fehler (5xx, etwa Ollama nicht erreichbar; 409, Live-Version
während der Analyse geändert) zählen nicht dazu und werden beim nächsten Durchlauf erneut versucht.

## 10. Aktualisierungen

- `next` ist exakt gepinnt (16.4.5, Stand 2026-12-13: `npm audit` ohne Befund; 16.0.0–16.4.4 waren betroffen).
  Updates nie automatisch und nie per `next upgrade`: nach `npm install next@<gepatchte Version> --save-exact` die Engine-Tests
  (`npm run test:engine`), `npx tsc --noEmit`, `npm run build` und einen Eval-Lauf im Modus `node` ausführen.
- Die Python-Pakete stehen mit genauer Version in `engine/constraints.txt`; `pip install -r engine/requirements.txt` hält sich daran.
  Erneuern nur bewusst, mit denselben Tests.
- Nach jeder Aktualisierung von Paketen `engine/.venv/bin/python scripts/components.py` ausführen: Das erneuert die Liste der Komponenten
  und Lizenzen ([KOMPONENTEN.md](./KOMPONENTEN.md)). Ein Test schlägt an, wenn sie veraltet ist.
- Die Nutzungsdaten von Next.js (Telemetrie) sind bei `npm run build`, `dev`, `start` und `serve` abgeschaltet, ebenso die Frage nach
  Updates bei registry.npmjs.org. Wer `npx next …` direkt aufruft, setzt vorher `NEXT_TELEMETRY_DISABLED=1`.
- Modelle nie nebenbei aktualisieren: Ein neuer Digest ist eine neue Basislinie (Abschnitt 2).

## 11. Bekannte Grenzen

- **Antwort aus verwandter Stelle, wenn die richtige fehlt.** Liegt die zutreffende Textstelle nicht unter den
  Suchtreffern, kann eine verwandte Stelle wörtlich zitiert und als Antwort ausgegeben werden (anderer Gegenstand,
  andere Behörde, Teilregel statt der ganzen Vorgabe). Jede Antwort zeigt Dokument und Abschnitt: bei Entscheidungen
  mit Tragweite die Quelle öffnen.
- **Falscher Satz aus der richtigen Stelle.** Selten beantwortet der Nachbarsatz derselben Textstelle eine angrenzende
  Frage (Export bei Kündigung statt Löschung nach der Migration).
- **Umformulierte Fragen** finden die Stelle seltener als Fragen in der Sprache der Richtlinie; die Engine lehnt dann
  eher ab („Keine belegbare Antwort“), als zu raten.
- **Echte Dokumente:** Auf ihnen beantwortet das System bisher deutlich weniger Fragen richtig als auf den mitgelieferten Beispielen
  ([Faktenblatt](./FACT_SHEET.md)). Fragen, die oft kommen, kann der CISO einmal für alle beantworten (Abschnitt 6).
- **Widersprüche** zwischen Dokumenten werden zuverlässig nur bei abweichenden Zahlenwerten erkannt. Beim Import von comp_2 meldet das System einen von vier eingebauten.
- **Homoglyphen** (ähnlich aussehende Zeichen anderer Schriften) werden nicht normalisiert; unsichtbare
  Unicode-Formatzeichen werden beim Import und in Fragen entfernt.

## 12. Abnahme auf der Zielhardware

Ein Befehl, nach Installation (Abschnitt 1–3) und mit laufendem Ollama; dauert etwa 15 Minuten (Import des fiktiven
comp_2-Bestands, 20 Fragen zweimal, kurzer Hardware-Benchmark):

```bash
engine/.venv/bin/python eval/acceptance.py            # Grenzen ändern: --p95-ms 6000 --memory-gb 22
```

Die letzte Zeile ist `BESTANDEN` (Rückgabewert 0) oder `NICHT BESTANDEN` (1); davor steht je Prüfung eine Zeile:

| Prüfung | Bestanden, wenn |
|---|---|
| Modell-Digests | Antwortmodell und `bge-m3` haben die Digests aus Abschnitt 2 |
| Korrektheit | 0 falsche Antworten, 0 Rollen-Lecks, 0 Injection-Fehler, keine Zeitüberschreitung |
| Bytegleich | beide Durchgänge liefern dieselben Antworten (setzt `OLLAMA_NUM_PARALLEL=1`, `LLAMA_ARG_CACHE_RAM=0` voraus) |
| Latenz | p95 der ganzen Antwort ≤ 6 s |
| Speicher | geladene Modelle zusammen ≤ 22 GB |

Die Tabelle von `eval/bench_hw.py` am Ende dient nur dem Vergleich (Prefill, Tokens/s). Zahl der richtig beantworteten
Fragen wird genannt, zählt aber nicht: Sie hängt vom Modell ab, nicht von der Maschine. Auf dem Entwicklungs-MacBook
(M3 Pro, 36 GB) ist das Ergebnis `NICHT BESTANDEN` allein wegen der Latenz (Lauf vom 14.12.2026: Digests ok, 0 falsche
Antworten, bytegleich, Speicher 19,6 GB, p50/p95 4,7/7,2 s).

## 13. Last: gleichzeitige Nutzer (gemessen 14.12.2026)

Aufbau: Gateway (`next start`) → Python-Engine → Ollama mit `OLLAMA_NUM_PARALLEL=1`, 30B, MacBook M3 Pro. Jeder Nutzer
stellt 20 comp_2-Fragen ohne Pause (Stufe 1, dann Stufe 2, wie die Oberfläche); die Rate-Limits waren für die Messung
praktisch abgeschaltet. Zeiten enthalten das Warten in der Schlange.

| Nutzer gleichzeitig | Antwort p50 / p95 | Fundstellen (Stufe 1) p95 | Fehler | vom Ersatz beantwortet | Antwort zu Fundstellen herabgestuft | Durchsatz |
|---|---|---|---|---|---|---|
| 1 | 4,7 / 7,6 s | 0,05 s | 0 | 0 von 20 | 0 | 15 Fragen/min |
| 3 | 12,0 / 21,3 s | 0,21 s | 0 | 1 von 60 | 5 von 60 | 14 Fragen/min |
| 5 | 14,0 / 23,9 s | 0,26 s | 0 | 3 von 100 | 30 von 100 | 22 Fragen/min* |

\* höher nur, weil abgebrochene Modellaufrufe schnell enden. Speicher in allen drei Läufen: Ollama 19,6 GB, Engine und
Gateway je etwa 0,1 GB.

Die Tabelle zeigt den Stand **vor** der Warteschlange: Die Wartezeit zählte als Modellzeit (`LLM_TIMEOUT`, 14 s), deshalb gingen ab
drei Nutzern Antworten verloren. Mit dem echten Modell ist seither nicht neu gemessen.

Seit dem 25.12.2026 stellt die Engine Modellaufrufe an (`engine/model_queue.py`): erst die Prüfung einer schon geschriebenen Antwort,
dann die nächste Frage, Importe in den Lücken. Die Wartezeit zählt nicht als Modellzeit. Eine Frage wartet höchstens
`LLM_QUEUE_WAIT` Sekunden (Standard 60, beide Prozesse brauchen denselben Wert), höchstens 16 Fragen warten. Danach zeigt die Engine
Fundstellen mit `trace.overloaded` und dem Hinweis, dass das Modell ausgelastet war. Ein Import kann bei Dauerlast lange brauchen.
Nur für Server, die mehrere Anfragen zugleich rechnen (vLLM): `LLM_PARALLEL`.

Vergleich mit einer Attrappe statt des Modells (Linux, 3,5 s je Antwort plus 0,5 s Prüfung, 5 Nutzer mit je 3 Fragen): vorher 9 von 15
beantwortet, nachher 15 von 15; längste Antwort 24,6 s vorher, 24,0 s nachher.

Für die Größe des Mac Mini heißt das: Mehr Speicher oder Kerne ändern daran nichts, solange ein Modell eine Anfrage
gleichzeitig bearbeitet; es zählt die Zeit je Antwort. Bei 4,7 s je Antwort trägt ein Gerät etwa 12 Fragen pro Minute
ohne Verlust – das reicht für ein Team, das gelegentlich fragt, nicht für mehrere Personen, die gleichzeitig Listen
abarbeiten. Bei Überlast zeigt die Oberfläche „System ausgelastet“; den Platz in
der Warteschlange zeigt sie nicht.
