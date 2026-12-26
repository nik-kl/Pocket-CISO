# UI-Notizen für den UI-Branch

Die Sperre der UI ist seit dem 25.12.2026 aufgehoben. Hier steht, wo sie auf neue, additive API-Antworten nicht passend reagiert.
Geprüft am 14.12.2026 mit Headless-Chromium gegen `next start` (Produktionsmodus, Build von `engine-v3`).
Screenshots: [`docs/ui-shots/`](ui-shots/) – nur erfundene Inhalte (leere Test-DB, erzeugtes „Grosses_Handbuch.md“).

Am 26.12.2026 zusätzlich mit WebKitGTK 2.52 (die Engine hinter Safari, aber nicht Safari selbst) bei 1360 und 390 px
geprüft, ohne Sprachmodell: Anmeldung, Einreichen, Freigabe, neue Fassung, Frage, alte Fassungen, Zurückziehen, Bericht.
Nicht geprüft: echtes Safari auf macOS und iOS, der Ausdruck selbst.

**Stand 25.12.2026, erledigt:** 202 ist ein Hinweis, die Freigabeliste lädt alle 15 s nach (Abschnitt 1); `DB_MISSING`/`DB_CORRUPT` zeigen den Text der
Antwort (5); Überlast (6); alte Fassungen (7); Entwürfe ohne geänderte Abschnitte (8). Beispielfragen, Demo-Passwörter und Zurücksetzen erscheinen nur
im Demo-Modus (`snapshot.demo`). Entfernt, weil es nicht stimmte: OIDC-Gruppen, Jira-Versand, erfundene Zeilennummern und Fortschrittsschritte.
`conflict.hunkId` nennt den neuen Abschnitt; fehlt es (ältere Entwürfe, Hinweise ohne Abschnitt), verweist die Oberfläche auf die Änderungen.

Die Abschnitte darunter beschreiben den Befund vom 14.12.2026.

**Priorität 1: `202 STILL_RUNNING` darf kein roter Fehler sein.** Wer den roten Toast sieht, lädt dieselbe Datei noch
einmal hoch oder meldet einen Ausfall, während der erste Import weiterläuft (Abschnitt 1).

Nichts bricht: keine JS-Fehler, keine leere Seite, die Freigabe bleibt gesperrt, wo der Server sie sperrt.

## 1. `202 STILL_RUNNING` bei „Sync Inbox“ und Upload

Antwort: `{ ok: false, status: 202, code: "STILL_RUNNING", error: "Das Python-Backend arbeitet noch …" }`.

| Feld | Ist | Erwartet | Screenshot |
|---|---|---|---|
| Toast nach „Sync Inbox“ | rot (Fehler-Ton), Text der Antwort | neutral/Info: der Import läuft weiter, es ist kein Fehler | [running-3](ui-shots/running-3-after-202.png) |
| Freigabeliste | bleibt leer: nur der Backend-Status wird regelmäßig nachgeladen (alle 8 s), die Liste nicht | nach 202 weiter nachladen, bis `pendingCount` steigt, und das neue Diff auswählen | `running-3-after-202.png` |
| Knopf „Sync Inbox“ | sofort wieder aktiv | in Ordnung (erneutes Auslösen ist sicher); schöner: „läuft noch“ anzeigen | `running-2-while-waiting.png` |
| Upload-Dialog (`stage_file`) | nicht im Browser geprüft; laut Code wird `error` als Fehler gezeigt | wie oben: Hinweis statt Fehler | – |

## 2. Abgeschnittenes Dokument (`conflict.kind === "truncated"`)

Ein Dokument mit mehr als 1000 Abschnitten (bis 24.12.2026: 200, daher die Bilder) kommt mit einem Konflikt `kind: "truncated"` (Abschnitt „Dokumentumfang“,
Zitat „1000 von N Abschnitten“), `summary` beginnt mit „ABGESCHNITTEN: …“, `stats.truncatedFrom = N`; der Sync-Bericht
hat `staged[].truncated`. Der Server gibt nur mit Override und Begründung frei, auch wenn ein Ticket dazu erledigt ist.

| Feld | Ist | Erwartet | Screenshot |
|---|---|---|---|
| Kopf der Konfliktkarte | „Cross-Document Conflict“, „similarity 1.00“ | eigener Titel („Dokument abgeschnitten“), keine Ähnlichkeit | [truncated-2](ui-shots/truncated-2-after-sync.png) |
| Tabelle der Karte | „Staged Rule“ = erster Abschnitt, „Conflicting Existing Document“ = dasselbe Dokument | nur die Meldung und „1000 von N Abschnitten“ | `truncated-2-after-sync.png` |
| Knopf „Create Sync-Ticket for Conflicting Doc“ | wird angeboten; legt ein Ticket für das Dokument selbst an | für `kind` (auch `"draft"`) nicht anbieten: ein Ticket löst diesen Konflikt nie | `truncated-4-after-ticket-click.png` |
| Zähler „ungelöster Konflikt“ | zählt einen Konflikt als gelöst, sobald sein Ticket erledigt ist (`!c.ticketResolved`) | Konflikte mit `kind` bleiben offen; sonst ist „Approve“ aktiv und der Server lehnt ab | Code `CisoDiffDashboard.tsx:62`, nicht im Browser nachgestellt |
| Bestätigungsdialog | „Override aktiv: … bleibt widersprüchlich.“ | „… wird unvollständig übernommen (1000 von N Abschnitten).“ | `truncated-6-approve-dialog.png` |
| Toast nach „Sync Inbox“ | „1 Dokument automatisch gestaged … (1 Konflikt)“ | zusätzlich `staged[].truncated` nennen | `truncated-2-after-sync.png` |
| Zusammenfassung | zeigt „ABGESCHNITTEN: 200 von 250 Abschnitten · …“ | in Ordnung | `truncated-2-after-sync.png` |
| Override mit Begründung | Häkchen + Text (≥ 10 Zeichen) schaltet „Approve“ frei | in Ordnung | `truncated-5-override-reason.png` |

## 3. Fehlerhafte Inbox-Dateien (`INBOX_FAILED`, `meta.failedFiles`) – neu, additiv

Eine Datei im Inbox-Ordner, die an sich selbst scheitert (leer, defekt, verschlüsselt, zu groß), wird einmal verarbeitet.
Danach: ein Audit-Eintrag `action: "INBOX_FAILED"`, `status: "FAILED"`, `target` = Dateiname, `detail` = Fehlertext; in der DB
`meta.failedFiles[<Datei>] = { sha256, error }` (nicht Teil des Snapshots). Der Sync-Bericht nennt sie bei jedem Durchlauf
weiter unter `report.failed[] = { file, error }`.

| Feld | Ist | Erwartet |
|---|---|---|
| Toast nach „Sync Inbox“ mit `report.failed` | nicht im Browser geprüft | je Datei Name und `error` nennen, als Warnung (kein Fehler des Syncs) |
| Audit-Log-Zeile `INBOX_FAILED` | gewöhnliche Zeile mit Status `FAILED` | hervorheben wie andere `FAILED`-Zeilen; `target` ist ein Dateiname, kein Dokument |
| Audit-Log-Zeile `UPLOAD_REJECTED` (neu, nur Python) | gewöhnliche Zeile | wie `INBOX_FAILED`: ein abgelehnter Upload (defekt, verschlüsselt, zu groß), `detail` = Code und Fehlertext |
| Hintergrund-Sync (alle 30 s, nur Python) | kein Hinweis in der UI | optional: Zähler „n Dateien im Inbox-Ordner fehlerhaft“ aus den Audit-Zeilen |

## 4. Sonstiges aus Runde 2

- Die Audit-Aktion `ANCHOR_BROKEN` erscheint im Audit-Log als gewöhnliche Zeile (Status `FAILED`);
  eine eigene Hervorhebung fehlt. Nicht im Browser geprüft.
- `main` muss `next` auf 16.4.5 nachziehen (siehe Commit 8a4c3f6).

## 5. Freigabe: neue Konflikte und Leserolle

- `approve` prüft gegen alles, was seit dem Einreichen live ging. Bei neuen Konflikten: 409 `CONFLICTS_ADDED`, auch mit
  Override. Sie stehen danach in `diff.conflicts`; die Oberfläche lädt nach und zeigt sie. Die zweite Freigabe läuft wie bisher.
- `approve` nimmt optional `minRole` (nur neue Dokumente, sonst 400 `ROLE_FIXED`). Unter einer von einer Person gewählten Rolle
  ist `overrideReason` Pflicht (400 `ROLE_REASON_REQUIRED`), bei Inbox-Dokumenten nicht. Der Dialog fragt „Wer darf dieses Dokument lesen?“.
- 503 `DB_MISSING` / `DB_CORRUPT`: `fetchSnapshot` verwirft den Text und zeigt „Backend nicht erreichbar“. Erwartet: `error` der
  Antwort anzeigen.

## 6. Warteschlange vor dem Modell

- `query` kann bis zu 60 s warten (`LLM_QUEUE_WAIT`). Die Oberfläche zeigt nach 8 s „Prüfung nicht abgeschlossen“ und ersetzt das, sobald
  die Antwort da ist. Erwartet: „wartet auf das Modell“, solange die Anfrage läuft.
- Erledigt: `trace.overloaded: true` zeigt „System ausgelastet“ mit der Bitte, noch einmal zu fragen.

## 7. Alte Fassungen und Zurückziehen (erledigt, nur L3)

- „Knowledge DB“: Abschnitt öffnen, „Ganzes Dokument zurückziehen“, Begründung. Reiter „Alte Fassungen“: Liste, Text erst beim Öffnen.
  `intact: false` ist als Fehler hervorgehoben, dann ohne Text.

## 8. Entwurf, der nur Abschnitte streicht

- `diff.hunks` kann leer sein, dann steht die Änderung allein in `removedChunkIds`. Die Oberfläche zeigt die entfallenden Klauseln, darüber
  aber „0 Chunk Modified“. Erwartet: bei leeren `hunks` diese Überschrift weglassen.
- `summary` nennt die Zahl der Konflikte über die sechs gezeigten hinaus. Sie kommen beim ersten Freigabeversuch dazu (Abschnitt 5).
