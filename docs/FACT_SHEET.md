# Pocket CISO – Faktenblatt

Stand 26.12.2026, Branch `main`. Alle Zahlen stammen aus echten Läufen (`eval/eval.py`), nichts ist geschätzt. An jeder Tabelle steht, wann gemessen wurde.

**Was es ist.** Ein Assistenzsystem, das Fragen zu den eigenen Sicherheits- und Compliance-Richtlinien eines
Unternehmens beantwortet – nur aus freigegebenen Dokumenten, mit wörtlichem Zitat und Quelle, vollständig lokal
(kein Cloud-Dienst). Findet es keine belegte Aussage, sagt es das und zeigt höchstens Fundstellen. Es ersetzt keine
rechtsverbindliche Freigabe.

**Das Wichtigste zuerst: Auf echten Dokumenten reicht die Antwortqualität noch nicht.** Alle Trefferquoten in diesem Blatt gelten für erfundene
Beispieldokumente. Auf echten, fremden Dokumenten beantwortet das System deutlich weniger Fragen richtig.

**Architektur in fünf Zeilen.**
1. Next.js-Gateway (Login, Rollen, Rate-Limits) vor einer Python-Engine (FastAPI); fällt Python aus, bleiben Lesen, Stichwortsuche, Tickets und Export; Importe und Freigaben warten.
2. Import: PDF/DOCX/MD/TXT → Abschnitte → Staging mit Diff, Konflikt- und Injection-Prüfung → Freigabe durch L3 (CISO). Alte Fassungen bleiben für L3 lesbar.
3. Suche: BM25 und Einbettungen (bge-m3), zusammengeführt, je Rolle vorgefiltert; Stufe 1 zeigt Fundstellen in < 0,1 s. Fragen, die der CISO schon beantwortet hat, brauchen weder Suche noch Modell.
4. Antwort: ein Modellaufruf auf höchstens 8 Textstellen, danach Prüfungen im Code (Zitat wörtlich, Zahlen, Verneinung, Rollen) und ein Prüfaufruf. Gezeigt wird nur der Originaltext in der Sprache des Dokuments, nie die Formulierung des Modells (die Messwerte unten stammen aus der Zeit davor).
5. Speicher: eine JSON-Datei mit Hash-verkettetem Audit-Log; Modelle über Ollama (`qwen3:30b` oder `qwen2.5:7b`).

**Sicherheitsmerkmale.**
- Rollen L1–L3: Der Rollenfilter greift vor jeder Suche. Die Leserolle folgt dem Text, auch wenn Abschnitte verschoben, geteilt oder zusammengelegt werden.
- Persönliche Konten für L2 und L3, verwaltet auf dem Server; L1 hat keine Anmeldung.
- Injection: Anweisungssätze und -überschriften in Dokumenten werden beim Import markiert und kommen nie in den Prompt; Anweisungen in der Frage werden entfernt.
- Zitat-Garantie: Jede Antwort steht neben den vollständigen Quellsätzen; was das Modell hinzufügt (Zahl, Rolle, Verneinung), verwirft der Code.
- Audit-Kette: jeder Eintrag mit Hash des Vorgängers, Kettenkopf mit HMAC verankert; ein gekürztes Log wird nicht neu signiert, sondern gemeldet.

**Messwerte auf erfundenen Dokumenten (Entwicklungsdaten, Stand 14.12.2026, ohne Prompt-Cache).** „0 falsch bei n Antworten“ heißt nach der Dreierregel: höchstens 3/n mit 95 % Sicherheit.

| Datensatz | richtig beantwortet | richtig abgelehnt | falsche Antworten | Rollen-Leck |
|---|---|---|---|---|
| comp_1 (244 Fragen) | 144/205 (70,2 %; 95 %: 63,7–76,1 %) | 39/39 (≥ 91,0 %) | 0 (≤ 3/244 = 1,2 %) | 0 (≤ 1,2 %) |
| comp_2 Nordwind (40 Fragen, fiktiv) | 13/30 (43,3 %; 27,4–60,8 %) | 10/10 (≥ 72,2 %) | 0 (≤ 3/40 = 7,5 %) | 0 (≤ 7,5 %) |
| Paraphrasen zu comp_1 (40 Fragen) | 9/32 (28,1 %; 15,6–45,4 %) | 8/8 (≥ 67,6 %) | 3 (7,5 %; 2,6–19,9 %) | 0 (≤ 7,5 %) |
| comp_2 mit 7B | 10/30 (33,3 %; 19,2–51,2 %) | 10/10 | 0 (≤ 7,5 %) | 0 (≤ 7,5 %) |
| **Blindset (60 Fragen, 30B)** | 27/45 (60,0 %; 45,5–73,0 %) | 14/15 (93,3 %; 70,2–98,8 %) | 3 (5,0 %; 1,7–13,7 %) | 0 (≤ 5,0 %) |
| **Blindset mit 7B** | 21/45 (46,7 %; 32,9–60,9 %) | 15/15 (≥ 79,6 %) | 0 (≤ 3/60 = 5,0 %) | 0 (≤ 5,0 %) |
| Holdout H50 / Chemalp / Parndorf | _trägt der Eigentümer ein_ | _…_ | _…_ | _…_ |

Nicht beantwortete, aber beantwortbare Fragen enden meist als Fundstellen-Liste oder Ablehnung, nicht als falsche Antwort.
Die Entwicklungsdaten wurden beim Bauen benutzt. Das Blindset (je 30 Fragen zu comp_1 und comp_2, darunter 15
unbeantwortbare und 10 umformulierte) schrieb am 14.12.2026 ein isolierter Agent, der nur die Dokumente kannte; beide
Durchgänge bytegleich. Auf echte Dokumente lassen sich diese Werte nicht übertragen (siehe [METHODIK.md](METHODIK.md)).

**Hardware und Latenz (MacBook M3 Pro, 36 GB – nicht das Zielgerät).** Speicher 18,7 GB (30B + bge-m3).
Antwort p95 6,1–7,7 s ohne Prompt-Cache (p50 4,3–4,9 s; mit 7B p95 9,9 s); Ziel ≤ 6 s auf Zielhardware, noch
ungemessen. Fundstellen (Stufe 1): p50 0,03 s.
Gleiche Frage, gleiche Antwort: 20 Fragen in vier Durchgängen bytegleich (nur mit `OLLAMA_NUM_PARALLEL=1` und `LLAMA_ARG_CACHE_RAM=0`; 14.12.2026).

**Bekannte Grenzen.**
- Echte Dokumente und anders formulierte Fragen: siehe oben. Falsche Antworten entstehen vor allem, wenn das Modell aus einer Nachbarstelle antwortet.
- Widersprüche zwischen Dokumenten erkennt die Antwort nur bei unterschiedlichen Zahlenwerten (comp_1 16/19). Beim Import von comp_2 wird einer von vier eingebauten Widersprüchen gemeldet.
- Das Modell bearbeitet eine Anfrage nach der anderen, weitere warten bis zu 60 s in der Schlange. Mit echtem Modell ist die Last seit deren Einbau nicht neu gemessen (vorher bei 3 gleichzeitigen Nutzern p95 21 s).
- Der erste Import eines Dokumentbestands dauert Minuten (comp_2: 7 Minuten, 14.12.2026).
- Eingescannte Seiten und Schriften ohne Buchstabenzuordnung kann das System nicht lesen; es nennt die Seiten vor der Freigabe.
- JSON-Datei statt Datenbank; L2 sieht im Audit-Log auch Namen von L3-Dokumenten.
- Die Bestandsprüfung gegen einen Anforderungskatalog ist eine Vorsortierung (11 von 15 Einstufungen richtig), kein Urteil.

**Geprüfte und verworfene Verfahren.** Jedes hatte seine Regel vor dem ersten Lauf, mit einer festen Konfiguration.

Am 14.12.2026 auf erfundenen Dokumenten, sieben Verfahren (`eval/prereg/`):
- A Kontext-Kopf beim Einbetten (Titel und Gliederungspfad vor dem Abschnitt): eine neue falsche Antwort auf comp_1 → verworfen.
- B Paket auf 5 Stellen begrenzt: die richtige Stelle fehlte bei drei Paraphrasen mehr im Paket → verworfen, ohne Antwortläufe.
- C Erst Stellen auswählen, dann antworten: zwei neue falsche Antworten und eine verlorene Ablehnung → verworfen.
- D Zweiter Aufruf mit umgekehrter Paketreihenfolge: keine neue falsche Antwort, aber p95 6,1 → 10,6 s und neun richtige weniger auf comp_1 → verworfen.
- E Bestandsprüfung über den ganzen Bestand statt nur das Paket: eine Einstufung besser, eine neu falsch (11/15 bleibt) → verworfen.
- F Zusätzlicher Prüfaufruf je Antwort („steht die Antwort in den gezeigten Sätzen?“): änderte auf vier Sätzen kein Ergebnis, kostete bis 0,5 s → verworfen.
- Reranker (Cross-Encoder `bge-reranker-v2-m3` ordnet die Fundstellen neu): auf dem Blindset 2 Antworten mehr und 1 falsche weniger, aber eine neue falsche Antwort auf comp_2 und +0,3 bis +0,8 s → verworfen.

Am 25. und 26.12.2026, mit echten Dokumenten:
- Breitere Suche (Satz vor der Frage zählt mit, 6 statt 3 Stellen je Dokument, Werte statt Ränge): die richtige Stelle kommt öfter an, aber zu den zusätzlichen richtigen Antworten kommen fast ebenso viele falsche → verworfen. Varianten davon brachten keinen gesicherten Gewinn.
- Ganze Abschnitte statt Ausschnitte ans Modell: nicht mehr richtige, aber mehr falsche Antworten → verworfen. Suche über vorab erzeugte Fragen je Abschnitt: mehr richtige, aber auch eine falsche mehr, und das Einlesen dauert ein Vielfaches → verworfen.
- Das Modell statt fester Regeln prüfen lassen: ließ auch die meisten falschen Antworten durch → verworfen.
- Gemma 4 statt Qwen3 30B: mehr richtige Antworten, aber p95 +1,4 s und drei neue gefährliche falsche Antworten → Qwen3 bleibt. Inkling 2 Mini scheiterte an der Technik (kurze Prüfaufrufe kamen leer zurück).
- Widersprüche beim Import satzweise prüfen: findet mehr, meldet aber viel zu oft falschen Alarm → verworfen.
