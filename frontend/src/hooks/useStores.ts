import { create } from "zustand";
import { getInitialTheme, persistTheme, type ThemeMode } from "../utils/theme";

interface AuthState {
  loadFailed: boolean;
  token: string | null;
  user: any | null;
  setToken: (token: string) => void;
  setUser: (user: any) => void;
  logout: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  token: localStorage.getItem("token"),
  user: null,
  loadFailed: false, // the account could not be fetched; "Try again" clears it
  setToken: (token) => {
    localStorage.setItem("token", token);
    set({ token, loadFailed: false });
  },
  setUser: (user) => set({ user }),
  logout: () => {
    localStorage.removeItem("token");
    set({ token: null, user: null, loadFailed: false });
  },
}));

interface ThemeState {
  dark: boolean;
  toggle: () => void;
}

const initialTheme = getInitialTheme();

export const useThemeStore = create<ThemeState>((set) => ({
  dark: initialTheme === "dark",
  toggle: () =>
    set((s) => {
      const next: ThemeMode = s.dark ? "light" : "dark";
      persistTheme(next);
      return { dark: next === "dark" };
    }),
}));
