/** Section text without Markdown marks. Display only: storage, hash, search and the comparison before approval keep the original. */
export function plainText(text: string): string {
  return text
    .replace(/(^|\s)> - /g, "\n• ")
    .replace(/(^|\s)> (?=\*\*\S)/g, "$1") // a quote mark, never the "greater than" of a rule
    .replace(/(?<![\w/])\*\*(\S(?:[^*]*\S)?)\*\*/g, "$1")
    .replace(/(^|\s)\*(\S(?:[^*]*\S)?)\*(?=\s|$)/g, "$1$2")
    .replace(/`([^`]+)`/g, "$1");
}

/** A whole section for people: the chunker's "Tabelle [§…]:" row label is dropped, every row becomes a "Spalte: Wert" list. */
export function readableChunk(content: string): string {
  return plainText(content)
    .split(/\s*Tabelle \[[^\]]*\]:\s*/)
    .map((part, i) => (i === 0 ? part : part.split(" | ").join("\n")))
    .filter((part) => part.trim())
    .join("\n\n");
}
