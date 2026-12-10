/** Language logic for the "have a fluent reader review it" guard. Pure, no React. */

const LANGUAGE_NAMES: Record<string, string> = {
  hi: "Hindi", ta: "Tamil", te: "Telugu", mr: "Marathi", es: "Spanish", fr: "French",
  bn: "Bengali", gu: "Gujarati", kn: "Kannada", ml: "Malayalam", pa: "Punjabi", ur: "Urdu",
};

// Indic scripts, Arabic and CJK: copy in these scripts is never English.
const NON_LATIN = /[؀-ۿऀ-෿぀-ヿ一-鿿]/;

export function languageCode(language?: string | null): string {
  return (language ?? "").trim().toLowerCase().replace("_", "-").split("-")[0];
}

export function languageLabel(language?: string | null): string {
  const code = languageCode(language);
  return LANGUAGE_NAMES[code] ?? (code ? code.toUpperCase() : "a non-English language");
}

export interface HumanReviewInput {
  /** Language code of the content when known (poster metadata, ad copy request, brand kit). */
  language?: string | null;
  /** Server-derived flag (needs_human_review); wins when present. */
  needsReview?: boolean | null;
  /** Visible text, used only to detect non-Latin scripts when the language is unknown. */
  texts?: Array<string | null | undefined>;
}

export interface HumanReview {
  needed: boolean;
  /** Language code, or "" when only detected from the script. */
  language: string;
}

export function humanReview({ language, needsReview, texts }: HumanReviewInput): HumanReview {
  const code = languageCode(language);
  if (code) return { needed: code !== "en", language: code };
  if (needsReview === true) return { needed: true, language: "" };
  if (needsReview === false) return { needed: false, language: "" };
  const scripted = (texts ?? []).some((t) => !!t && NON_LATIN.test(t));
  return { needed: scripted, language: "" };
}
