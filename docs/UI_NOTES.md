# UI-Notizen: was offen ist

Stand 26.12.2026, am Code von `main` geprüft. Die Befunde vom 14.12.2026 (202 als roter Fehler, Liste lädt nicht nach, fehlender Hinweis auf
Überlast, „0 Chunk Modified“, Texte zu `DB_MISSING`) sind behoben; der frühere Text steht in der Git-Historie, die Bilder dazu in [`ui-shots/`](ui-shots/).

**Grundregel:** Nichts anzeigen, was das System nicht tut. Früher standen dort Jira-Versand, Entra-ID-Gruppen und erfundene Zeilennummern.

## Offen

1. **Konflikte, die keine Widersprüche sind** (`conflict.kind`: `truncated` = Dokument abgeschnitten, ab 1000 Abschnitten; `draft` = Entwurf laut Dokument;
   `downgrade` = niedrigere Leserolle). Die Karte in `CisoDiffDashboard.tsx` behandelt sie wie jeden Konflikt:
   - Überschrift „Widerspruch zu einem gültigen Dokument“ und „Ähnlichkeit 1.00“. Erwartet: eigener Titel, keine Ähnlichkeit.
   - „Aufgabe anlegen“ wird angeboten, obwohl eine Aufgabe diese Konflikte nie löst. Ist sie erledigt, gilt der Konflikt in der Oberfläche als gelöst und
     „Freigeben“ wird aktiv; der Server lehnt ab, weil hier nur „Trotz Konflikt freigeben“ mit Begründung hilft.
2. **Sync-Meldung:** nennt bei mehreren fehlerhaften Dateien nur die erste mit Grund. Der Hintergrund-Abgleich meldet Fehler nur im Audit-Log.
3. **Audit-Log:** `ANCHOR_BROKEN` hat keine eigene Hervorhebung.
4. **Warteschlange:** Nach 8 s steht „Prüfung läuft noch“. Wie viele Fragen davor warten, sagt die Oberfläche nicht.

## Womit geprüft wurde

- Chromium, 360 bis 1440 px, hell und dunkel.
- WebKitGTK 2.52 (die Engine hinter Safari, nicht Safari selbst), 26.12.2026, 1360 und 390 px, ohne Sprachmodell: Anmeldung, Einreichen, Freigabe, neue
  Fassung, Frage, alte Fassungen, Zurückziehen, Bericht.
- Nicht geprüft: echtes Safari auf macOS und iOS, der Ausdruck selbst, Vorlesesoftware.

## Verhalten der Schnittstelle, das die Oberfläche kennen muss

- `202 STILL_RUNNING`: Der Import läuft weiter, kein Fehler. Die Freigabeliste lädt alle 15 s nach.
- `approve`: 409 `CONFLICTS_ADDED` bei neuen Konflikten, auch mit Override; sie stehen danach in `diff.conflicts`, die zweite Freigabe läuft wie gewohnt.
  409 `REPLACEMENT_UNDECIDED`, bis L3 entschieden hat, ob der Entwurf ein ähnliches Dokument ersetzt.
- `approve` nimmt optional `minRole` (nur neue Dokumente, sonst 400 `ROLE_FIXED`). Unter einer von einer Person gewählten Rolle ist `overrideReason` Pflicht
  (400 `ROLE_REASON_REQUIRED`), bei Dokumenten aus dem Eingangsordner nicht.
- `conflict.hunkId` nennt den neuen Abschnitt; fehlt es, verweist die Oberfläche auf die Änderungen.
- `diff.hunks` kann leer sein, dann steht die Änderung allein in `removedChunkIds`.
- Beispielfragen, Demo-Passwörter und Zurücksetzen erscheinen nur im Demo-Modus (`snapshot.demo`).
- Alte Fassungen (nur L3): `intact: false` wird als Fehler gezeigt, dann ohne Text.
