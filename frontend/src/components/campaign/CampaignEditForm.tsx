"use client";

import { FormEvent, useState } from "react";
import { api, Campaign } from "@/lib/api";
import { formatLocal, localInputNow, localInputToUtcIso, parseApiDate } from "@/lib/datetime";

const textFields = [
  ["name", "Campaign name"], ["product_name", "Product or service"],
  ["offer", "Offer"], ["target_audience", "Target audience"], ["campaign_goal", "Campaign goal"],
] as const;

export function CampaignEditForm({ campaign, onSaved }: { campaign: Campaign; onSaved: (campaign: Campaign) => void }) {
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const initialSchedule = campaign.post_schedule ? localInputNow(parseApiDate(campaign.post_schedule)) : "";

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const value = (key: string) => String(form.get(key) ?? "").trim();
    const schedule = value("post_schedule");
    const budget = value("budget");
    setSaving(true);
    setError("");
    try {
      const updated = await api.campaigns.edit(campaign.id, {
        ...Object.fromEntries(textFields.map(([key]) => [key, value(key)])),
        description: value("description"),
        preferred_platform: value("preferred_platform"),
        brand_style: value("brand_style") || null,
        budget: budget ? Number(budget) : null,
        click_url: value("click_url") || null,
        ...(schedule !== initialSchedule ? { post_schedule: localInputToUtcIso(schedule) ?? null } : {}),
      });
      onSaved(updated);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the campaign.");
    } finally {
      setSaving(false);
    }
  }

  if (!editing) {
    return (
      <div className="flex items-center gap-4">
        <button className="btn-secondary px-4 py-2 text-sm" onClick={() => setEditing(true)}>Edit campaign</button>
        {campaign.post_schedule && <span className="text-sm text-ink-muted">Scheduled for {formatLocal(campaign.post_schedule)}</span>}
      </div>
    );
  }
  return (
    <form onSubmit={save} className="rounded-xl border border-line bg-panel p-5 space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        {textFields.map(([key, label]) => (
          <label key={key} className="block text-sm text-ink-muted">
            {label}
            <input className="input-dark" name={key} defaultValue={campaign[key]} required />
          </label>
        ))}
        <label className="block text-sm text-ink-muted">
          Platform
          <select className="input-dark" name="preferred_platform" defaultValue={campaign.preferred_platform}>
            {["instagram", "facebook", "telegram", "whatsapp", "all"].map((platform) => (
              <option key={platform} value={platform}>{platform}</option>
            ))}
          </select>
        </label>
        <label className="block text-sm text-ink-muted">
          Budget (USD)
          <input className="input-dark" name="budget" type="number" min="0" step="0.01" defaultValue={campaign.budget ?? ""} />
        </label>
        <label className="block text-sm text-ink-muted">
          Visual style hint
          <input className="input-dark" name="brand_style" defaultValue={campaign.brand_style ?? ""} />
        </label>
        <label className="block text-sm text-ink-muted">
          Campaign link
          <input className="input-dark" name="click_url" type="url" defaultValue={campaign.click_url ?? ""} />
        </label>
        <label className="block text-sm text-ink-muted">
          Schedule (your local time)
          <input className="input-dark" name="post_schedule" type="datetime-local" defaultValue={initialSchedule} />
        </label>
      </div>
      <label className="block text-sm text-ink-muted">
        Description
        <textarea className="input-dark" name="description" defaultValue={campaign.description} required rows={3} />
      </label>
      {error && <p role="alert" className="text-sm text-danger-text">{error}</p>}
      <div className="flex gap-3">
        <button className="btn-brand px-4 py-2 text-sm" disabled={saving}>{saving ? "Saving…" : "Save campaign"}</button>
        <button type="button" className="btn-secondary px-4 py-2 text-sm" disabled={saving}
          onClick={() => { setError(""); setEditing(false); }}>Cancel</button>
      </div>
    </form>
  );
}
