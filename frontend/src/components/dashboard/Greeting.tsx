"use client";

import { useEffect, useState } from "react";
import { greeting } from "@/lib/datetime";

/**
 * Rendered in the browser: the server (a container on UTC) does not know the viewer's local hour,
 * so a server-rendered greeting and date were wrong for anyone outside UTC.
 */
export function Greeting() {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    setNow(new Date());
    const timer = setInterval(() => setNow(new Date()), 60_000);
    return () => clearInterval(timer);
  }, []);
  if (!now) return <span className="invisible">Hello</span>;
  return (
    <>
      {greeting(now)} 👋 ·{" "}
      {now.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short", year: "numeric" })}
    </>
  );
}
