# UI-Notizen für den UI-Branch

Die UI ist auf `engine-v3` eingefroren. Hier steht, wo sie auf neue, additive API-Antworten nicht passend reagiert.
Geprüft am 14.12.2026 mit Headless-Chromium gegen `next start` (Produktionsmodus, Build von `engine-v3`).
Screenshots (außerhalb des Repos):
`~/Library/Application Support/Claude/side-session-notes/local_4dbb98b2-b389-43c2-8606-dba6470e24b9/ui-shots-2026-12-14/`

Nichts bricht: keine JS-Fehler, keine leere Seite, die Freigabe bleibt gesperrt, wo der Server sie sperrt.

## 1. `202 STILL_RUNNING` bei „Sync Inbox“ und Upload

Antwort: `{ ok: false, status: 202, code: "STILL_RUNNING", error: "Das Python-Backend arbeitet noch …" }`.

| Feld | Ist | Erwartet | Screenshot |
|---|---|---|---|
| Toast nach „Sync Inbox“ | rot (Fehler-Ton), Text der Antwort | neutral/Info: der Import läuft weiter, es ist kein Fehler | `running-3-after-202.png` |
| Freigabeliste | bleibt leer: nur der Backend-Status wird regelmäßig nachgeladen (alle 8 s), die Liste nicht | nach 202 weiter nachladen, bis `pendingCount` steigt, und das neue Diff auswählen | `running-3-after-202.png` |
| Knopf „Sync Inbox“ | sofort wieder aktiv | in Ordnung (erneutes Auslösen ist sicher); schöner: „läuft noch“ anzeigen | `running-2-while-waiting.png` |
| Upload-Dialog (`stage_file`) | nicht im Browser geprüft; laut Code wird `error` als Fehler gezeigt | wie oben: Hinweis statt Fehler | – |

## 2. Abgeschnittenes Dokument (`conflict.kind === "truncated"`)

Ein Dokument mit mehr als 200 Abschnitten kommt mit einem Konflikt `kind: "truncated"` (Abschnitt „Dokumentumfang“,
Zitat „200 von N Abschnitten“), `summary` beginnt mit „ABGESCHNITTEN: …“, `stats.truncatedFrom = N`; der Sync-Bericht
hat `staged[].truncated`. Der Server gibt nur mit Override und Begründung frei, auch wenn ein Ticket dazu erledigt ist.

| Feld | Ist | Erwartet | Screenshot |
|---|---|---|---|
| Kopf der Konfliktkarte | „Cross-Document Conflict“, „similarity 1.00“ | eigener Titel („Dokument abgeschnitten“), keine Ähnlichkeit | `truncated-2-after-sync.png` |
| Tabelle der Karte | „Staged Rule“ = erster Abschnitt, „Conflicting Existing Document“ = dasselbe Dokument | nur die Meldung und „200 von N Abschnitten“ | `truncated-2-after-sync.png` |
| Knopf „Create Sync-Ticket for Conflicting Doc“ | wird angeboten; legt ein Ticket für das Dokument selbst an | für `kind` (auch `"draft"`) nicht anbieten: ein Ticket löst diesen Konflikt nie | `truncated-4-after-ticket-click.png` |
| Zähler „ungelöster Konflikt“ | zählt einen Konflikt als gelöst, sobald sein Ticket erledigt ist (`!c.ticketResolved`) | Konflikte mit `kind` bleiben offen; sonst ist „Approve“ aktiv und der Server lehnt ab | Code `CisoDiffDashboard.tsx:62`, nicht im Browser nachgestellt |
| Bestätigungsdialog | „Override aktiv: … bleibt widersprüchlich.“ | „… wird unvollständig übernommen (200 von N Abschnitten).“ | `truncated-6-approve-dialog.png` |
| Toast nach „Sync Inbox“ | „1 Dokument automatisch gestaged … (1 Konflikt)“ | zusätzlich `staged[].truncated` nennen | `truncated-2-after-sync.png` |
| Zusammenfassung | zeigt „ABGESCHNITTEN: 200 von 250 Abschnitten · …“ | in Ordnung | `truncated-2-after-sync.png` |
| Override mit Begründung | Häkchen + Text (≥ 10 Zeichen) schaltet „Approve“ frei | in Ordnung | `truncated-5-override-reason.png` |

## 3. Sonstiges aus Runde 2

- Audit-Aktionen `ANCHOR_BROKEN` und `INBOX_FAILED` erscheinen im Audit-Log als gewöhnliche Zeilen (Status `FAILED`);
  eine eigene Hervorhebung fehlt. Nicht im Browser geprüft.
- `main` muss `next` auf 16.4.5 nachziehen (siehe Commit 8a4c3f6).
