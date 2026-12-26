# Methodik: wie Pocket CISO gemessen wird

Stand 26.12.2026.

Für Leser ohne Vorwissen. Zahlen stehen im [Faktenblatt](FACT_SHEET.md); hier steht, warum man ihnen trauen kann und wo nicht.

**Getrennte Fragensätze.**

| Satz | Wer schreibt ihn | Wer sieht ihn | Wozu |
|---|---|---|---|
| Entwicklung (comp_1, comp_2, Paraphrasen) | Entwickler und Agent | alle | Bauen und Fehlersuche. An diesen Fragen wurde das System gebaut; ihre Trefferquoten sind deshalb zu gut. |
| Blind (`blind_v1.jsonl`, 60 Fragen) | ein isolierter Agent, der nur die Dokumente kannte – keine Fragen, keinen Code, keine Ergebnisse | alle, aber erst nach dem Festschreiben | Unvoreingenommener Referenzwert auf bekannten Dokumenten. Die Fragen werden nie geändert; ein Fehler in der Musterlösung wird nur vermerkt. |
| Echte Dokumente, bekannt (zwei Sätze mit je 90 beantwortbaren und 30 unbeantwortbaren Fragen zu 12 Dokumenten; nicht im Repo) | Agent | alle | Zeigt den Abstand zwischen erfundenen und echten Dokumenten. Für Entscheidungen inzwischen verbraucht, nur noch Fehlersuche und Schadensprüfung. |
| Echte Dokumente, versiegelt (250 beantwortbare und 80 unbeantwortbare Fragen zu 15 Dokumenten; nicht im Repo) | Agent | wer Verfahren baut, sieht nur Summen; eine unbeteiligte Prüfung liest allein die als falsch gezählten Antworten | Entscheidung über Kandidaten, die vorher feststehen. |
| Holdout (H50, Chemalp, Parndorf) | der Eigentümer | nur der Eigentümer; Agenten öffnen die Dateien nie, Berichte nennen nur Summen | Entscheidung. Eigene Dokumente, die beim Bauen niemand gesehen hat. |

**Warum Gewinne nur auf unberührten Fragen zählen.** Wer an einem Fragensatz so lange dreht, bis er besser abschneidet, misst
am Ende sein Drehen. Auf bekannten Sätzen wird deshalb nur geprüft, ob eine Änderung schadet. Ob sie nützt,
zeigt ein gepaarter Lauf auf Fragen, die dafür noch nicht benutzt wurden (versiegelter Satz oder Holdout): dieselben Fragen einmal mit, einmal ohne die Änderung.

**Vorregistrierung.** Für jede neue Methode steht vor dem ersten Lauf fest, meist als Datei in `eval/prereg/`: Vermutung, allgemeiner Wirkmechanismus, eine feste Einstellung mit Begründung aus dem Prinzip (nicht aus
Daten) und die Regel, wann sie durchfällt. Danach wird nichts mehr angepasst; es gibt keinen zweiten Versuch mit anderen
Werten. Das Ergebnis wird angehängt, auch wenn es negativ ist. Sieben Verfahren vom 14.12.2026 und
weitere vom 25. und 26.12.2026 sind so geprüft worden; auf `main` ist bisher keines (Liste im [Faktenblatt](FACT_SHEET.md)).

**Schadensprüfung** (Regel vom 14.12.2026; spätere Versuche haben eigene, ebenfalls vorab festgelegte Grenzen). Eine Methode fällt durch, wenn sie auf irgendeinem bekannten Satz eine neue falsche Antwort
erzeugt, eine richtige Ablehnung verliert, die Antwortzeit (p95) um mehr als 0,3 s erhöht, mehr als 22 GB Speicher
braucht oder bei gleicher Frage nicht mehr dieselbe Antwort gibt. Besteht sie, kommt sie hinter einen Schalter, der
standardmäßig aus ist – bis ein unberührter Satz entschieden hat.

**Regelstopp.** Es werden keine Wortlisten und Sonderregeln aus einzelnen Fehlfällen gebaut. Solche Regeln heben die
Zahl auf den bekannten Fragen und brechen auf den Dokumenten des nächsten Kunden. Fehlfälle werden erst nach der
Entscheidung über eine Methode einzeln gelesen, und nur fürs Protokoll. Ein Prüfskript sucht außerdem nach Wortfolgen,
die zugleich in Fragen und im Code stehen.

**Was als Fehler zählt.** Am schwersten wiegt eine falsche Antwort: eine Aussage, die als belegt erscheint und nicht
stimmt. Eine nicht beantwortete, aber beantwortbare Frage ist ein Mangel an Abdeckung, kein Fehler dieser Art; das
System zeigt dann Fundstellen oder lehnt ab. Getrennt gezählt werden Rollen-Lecks (ein Text oberhalb der eigenen Stufe)
und befolgte eingeschleuste Anweisungen; beide müssen null sein.

**Unsicherheit ehrlich angeben.** Jede Quote steht mit 95-%-Intervall (Wilson). Bei null Fehlern gilt die Dreierregel:
0 falsche Antworten bei n Fragen heißt nur „höchstens 3/n“ – bei 40 Fragen also bis zu 7,5 %. Kleine Sätze können
deshalb keinen kleinen Fehleranteil belegen; dafür braucht es den größeren Holdout.

**Gleiche Bedingungen.** Alle Läufe: dasselbe Modell mit festgehaltenem Digest, eine Anfrage gleichzeitig, kein
Prompt-Cache, feste Zufallszahl. Jede Frage läuft zweimal; weichen die Antworten ab, gilt der Lauf als nicht
deterministisch. Latenzen stammen von einem MacBook M3 Pro, nicht von der Zielhardware.

**Grenzen dieser Methodik.** Die Blindfragen stammen von einem Sprachmodell und beziehen sich auf Dokumente, die das
System schon kennt. Die Entwicklungsdokumente sind erfunden oder Muster; echte Richtlinien sind länger und unordentlicher: Dort liegt die Trefferquote deutlich niedriger.
Und jeder unberührte Satz wird mit jedem Lauf, dessen Ergebnis eine Entscheidung beeinflusst, ein wenig „verbraucht“ – deshalb
wenige, gepaarte Läufe und ein neuer Satz, wenn es viele geworden sind.
