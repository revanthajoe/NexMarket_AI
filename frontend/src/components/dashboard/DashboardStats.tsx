"use client";

import { useEffect, useState } from "react";
import {
  Megaphone, Send, TrendingUp,
  Target, Users, ArrowUpRight, Zap,
} from "lucide-react";
import Link from "next/link";
import { api, DashboardSummary } from "@/lib/api";

const STAT_CONFIG = [
  {
    key: "total_campaigns" as const,
    href: "/campaign",
    label: "Total Campaigns",
    icon: Megaphone,
    color: { bg: "bg-primary-soft", icon: "text-primary-text", value: "text-ink", border: "border-l-line" },
    format: (v: number) => v.toString(),
  },
  {
    key: "active_campaigns" as const,
    href: "/campaign",
    label: "Active Campaigns",
    icon: Zap,
    color: { bg: "bg-success-soft", icon: "text-success", value: "text-ink", border: "border-l-line" },
    format: (v: number) => v.toString(),
  },
  {
    key: "successful_posts" as const,
    href: "/posting",
    label: "Posts Published",
    icon: Send,
    color: { bg: "bg-primary-soft", icon: "text-primary-text", value: "text-ink", border: "border-l-line" },
    format: (v: number) => v.toString(),
  },
  {
    key: "avg_engagement_rate" as const,
    href: "/analytics",
    label: "Avg Engagement",
    icon: TrendingUp,
    color: { bg: "bg-primary-soft", icon: "text-primary-text", value: "text-ink", border: "border-l-line" },
    format: (v: number) => `${v}%`,
  },
  {
    key: "total_leads" as const,
    href: "/leads",
    label: "Total Leads",
    icon: Users,
    color: { bg: "bg-primary-soft", icon: "text-primary-text", value: "text-ink", border: "border-l-line" },
    format: (v: number) => v.toString(),
  },
  {
    key: "hot_leads" as const,
    href: "/leads",
    label: "Hot Leads (indicative)",
    icon: Target,
    color: { bg: "bg-danger-soft", icon: "text-danger-text", value: "text-ink", border: "border-l-line" },
    format: (v: number) => v.toString(),
  },
];

function StatCardSkeleton() {
  return (
    <div className="card p-5">
      <div className="flex items-start justify-between mb-4">
        <div className="w-9 h-9 rounded-lg shimmer" />
        <div className="w-4 h-4 rounded shimmer" />
      </div>
      <div className="w-16 h-7 rounded shimmer mb-2" />
      <div className="w-28 h-3.5 rounded shimmer" />
    </div>
  );
}

function StatCard({
  label,
  value,
  sub,
  icon: Icon,
  color,
  href,
}: {
  href: string;
  label: string;
  value: string;
  sub?: string;
  icon: React.ElementType;
  color: { bg: string; icon: string; value: string; border: string };
}) {
  return (
    <Link
      href={href}
      aria-label={`${label}: ${value}. Open details`}
      className="card block p-5 hover:shadow-card-hover hover:border-primary/40 transition-shadow duration-150 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
    >
      <div className="flex items-start justify-between mb-3">
        <div className={`w-9 h-9 rounded-lg ${color.bg} flex items-center justify-center`}>
          <Icon size={16} className={color.icon} />
        </div>
        <ArrowUpRight size={13} className="text-slate-400" aria-hidden="true" />
      </div>
      <p className={`text-2xl font-bold tracking-tight ${color.value}`}>{value}</p>
      <p className="text-sm text-slate-500 mt-1">{label}</p>
      {sub && <p className="text-xs text-slate-400 mt-0.5">{sub}</p>}
    </Link>
  );
}

export function DashboardStats() {
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  useEffect(() => {
    api.analytics.dashboard()
      .then(setSummary)
      .catch(() => setError(true))
      .finally(() => setLoading(false));
  }, []);

  if (loading) {
    return (
      <div className="grid grid-cols-2 lg:grid-cols-3 gap-4">
        {Array.from({ length: 6 }).map((_, i) => (
          <StatCardSkeleton key={i} />
        ))}
      </div>
    );
  }

  if (error || !summary) {
    return (
      <div className="bg-rose-50 border border-rose-200 rounded-xl px-5 py-4 text-sm text-rose-700">
        Failed to load dashboard metrics. Check that the backend is running.
      </div>
    );
  }

  return (
    <div className="grid grid-cols-2 lg:grid-cols-3 gap-4">
      {STAT_CONFIG.map((cfg, i) => (
        <StatCard
          key={i}
          label={cfg.label}
          value={cfg.format(summary[cfg.key] as number)}
          sub={cfg.key === "successful_posts" ? `${summary.total_posts} total posts` : undefined}
          icon={cfg.icon}
          href={cfg.href}
          color={cfg.color}
        />
      ))}
    </div>
  );
}
