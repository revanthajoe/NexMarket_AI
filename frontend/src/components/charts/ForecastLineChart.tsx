"use client";

import {
  LineChart, Line, XAxis, YAxis, CartesianGrid,
  Tooltip, Legend, ResponsiveContainer,
} from "recharts";
import { useThemeColors, chartAxisFor } from "@/lib/theme";
import type { Forecast } from "@/lib/api";

export function ForecastLineChart({ forecast }: { forecast: Forecast }) {
  const theme = useThemeColors();
  const chartAxis = chartAxisFor(theme);
  const chartData = forecast.predicted_likes.map((v, i) => ({
    day: `Day ${i + 1}`,
    likes:    Math.round(v),
    shares:   Math.round(forecast.predicted_shares[i] || 0),
    comments: Math.round(forecast.predicted_comments[i] || 0),
    reach:    Math.round(forecast.predicted_reach[i] || 0),
  }));

  return (
    <>
    <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mb-3">
      Indicative only: the engagement forecaster has not been trained on your real engagement history yet.
    </p>
    <ResponsiveContainer width="100%" height={280}>
      <LineChart data={chartData}>
        <CartesianGrid strokeDasharray="3 3" stroke={chartAxis.grid} />
        <XAxis dataKey="day" tick={{ fill: chartAxis.stroke, fontSize: 11 }} axisLine={false} tickLine={false} />
        <YAxis tick={{ fill: chartAxis.stroke, fontSize: 11 }} axisLine={false} tickLine={false} />
        <Tooltip contentStyle={{ background: theme.panel, border: `1px solid ${theme.line}`, borderRadius: 8, color: theme.ink }} />
        <Legend />
        <Line type="monotone" dataKey="likes"    stroke={theme.primary} strokeWidth={2} dot={{ r: 3 }} activeDot={{ r: 5 }} />
        <Line type="monotone" dataKey="shares"   stroke={theme.inkMuted} strokeWidth={2} dot={false} />
        <Line type="monotone" dataKey="comments" stroke={theme.accent} strokeWidth={2} dot={false} />
        <Line type="monotone" dataKey="reach"    stroke={theme.warning} strokeWidth={2} dot={false} />
      </LineChart>
    </ResponsiveContainer>
    </>
  );
}
