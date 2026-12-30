"use client";

import dynamic from "next/dynamic";

export const EngagementChart = dynamic(
  () => import("@/components/charts/EngagementChart").then((module) => module.EngagementChart),
  { ssr: false, loading: () => <div className="h-[240px] shimmer rounded-xl" /> },
);

export const InsightsPieChart = dynamic(
  () => import("@/components/charts/InsightsPieChart").then((module) => module.InsightsPieChart),
  { ssr: false, loading: () => <div className="h-[200px] shimmer rounded-xl" /> },
);
