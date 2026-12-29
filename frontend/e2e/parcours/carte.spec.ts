import { expect, test } from '@playwright/test';
import { ouvrirAvecApi } from './api';
import { ouvrir, surveiller, unique } from './outils';
import { carte, visiteur } from './outils-restauration';

test('un plat créé par le manager paraît sur la carte des clients, et en sort dès qu’il est désactivé', async ({ page, browser, baseURL }) => {
  const suivi = surveiller(page);
  const api = await ouvrirAvecApi(page, 'unites');
  const categorie = unique('Desserts');
  const sousCategorie = unique('Tartes');
  const { id } = await api('POST', 'categories-plat/', { nom: categorie });
  await api('POST', 'sous-categories-plat/', { nom: sousCategorie, categorie: id });
  const nom = unique('Tarte au citron');

  await ouvrir(page, 'plats');
  await page.getByRole('button', { name: '+ Nouveau plat' }).click();
  // Les libellés de cette fenêtre ne sont pas liés à leurs champs : repérage par `name`.
  const fenetre = page.locator('.modal');
  await fenetre.locator('[name="nom"]').fill(nom);
  await fenetre.locator('[name="prix_unitaire"]').fill('7.5');
  await fenetre.locator('[name="categorie_id"]').selectOption({ label: categorie });
  await fenetre.locator('[name="sous_categorie"]').selectOption({ label: sousCategorie });
  await fenetre.getByLabel('Végétarien').check();
  await fenetre.getByRole('button', { name: 'Enregistrer' }).click();
  await expect(fenetre).toBeHidden();
  await expect(carte(page, nom)).toContainText('7.50 €');

  const client = await visiteur(browser, baseURL);
  const suiviClient = surveiller(client);
  await ouvrir(client, 'commander?table=1');
  // La carte du client range le plat sous sa catégorie.
  await client.getByRole('button', { name: categorie }).click();
  await expect(client.locator('.plat-card')).toHaveCount(1);
  await expect(carte(client, nom)).toContainText('7.50 €');
  await expect(carte(client, nom)).toContainText('Végétarien');

  const retrait = page.waitForResponse((r) => r.request().method() === 'PATCH' && /\/api\/plats\/\d+\/$/.test(r.url()));
  await carte(page, nom).getByRole('button', { name: 'Désactiver' }).click();
  expect((await retrait).ok()).toBe(true);

  const relue = client.waitForResponse((r) => r.url().endsWith('/api/public/plats/'));
  await client.reload();
  expect((await relue).ok()).toBe(true);
  await expect(client.getByText('Chargement de la carte…')).toBeHidden();
  await expect(carte(client, nom)).toHaveCount(0);

  suiviClient.verifier();
  suivi.verifier();
  await client.context().close();
});
