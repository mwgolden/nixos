// The System / Light / Dark switch in the header. The choice is kept per browser in
// localStorage; the script in index.html applies it (and follows the OS setting while
// System is chosen), so the page has the right mode before React starts.
import { useState } from "react";

const KEY = "nixlab.theme";
type Choice = "system" | "light" | "dark";

function stored(): Choice {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

export function ThemeSwitch() {
  const [choice, setChoice] = useState<Choice>(stored);
  const change = (next: Choice) => {
    try {
      if (next === "system") localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, next);
    } catch {
      // Storage blocked: the choice still applies to this page, just isn't kept.
      document.documentElement.dataset.theme =
        next === "system" ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : next;
    }
    setChoice(next);
    window.dispatchEvent(new Event("nixlab-theme"));
  };
  return (
    <label className="theme-pick" title="Colour mode. System follows your operating system's setting.">
      <span className="muted small">Theme</span>
      <select value={choice} onChange={(e) => change(e.target.value as Choice)}>
        <option value="system">System</option>
        <option value="light">Light</option>
        <option value="dark">Dark</option>
      </select>
    </label>
  );
}
