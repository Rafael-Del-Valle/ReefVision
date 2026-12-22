import { useEffect, useRef, useState } from "react";

const preferenceKey = "reefvision:annotation:inspector";
const minimum = 248;
const maximum = 500;
function bounded(value: number) {
  return Math.max(minimum, Math.min(maximum, Math.round(value)));
}

export function useInspectorLayout() {
  const [layout, setLayout] = useState(() => {
    const initial = { visible: true, width: 308 };
    try {
      const saved = JSON.parse(localStorage.getItem(preferenceKey) ?? "null");
      return {
        visible:
          typeof saved?.visible === "boolean" ? saved.visible : initial.visible,
        width: Number.isFinite(saved?.width)
          ? bounded(saved.width)
          : initial.width,
      };
    } catch {
      return initial;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(preferenceKey, JSON.stringify(layout));
    } catch {
      /* Layout remains usable when browser storage is unavailable. */
    }
  }, [layout]);
  return {
    layout,
    toggle: () => setLayout((value) => ({ ...value, visible: !value.visible })),
    resize: (width: number) =>
      setLayout((value) => ({ ...value, width: bounded(width) })),
  };
}

export function InspectorDivider({
  width,
  resize,
}: {
  width: number;
  resize: (width: number) => void;
}) {
  const drag = useRef<{ x: number; width: number; pointer: number } | null>(
    null,
  );
  return (
    <div
      role="separator"
      aria-label="Inspector width"
      aria-orientation="vertical"
      aria-controls="annotation-inspector"
      aria-valuemin={minimum}
      aria-valuemax={maximum}
      aria-valuenow={width}
      aria-valuetext={width + " pixels"}
      tabIndex={0}
      title="Drag to resize the inspector. Use Left or Right for 24-pixel steps, Home for minimum and End for maximum."
      className="editor-inspector-divider"
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        event.currentTarget.focus();
        event.currentTarget.setPointerCapture(event.pointerId);
        drag.current = { x: event.clientX, width, pointer: event.pointerId };
      }}
      onPointerMove={(event) => {
        if (drag.current?.pointer === event.pointerId)
          resize(drag.current.width + drag.current.x - event.clientX);
      }}
      onLostPointerCapture={() => {
        drag.current = null;
      }}
      onKeyDown={(event) => {
        const widths: Record<string, number> = {
          ArrowLeft: width + 24,
          ArrowRight: width - 24,
          Home: minimum,
          End: maximum,
        };
        if (!(event.key in widths)) return;
        event.preventDefault();
        event.stopPropagation();
        resize(widths[event.key]);
      }}
    />
  );
}
