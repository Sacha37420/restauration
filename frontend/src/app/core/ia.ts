import { labEnv } from './env';

/**
 * IA du lab (Modal, par oauth-hub — chantier « modal-ia »). Une vue qui appelle l'IA
 * répond, en cas d'échec, `{ code: "ai_<code>", detail, manage_url? }` ; `manage_url`
 * (« /oauth-hub/ai?app=… », chemin sous l'origine) n'est présent que lorsque la
 * personne doit activer l'IA de cette application (ou que son crédit est épuisé).
 * Cette interface n'appelle jamais oauth-hub : elle n'en affiche que le lien.
 */
export interface ErreurIA {
  code: string;
  detail: string;
  manage_url?: string | null;
}

/** L'erreur de l'IA portée par une réponse HTTP en échec, ou null. */
export function erreurIA(err: unknown): ErreurIA | null {
  const corps = (err as { error?: unknown } | null)?.error as Partial<ErreurIA> | null | undefined;
  if (!corps || typeof corps.code !== 'string' || !corps.code.startsWith('ai_')) return null;
  return {
    code: corps.code,
    detail: typeof corps.detail === 'string' ? corps.detail : '',
    manage_url: lienIA(corps.manage_url),
  };
}

/** N'accepte qu'un chemin sous l'origine (jamais une adresse absolue reçue). */
export function lienIA(url: unknown): string | null {
  return typeof url === 'string' && url.startsWith('/') && !url.startsWith('//') ? url : null;
}

/** Lien vers la page de l'IA de cette application dans oauth-hub. */
export function iaManageUrl(): string {
  const app = labEnv().keycloakClientId || 'restauration';
  return `/oauth-hub/ai?app=${encodeURIComponent(app)}`;
}
