import { expect, test } from '@playwright/test';
import { ouvrirAvecApi } from './api';
import { ouvrir, surveiller } from './outils';
import { creerPlat, creerTable, ouvrirCommande } from './outils-restauration';

test('une commande encaissée ne se modifie plus : l’annuler exige un motif et laisse les deux écritures en caisse', async ({ page }) => {
  const suivi = surveiller(page);
  const api = await ouvrirAvecApi(page, 'unites');
  const table = await creerTable(api);
  const plat = await creerPlat(api, 'Pavé de saumon', '12.50');
  const dessert = await creerPlat(api, 'Crème brûlée', '9.90');

  await ouvrir(page, 'commandes');
  // Les listes de référence se chargent après l'affichage ; sans statut, l'écran refuse de créer.
  await expect(page.locator('[name="filterStatut"] option', { hasText: 'En attente' })).toHaveCount(1);
  await expect(page.locator('[name="filterCanal"] option', { hasText: 'Sur place' })).toHaveCount(1);
  await page.getByRole('button', { name: '+ Nouvelle commande' }).click();
  // Libellés non liés à leurs champs : repérage par `name`.
  await page.locator('.modal [name="canal"]').selectOption({ label: 'Sur place' });
  await page.locator('.modal [name="numero_table"]').fill(String(table.numero));
  await page.locator('.modal').getByRole('button', { name: 'Créer' }).click();

  const detail = page.locator('.modal-lg');
  const titre = detail.getByRole('heading', { name: /^Commande #\d+$/ });
  await expect(titre).toBeVisible();
  const id = /#(\d+)/.exec(await titre.innerText())![1];

  await detail.locator('[name="plat"]').selectOption({ label: `${plat.nom} — 12.50 €` });
  await detail.locator('[name="quantite"]').fill('2');
  await detail.getByRole('button', { name: 'Ajouter', exact: true }).click();
  await expect(detail.locator('.total-row')).toContainText('25.00 €');
  await detail.locator('[name="plat"]').selectOption({ label: `${dessert.nom} — 9.90 €` });
  await detail.locator('[name="quantite"]').fill('1');
  await detail.getByRole('button', { name: 'Ajouter', exact: true }).click();
  await expect(detail.locator('.total-row')).toContainText('34.90 €');

  await detail.locator('[name="methode"]').selectOption({ label: 'Carte' });
  await detail.getByRole('button', { name: /Encaisser sur place/ }).click();
  await expect(detail.locator('.paiement-info')).toContainText('34.90 € — Carte');
  await expect(detail).toContainText('Commande encaissée : ses lignes et son montant ne se modifient plus.');
  await expect(detail.getByRole('button', { name: `Retirer ${plat.nom}` })).toHaveCount(0);
  await expect(api('POST', `commandes/${id}/lignes/`, { plat: plat.id, quantite: 1 })).rejects.toThrow(/409/);

  const annuler = detail.getByRole('button', { name: 'Annuler l\'encaissement' });
  await expect(annuler).toBeDisabled();
  await detail.getByLabel('Motif de l\'annulation').fill('Erreur de table');
  page.once('dialog', (d) => d.accept());
  await annuler.click();
  await expect(detail.locator('.paiement-info')).toContainText('Encaissement annulé');

  await page.reload();
  const relu = await ouvrirCommande(page, id);
  await expect(relu.locator('.paiement-info')).toContainText('Encaissement annulé');
  await expect(relu.locator('.total-row')).toContainText('34.90 €');
  const ecritures = await api<{ montant_ttc: string; motif: string }[]>('GET', `caisse/ecritures/?commande=${id}`);
  expect(ecritures.map((e) => Number(e.montant_ttc)).sort((a, b) => a - b)).toEqual([-34.9, 34.9]);
  expect(ecritures.map((e) => e.motif)).toContain('Erreur de table');

  suivi.verifier();
});
