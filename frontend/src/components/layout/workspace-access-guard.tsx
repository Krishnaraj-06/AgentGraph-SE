"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Cookies from "js-cookie";
import { Alert } from "@/components/ui/alert";
import { authApi } from "@/lib/auth-api";
import { useAuthStore } from "@/lib/store";

interface WorkspaceAccessGuardProps {
  children: React.ReactNode;
  workspaceSlug: string;
}

export function WorkspaceAccessGuard({
  children,
  workspaceSlug,
}: WorkspaceAccessGuardProps) {
  const router = useRouter();
  const { workspace, verifiedWorkspaceSlugs, addVerifiedWorkspace, setWorkspace, clear } =
    useAuthStore();

  // Instant check: only trust cached workspace if session cookies exist too
  const isInitiallyAuthorized =
    workspace?.slug === workspaceSlug ||
    verifiedWorkspaceSlugs.includes(workspaceSlug);

  const [authorized, setAuthorized] = useState(isInitiallyAuthorized);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const hasSessionToken = Boolean(Cookies.get("access_token") || Cookies.get("refresh_token"));
    if (!hasSessionToken) {
      setAuthorized(false);
      clear();
      router.replace("/login");
      return;
    }

    // If already verified and cookies exist, authorize immediately
    if (isInitiallyAuthorized) {
      setAuthorized(true);
      return;
    }

    let active = true;

    authApi
      .listWorkspaces()
      .then((workspaces) => {
        if (!active) return;

        const targetWorkspace = workspaces.find((w) => w.slug === workspaceSlug);
        if (targetWorkspace) {
          addVerifiedWorkspace(workspaceSlug);
          setWorkspace(targetWorkspace);
          setAuthorized(true);
          return;
        }

        const nextPath =
          workspaces.length > 0
            ? `/${workspaces[0].slug}/overview`
            : "/workspace";
        router.replace(nextPath);
      })
      .catch((err: unknown) => {
        if (!active) return;

        const status = (err as { response?: { status?: number } })?.response
          ?.status;
        if (status === 401 || status === 403) {
          router.replace("/login");
          return;
        }

        setError("Could not verify workspace access. Please try again.");
      });

    return () => {
      active = false;
    };
  }, [
    router,
    workspaceSlug,
    isInitiallyAuthorized,
    addVerifiedWorkspace,
    setWorkspace,
    clear,
  ]);

  if (authorized) return children;

  if (error) {
    return (
      <div className="mx-auto mt-8 max-w-lg">
        <Alert variant="error">{error}</Alert>
      </div>
    );
  }

  return (
    <div className="flex min-h-64 items-center justify-center">
      <span className="h-6 w-6 animate-spin rounded-full border-2 border-primary border-t-transparent" />
      <span className="sr-only">Checking workspace access</span>
    </div>
  );
}
