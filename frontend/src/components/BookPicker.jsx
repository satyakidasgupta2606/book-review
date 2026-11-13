import { useEffect, useMemo, useRef, useState } from "react";

/**
 * One box: selected books show as removable chips inside it, followed by the text input.
 * Typing any character lists the matching books (title or author) with a checkbox each — tick
 * several, they appear as chips in the same box. Backspace on an empty input removes the last chip.
 */
const MAX_ROWS = 25;

export default function BookPicker({ books, selected, onChange }) {
  const [query, setQuery] = useState("");
  const [isOpen, setIsOpen] = useState(false);
  const containerRef = useRef(null);
  const inputRef = useRef(null);

  const results = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return [];
    return books.filter((b) => (b.title || "").toLowerCase().includes(needle) ||
                               (b.author || "").toLowerCase().includes(needle));
  }, [books, query]);

  useEffect(() => {
    function onDown(e) {
      if (containerRef.current && !containerRef.current.contains(e.target)) setIsOpen(false);
    }
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);

  function bookLabel(b) {
    const title = b.title || b.file_name;
    const author = b.author && b.author !== "Unknown" && b.author !== "—" ? b.author : "Unknown";
    return `${title}, ${author}`;
  }
  function titleFor(fileName) {
    const b = books.find((bk) => bk.file_name === fileName);
    return b ? bookLabel(b) : fileName;
  }

  function toggleFile(fileName) {
    onChange(selected.includes(fileName) ? selected.filter((f) => f !== fileName) : [...selected, fileName]);
    inputRef.current?.focus();
  }
  function removeChip(fileName) { onChange(selected.filter((f) => f !== fileName)); }

  function toggleAll() {
    const visible = results.map((b) => b.file_name);
    const all = visible.length > 0 && visible.every((f) => selected.includes(f));
    onChange(all ? selected.filter((f) => !visible.includes(f)) : Array.from(new Set([...selected, ...visible])));
    inputRef.current?.focus();
  }

  const allTicked = results.length > 0 && results.every((b) => selected.includes(b.file_name));

  return (
    <div ref={containerRef} style={{ position: "relative" }}>
      <div
        onClick={() => inputRef.current?.focus()}
        style={{
          border: `1px solid ${isOpen ? "#FF6B00" : "#1E3448"}`, borderRadius: 8, background: "#0A1520",
          padding: "6px 8px", display: "flex", flexWrap: "wrap", alignItems: "center", gap: 6,
          minHeight: 40, cursor: "text",
        }}
      >
        {selected.map((fileName) => (
          <span className="book-chip" key={fileName} title={titleFor(fileName)}>
            <span className="book-chip-label">{titleFor(fileName)}</span>
            <button type="button" aria-label={`Remove ${titleFor(fileName)}`}
                    onClick={(e) => { e.stopPropagation(); removeChip(fileName); }}>×</button>
          </span>
        ))}
        <input
          ref={inputRef}
          type="text"
          value={query}
          disabled={!books.length}
          placeholder={selected.length ? "" : "Type to search books by title or author…"}
          onChange={(e) => { setQuery(e.target.value); setIsOpen(e.target.value.trim() !== ""); }}
          onKeyDown={(e) => {
            if (e.key === "Escape") setIsOpen(false);
            else if (e.key === "Backspace" && !query && selected.length) removeChip(selected[selected.length - 1]);
          }}
          style={{ flex: 1, minWidth: 160, border: "none", outline: "none", background: "transparent",
                   boxShadow: "none", padding: "4px 2px", margin: 0 }}
        />
      </div>

      {isOpen && (
        <div
          style={{
            position: "absolute", zIndex: 20, top: "calc(100% + 4px)", left: 0, right: 0,
            background: "#0A1520", border: "1px solid #1E3448", borderRadius: 8,
            maxHeight: 260, overflowY: "auto", boxShadow: "0 8px 20px rgba(0,0,0,0.4)",
          }}
        >
          {results.length === 0 ? (
            <div style={{ padding: "8px 12px", fontSize: "0.8rem", color: "#7A8FA6" }}>No matches.</div>
          ) : (
            <>
              <label style={rowStyle(false, true)}>
                <input type="checkbox" checked={allTicked} onChange={toggleAll} style={cbStyle} />
                <span style={{ color: "#D4A017", fontWeight: 600 }}>
                  Select all{results.length > MAX_ROWS ? ` (${results.length})` : ""}
                </span>
              </label>
              {results.slice(0, MAX_ROWS).map((b) => {
                const on = selected.includes(b.file_name);
                return (
                  <label key={b.file_name} style={rowStyle(on)}>
                    <input type="checkbox" checked={on} onChange={() => toggleFile(b.file_name)} style={cbStyle} />
                    <span>{bookLabel(b)}</span>
                  </label>
                );
              })}
              {results.length > MAX_ROWS && (
                <div style={{ padding: "8px 12px", fontSize: "0.75rem", color: "#7A8FA6", fontStyle: "italic" }}>
                  Showing {MAX_ROWS} of {results.length} matches — type more to narrow (Select all still ticks all {results.length}).
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}

const cbStyle = { width: 16, height: 16, margin: 0, accentColor: "#FF6B00", flexShrink: 0, cursor: "pointer" };
function rowStyle(on, head) {
  return {
    display: "flex", alignItems: "center", gap: 10, padding: "8px 12px", fontSize: "0.82rem", cursor: "pointer",
    color: "#F0EAD6", background: on ? "#12243A" : "transparent", margin: 0, fontWeight: "normal",
    borderBottom: head ? "1px solid #1E3448" : "none", textTransform: "none", letterSpacing: "normal",
  };
}
