import { Component, inject, OnDestroy, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { DecimalPipe } from '@angular/common';
import { ApiService, Plat, Recette, CategoriePlat, SousCategoriePlat } from '../../core/api.service';

@Component({
  selector: 'app-plats',
  standalone: true,
  imports: [FormsModule, DecimalPipe],
  templateUrl: './plats.component.html',
  styleUrl: './plats.component.scss',
})
export class PlatsComponent implements OnInit, OnDestroy {
  private api = inject(ApiService);

  items = signal<Plat[]>([]);
  recettes = signal<Recette[]>([]);
  categories = signal<CategoriePlat[]>([]);
  sousCategories = signal<SousCategoriePlat[]>([]);
  loading = signal(true);
  error = signal<string | null>(null);
  showModal = signal(false);
  editing = signal<Plat | null>(null);

  filters = { actif: true as boolean | undefined, sans_gluten: undefined as boolean | undefined,
               halal: undefined as boolean | undefined, vegetarien: undefined as boolean | undefined };
  form: Partial<Plat> = {};

  /** Photo choisie dans la fenêtre d'édition (envoyée en multipart), et son aperçu local. */
  photoFile: File | null = null;
  photoApercu = signal<string | null>(null);
  saveError = signal<string | null>(null);
  saving = signal(false);

  ngOnInit(): void {
    this.load();
    this.api.getRecettes().subscribe({ next: r => this.recettes.set(r) });
    this.api.getCategories().subscribe({ next: c => this.categories.set(c) });
    this.api.getSousCategories().subscribe({ next: s => this.sousCategories.set(s) });
  }

  selectedCategorieId: number | null = null;

  sousCategoriesFiltrees(): SousCategoriePlat[] {
    if (!this.selectedCategorieId) return [];
    return this.sousCategories().filter(sc => sc.categorie === this.selectedCategorieId);
  }

  onCategorieChange(): void {
    this.form.sous_categorie = null;
  }

  load(): void {
    this.loading.set(true);
    const f: Record<string, boolean> = {};
    if (this.filters.actif !== undefined) f['actif'] = this.filters.actif;
    if (this.filters.sans_gluten) f['sans_gluten'] = true;
    if (this.filters.halal) f['halal'] = true;
    if (this.filters.vegetarien) f['vegetarien'] = true;
    this.api.getPlats(f).subscribe({
      next: items => { this.items.set(items); this.loading.set(false); },
      error: err => { this.error.set(`Erreur ${err.status}`); this.loading.set(false); },
    });
  }

  openCreate(): void {
    this.form = { nom: '', description: '', prix_unitaire: 0, taux_tva: 10,
                  sans_gluten: false, halal: false, vegetarien: false, actif: true,
                  recette: null, sous_categorie: null };
    this.selectedCategorieId = null;
    this.resetPhoto();
    this.editing.set(null);
    this.showModal.set(true);
  }

  openEdit(item: Plat): void {
    this.form = { ...item };
    this.selectedCategorieId = item.sous_categorie_detail?.categorie_detail?.id ?? null;
    this.resetPhoto(item.photo ?? null);
    this.editing.set(item);
    this.showModal.set(true);
  }

  onPhotoChange(event: Event): void {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0] ?? null;
    if (file && !file.type.startsWith('image/')) {
      this.saveError.set('Le fichier choisi n\'est pas une image.');
      input.value = '';
      return;
    }
    this.saveError.set(null);
    this.revokeApercu();
    this.photoFile = file;
    this.photoApercu.set(file ? URL.createObjectURL(file) : (this.editing()?.photo ?? null));
  }

  save(): void {
    const id = this.editing()?.id;
    const data = this.photoFile ? this.toFormData() : this.toJson();
    const obs = id ? this.api.updatePlat(id, data) : this.api.createPlat(data);
    this.saving.set(true);
    this.saveError.set(null);
    obs.subscribe({
      next: () => { this.saving.set(false); this.close(); this.load(); },
      error: err => {
        this.saving.set(false);
        this.saveError.set(this.messageErreur(err));
      },
    });
  }

  /** Champs envoyés : seulement ceux du formulaire (pas `photo`, URL en lecture seule). */
  private champs(): Record<string, unknown> {
    const f = this.form;
    return {
      nom: f.nom, description: f.description ?? '', prix_unitaire: f.prix_unitaire,
      taux_tva: f.taux_tva, sans_gluten: !!f.sans_gluten, halal: !!f.halal,
      vegetarien: !!f.vegetarien, actif: !!f.actif,
      recette: f.recette ?? null, sous_categorie: f.sous_categorie ?? null,
    };
  }

  private toJson(): Partial<Plat> {
    return this.champs() as Partial<Plat>;
  }

  /** Multipart : tout est texte ; une clé étrangère absente s'envoie vide (lue comme null par l'API). */
  private toFormData(): FormData {
    const fd = new FormData();
    for (const [k, v] of Object.entries(this.champs())) {
      fd.append(k, v === null || v === undefined || v === 'null' ? '' : String(v));
    }
    fd.append('photo_file', this.photoFile as File, (this.photoFile as File).name);
    return fd;
  }

  private messageErreur(err: { status?: number; error?: unknown }): string {
    const e = err?.error;
    if (e && typeof e === 'object') {
      const o = e as Record<string, unknown>;
      if (typeof o['detail'] === 'string') return o['detail'] as string;
      const premier = Object.entries(o)[0];
      if (premier) {
        const [champ, msg] = premier;
        return `${champ} : ${Array.isArray(msg) ? msg.join(' ') : String(msg)}`;
      }
    }
    return `Enregistrement impossible (erreur ${err?.status ?? 'réseau'}).`;
  }

  private resetPhoto(actuelle: string | null = null): void {
    this.revokeApercu();
    this.photoFile = null;
    this.photoApercu.set(actuelle);
    this.saveError.set(null);
  }

  private revokeApercu(): void {
    const url = this.photoApercu();
    if (url?.startsWith('blob:')) URL.revokeObjectURL(url);
  }

  ngOnDestroy(): void { this.revokeApercu(); }

  toggleActif(item: Plat): void {
    this.api.updatePlat(item.id!, { actif: !item.actif }).subscribe({ next: () => this.load() });
  }

  delete(item: Plat): void {
    if (!confirm(`Supprimer "${item.nom}" ?`)) return;
    this.api.deletePlat(item.id!).subscribe({ next: () => this.load() });
  }

  close(): void { this.resetPhoto(); this.showModal.set(false); }
}
