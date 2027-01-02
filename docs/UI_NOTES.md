# UI-Notizen: was offen ist

Stand 26.12.2026, am Code von `main` geprüft. Die Befunde vom 14.12.2026 (202 als roter Fehler, Liste lädt nicht nach, fehlender Hinweis auf
Überlast, „0 Chunk Modified“, Texte zu `DB_MISSING`) sind behoben; der frühere Text steht in der Git-Historie, die Bilder dazu in [`ui-shots/`](ui-shots/).

**Grundregel:** Nichts anzeigen, was das System nicht tut. Früher standen dort Jira-Versand, Entra-ID-Gruppen und erfundene Zeilennummern.

## Gestaltung

- **Mappe:** Ein Dokument ist überall eine Mappe mit dem Dateinamen am Reiter (`Folder`).
- **Nichts bewegt sich:** keine Animationen, keine Übergänge.
- **Klartext:** „Alle“, „IT und CISO“, „Nur CISO“ statt L1 bis L3; „Protokoll“ statt Audit-Log. Hashes, Kennungen und Messwerte stehen eingeklappt.
- **Freigabe:** eine Seite von oben nach unten, unten steht immer, was noch offen ist.
- **Testversion:** Der Hinweis steht fest über jeder Ansicht und im Fenstertitel, ohne Schalter. Er kommt erst weg, wenn das Produkt keine Testversion mehr ist.
- **Farben** nur aus `globals.css`: Text mindestens 4,5:1. Knöpfe mindestens 44 px hoch.

## Offen

1. **Sync-Meldung:** nennt bei mehreren fehlerhaften Dateien nur die erste mit Grund. Der Hintergrund-Abgleich meldet Fehler nur im Audit-Log.
2. **Protokoll:** `ANCHOR_BROKEN` hat keine eigene Hervorhebung.
3. **Warteschlange:** Nach 8 s steht „Prüfung läuft noch“. Wie viele Fragen davor warten, sagt die Oberfläche nicht.

## Womit geprüft wurde

- Neue Oberfläche, 26.12.2026, im Demo-Modus ohne Sprachmodell (KI-Antworten mit nachgestellten Daten): Chromium 360, 390 und 1360 px, hell und dunkel, mit
  Kontrast je Text. WebKitGTK 2.52 (die Engine hinter Safari, nicht Safari selbst) 390 und 1360 px: Frage, Anmeldung, Freigabeseite, Bestand.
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
