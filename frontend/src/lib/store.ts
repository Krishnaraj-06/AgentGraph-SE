"use client";

import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { User, Workspace } from "@/types";

interface AuthState {
  user: User | null;
  workspace: Workspace | null;
  verifiedWorkspaceSlugs: string[];
  selectedProjectId: string | null;
  setUser: (user: User | null) => void;
  setWorkspace: (workspace: Workspace | null) => void;
  addVerifiedWorkspace: (slug: string) => void;
  setSelectedProjectId: (projectId: string | null) => void;
  clear: () => void;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      user: null,
      workspace: null,
      verifiedWorkspaceSlugs: [],
      selectedProjectId: null,
      setUser: (user) => set({ user }),
      setWorkspace: (workspace) => set({ workspace }),
      addVerifiedWorkspace: (slug) =>
        set((state) => ({
          verifiedWorkspaceSlugs: state.verifiedWorkspaceSlugs.includes(slug)
            ? state.verifiedWorkspaceSlugs
            : [...state.verifiedWorkspaceSlugs, slug],
        })),
      setSelectedProjectId: (selectedProjectId) => set({ selectedProjectId }),
      clear: () =>
        set({
          user: null,
          workspace: null,
          verifiedWorkspaceSlugs: [],
          selectedProjectId: null,
        }),
    }),
    { name: "agentgraph-auth" }
  )
);
