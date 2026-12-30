import axios, { AxiosError, InternalAxiosRequestConfig } from "axios";
import Cookies from "js-cookie";
import { useAuthStore } from "@/lib/store";

const BASE_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const api = axios.create({
  baseURL: BASE_URL,
  headers: { "Content-Type": "application/json" },
  timeout: 30_000,
});

interface RetryConfig extends InternalAxiosRequestConfig {
  _retry?: boolean;
}

let refreshPromise: Promise<string | null> | null = null;

async function refreshAccessToken(): Promise<string | null> {
  const refreshToken = Cookies.get("refresh_token");
  if (!refreshToken) return null;
  if (!refreshPromise) {
    refreshPromise = axios
      .post<{ access_token: string; refresh_token: string }>(
        `${BASE_URL}/api/v1/auth/refresh`,
        { refresh_token: refreshToken },
        { headers: { "Content-Type": "application/json" }, timeout: 10_000 }
      )
      .then((res) => {
        const cookieOptions = {
          secure: typeof window !== "undefined" && window.location.protocol === "https:",
          sameSite: "lax" as const,
        };
        Cookies.set("access_token", res.data.access_token, cookieOptions);
        Cookies.set("refresh_token", res.data.refresh_token, cookieOptions);
        return res.data.access_token;
      })
      .catch(() => null)
      .finally(() => {
        refreshPromise = null;
      });
  }
  return refreshPromise;
}

// Attach access token
api.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  const token = Cookies.get("access_token");
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

// Handle 401 (or FastAPI missing-bearer 403 "Not authenticated") — refresh once or redirect cleanly to /login
api.interceptors.response.use(
  (res) => res,
  async (error: AxiosError<{ detail?: string }>) => {
    const status = error.response?.status;
    const detail = String(error.response?.data?.detail ?? "").toLowerCase();
    const isUnauthenticated =
      status === 401 || (status === 403 && detail.includes("not authenticated"));
    const originalConfig = error.config as RetryConfig | undefined;

    if (
      isUnauthenticated &&
      originalConfig &&
      !originalConfig._retry &&
      !String(originalConfig.url ?? "").includes("/auth/login") &&
      !String(originalConfig.url ?? "").includes("/auth/refresh")
    ) {
      originalConfig._retry = true;
      const newToken = await refreshAccessToken();
      if (newToken) {
        originalConfig.headers.Authorization = `Bearer ${newToken}`;
        return api(originalConfig);
      }
      Cookies.remove("access_token");
      Cookies.remove("refresh_token");
      useAuthStore.getState().clear();
      if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
        window.location.href = "/login";
      }
    }
    return Promise.reject(error);
  }
);

export default api;
