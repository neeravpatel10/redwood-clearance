// Renders one Mermaid diagram in the browser (the mermaid package is loaded on demand, client side only).
// ⚠️ Mermaid rules for these diagrams: use `flowchart TD`, quote labels, no Unicode in labels.
"use client";

import { useEffect, useId, useState } from "react";

export default function Mermaid({ code }: { code: string }) {
  // mermaid needs a DOM-safe id; React's useId contains colons
  const id = "mmd" + useId().replace(/[^a-zA-Z0-9]/g, "");
  const [svg, setSvg] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function render() {
      const mermaid = (await import("mermaid")).default;
      const dark = window.matchMedia("(prefers-color-scheme: dark)").matches;
      mermaid.initialize({ startOnLoad: false, theme: dark ? "dark" : "default", securityLevel: "strict" });
      try {
        const result = await mermaid.render(id, code);
        if (!cancelled) {
          setSvg(result.svg);
        }
      } catch (caught) {
        if (!cancelled) {
          setError(String(caught));
        }
      }
    }
    render();
    return () => {
      cancelled = true;
    };
  }, [id, code]);

  if (error) {
    return <pre className="whitespace-pre-wrap text-sm text-red-700">Mermaid error: {error}</pre>;
  }
  if (!svg) {
    return <div className="h-48 animate-pulse rounded bg-line" />;
  }
  // the svg comes from our own diagram source, rendered by mermaid with securityLevel "strict"
  return <div className="overflow-x-auto [&_svg]:mx-auto [&_svg]:h-auto [&_svg]:max-w-full" dangerouslySetInnerHTML={{ __html: svg }} />;
}
