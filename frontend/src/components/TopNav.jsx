import { useEffect, useRef, useState } from "react";

/**
 * menu: [{ id, label, children?: [{id, label}] }]
 * A group with no `children` navigates directly on click (e.g. Payment).
 * A group WITH children opens a dropdown; clicking a child navigates and
 * closes it. The top-level button is highlighted if the active leaf is
 * itself or one of its children.
 */
export default function TopNav({ menu, activeId, onSelect }) {
  const [openGroup, setOpenGroup] = useState(null);
  const containerRef = useRef(null);

  useEffect(() => {
    function handleClickOutside(e) {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpenGroup(null);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  function isGroupActive(group) {
    if (group.id === activeId) return true;
    return (group.children || []).some((c) => c.id === activeId);
  }

  function handleGroupClick(group) {
    if (!group.children) {
      onSelect(group.id);
      setOpenGroup(null);
      return;
    }
    setOpenGroup((g) => (g === group.id ? null : group.id));
  }

  function handleChildClick(childId) {
    onSelect(childId);
    setOpenGroup(null);
  }

  return (
    <nav className="top-nav" ref={containerRef}>
      {menu.map((group) => (
        <div className="top-nav-group" key={group.id}>
          <button
            className={`top-nav-item ${isGroupActive(group) ? "active" : ""}`}
            onClick={() => handleGroupClick(group)}
          >
            {group.label}
            {group.children && <span className="top-nav-caret">{openGroup === group.id ? "▲" : "▼"}</span>}
          </button>

          {group.children && openGroup === group.id && (
            <div className="top-nav-dropdown">
              {group.children.map((child) => (
                <div
                  key={child.id}
                  className={`top-nav-dropdown-item ${activeId === child.id ? "active" : ""}`}
                  onClick={() => handleChildClick(child.id)}
                >
                  {child.label}
                </div>
              ))}
            </div>
          )}
        </div>
      ))}
    </nav>
  );
}
