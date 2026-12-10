import { humanReview, languageLabel, type HumanReviewInput } from "@/lib/humanReview";

interface Props extends HumanReviewInput {
  className?: string;
}

/**
 * Shown wherever AI-written non-English copy or posters appear. Renders nothing for English.
 * Rendering correctly (fonts) does not prove the wording is right: the local model is unreliable for hi/ta/te.
 */
export function HumanReviewNotice({ className = "", ...input }: Props) {
  const { needed, language } = humanReview(input);
  if (!needed) return null;
  const label = language ? languageLabel(language) : "a non-English language";
  return (
    <p
      role="note"
      data-testid="human-review-notice"
      className={`text-sm text-amber-900 bg-amber-50 border border-amber-300 rounded-lg px-3 py-2 ${className}`}
    >
      <strong>Machine-written copy in {label}:</strong> have a fluent reader review it before publishing.
      The text can look correct and still contain wrong or meaningless words.
    </p>
  );
}
