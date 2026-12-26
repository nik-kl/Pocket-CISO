#!/usr/bin/env python3
"""Invented pairs of similar sections: does the conflict check at import tell a contradiction from a mere likeness?

    PYTHONPATH=. engine/.venv/bin/python eval/conflict_pairs.py        # uses the configured models, writes nothing

Per pair: what the rules say about the sections, which two sentences the model sees, and its verdict. The last line counts hits and false alarms.
Every pair is treated as chosen by the vector pre-selection. The texts are made up; never tune a rule to a single one of them.
"""
from __future__ import annotations

# (section A, text A, section B, text B, words of the sentence in dispute in A and in B)
CONTRADICTIONS = [
    ("§3 Kennwörter", "Kennwörter müssen mindestens 14 Zeichen lang sein. Sie werden gegen eine Liste bekannter Kennwörter geprüft. Ein Wechsel ist nur bei Verdacht nötig.",
     "§2 Tipps für den Alltag", "Sperren Sie den Bildschirm beim Verlassen des Platzes. Kennwörter müssen mindestens 8 Zeichen lang sein. Öffnen Sie keine unbekannten Anhänge. Melden Sie verlorene Geräte sofort.", "14 Zeichen", "8 Zeichen"),
    ("§7 Kontenprüfung", "Alle Benutzerkonten werden vierteljährlich durch die Abteilungsleitung geprüft. Nicht bestätigte Konten werden gesperrt.",
     "§4 Zugriff", "Zugriff wird nur bei Bedarf vergeben. Alle Benutzerkonten werden jährlich durch die Abteilungsleitung geprüft.", "vierteljährlich", "jährlich"),
    ("§5 Wechseldatenträger", "Private USB-Sticks dürfen an Arbeitsplatzrechnern nicht verwendet werden. Ausnahmen genehmigt die IT-Leitung.",
     "§9 Datenaustausch", "Für große Dateien steht ein Austauschordner bereit. Private USB-Sticks dürfen an Arbeitsplatzrechnern verwendet werden, wenn sie vorher geprüft wurden.", "nicht verwendet", "vorher geprüft"),
    ("§2 Fernzugriff", "Der Fernzugriff ist nur über das VPN der Firma erlaubt. Die Verbindung wird protokolliert.",
     "§6 Arbeiten unterwegs", "Achten Sie auf Blickschutz in der Bahn. Der Fernzugriff ist auch ohne VPN der Firma erlaubt, wenn die Webseite verschlüsselt ist.", "nur über das VPN", "auch ohne VPN"),
    ("§8 Vorfälle", "Sicherheitsvorfälle sind innerhalb von 4 Stunden an die Leitstelle zu melden. Beweise dürfen nicht verändert werden.",
     "§3 Meldeweg", "Ansprechpartner stehen im Intranet. Sicherheitsvorfälle sind innerhalb von 24 Stunden an die Leitstelle zu melden.", "4 Stunden", "24 Stunden"),
    ("§4 Freigaben", "Bestellungen über 5000 Euro gibt die Geschäftsführung frei. Angebote sind zu vergleichen.",
     "§2 Einkauf", "Drei Angebote sind einzuholen. Bestellungen über 5000 Euro gibt die Abteilungsleitung frei.", "Geschäftsführung", "Abteilungsleitung"),
    ("§6 Besucher", "Besucher werden im Gebäude immer begleitet. Der Ausweis ist sichtbar zu tragen.",
     "§1 Empfang", "Besucher tragen sich in die Liste ein. Besucher dürfen sich im Gebäude ohne Begleitung bewegen, sobald sie einen Ausweis haben.", "immer begleitet", "ohne Begleitung"),
    ("§3 Updates", "Kritische Updates werden innerhalb von 7 Tagen auf allen Servern eingespielt. Vorher wird eine Sicherung erstellt.",
     "§5 Serverbetrieb", "Server stehen im Rechenraum. Kritische Updates werden innerhalb von 30 Tagen auf allen Servern eingespielt. Wartungsfenster ist Sonntag.", "7 Tagen", "30 Tagen"),
    ("§9 Notfallübung", "Die Notfallübung findet alle sechs Monate statt. Das Ergebnis wird der Leitung berichtet.",
     "§7 Übungen", "Neue Mitarbeitende erhalten eine Einweisung. Die Notfallübung findet einmal im Jahr statt.", "sechs Monate", "einmal im Jahr"),
    ("§2 Private Nutzung", "Die private Nutzung des Firmen-E-Mail-Kontos ist untersagt. Verstöße werden der Personalabteilung gemeldet.",
     "§4 E-Mail", "Anhänge sind auf 20 MB begrenzt. Die private Nutzung des Firmen-E-Mail-Kontos ist in geringem Umfang gestattet.", "untersagt", "gestattet"),
    ("§5 Löschung", "Bewerbungsunterlagen werden sechs Monate nach der Absage gelöscht. Verantwortlich ist die Personalabteilung.",
     "§8 Aufbewahrung", "Verträge liegen im Archiv. Bewerbungsunterlagen werden zwei Jahre nach der Absage gelöscht.", "sechs Monate", "zwei Jahre"),
    ("§4 Backups", "Backups are tested every quarter. The result is recorded by the operations team.",
     "§6 Restore", "Restores need a ticket. Backups are tested once a year by the operations team.", "every quarter", "once a year"),
]
# (section A, text A, section B, text B): alike in topic or wording, no contradiction
ALIKE = [
    ("§3 Kennwörter", "Kennwörter müssen mindestens 12 Zeichen lang sein. Sie dürfen nicht weitergegeben werden.", "§5 Anmeldung", "Kennwörter müssen mindestens zwölf Zeichen lang sein. Nach fünf Fehlversuchen wird das Konto gesperrt."),
    ("§7 Kontenprüfung", "Benutzerkonten werden halbjährlich geprüft.", "§2 Konten", "Benutzerkonten werden alle 6 Monate geprüft."),
    ("§7 Kontenprüfung", "Benutzerkonten werden quartalsweise geprüft.", "§2 Konten", "Benutzerkonten werden alle 90 Tage geprüft."),
    ("§1 Übungen", "Notfallübungen finden einmal im Jahr statt.", "§3 Übungen", "Notfallübungen werden jährlich durchgeführt und protokolliert."),
    ("§5 Schulung", "Alle Mitarbeitenden besuchen jährlich eine Schulung zur Informationssicherheit.", "§6 Testmails", "Die IT verschickt monatlich Testmails, um Phishing zu üben."),
    ("§4 Virenschutz", "Virensignaturen werden täglich aktualisiert.", "§5 Schwachstellen", "Server werden wöchentlich auf Schwachstellen untersucht."),
    ("§2 Sicherung", "Die Datenbank wird stündlich gesichert.", "§3 Rücksicherung", "Die Rücksicherung der Datenbank wird jährlich getestet."),
    ("§6 Besucher", "Besucher werden im Gebäude begleitet.", "§2 Lieferanten", "Lieferanten melden sich am Tor und werden zur Rampe geschickt."),
    ("§8 Vorfälle", "Sicherheitsvorfälle sind unverzüglich an die Leitstelle zu melden.", "§9 Behörden", "Die Leitstelle meldet erhebliche Sicherheitsvorfälle innerhalb von 24 Stunden an die Behörde."),
    ("§8 Vorfälle", "Der Verlust eines Laptops ist sofort zu melden.", "§3 Geräte", "Der Verlust eines Schlüssels ist sofort dem Empfang zu melden."),
    ("§5 Datenträger", "Private USB-Sticks sind verboten.", "§6 Datenträger", "USB-Sticks der Firma sind verschlüsselt und werden von der IT ausgegeben."),
    ("§2 Fernzugriff", "Der Fernzugriff erfolgt über das VPN.", "§4 WLAN", "Gäste nutzen das Gäste-WLAN, das vom Firmennetz getrennt ist."),
    ("§4 Freigaben", "Bestellungen über 5000 Euro gibt die Geschäftsführung frei.", "§5 Freigaben", "Bestellungen bis 5000 Euro gibt die Abteilungsleitung frei."),
    ("§3 Updates", "Kritische Updates werden innerhalb von 7 Tagen eingespielt.", "§4 Updates", "Kritische Updates werden vor dem Einspielen auf einem Testsystem geprüft."),
    ("§9 Archiv", "Rechnungen werden 7 Jahre aufbewahrt.", "§8 Archiv", "Rechnungen werden sieben Jahre im Archiv aufbewahrt und danach vernichtet."),
    ("§5 Löschung", "Bewerbungsunterlagen werden nach der Absage gelöscht.", "§6 Löschung", "Personalakten werden nach dem Austritt archiviert."),
    ("§1 Geltung", "Diese Richtlinie gilt für alle Mitarbeitenden.", "§1 Geltungsbereich", "Dieses Dokument gilt für alle Mitarbeitenden und externen Dienstleister."),
    ("§1 Zuständigkeit", "Verantwortlich für dieses Dokument ist die IT-Leitung.", "§1 Zuständigkeit", "Verantwortlich für dieses Dokument ist die Personalabteilung."),
    ("§9 Überprüfung", "Diese Richtlinie wird jährlich überprüft.", "§7 Pflege", "Dieses Merkblatt wird bei Bedarf überarbeitet."),
    ("§7 Verstöße", "Verstöße gegen diese Richtlinie können arbeitsrechtliche Folgen haben.", "§9 Verstöße", "Verstöße sind der Führungskraft zu melden."),
    ("§3 Verschlüsselung", "Laptops werden mit einer Festplattenverschlüsselung ausgeliefert.", "§4 Verschlüsselung", "E-Mails mit Kundendaten werden verschlüsselt versendet."),
    ("§2 Anmeldung", "Für privilegierte Konten ist ein zweiter Faktor Pflicht.", "§3 Anmeldung", "Für den Fernzugriff ist ein zweiter Faktor Pflicht."),
    ("§6 Protokolle", "Protokolle werden 90 Tage aufbewahrt.", "§5 Kameras", "Aufnahmen der Kameras werden nach 72 Stunden überschrieben."),
    ("§4 Backups", "Backups are encrypted and stored at a second site.", "§6 Restore", "Restores are requested by ticket and approved by the owner of the data."),
    ("§2 Cloud", "Kundendaten dürfen nur in freigegebenen Cloud-Diensten gespeichert werden.", "§5 Cloud", "Neue Cloud-Dienste gibt der Informationssicherheitsbeauftragte frei."),
]


def main() -> None:
    from engine import staging
    from engine.llm import EMBEDDER, OLLAMA
    model = OLLAMA.judge_model()
    print(f"Sprachmodell: {model or 'keines, nur Regeln'} · Suchmodell: {EMBEDDER.engine_id()}\n")
    counts: dict[tuple[str, str], int] = {}
    for kind, pairs in (("Widerspruch", CONTRADICTIONS), ("ähnlich", ALIKE)):
        for (sa, a, sb, b, *_), closest in zip(pairs, staging._closest_sentences([(p[1], p[3]) for p in pairs], EMBEDDER.engine_id())):
            rules = staging._rule_conflict(a, b)["has_conflict"]
            verdict = staging.check_conflict({"doc": "Neu.md", "section": sa, "text": closest[0]}, {"doc": "Bestand.md", "section": sb, "text": closest[1]}) if model and closest else None
            said = verdict["has_conflict"] if verdict else None
            for name, hit in (("Regeln", rules), ("KI", bool(said)), ("gemeldet", rules or bool(said)), ("KI ohne verwertbares Urteil", bool(model) and verdict is None)):
                counts[kind, name] = counts.get((kind, name), 0) + hit
            print(f"{kind}: Regeln {'ja' if rules else 'nein'}, KI {'-' if said is None else 'ja' if said else 'nein'}\n  A: {closest and closest[0]}\n  B: {closest and closest[1]}")
    for kind, pairs in (("Widerspruch", CONTRADICTIONS), ("ähnlich", ALIKE)):
        print(f"\n{kind} ({len(pairs)}): " + ", ".join(f"{name} {n}" for (k, name), n in counts.items() if k == kind), end="")
    print()


if __name__ == "__main__":
    main()
