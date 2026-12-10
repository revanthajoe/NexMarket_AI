"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  LayoutDashboard,
  Megaphone,
  Image as ImageIcon,
  Send,
  BarChart3,
  Target,
  Users,
  Zap,
  Plus,
  Settings,
  Type,
  ChevronRight,
  LogOut,
  Moon,
  Sun,
  Menu,
} from "lucide-react";
import { clsx } from "clsx";
import { useTheme } from "next-themes";
import { useEffect, useState } from "react";

type ProfileDetails = { name: string; role: string };

const NAV_GROUPS = [
  {
    title: "MAIN",
    items: [
      { href: "/",             label: "Dashboard",       icon: LayoutDashboard },
      { href: "/campaign",     label: "Campaigns",       icon: Megaphone },
      { href: "/campaign/new", label: "Create Campaign", icon: Plus },
    ]
  },
  {
    title: "AI",
    items: [
      { href: "/poster",       label: "Poster Gallery",  icon: ImageIcon },
      { href: "/adcopy",       label: "Ad Copy",         icon: Type },
      { href: "/leads",        label: "Leads & Sentiment", icon: Users },
    ]
  },
  {
    title: "ANALYTICS",
    items: [
      { href: "/analytics",    label: "Analytics",       icon: BarChart3 },
      { href: "/optimization", label: "Optimization",    icon: Target },
    ]
  },
  {
    title: "OPERATIONS",
    items: [
      { href: "/posting",      label: "Social Media",    icon: Send },
    ]
  },
  {
    title: "SETTINGS",
    items: [
      { href: "/settings",     label: "Settings",        icon: Settings },
    ]
  }
];

const ALL_HREFS = NAV_GROUPS.flatMap((group) => group.items.map((item) => item.href));

/** Exact match, or a nested route - unless a longer nav entry matches (so /campaign/new is not also /campaign). */
export function isActive(pathname: string, href: string): boolean {
  if (href === "#") return false;
  if (href === "/") return pathname === "/";
  const matches = (h: string) => pathname === h || pathname.startsWith(h + "/");
  return matches(href) && !ALL_HREFS.some((other) => other.length > href.length && matches(other));
}

export function Sidebar() {
  const pathname = usePathname();
  const { theme, setTheme } = useTheme();
  const [mounted, setMounted] = useState(false);
  // Below the md breakpoint the sidebar is an off-canvas drawer; it used to take 240px of a 375px screen.
  const [open, setOpen] = useState(false);
  useEffect(() => { setOpen(false); }, [pathname]);
  const [profile, setProfile] = useState<ProfileDetails>({ name: "Revanth", role: "Student" });

  useEffect(() => {
    setMounted(true);
    const loadProfile = () => {
      try {
        const saved = window.localStorage.getItem("nexmarket-profile");
        if (saved) setProfile(JSON.parse(saved) as ProfileDetails);
      } catch {
        window.localStorage.removeItem("nexmarket-profile");
      }
    };
    loadProfile();
    window.addEventListener("nexmarket-profile-updated", loadProfile);
    return () => window.removeEventListener("nexmarket-profile-updated", loadProfile);
  }, []);

  async function logout() {
    try {
      await fetch("/api/auth/logout", { method: "POST" });
    } finally {
      window.location.assign("/login");
    }
  }

  return (
    <>
    <div className="md:hidden fixed top-0 inset-x-0 z-30 h-12 flex items-center gap-2 px-3 bg-sidebar border-b border-line">
      <button
        onClick={() => setOpen((value) => !value)}
        aria-label={open ? "Close navigation" : "Open navigation"}
        aria-expanded={open}
        aria-controls="app-sidebar"
        className="p-2.5 -ml-1 rounded-lg text-ink-muted hover:text-ink"
      >
        <Menu size={20} />
      </button>
      <span className="font-bold text-ink text-sm tracking-tight">NexMarket</span>
    </div>
    {open && <div className="md:hidden fixed inset-0 z-30 bg-black/40" onClick={() => setOpen(false)} aria-hidden="true" />}
    <aside
      id="app-sidebar"
      className={clsx(
        "w-60 flex-shrink-0 flex flex-col bg-sidebar border-r border-line",
        "max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:z-40",
        !open && "max-md:invisible"
      )}
    >
      {/* Logo & Theme Toggle */}
      <div className="px-5 py-5 border-b border-line flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-lg bg-primary-strong flex items-center justify-center">
            <Zap size={15} className="text-white" />
          </div>
          <div>
            <p className="font-bold text-ink text-sm leading-none tracking-tight">NexMarket</p>
            <p className="text-[11px] text-ink-muted mt-0.5 font-medium">AI Platform</p>
          </div>
        </div>
        {mounted && (
          <button
            onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
            className="p-1.5 rounded-lg bg-panel text-ink-muted hover:text-ink hover:border-primary/50 transition-colors border border-line"
            title="Toggle theme"
          >
            {theme === 'dark' ? <Sun size={14} /> : <Moon size={14} />}
          </button>
        )}
      </div>

      {/* Navigation */}
      <nav className="flex-1 px-3 py-4 space-y-6 overflow-y-auto">
        {NAV_GROUPS.map((group) => (
          <div key={group.title}>
            <p className="px-3 mb-2 text-xs font-semibold text-ink-muted tracking-wider">
              {group.title}
            </p>
            <div className="space-y-0.5">
              {group.items.map(({ href, label, icon: Icon }) => {
                const active = isActive(pathname, href);
                return (
                  <Link
                    key={label}
                    href={href}
                    prefetch={true}
                    className={clsx(
                      "flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm transition-colors duration-150 border-l-[3px]",
                      active
                        ? "bg-primary-soft text-primary-text font-semibold border-primary pl-[9px]"
                        : "text-ink-muted font-medium border-transparent pl-[9px] hover:bg-canvas hover:text-ink"
                    )}
                  >
                    <Icon
                      size={16}
                      className={clsx(
                        "flex-shrink-0",
                        active ? "text-primary" : "text-ink-muted"
                      )}
                    />
                    {label}
                  </Link>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {/* Footer — User Profile */}
      <div className="px-3 py-4 border-t border-line">
        <Link href="/profile" className="flex items-center justify-between p-2 hover:bg-canvas rounded-lg transition-colors group">
          <div className="flex items-center gap-3">
            <div className="w-8 h-8 rounded-full bg-canvas-muted flex items-center justify-center overflow-hidden flex-shrink-0">
              <Users size={16} className="text-ink-muted" />
            </div>
            <div>
              <p className="text-sm font-semibold text-ink leading-none mb-1">{profile.name}</p>
              <p className="text-[10px] text-ink-muted leading-none">{profile.role}</p>
            </div>
          </div>
          <ChevronRight size={16} className="text-ink-muted group-hover:text-ink transition-colors" />
        </Link>
        <button
          onClick={logout}
          className="mt-2 flex w-full items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium text-ink-muted transition-colors hover:bg-canvas hover:text-ink"
        >
          <LogOut size={16} className="flex-shrink-0" />
          Sign out
        </button>
      </div>
    </aside>
    </>
  );
}
