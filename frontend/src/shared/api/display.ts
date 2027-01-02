import { apiGet } from "./client";

export interface CharacterDisplaySettings {
  pets_enabled: boolean;
  avatar_enabled: boolean;
}

export const PERFORMANCE_PATH = "/api/v1/system/settings/performance";
export const readDisplay = () => apiGet<typeof PERFORMANCE_PATH, CharacterDisplaySettings>(PERFORMANCE_PATH);
