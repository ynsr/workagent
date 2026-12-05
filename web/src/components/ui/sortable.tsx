import { createContext, useContext, useMemo, type ReactNode } from "react";
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DraggableAttributes,
  type DraggableSyntheticListeners,
} from "@dnd-kit/core";
import {
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";

import { cn } from "@/lib/utils";

interface SortableItemContextValue {
  attributes: DraggableAttributes;
  listeners: DraggableSyntheticListeners;
  isDragging: boolean;
}

const SortableItemContext = createContext<SortableItemContextValue | null>(null);

export interface SortableListProps<T> {
  items: T[];
  getId: (item: T) => string;
  onReorder: (oldIndex: number, newIndex: number) => void;
  children: ReactNode;
}

export function SortableList<T>({
  items,
  getId,
  onReorder,
  children,
}: SortableListProps<T>) {
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const ids = useMemo(() => items.map(getId), [items, getId]);

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const oldIndex = ids.indexOf(String(active.id));
    const newIndex = ids.indexOf(String(over.id));
    if (oldIndex !== -1 && newIndex !== -1) {
      onReorder(oldIndex, newIndex);
    }
  };

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={closestCenter}
      onDragEnd={handleDragEnd}
      accessibility={{
        container: typeof document !== "undefined" ? document.body : undefined,
        announcements: {
          onDragStart: ({ active }) => `Picked up sortable item ${active.id}`,
          onDragOver: ({ active, over }) =>
            over
              ? `Sortable item ${active.id} is over position ${ids.indexOf(String(over.id)) + 1}`
              : `Sortable item ${active.id} is no longer over a droppable area`,
          onDragEnd: ({ active, over }) =>
            over
              ? `Sortable item ${active.id} moved to position ${ids.indexOf(String(over.id)) + 1}`
              : `Sortable item ${active.id} was dropped`,
          onDragCancel: ({ active }) => `Dragging was cancelled for ${active.id}`,
        },
      }}
    >
      <SortableContext items={ids} strategy={verticalListSortingStrategy}>
        {children}
      </SortableContext>
    </DndContext>
  );
}

export function SortableItem({
  id,
  className,
  children,
}: {
  id: string;
  className?: string;
  children: ReactNode;
}) {
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id });

  const style: React.CSSProperties = {
    transform: CSS.Transform.toString(transform),
    transition,
  };

  const ctx = useMemo(
    () => ({ attributes, listeners, isDragging }),
    [attributes, listeners, isDragging],
  );

  return (
    <SortableItemContext.Provider value={ctx}>
      <li
        ref={setNodeRef}
        style={style}
        data-dragging={isDragging ? "true" : undefined}
        className={cn(isDragging && "relative z-10 opacity-75", className)}
      >
        {children}
      </li>
    </SortableItemContext.Provider>
  );
}

export function SortableDragHandle({
  label,
  className,
  children,
}: {
  label: string;
  className?: string;
  children: ReactNode;
}) {
  const ctx = useContext(SortableItemContext);
  return (
    <button
      type="button"
      aria-label={label}
      className={cn(
        "inline-flex cursor-grab items-center justify-center rounded p-1 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 active:cursor-grabbing",
        className,
      )}
      {...(ctx?.attributes ?? {})}
      {...(ctx?.listeners ?? {})}
    >
      {children}
    </button>
  );
}
