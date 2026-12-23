import { Component, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { DatePipe } from '@angular/common';
import { ApiService, PlageTravail, Employe } from '../../core/api.service';

@Component({
  selector: 'app-planning',
  standalone: true,
  imports: [FormsModule, DatePipe],
  templateUrl: './planning.component.html',
  styleUrl: './planning.component.scss',
})
export class PlanningComponent implements OnInit {
  private api = inject(ApiService);

  plages = signal<PlageTravail[]>([]);
  employes = signal<Employe[]>([]);
  loading = signal(true);
  error = signal<string | null>(null);
  showModal = signal(false);
  formError = signal<string | null>(null);
  editing = signal<PlageTravail | null>(null);
  filterEmployeId: number | '' = '';

  form: Partial<PlageTravail> = {};

  ngOnInit(): void {
    this.load();
    this.api.getEmployes().subscribe({ next: e => this.employes.set(e) });
  }

  load(): void {
    this.loading.set(true);
    this.api.getPlagesTravail(this.filterEmployeId || undefined).subscribe({
      next: items => { this.plages.set(items); this.loading.set(false); },
      error: err => { this.error.set(`Erreur ${err.status}`); this.loading.set(false); },
    });
  }

  openCreate(): void {
    this.form = { employe: undefined, debut: '', fin: '', note: '' };
    this.formError.set(null);
    this.editing.set(null);
    this.showModal.set(true);
  }

  openEdit(item: PlageTravail): void {
    // L'API rend des dates ISO avec fuseau ; un champ datetime-local n'affiche que
    // « AAAA-MM-JJTHH:mm » à l'heure locale.
    this.form = { ...item, debut: versSaisie(item.debut), fin: versSaisie(item.fin) };
    this.formError.set(null);
    this.editing.set(item);
    this.showModal.set(true);
  }

  save(): void {
    const id = this.editing()?.id;
    // Une heure saisie sans fuseau serait lue dans celui du serveur, pas celui de
    // la personne : on l'envoie en ISO 8601 avec son décalage (UTC).
    const data = { ...this.form, debut: versIso(this.form.debut), fin: versIso(this.form.fin) };
    if (data.debut && data.fin && data.fin <= data.debut) {
      this.formError.set('La fin de la plage doit être postérieure à son début.');
      return;
    }
    this.formError.set(null);
    const obs = id
      ? this.api.updatePlageTravail(id, data)
      : this.api.createPlageTravail(data);
    obs.subscribe({
      next: () => { this.showModal.set(false); this.load(); },
      error: err => {
        const e = err.error ?? {};
        const champ = [...(e.fin ?? []), ...(e.debut ?? []), ...(e.employe ?? [])];
        this.formError.set(champ.length
          ? champ.join(' ')
          : "La plage n'a pas été enregistrée. Réessayez.");
      },
    });
  }

  delete(item: PlageTravail): void {
    if (!confirm('Supprimer cette plage de travail ?')) return;
    this.api.deletePlageTravail(item.id!).subscribe({ next: () => this.load() });
  }

  duration(p: PlageTravail): string {
    const diff = new Date(p.fin).getTime() - new Date(p.debut).getTime();
    const h = Math.floor(diff / 3600000);
    const m = Math.floor((diff % 3600000) / 60000);
    return `${h}h${m.toString().padStart(2, '0')}`;
  }

  close(): void { this.showModal.set(false); }
}

/** ISO 8601 (avec fuseau) → valeur d'un champ datetime-local, à l'heure locale. */
function versSaisie(iso: string | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return '';
  const p = (n: number) => n.toString().padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** Valeur d'un champ datetime-local (heure locale) → ISO 8601 en UTC. */
function versIso(saisie: string | undefined): string {
  if (!saisie) return '';
  const d = new Date(saisie);
  return isNaN(d.getTime()) ? saisie : d.toISOString();
}
