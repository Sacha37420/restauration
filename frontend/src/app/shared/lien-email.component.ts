/**
 * Lien « régler l'envoi d'emails » d'une réponse `mail_error` de l'API (`api/lab_mail.py`,
 * `LabMailError.as_dict()`) : `<app-lien-email [corps]="err.error" />`, à côté du message.
 * Rien si la réponse n'est pas une erreur d'envoi, ou si l'adresse sort de `/oauth-hub/`.
 */
import { Component, Input } from '@angular/core';
import { manageHref } from './lab-ai/lab-ai';

@Component({
  selector: 'app-lien-email',
  standalone: true,
  template: `
    @if (href) {
      <a [href]="href" target="_blank" rel="noopener">{{ texte }}</a>
    }
  `,
  styles: [`
    a {
      display: inline-flex; align-items: center; min-height: 44px; min-width: 44px;
      color: var(--accent); font-weight: 600; text-decoration: underline; text-underline-offset: 2px;
    }
    a:hover { color: var(--accent-deep); }
  `],
})
export class LienEmailComponent {
  protected href: string | null = null;
  protected texte = '';

  @Input() set corps(value: unknown) {
    const c = (value ?? {}) as { code?: unknown; manage_url?: unknown; manage_label?: unknown };
    this.href = c.code === 'mail_error' && typeof c.manage_url === 'string'
      ? manageHref(c.manage_url, window.location.origin)
      : null;
    this.texte = typeof c.manage_label === 'string' && c.manage_label ? c.manage_label : 'Régler l\'envoi';
  }
}
