/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_URL: string;
  readonly VITE_APP_NAME?: string;
  readonly VITE_CONTACT_EMAIL?: string;
  readonly VITE_APP_DOMAIN?: string;
  readonly VITE_ADMIN_APP?: string; // set to "1" by vite.admin.config.ts only
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
