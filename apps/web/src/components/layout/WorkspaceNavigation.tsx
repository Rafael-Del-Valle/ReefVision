import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import {
  researchWorkspaces,
  searchDestinations,
  workspaceFor,
  type ResearchView,
} from "./researchNavigation";

const marks = ["▦", "▧", "✎", "◇", "⌁", "⇄", "⚙"];

function tabKeys(event: KeyboardEvent<HTMLButtonElement>) {
  const list = event.currentTarget.closest('[role="tablist"]');
  const tabs = Array.from(
    list?.querySelectorAll<HTMLButtonElement>(':scope > [role="tab"]') ?? [],
  );
  const current = tabs.indexOf(event.currentTarget);
  let index = current;
  switch (event.key) {
    case "ArrowRight":
    case "ArrowDown":
      index = (current + 1) % tabs.length;
      break;
    case "ArrowLeft":
    case "ArrowUp":
      index = (current + tabs.length - 1) % tabs.length;
      break;
    case "Home":
      index = 0;
      break;
    case "End":
      index = tabs.length - 1;
      break;
    default:
      return;
  }
  event.preventDefault();
  tabs[index]?.focus();
  tabs[index]?.click();
}
type NavigationProps = {
  view: ResearchView;
  onOpen: (view: ResearchView) => void;
};
export function PrimaryNavigation({ view, onOpen }: NavigationProps) {
  const active = workspaceFor(view);
  return (
    <nav className="rv-project-nav" aria-label="Research workspaces">
      <div
        className="rv-workspace-links"
        role="tablist"
        aria-label="Workspaces"
        aria-orientation="vertical"
      >
        {researchWorkspaces.map((group, index) => (
          <button
            type="button"
            role="tab"
            data-workspace-group={group.id}
            aria-label={group.label}
            title={group.label}
            aria-selected={active === group}
            tabIndex={active === group ? 0 : -1}
            key={group.id}
            onKeyDown={tabKeys}
            onClick={() => onOpen(group.items[0].id)}
          >
            <span aria-hidden="true" className="rv-workspace-icon">
              {marks[index]}
            </span>
            <span className="rv-workspace-name">{group.label}</span>
          </button>
        ))}
      </div>
    </nav>
  );
}
export function ContextNavigation({ view, onOpen }: NavigationProps) {
  const group = workspaceFor(view);
  if (!group || group.items.length < 2) return null;
  const current = view === "research_ecology" ? "ecology" : view;
  return (
    <div
      className="rv-project-nav-items rv-context-tabs"
      role="tablist"
      aria-label={group.label}
    >
      {group.items.map((item) => (
        <button
          type="button"
          role="tab"
          key={item.id}
          tabIndex={item.id === current ? 0 : -1}
          aria-selected={item.id === current}
          title={item.description}
          onKeyDown={tabKeys}
          onClick={() => onOpen(item.id)}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}
export function FindTool({ onOpen }: Pick<NavigationProps, "onOpen">) {
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const id = useId();
  const [query, setQuery] = useState("");
  function open() {
    setQuery("");
    dialog.current?.showModal();
    input.current?.focus();
  }
  useEffect(() => {
    function hotkey(e: globalThis.KeyboardEvent) {
      if (
        (e.ctrlKey || e.metaKey) &&
        e.key.toLowerCase() === "k" &&
        !document.querySelector("dialog[open], [role=dialog][aria-modal=true]")
      ) {
        e.preventDefault();
        open();
      }
    }
    window.addEventListener("keydown", hotkey);
    return () => window.removeEventListener("keydown", hotkey);
  }, []);
  const items = searchDestinations(query);
  function select(view: ResearchView) {
    dialog.current?.close();
    onOpen(view);
  }
  return (
    <>
      <button
        className="secondary rv-find-tool"
        ref={trigger}
        onClick={open}
        title="Find a tool (Ctrl+K)"
      >
        Find a tool <kbd>Ctrl K</kbd>
      </button>
      <dialog
        ref={dialog}
        className="rv-tool-dialog"
        aria-labelledby={id}
        onClose={() => trigger.current?.focus()}
      >
        <div className="section-heading">
          <h2 id={id}>Find a tool</h2>
          <button className="secondary" onClick={() => dialog.current?.close()}>
            Close
          </button>
        </div>
        <label>
          Search workspaces and tools
          <input
            type="search"
            ref={input}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && items.length) {
                e.preventDefault();
                select(items[0].id);
              }
              if (e.key === "ArrowDown") {
                e.preventDefault();
                dialog.current
                  ?.querySelector<HTMLButtonElement>(".rv-tool-results button")
                  ?.focus();
              }
            }}
          />
        </label>
        <div className="rv-tool-results">
          {items.map((item) => (
            <button key={item.id} onClick={() => select(item.id)}>
              <span>{item.label}</span>
              <small>{item.workspace}</small>
            </button>
          ))}
          {!items.length && (
            <p role="status">
              No matching tools. Try a task, file type or workspace name.
            </p>
          )}
        </div>
      </dialog>
    </>
  );
}
