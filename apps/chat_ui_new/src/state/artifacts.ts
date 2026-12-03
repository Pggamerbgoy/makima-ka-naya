import { create } from 'zustand';
import type { Artifact } from '../protocol/types';

export type ArtifactViewMode = 'grid' | 'list';

interface ArtifactsState {
  artifacts: Artifact[];
  selectedArtifactId: string | null;
  kindFilter: string;
  sessionFilter: string;
  searchQuery: string;
  viewMode: ArtifactViewMode;

  addArtifacts: (newItems: Artifact[]) => void;
  setSelectedArtifactId: (id: string | null) => void;
  setKindFilter: (kind: string) => void;
  setSessionFilter: (session: string) => void;
  setSearchQuery: (q: string) => void;
  setViewMode: (m: ArtifactViewMode) => void;
  clear: () => void;
}

export const useArtifacts = create<ArtifactsState>((set) => ({
  artifacts: [],
  selectedArtifactId: null,
  kindFilter: 'all',
  sessionFilter: 'all',
  searchQuery: '',
  viewMode: 'grid',

  addArtifacts: (newItems) =>
    set((state) => {
      if (!newItems || newItems.length === 0) return state;
      const existingIds = new Set(state.artifacts.map((a) => a.id));
      const filtered = newItems.filter((item) => !existingIds.has(item.id));
      if (filtered.length === 0) return state;
      return {
        artifacts: [...state.artifacts, ...filtered],
      };
    }),

  setSelectedArtifactId: (selectedArtifactId) => set({ selectedArtifactId }),
  setKindFilter: (kindFilter) => set({ kindFilter }),
  setSessionFilter: (sessionFilter) => set({ sessionFilter }),
  setSearchQuery: (searchQuery) => set({ searchQuery }),
  setViewMode: (viewMode) => set({ viewMode }),
  clear: () => set({ artifacts: [], selectedArtifactId: null }),
}));
