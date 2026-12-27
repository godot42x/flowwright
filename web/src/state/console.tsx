import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

interface SelectionValue {
  selectedFlows: Set<string>;
  setFlowSelected: (id: string, selected: boolean) => void;
  addFlows: (ids: Iterable<string>) => void;
  invertFlows: (ids: Iterable<string>) => void;
  clearSelection: () => void;
}

const SelectionContext = createContext<SelectionValue | null>(null);

export function SelectionProvider({ children }: { children: ReactNode }) {
  const [selectedFlows, setSelectedFlows] = useState<Set<string>>(() => new Set());

  const setFlowSelected = useCallback((id: string, selected: boolean) => {
    setSelectedFlows((current) => {
      const next = new Set(current);
      if (selected) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);

  const addFlows = useCallback((ids: Iterable<string>) => {
    setSelectedFlows((current) => {
      const next = new Set(current);
      for (const id of ids) next.add(id);
      return next;
    });
  }, []);

  const invertFlows = useCallback((ids: Iterable<string>) => {
    setSelectedFlows((current) => {
      const next = new Set(current);
      for (const id of ids) {
        if (next.has(id)) next.delete(id);
        else next.add(id);
      }
      return next;
    });
  }, []);

  const clearSelection = useCallback(() => setSelectedFlows(new Set()), []);

  const value = useMemo<SelectionValue>(
    () => ({ selectedFlows, setFlowSelected, addFlows, invertFlows, clearSelection }),
    [selectedFlows, setFlowSelected, addFlows, invertFlows, clearSelection],
  );
  return <SelectionContext.Provider value={value}>{children}</SelectionContext.Provider>;
}

export function useSelection(): SelectionValue {
  const value = useContext(SelectionContext);
  if (!value) throw new Error("useSelection must be used inside SelectionProvider");
  return value;
}
