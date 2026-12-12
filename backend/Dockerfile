FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Chromium + ses dépendances système, pour le robot de catalogue (Playwright).
# libatomic1 d'abord : le `node` embarqué par Playwright (>= 1.65) en a besoin
# pour s'exécuter, avant même que --with-deps n'installe le reste.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 \
 && rm -rf /var/lib/apt/lists/* \
 && playwright install --with-deps chromium
COPY . .
EXPOSE 8000
# gunicorn et non runserver (serveur de développement). Réglages et raisons :
# gunicorn.conf.py.
# `enregistrer_ia` envoie lab-ai.json à oauth-hub (IA du lab, chantier « modal-ia ») :
# son échec ne bloque pas le démarrage ; celui de `migrate`, si.
CMD ["sh", "-c", "python manage.py migrate --no-input && { python manage.py enregistrer_ia || true; } && exec gunicorn -c gunicorn.conf.py config.wsgi:application"]
