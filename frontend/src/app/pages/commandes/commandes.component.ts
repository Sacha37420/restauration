import { Component, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { DatePipe, DecimalPipe } from '@angular/common';
import {
  ApiService, Commande, Plat, CanalCommande, StatutCommande, Facture,
} from '../../core/api.service';
import { KeycloakService } from '../../core/keycloak.service';
import { LienEmailComponent } from '../../shared/lien-email.component';

const METHODES_PAIEMENT = ['carte', 'espèces', 'ticket_restaurant', 'virement'];

// Libellés des codes de référence (migration 0004, constants.py) : la base ne
// porte que les codes (« en_preparation », « paye »…), pas un texte à montrer.
const LIBELLES: Record<string, string> = {
  sur_place: 'Sur place', a_emporter: 'À emporter', livraison: 'Livraison',
  en_attente: 'En attente', en_preparation: 'En préparation', prete: 'Prête',
  servie: 'Servie', annulee: 'Annulée',
  paye: 'Payé', 'payé': 'Payé', rembourse: 'Remboursé',
  carte: 'Carte', 'espèces': 'Espèces', ticket_restaurant: 'Ticket restaurant',
  virement: 'Virement', stripe: 'Carte en ligne (Stripe)',
};

@Component({
  selector: 'app-commandes',
  standalone: true,
  imports: [FormsModule, DatePipe, DecimalPipe, LienEmailComponent],
  templateUrl: './commandes.component.html',
  styleUrl: './commandes.component.scss',
})
export class CommandesComponent implements OnInit {
  private api = inject(ApiService);
  private kc = inject(KeycloakService);
  isManager = this.kc.isManager();

  items = signal<Commande[]>([]);
  plats = signal<Plat[]>([]);
  canaux = signal<CanalCommande[]>([]);
  statuts = signal<StatutCommande[]>([]);
  loading = signal(true);
  error = signal<string | null>(null);
  showCreateModal = signal(false);
  showDetail = signal(false);
  selectedCommande = signal<Commande | null>(null);

  // Filtres
  filterStatut = signal<number | ''>('');
  filterCanal = signal<number | ''>('');
  filterDateDebut = signal('');
  filterDateFin = signal('');

  createForm: { numero_table?: number | null; canal?: number } = {};
  createError = signal<string | null>(null);

  ligneForm = { plat: 0, quantite: 1 };
  ligneError = signal<string | null>(null);

  paiementForm = { methode: 'espèces' };
  paiementError = signal<string | null>(null);
  methodesPaiement = METHODES_PAIEMENT;

  // Annulation d'un encaissement (manager) : écriture inverse au journal de caisse
  motifAnnulation = '';
  annulationEnCours = signal(false);

  // Facture
  facture = signal<Facture | null>(null);
  factureEmail = '';
  factureLoading = signal(false);
  factureError = signal<string | null>(null);
  factureEchec = signal<unknown>(null);
  factureMessage = signal<string | null>(null);

  ngOnInit(): void {
    this.load();
    this.api.getPlats({ actif: true }).subscribe({ next: p => this.plats.set(p) });
    this.api.getCanaux().subscribe({ next: c => this.canaux.set(c) });
    this.api.getStatutsCommande().subscribe({ next: s => this.statuts.set(s) });
  }

  load(): void {
    this.loading.set(true);
    const filters: Record<string, string | number> = {};
    if (this.filterStatut()) filters['statut'] = this.filterStatut() as number;
    if (this.filterCanal()) filters['canal'] = this.filterCanal() as number;
    if (this.filterDateDebut()) filters['date_debut'] = this.filterDateDebut();
    if (this.filterDateFin()) filters['date_fin'] = this.filterDateFin();
    this.api.getCommandes(filters as never).subscribe({
      next: items => { this.items.set(items); this.loading.set(false); },
      error: err => { this.error.set(`Erreur ${err.status}`); this.loading.set(false); },
    });
  }

  applyFilters(): void { this.load(); }

  resetFilters(): void {
    this.filterStatut.set('');
    this.filterCanal.set('');
    this.filterDateDebut.set('');
    this.filterDateFin.set('');
    this.load();
  }

  openCreate(): void {
    this.createForm = { numero_table: undefined, canal: this.canaux()[0]?.id };
    this.createError.set(null);
    this.showCreateModal.set(true);
  }

  create(): void {
    // Les statuts arrivent triés par nom (« annulee » en tête) : une commande
    // nouvelle part « en attente », comme celles de la page publique.
    const firstStatut = this.statuts().find(s => s.nom === 'en_attente') ?? this.statuts()[0];
    if (!firstStatut) {
      this.createError.set('Aucun statut disponible. Vérifiez la base de données.');
      return;
    }
    this.createError.set(null);
    this.api.createCommande({
      numero_table: this.createForm.numero_table ?? null,
      canal: this.createForm.canal,
      statut: firstStatut.id!,
    }).subscribe({
      next: c => {
        this.showCreateModal.set(false);
        this.load();
        this.openDetail(c);
      },
      error: err => this.createError.set(this.message(err, 'La commande n\'a pas pu être créée.')),
    });
  }

  openDetail(c: Commande): void {
    this.api.getCommande(c.id!).subscribe({
      next: full => {
        this.proposerMethode(full);
        this.selectedCommande.set(full);
        this.showDetail.set(true);
      },
    });
    this.ligneForm = { plat: 0, quantite: 1 };
    this.ligneError.set(null);
    this.paiementError.set(null);
    // Facture (peut ne pas exister → 404 silencieux)
    this.facture.set(null);
    this.factureError.set(null);
    this.factureEchec.set(null);
    this.factureMessage.set(null);
    this.factureEmail = '';
    this.api.getFacture(c.id!).subscribe({
      next: f => { this.facture.set(f); this.factureEmail = f.email_destinataire ?? ''; },
      error: () => { /* pas encore de facture */ },
    });
  }

  /** À l'ouverture d'une commande, ou quand son paiement change : propose le mode choisi par le client,
   *  sinon les espèces. Une simple relecture (ligne ajoutée) garde le choix de l'employé. */
  private proposerMethode(full: Commande): void {
    const avant = this.showDetail() ? this.selectedCommande() : null;
    if (avant?.id === full.id && avant?.paiement?.id === full.paiement?.id) return;
    const choisie = full.paiement?.methode ?? '';
    this.paiementForm.methode = METHODES_PAIEMENT.includes(choisie) ? choisie : 'espèces';
  }

  addLigne(): void {
    const c = this.selectedCommande();
    if (!c?.id || !this.ligneForm.plat) return;
    this.ligneError.set(null);
    this.api.addLigneCommande(c.id, {
      plat: +this.ligneForm.plat,
      quantite: this.ligneForm.quantite,
      prix_unitaire_snapshot: 0,
    }).subscribe({
      next: () => this.openDetail(c),
      error: err => this.ligneError.set(this.message(err, 'Le plat n\'a pas pu être ajouté.')),
    });
  }

  deleteLigne(ligneId: number): void {
    const c = this.selectedCommande();
    if (!c?.id) return;
    this.ligneError.set(null);
    this.api.deleteLigneCommande(c.id, ligneId).subscribe({
      next: () => this.openDetail(c),
      error: err => this.ligneError.set(this.message(err, 'La ligne n\'a pas pu être retirée.')),
    });
  }

  updateStatut(c: Commande, statutId: number): void {
    this.error.set(null);
    this.api.updateCommande(c.id!, { statut: statutId }).subscribe({
      next: () => { this.load(); if (this.selectedCommande()?.id === c.id) this.openDetail(c); },
      error: err => {
        this.error.set(this.message(err, `Le statut de la commande #${c.id} n'a pas été modifié.`));
        this.load();
      },
    });
  }

  // Encaissement sur place par l'employé connecté (liquide, ticket resto…).
  // Crée le paiement s'il n'existe pas, ou confirme un paiement « en attente ».
  confirmerSurPlace(): void {
    const c = this.selectedCommande();
    if (!c?.id) return;
    this.paiementError.set(null);
    this.api.confirmerPaiementSurPlace(c.id, this.paiementForm.methode).subscribe({
      next: () => this.openDetail(c),
      error: err => this.paiementError.set(this.message(err, 'Le règlement n\'a pas pu être enregistré.')),
    });
  }

  /** Une commande encaissée ne se modifie plus (lignes, montant, paiement). */
  estClose(c: Commande | null): boolean {
    return !!c?.encaissement?.close;
  }

  annulerEncaissement(): void {
    const c = this.selectedCommande();
    const motif = this.motifAnnulation.trim();
    if (!c?.id || !motif) return;
    if (!confirm(`Annuler l'encaissement de la commande #${c.id} ? Une écriture inverse sera ajoutée au journal de caisse ; l'encaissement d'origine reste visible.`)) return;
    this.annulationEnCours.set(true);
    this.paiementError.set(null);
    this.api.annulerEncaissement(c.id, motif).subscribe({
      next: () => { this.annulationEnCours.set(false); this.motifAnnulation = ''; this.openDetail(c); },
      error: err => {
        this.annulationEnCours.set(false);
        this.paiementError.set(err.error?.detail ?? `Erreur ${err.status}`);
      },
    });
  }

  genererFacture(): void {
    const c = this.selectedCommande();
    if (!c?.id) return;
    this.factureLoading.set(true);
    this.factureError.set(null);
    this.factureEchec.set(null);
    this.factureMessage.set(null);
    this.api.genererFacture(c.id).subscribe({
      next: f => { this.facture.set(f); this.factureLoading.set(false); },
      error: err => {
        this.factureError.set(err.error?.detail ?? `Erreur ${err.status}`);
        this.factureLoading.set(false);
      },
    });
  }

  envoyerFactureEmail(): void {
    const c = this.selectedCommande();
    if (!c?.id || !this.factureEmail) return;
    this.factureLoading.set(true);
    this.factureError.set(null);
    this.factureEchec.set(null);
    this.factureMessage.set(null);
    this.api.genererFacture(c.id, this.factureEmail).subscribe({
      next: f => {
        this.facture.set(f);
        this.factureLoading.set(false);
        this.factureMessage.set(`Facture envoyée à ${this.factureEmail}.`);
      },
      error: err => {
        this.factureError.set(err.error?.detail ?? `Erreur ${err.status}`);
        this.factureEchec.set(err.error);
        this.factureLoading.set(false);
      },
    });
  }

  telechargerFacture(): void {
    const c = this.selectedCommande();
    if (!c?.id) return;
    this.api.telechargerFacturePdf(c.id).subscribe({
      next: blob => {
        const url = URL.createObjectURL(blob);
        window.open(url, '_blank');
        setTimeout(() => URL.revokeObjectURL(url), 10000);
      },
      error: err => this.factureError.set(`Erreur ${err.status}`),
    });
  }

  /** Message d'erreur lisible : le `detail` du backend, sinon une phrase fixe. */
  private message(err: { status?: number; error?: { detail?: unknown } }, defaut: string): string {
    const detail = err?.error?.detail;
    if (typeof detail === 'string' && detail) return detail;
    if (err?.status === 0) return `${defaut} Le serveur est injoignable : vérifiez la connexion.`;
    return `${defaut} Réessayez.`;
  }

  libelle(code: string | null | undefined): string {
    if (!code) return '—';
    return LIBELLES[code] ?? code.replace(/_/g, ' ');
  }

  canalName(id: number): string {
    const nom = this.canaux().find(c => c.id === id)?.nom;
    return nom ? this.libelle(nom) : '—';
  }

  statutName(id: number): string {
    return this.statuts().find(s => s.id === id)?.nom ?? String(id);
  }

  platName(id: number): string {
    return this.plats().find(p => p.id === id)?.nom ?? String(id);
  }

  total(c: Commande): number {
    return (c.lignes_commande ?? []).reduce(
      (s, l) => s + +l.quantite * +l.prix_unitaire_snapshot, 0
    );
  }

  close(): void { this.showCreateModal.set(false); this.showDetail.set(false); }
}
