import { RowportError } from "./client";
import type { Locale } from "./types";

/** Every string the widget shows. Issue messages are not here: the server sends them localized. */
const strings = {
  "step.upload": { en: "Upload", ro: "Încărcare" },
  "step.match": { en: "Match columns", ro: "Potrivire coloane" },
  "step.review": { en: "Review", ro: "Verificare" },
  "step.done": { en: "Done", ro: "Gata" },
  "steps.label": { en: "Import progress", ro: "Progresul importului" },
  "step.of": { en: "Step {n} of {total}", ro: "Pasul {n} din {total}" },

  cancel: { en: "Cancel", ro: "Renunță" },
  back: { en: "Back", ro: "Înapoi" },
  continue: { en: "Continue", ro: "Continuă" },
  retry: { en: "Try again", ro: "Încearcă din nou" },
  loading: { en: "Loading…", ro: "Se încarcă…" },
  empty: { en: "(empty)", ro: "(gol)" },

  "upload.title": { en: "Upload your file", ro: "Încarcă fișierul" },
  "upload.drop": { en: "Drag a file here", ro: "Trage un fișier aici" },
  "upload.dropActive": { en: "Drop the file to upload it", ro: "Eliberează fișierul pentru a-l încărca" },
  "upload.or": { en: "or", ro: "sau" },
  "upload.choose": { en: "Choose a file", ro: "Alege un fișier" },
  "upload.accepted": { en: "Accepted files: {extensions}", ro: "Fișiere acceptate: {extensions}" },
  "upload.limit": { en: "Up to {size}.", ro: "Cel mult {size}." },
  "upload.limitRows": { en: "Up to {size} and {rows}.", ro: "Cel mult {size} și {rows}." },
  "upload.uploading": { en: "Uploading {name}…", ro: "Se încarcă {name}…" },
  "upload.progress": { en: "Upload progress", ro: "Progresul încărcării" },
  "upload.reading": { en: "Reading {name}…", ro: "Se citește {name}…" },
  "upload.badType": {
    en: "“{name}” is not a file this importer can read. Accepted files: {extensions}.",
    ro: "„{name}” nu este un fișier pe care îl putem citi. Fișiere acceptate: {extensions}.",
  },
  "upload.oneFile": { en: "Upload one file at a time.", ro: "Încarcă câte un singur fișier." },
  "upload.replace": { en: "Choose another file", ro: "Alege alt fișier" },
  "upload.keep": { en: "Keep the current file", ro: "Păstrează fișierul curent" },
  "upload.sheet": { en: "Sheet", ro: "Foaie" },
  "upload.headerRow": { en: "Column names are on", ro: "Numele coloanelor sunt pe" },
  "upload.rowN": { en: "Row {n}", ro: "Rândul {n}" },
  "upload.noHeader": { en: "My file has no header row", ro: "Fișierul meu nu are rând de antet" },
  "upload.detect": { en: "Detect automatically", ro: "Detectează automat" },
  "upload.preview": { en: "Preview", ro: "Previzualizare" },
  "upload.previewHint": {
    en: "The first rows of your file. Check that the highlighted row holds the column names.",
    ro: "Primele rânduri din fișier. Verifică dacă rândul evidențiat conține numele coloanelor.",
  },
  "upload.previewHintNoHeader": {
    en: "The first rows of your file. Columns are numbered because the file has no header row.",
    ro: "Primele rânduri din fișier. Coloanele sunt numerotate pentru că fișierul nu are rând de antet.",
  },
  "upload.headerBadge": { en: "Header", ro: "Antet" },
  "upload.line": { en: "Line", ro: "Linia" },
  "upload.emptyFile": { en: "This file has no data rows.", ro: "Fișierul nu are rânduri cu date." },
  "upload.updating": { en: "Reading the file again…", ro: "Se recitește fișierul…" },
  "upload.headTitle": { en: "First lines of your file", ro: "Primele linii din fișier" },
  "upload.headHint": {
    en: "Choose the line that holds the column names. Lines above it are skipped.",
    ro: "Alege linia care conține numele coloanelor. Liniile de deasupra ei sunt ignorate.",
  },
  "upload.headHintNoHeader": {
    en: "Every line is read as data and the columns are numbered. Choose a line if it holds the column names.",
    ro: "Toate liniile sunt citite ca date, iar coloanele sunt numerotate. Alege o linie dacă ea conține numele coloanelor.",
  },
  "upload.headGroup": { en: "Header row", ro: "Rândul de antet" },
  "upload.headUse": { en: "Line {n}: use as the header row", ro: "Linia {n}: folosește-o ca rând de antet" },
  "upload.headSkipped": { en: "skipped", ro: "ignorată" },
  "upload.headerOn": { en: "Column names are on line {n}.", ro: "Numele coloanelor sunt pe linia {n}." },
  "upload.headerNone": { en: "No header row: the columns are numbered.", ro: "Fără rând de antet: coloanele sunt numerotate." },
  "upload.columnN": { en: "Column {n}", ro: "Coloana {n}" },
  "upload.textWrong": { en: "The text looks wrong?", ro: "Textul arată greșit?" },
  "upload.textWrongHint": {
    en: "If accented letters are garbled, or everything sits in one column, choose how the file is read.",
    ro: "Dacă literele cu diacritice apar greșit sau totul stă într-o singură coloană, alege cum este citit fișierul.",
  },
  "upload.encoding": { en: "Encoding", ro: "Codificare" },
  "upload.delimiter": { en: "Delimiter", ro: "Separator" },
  "upload.readAs": { en: "Read as: {encoding} · {delimiter}", ro: "Citit ca: {encoding} · {delimiter}" },
  "encoding.utf8": { en: "UTF-8", ro: "UTF-8" },
  "encoding.cp1250": { en: "Windows-1250 (Central European)", ro: "Windows-1250 (Europa Centrală)" },
  "encoding.cp1252": { en: "Windows-1252 (Western European)", ro: "Windows-1252 (Europa de Vest)" },
  "encoding.utf16": { en: "UTF-16", ro: "UTF-16" },
  "delimiter.comma": { en: "Comma (,)", ro: "Virgulă (,)" },
  "delimiter.semicolon": { en: "Semicolon (;)", ro: "Punct și virgulă (;)" },
  "delimiter.tab": { en: "Tab", ro: "Tab" },
  "delimiter.pipe": { en: "Vertical bar (|)", ro: "Bară verticală (|)" },
  "upload.moreColumns": { en: "Not shown here: {columns}.", ro: "Nu sunt afișate aici: {columns}." },

  "match.title": { en: "Match columns", ro: "Potrivește coloanele" },
  "match.intro": {
    en: "Choose which column of your file fills each field. We matched what we could.",
    ro: "Alege ce coloană din fișier completează fiecare câmp. Am potrivit ce am putut.",
  },
  "match.field": { en: "Field", ro: "Câmp" },
  "match.column": { en: "Column in your file", ro: "Coloana din fișier" },
  "match.samples": { en: "Sample values", ro: "Exemple de valori" },
  "match.dontImport": { en: "Don't import", ro: "Nu importa" },
  "match.usedBy": { en: "{column} (used by {field})", ro: "{column} (folosită de {field})" },
  "match.required": { en: "Required", ro: "Obligatoriu" },
  "match.byName": { en: "Matched by name", ro: "Potrivit după nume" },
  "match.byContent": { en: "Matched by content", ro: "Potrivit după conținut" },
  "match.manual": { en: "Chosen by you", ro: "Ales de tine" },
  "match.none": { en: "Not matched", ro: "Fără coloană" },
  "match.noSamples": { en: "No values in the first rows", ro: "Nicio valoare în primele rânduri" },
  "match.example": { en: "e.g. {example}", ro: "de ex. {example}" },
  "match.requiredMissing": {
    en: "Required fields without a column: {fields}. You can continue, but every row will be flagged until they are filled in.",
    ro: "Câmpuri obligatorii fără coloană: {fields}. Poți continua, dar fiecare rând va fi marcat până când sunt completate.",
  },
  "match.unused": { en: "Columns that will not be imported:", ro: "Coloane care nu vor fi importate:" },
  "match.allUsed": { en: "Every column of your file is used.", ro: "Toate coloanele din fișier sunt folosite." },
  "match.swapped": {
    en: "“{column}” now fills {field}. {other} took the previous column of {field}.",
    ro: "„{column}” completează acum {field}. {other} a primit coloana anterioară a câmpului {field}.",
  },
  "match.unmatchedOther": {
    en: "“{column}” now fills {field}. {other} is no longer matched.",
    ro: "„{column}” completează acum {field}. {other} nu mai are coloană.",
  },
  "match.checking": { en: "Checking {rows}…", ro: "Se verifică {rows}…" },
  "match.nothing": { en: "Match at least one field to continue.", ro: "Potrivește cel puțin un câmp pentru a continua." },
  "match.recheck": {
    en: "Changing the matching checks the whole file again. The corrections you made on the Review step will be lost.",
    ro: "Dacă schimbi potrivirea, tot fișierul este verificat din nou. Corecturile pe care le-ai făcut la pasul Verificare se vor pierde.",
  },

  "type.string": { en: "Text", ro: "Text" },
  "type.integer": { en: "Whole number", ro: "Număr întreg" },
  "type.number": { en: "Number", ro: "Număr" },
  "type.decimal": { en: "Decimal", ro: "Număr zecimal" },
  "type.boolean": { en: "Yes / no", ro: "Da / nu" },
  "type.date": { en: "Date", ro: "Dată" },
  "type.datetime": { en: "Date and time", ro: "Dată și oră" },
  "type.email": { en: "E-mail", ro: "E-mail" },
  "type.url": { en: "Link", ro: "Link" },
  "type.choice": { en: "Choice", ro: "Listă de valori" },

  "review.title": { en: "Review and fix", ro: "Verifică și corectează" },
  "review.rows": { en: "Rows", ro: "Rânduri" },
  "review.valid": { en: "Valid", ro: "Valide" },
  "review.invalid": { en: "With issues", ro: "Cu probleme" },
  "review.notes": { en: "How we read your file", ro: "Cum am citit fișierul" },
  "review.issues": { en: "Issues", ro: "Probleme" },
  "review.issuesHint": {
    en: "Select an issue to see its rows and fix them in bulk.",
    ro: "Selectează o problemă pentru a-i vedea rândurile și a le corecta în bloc.",
  },
  "review.noIssues": { en: "No issues left. Every row is ready to import.", ro: "Nu mai sunt probleme. Toate rândurile pot fi importate." },
  "review.showIssues": { en: "Show issues ({n})", ro: "Arată problemele ({n})" },
  "review.hideIssues": { en: "Hide issues ({n})", ro: "Ascunde problemele ({n})" },
  "review.replaceWith": { en: "Replace with", ro: "Înlocuiește cu" },
  "review.replaceLabel": { en: "Replace “{value}” with", ro: "Înlocuiește „{value}” cu" },
  "review.apply": { en: "Apply", ro: "Aplică" },
  "review.applyAll": { en: "Apply all suggestions ({n})", ro: "Aplică toate sugestiile ({n})" },
  "review.moreValues": { en: "Showing the {shown} most frequent of {total}.", ro: "Sunt afișate cele mai frecvente {shown} din {total}." },
  "review.times": { en: "×{n}", ro: "×{n}" },
  "review.replaced": { en: "Replaced {cells}.", ro: "Am înlocuit {cells}." },
  "review.removed": { en: "Removed {rows}.", ro: "Am eliminat {rows}." },
  "review.saved": { en: "Saved.", ro: "Salvat." },
  "review.duplicate": { en: "Repeats a value from an earlier row.", ro: "Repetă o valoare dintr-un rând anterior." },
  "review.filter": { en: "Rows shown", ro: "Rânduri afișate" },
  "review.all": { en: "All rows", ro: "Toate rândurile" },
  "review.onlyInvalid": { en: "Only rows with issues", ro: "Doar rândurile cu probleme" },
  "review.search": { en: "Search rows", ro: "Caută în rânduri" },
  "review.searchPlaceholder": { en: "Search…", ro: "Caută…" },
  "review.filteredBy": { en: "Filtered by:", ro: "Filtru:" },
  "review.clearFilter": { en: "Remove filter {name}", ro: "Elimină filtrul {name}" },
  "review.showing": { en: "Showing {rows}", ro: "Se afișează {rows}" },
  "review.noRows": { en: "No rows match.", ro: "Niciun rând nu corespunde." },
  "review.grid": { en: "Rows of your file", ro: "Rândurile din fișier" },
  "review.gridHelp": {
    en: "Use the arrow keys to move, Enter to edit a cell, Enter again to save, Escape to cancel.",
    ro: "Folosește săgețile pentru a te deplasa, Enter pentru a edita o celulă, Enter din nou pentru a salva, Escape pentru a renunța.",
  },
  "review.rowNumber": { en: "Row", ro: "Rând" },
  "review.editing": { en: "Editing {field}, row {row}", ro: "Editezi {field}, rândul {row}" },
  "review.useSuggestion": { en: "Use “{value}”", ro: "Folosește „{value}”" },
  "review.download": { en: "Download rows with issues", ro: "Descarcă rândurile cu probleme" },
  "review.remove": { en: "Remove rows with issues", ro: "Elimină rândurile cu probleme" },
  "review.removeTitle": { en: "Remove {rows} with issues?", ro: "Elimini {rows} cu probleme?" },
  "review.removeBody": {
    en: "Rows with issues are taken out of this import. Your file is not changed. Download them first if you want to fix and import them later.",
    ro: "Rândurile cu probleme sunt scoase din acest import. Fișierul tău nu se schimbă. Descarcă-le mai întâi dacă vrei să le corectezi și să le imporți mai târziu.",
  },
  "review.removeConfirm": { en: "Remove rows", ro: "Elimină rândurile" },
  "review.import": { en: "Import {rows}", ro: "Importă {rows}" },
  "review.importSkip": { en: "Import {valid}, skip {skipped}", ro: "Importă {valid}, omite {skipped}" },
  "review.importTitle": { en: "Import and skip {rows}?", ro: "Imporți și omiți {rows}?" },
  "review.importValid.one": { en: "{rows} will be imported.", ro: "Se va importa {rows}." },
  "review.importValid.other": { en: "{rows} will be imported.", ro: "Se vor importa {rows}." },
  "review.importSkipped.one": {
    en: "{rows} still has issues and will be left out; you can download it afterwards.",
    ro: "{rows} are încă probleme și va fi lăsat deoparte; îl poți descărca după aceea.",
  },
  "review.importSkipped.other": {
    en: "{rows} still have issues and will be left out; you can download them afterwards.",
    ro: "{rows} au încă probleme și vor fi lăsate deoparte; le poți descărca după aceea.",
  },
  "review.importConfirm": { en: "Import valid rows", ro: "Importă rândurile valide" },
  "review.importing": { en: "Importing…", ro: "Se importă…" },
  "review.nothingValid": { en: "No valid rows to import yet.", ro: "Încă nu există rânduri valide de importat." },
  "review.working": { en: "Working…", ro: "Se lucrează…" },

  "done.title": { en: "Import complete", ro: "Import finalizat" },
  "done.imported": { en: "{rows} imported", ro: "{rows}" },
  "done.skipped": { en: "{rows} skipped because of issues", ro: "{rows} din cauza problemelor" },
  "done.none": { en: "No rows were skipped.", ro: "Niciun rând nu a fost omis." },
  "done.download": { en: "Download the skipped rows", ro: "Descarcă rândurile omise" },
  "done.downloadHint": {
    en: "An Excel file with one extra column explaining what to fix in each row.",
    ro: "Un fișier Excel cu o coloană în plus care explică ce trebuie corectat în fiecare rând.",
  },

  "expiry.soon": {
    en: "This import session ends in about {time}. Finish the import before then, or it will have to be started again.",
    ro: "Sesiunea de import se încheie în aproximativ {time}. Finalizează importul până atunci, altfel va trebui reluat.",
  },
  "expiry.verySoon": {
    en: "This import session ends in less than a minute. Finish the import now, or it will have to be started again.",
    ro: "Sesiunea de import se încheie în mai puțin de un minut. Finalizează importul acum, altfel va trebui reluat.",
  },
  "expiry.expired": {
    en: "This import session has expired. Nothing more can be saved; start the import again.",
    ro: "Sesiunea de import a expirat. Nu se mai poate salva nimic; pornește importul din nou.",
  },
  "busy.waiting": { en: "The server is busy. Trying again…", ro: "Serverul este ocupat. Se încearcă din nou…" },
  "notice.resynced": {
    en: "The import was changed somewhere else (another tab, perhaps), so this page was brought up to date.",
    ro: "Importul a fost modificat în altă parte (poate în altă filă), așa că pagina a fost adusă la zi.",
  },

  "error.title": { en: "Something went wrong.", ro: "Ceva nu a mers bine." },
  "error.render": {
    en: "Something went wrong while showing this step. Your import is safe on the server.",
    ro: "Ceva nu a mers bine la afișarea acestui pas. Importul tău este în siguranță pe server.",
  },
  "error.lostTitle": { en: "This import cannot continue", ro: "Importul nu poate continua" },
  "error.network": {
    en: "Could not reach the server. Check your connection and try again.",
    ro: "Serverul nu a putut fi contactat. Verifică conexiunea și încearcă din nou.",
  },
  "error.internal": {
    en: "Something went wrong on the server. Try again.",
    ro: "Ceva nu a mers bine pe server. Încearcă din nou.",
  },
  "error.http_error": { en: "The server answered with an error (HTTP {status}).", ro: "Serverul a răspuns cu o eroare (HTTP {status})." },
  "error.bad_response": {
    en: "The server's answer could not be understood. Try again.",
    ro: "Răspunsul serverului nu a putut fi înțeles. Încearcă din nou.",
  },
  "error.unauthorized": {
    en: "This import session is no longer valid. It may have expired; start the import again.",
    ro: "Sesiunea de import nu mai este validă. Este posibil să fi expirat; pornește importul din nou.",
  },
  "error.forbidden": {
    en: "This import session cannot be opened from here. Start the import again.",
    ro: "Sesiunea de import nu poate fi deschisă de aici. Pornește importul din nou.",
  },
  "error.not_found": {
    en: "This import session no longer exists. It may have expired; start the import again.",
    ro: "Sesiunea de import nu mai există. Este posibil să fi expirat; pornește importul din nou.",
  },
  "error.wrong_state": {
    en: "The import could not do this in its current state.",
    ro: "Importul nu a putut face asta în starea în care se află.",
  },
  "error.version_conflict": {
    en: "The rows changed since you last saw them. Check them and try again.",
    ro: "Rândurile s-au schimbat de când le-ai văzut ultima dată. Verifică-le și încearcă din nou.",
  },
  "error.file_too_large": { en: "The file is too large (limit {limit} MB).", ro: "Fișierul este prea mare (limita este de {limit} MB)." },
  "error.file_too_large_plain": { en: "The file is larger than this server accepts.", ro: "Fișierul este mai mare decât acceptă serverul." },
  "error.payload_too_large": {
    en: "That is more data than this server accepts in one request.",
    ro: "Sunt mai multe date decât acceptă serverul într-o singură cerere.",
  },
  "error.unreadable_file": { en: "The file could not be read.", ro: "Fișierul nu a putut fi citit." },
  "error.invalid_request": { en: "The server did not accept the request.", ro: "Serverul nu a acceptat cererea." },
  "error.busy": {
    en: "The server is busy right now. Try again in a moment.",
    ro: "Serverul este ocupat în acest moment. Încearcă din nou peste câteva clipe.",
  },
  "error.commit_failed": {
    en: "The application could not save the rows, so nothing was imported. Try again.",
    ro: "Aplicația nu a putut salva rândurile, așa că nu s-a importat nimic. Încearcă din nou.",
  },
  "error.missingProps": {
    en: "The importer needs an API address and a session to start.",
    ro: "Importatorul are nevoie de adresa API-ului și de o sesiune pentru a porni.",
  },
} as const satisfies Record<string, Record<Locale, string>>;

/** Counted nouns. English: [one, other]. Romanian: [one, few (0, 2-19, 101-119…), many ("de")]. */
const nouns = {
  rows: { en: ["row", "rows"], ro: ["rând", "rânduri", "de rânduri"] },
  validRows: { en: ["valid row", "valid rows"], ro: ["rând valid", "rânduri valide", "de rânduri valide"] },
  rowsImported: { en: ["row", "rows"], ro: ["rând importat", "rânduri importate", "de rânduri importate"] },
  rowsSkipped: { en: ["row", "rows"], ro: ["rând omis", "rânduri omise", "de rânduri omise"] },
  columns: { en: ["column", "columns"], ro: ["coloană", "coloane", "de coloane"] },
  cells: { en: ["cell", "cells"], ro: ["celulă", "celule", "de celule"] },
  values: { en: ["value", "values"], ro: ["valoare", "valori", "de valori"] },
  minutes: { en: ["minute", "minutes"], ro: ["minut", "minute", "de minute"] },
} as const satisfies Record<string, { en: readonly [string, string]; ro: readonly [string, string, string] }>;

export type StringKey = keyof typeof strings;
export type NounKey = keyof typeof nouns;
/** Keys that come as a `.one` / `.other` pair. */
export type PluralKey = {
  [K in StringKey]: K extends `${infer Base}.one` ? Base : never;
}[StringKey];

/** Error codes that have a sentence of their own and need nothing from the server's text. */
const PLAIN_ERRORS = [
  "network",
  "bad_response",
  "unauthorized",
  "forbidden",
  "not_found",
  "version_conflict",
  "payload_too_large",
  "busy",
  "internal",
] as const;
/** Error codes whose sentence is followed by what the server said. */
const DETAILED_ERRORS = ["wrong_state", "invalid_request", "commit_failed"] as const;

export function pluralForm(locale: Locale, n: number): 0 | 1 | 2 {
  if (n === 1) return 0;
  if (locale === "en") return 1;
  const rest = Math.abs(n) % 100;
  return n === 0 || (rest >= 1 && rest <= 19) ? 1 : 2;
}

/** One line of server text as a sentence: first line only, capital first letter, one full stop, not endless. */
export function sentence(text: string, max = 300): string {
  const line = (text.split("\n")[0] ?? "").trim().replace(/[.:\s]+$/, "");
  if (!line) return "";
  if (line.length > max) return `${line.charAt(0).toUpperCase()}${line.slice(1, max).trimEnd()}…`;
  return `${line.charAt(0).toUpperCase()}${line.slice(1)}.`;
}

/**
 * Why a file could not be read, as the server says it: its first line, as a sentence. (Older servers
 * appended a library trace on further lines; the first line is the part for people.)
 */
export function readableReason(message: string): string {
  return sentence(message) || message;
}

/** Megabytes for "limit N MB": whole when it is, otherwise one decimal; a limit under 0.1 MB keeps two digits that count. */
export function megabytes(bytes: number): number {
  const exact = bytes / (1024 * 1024);
  return exact >= 0.1 ? Math.round(exact * 10) / 10 : Number(exact.toPrecision(2));
}

/** What to show for a failure: our sentence in the user's language and, under it, what the server said. */
export interface ErrorText {
  message: string;
  detail?: string;
}

export interface Translator {
  (key: StringKey, vars?: Record<string, string | number>): string;
  locale: Locale;
  /** A number in the locale's notation: 1,200 or 1.200. */
  n(value: number): string;
  /** A number with its noun: "1,200 rows", "1.200 de rânduri". */
  count(noun: NounKey, value: number): string;
  /** A sentence whose wording depends on whether `value` is one or several. */
  plural(key: PluralKey, value: number, vars?: Record<string, string | number>): string;
  /** A readable message for anything a request can throw, as one string. */
  error(error: unknown): string;
  /** The same in two parts: the localized sentence, and the server's own detail when it adds something. */
  errorText(error: unknown): ErrorText;
  /** A field type as people call it. */
  type(type: string): string;
}

export function createT(locale: Locale): Translator {
  // Romanian writes 1.200 and 12,5. ro-RO leaves four-digit numbers ungrouped ("1200"), so take
  // a locale with the same separators that groups them, to stay consistent with longer numbers.
  const number = new Intl.NumberFormat(locale === "ro" ? "de-DE" : "en-US");
  const format = (value: number) => number.format(value);

  const t = ((key, vars) => {
    const template: string = strings[key][locale];
    if (!vars) return template;
    return template.replace(/\{(\w+)\}/g, (whole, name: string) => (name in vars ? String(vars[name]) : whole));
  }) as Translator;

  t.locale = locale;
  t.n = format;
  t.count = (noun, value) => {
    const forms: readonly string[] = nouns[noun][locale];
    return `${format(value)} ${forms[pluralForm(locale, value)] ?? forms[forms.length - 1]}`;
  };
  t.plural = (key, value, vars) => t(`${key}.${value === 1 ? "one" : "other"}`, vars);
  t.type = (type) => {
    const key = `type.${type}`;
    return key in strings ? t(key as StringKey) : type;
  };
  t.errorText = (error) => {
    // anything that is not an answer from the server is a bug of ours: its text is not for users
    if (!(error instanceof RowportError)) return { message: t("error.title") };
    const code = error.code;
    const said = sentence(error.message);
    if (isOneOf(PLAIN_ERRORS, code)) return { message: t(`error.${code}`) };
    if (isOneOf(DETAILED_ERRORS, code)) {
      return { message: t(`error.${code}`), detail: said && error.message !== code ? said : undefined };
    }
    if (code === "http_error") return { message: t("error.http_error", { status: error.status }) };
    if (code === "file_too_large") {
      const limit = /(\d+(?:\.\d+)?)\s*MB/.exec(error.message)?.[1];
      return { message: limit ? t("error.file_too_large", { limit: format(Number(limit)) }) : t("error.file_too_large_plain") };
    }
    if (code === "unreadable_file") {
      return { message: t("error.unreadable_file"), detail: error.message !== code ? readableReason(error.message) : undefined };
    }
    // a code this version does not know: say so in the user's language and keep what the server said
    return { message: t("error.title"), detail: said && error.message !== code ? said : undefined };
  };
  t.error = (error) => {
    const { message, detail } = t.errorText(error);
    return detail ? `${message} ${detail}` : message;
  };
  return t;
}

function isOneOf<const T extends readonly string[]>(list: T, value: string): value is T[number] {
  return list.includes(value);
}
