import { expect, test } from '@playwright/test';
import { ouvrirAvecApi } from './api';
import { ouvrir, surveiller } from './outils';
import { carte, creerPlat, creerTable, ouvrirCommande, visiteur } from './outils-restauration';

const API = process.env.ESSAI_API_URL ?? '';

test('un client commande à sa table sans compte, le serveur encaisse, et le client voit sa commande réglée', async ({ page, browser, baseURL }) => {
  const suivi = surveiller(page);
  const api = await ouvrirAvecApi(page, 'unites');
  const table = await creerTable(api);
  const plat = await creerPlat(api, 'Bavette', '12.50');
  const boisson = await creerPlat(api, 'Limonade', '4.90');

  const client = await visiteur(browser, baseURL);
  const suiviClient = surveiller(client);
  await ouvrir(client, `commander?table=${table.numero}`);
  await carte(client, plat.nom).getByRole('button', { name: 'Ajouter' }).click();
  await carte(client, plat.nom).getByRole('button', { name: `Un ${plat.nom} de plus` }).click();
  await carte(client, boisson.nom).getByRole('button', { name: 'Ajouter' }).click();
  await client.getByRole('button', { name: /Voir mon panier/ }).click();
  // 2 × 12,50 + 4,90
  await expect(client.locator('.cart-total')).toContainText('29.90 €');
  await client.getByRole('button', { name: 'Valider la commande' }).click();
  const titre = client.getByRole('heading', { name: /^Commande #\d+ enregistrée/ });
  await expect(titre).toBeVisible();
  const id = /#(\d+)/.exec(await titre.innerText())![1];

  await client.getByRole('button', { name: /Procéder au paiement/ }).click();
  await expect(client.locator('.pub-total-label')).toContainText('29.90 €');
  // Ni carte en ligne (Stripe) ni email : seulement le règlement sur place.
  // Le bouton radio est masqué (`display: none`) : comme un client, on touche son libellé.
  const ticket = client.locator('.methode-option').filter({ hasText: 'ticket_restaurant' });
  await ticket.click();
  await expect(ticket).toHaveClass(/selected/);
  await client.getByRole('button', { name: 'Valider le paiement sur place' }).click();
  await expect(client.locator('.pub-card')).toContainText('29.90 € à régler sur place par ticket_restaurant');

  await ouvrir(page, 'commandes');
  const detail = await ouvrirCommande(page, id);
  await expect(detail).toContainText(`Table ${table.numero}`);
  await expect(detail.locator('.total-row')).toContainText('29.90 €');
  await expect(detail.locator('.paiement-info')).toContainText('En attente');
  // Le mode choisi par le client est repris : le serveur n'a rien à corriger, et la caisse est juste.
  await expect(detail.locator('[name="methodeConfirm"]')).toHaveValue(/ticket_restaurant/);
  await detail.getByRole('button', { name: /Confirmer le règlement sur place/ }).click();
  await expect(detail.locator('.paiement-info')).toContainText('Payé');
  await expect(detail.locator('.paiement-info')).toContainText('29.90 € — Ticket restaurant');

  // Relecture par le client, dans le même onglet : l'adresse de retour de l'app, sans aucun appel à Stripe.
  await ouvrir(client, `commander?paiement=succes&commande=${id}&table=${table.numero}`);
  await expect(client.locator('.pub-card')).toContainText('29.90 € réglés par ticket_restaurant');

  suiviClient.verifier();
  suivi.verifier();
  await client.context().close();
});

test('la commande d’une table ne se lit pas depuis un autre appareil, même en connaissant son numéro', async ({ page, browser, baseURL }) => {
  const suivi = surveiller(page);
  const api = await ouvrirAvecApi(page, 'unites');
  const table = await creerTable(api);
  const plat = await creerPlat(api, 'Risotto', '15.00');
  const commande = await api<{ id: number; jeton: string }>('POST', 'public/commandes/', { numero_table: table.numero });

  const curieux = await visiteur(browser, baseURL);
  const suiviCurieux = surveiller(curieux);
  await ouvrir(curieux, `commander?paiement=succes&commande=${commande.id}&table=${table.numero}`);
  await expect(curieux.getByText('Cette commande n’est consultable que depuis l’onglet où elle a été passée.')).toBeVisible();

  const statut = (methode: string, chemin: string, jeton?: string, corps?: unknown) =>
    curieux.evaluate(async ({ url, methode, jeton, corps }) => (await fetch(url, {
      method: methode,
      headers: { 'Content-Type': 'application/json', ...(jeton ? { 'X-Commande-Jeton': jeton } : {}) },
      body: corps ? JSON.stringify(corps) : undefined,
    })).status, { url: `${API}api/public/commandes/${commande.id}/${chemin}`, methode, jeton, corps });

  expect(await statut('GET', ''), 'sans jeton').toBe(404);
  expect(await statut('GET', '', 'jeton-invente'), 'jeton inventé').toBe(404);
  expect(await statut('POST', 'lignes/', undefined, { plat: plat.id, quantite: 9 }), 'ajout sans jeton').toBe(404);
  // Témoin : c'est bien le jeton qui manque, pas la commande.
  expect(await statut('GET', '', commande.jeton), 'avec son jeton').toBe(200);

  // Les écrans du personnel, eux, demandent un compte.
  await curieux.goto('./commandes');
  await expect(curieux).toHaveURL(/\/auth\/realms\//);

  suiviCurieux.verifier();
  suivi.verifier();
  await curieux.context().close();
});

test('une table hors service ne peut pas passer commande', async ({ page, browser, baseURL }) => {
  const suivi = surveiller(page);
  const api = await ouvrirAvecApi(page, 'unites');
  const table = await creerTable(api, false);
  const plat = await creerPlat(api, 'Velouté', '6.00');

  const client = await visiteur(browser, baseURL);
  const suiviClient = surveiller(client);
  await ouvrir(client, `commander?table=${table.numero}`);
  await carte(client, plat.nom).getByRole('button', { name: 'Ajouter' }).click();
  await client.getByRole('button', { name: /Voir mon panier/ }).click();
  await client.getByRole('button', { name: 'Valider la commande' }).click();
  await expect(client.locator('.alert-danger')).toContainText('Erreur lors de la création de la commande');
  await expect(client.getByRole('heading', { name: 'Votre commande' })).toBeVisible();
  expect(await api<unknown[]>('GET', `commandes/?numero_table=${table.numero}`)).toEqual([]);

  suiviClient.verifier();
  suivi.verifier();
  await client.context().close();
});
