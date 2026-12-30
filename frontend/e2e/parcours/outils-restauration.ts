/** Aides propres à restauration : données de départ par l'API, et visiteur sans compte (page /commander). */
import type { Browser, Page } from '@playwright/test';
import type { Appel } from './api';
import { unique } from './outils';

export interface Plat { id: number; nom: string }
export interface Table { id: number; numero: number }

export async function creerPlat(api: Appel, prefixe: string, prix: string): Promise<Plat> {
  const nom = unique(prefixe);
  const { id } = await api('POST', 'plats/', { nom, prix_unitaire: prix, taux_tva: '10', actif: true });
  return { id, nom };
}

/** Une table à un numéro jamais servi (entier unique en base). */
export async function creerTable(api: Appel, actif = true): Promise<Table> {
  const numero = Math.floor(Date.now() / 100) % 1_000_000_000;
  const { id } = await api('POST', 'tables/', { numero, token_qr: unique('parcours'), actif });
  return { id, numero };
}

/** La page d'un client du restaurant : autre navigateur, aucune session, aucun compte. */
export async function visiteur(browser: Browser, baseURL: string | undefined): Promise<Page> {
  const contexte = await browser.newContext({ baseURL, storageState: { cookies: [], origins: [] } });
  return contexte.newPage();
}

export function carte(page: Page, nom: string) {
  return page.locator('.plat-card').filter({ hasText: nom });
}

/** Ouvre le détail d'une commande depuis la liste du personnel. */
export async function ouvrirCommande(page: Page, id: string) {
  const ligne = page.locator('tbody tr').filter({ has: page.getByText(`#${id}`, { exact: true }) });
  await ligne.getByRole('button', { name: 'Détail' }).click();
  return page.locator('.modal-lg');
}
