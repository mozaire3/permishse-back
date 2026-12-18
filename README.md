# ElectroPermit — Django + React

Plateforme numérique de permis de travail et de main courante HSE.
Réécriture de la version artifact en application complète : API Django REST et interface React + Tailwind, responsive.

## Démarrage rapide

```bash
# 0. PostgreSQL local (obligatoire : un schéma par entreprise)
docker run -d --name electropermit-db -p 127.0.0.1:55470:5432 \
  -e POSTGRES_USER=electropermit -e POSTGRES_PASSWORD=electropermit -e POSTGRES_DB=electropermit postgres:17-alpine

# 1. Backend (API sur le port 8000)
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate_schemas   # schéma commun + schéma de chaque entreprise
python manage.py seed              # entreprise « démo » : activités, chantiers, comptes
python manage.py runserver

# 2. Frontend (http://localhost:5173)
cd frontend
npm install
npm run dev
```

Si le port 8000 est déjà pris : `python manage.py runserver 8765` puis `API_TARGET=http://127.0.0.1:8765 npm run dev`.

Comptes de démo (mot de passe `demo12345`) : `responsable`, `superviseur`, `superviseur2`.
Pour la production : `python manage.py seed --no-demo`, puis `python manage.py createsuperuser`.

Tests : `cd backend && python manage.py test hse` (PostgreSQL requis)

## Multi-entreprise (multi-tenant)

Chaque entreprise cliente a **son propre schéma PostgreSQL** ([django-tenants](https://django-tenants.readthedocs.io)) :

| Schéma | Contenu |
|---|---|
| `public` | entreprises (`tenants.Organization`), comptes utilisateurs, admin de la plateforme |
| `t_<entreprise>_<id>` | chantiers, activités, permis, photos, main courante, notifications de l'entreprise |

- **Identification par le compte** : une seule adresse pour tout le monde. À chaque requête, le middleware
  `tenants.middleware.TenantFromTokenMiddleware` lit le jeton JWT, retrouve l'entreprise de l'utilisateur et
  bascule la connexion sur son schéma. Un compte sans entreprise active reçoit une erreur 403.
- **Inscription libre** : `POST /api/auth/signup/` (page `/inscription` du frontend) crée l'entreprise, son schéma
  (migré automatiquement), charge les activités types, puis crée le premier **responsable HSE**. Limité à 10 essais/heure par IP.
- Le responsable crée ensuite ses superviseurs depuis *Administration* ; ils sont rattachés à son entreprise.
- Les fichiers sont rangés par schéma (`<schéma>/permits/…`).
- Désactiver une entreprise : admin Django (`/admin/`, compte `createsuperuser`) → Entreprises → décocher *Active*.
- Après chaque nouvelle migration : `python manage.py migrate_schemas` (migre tous les schémas).

## Déploiement sur Vercel

1. Base PostgreSQL : Vercel → Storage → **Neon** (ajoute `DATABASE_URL`).
2. Variables du projet backend : `DJANGO_SECRET_KEY`, `CORS_ALLOWED_ORIGINS` (URL du frontend),
   et pour les photos un bucket S3 compatible (`S3_*`, voir `.env.example`) — le disque de Vercel est éphémère.
3. Depuis votre poste, avec la `DATABASE_URL` de Neon : `python manage.py migrate_schemas` puis, si besoin, `python manage.py seed`.
4. Frontend : `VITE_API_URL=https://<backend>.vercel.app/api`. Landing : `NEXT_PUBLIC_APP_URL=https://<frontend>.vercel.app`.

## Architecture

```
backend/
  config/            réglages (PostgreSQL via DATABASE_URL, schémas par entreprise), urls
  accounts/          utilisateur personnalisé (rôle, téléphone, chantiers), JWT, gestion des comptes
  hse/
    models.py        Site, Company, Activity, Permit, RiskRow, PermitPhoto, PermitEvent,
                     JournalEntry, JournalPhoto, Notification
    services.py      circuit de validation (transitions autorisées par rôle) + notifications
    serializers.py   permis avec risques et photos imbriqués, envoi idempotent (client_uuid)
    views.py         API, tableau de bord, export CSV
    management/commands/seed.py   activités types avec analyses de risques et contrôles
frontend/src/
  lib/               client API (renouvellement du jeton), file d'envoi hors ligne, compression photo
  components/        Layout (barre latérale / onglets mobile), UI, éditeur de risques, photos
  pages/             Login, NewPermit (formulaire par étapes), MyPermits, PermitDetail,
                     Journal, Dashboard, Admin
```

### API principale

| Méthode | Route | Rôle |
|---|---|---|
| POST | `/api/auth/login/` · `/api/auth/refresh/` | tous |
| GET/PATCH | `/api/auth/me/` | tous |
| CRUD | `/api/auth/users/` | responsable |
| GET (CRUD resp.) | `/api/sites/` `/api/companies/` `/api/activities/` | tous |
| GET/POST/PATCH | `/api/permits/` (filtres : site, supervisor, activity, status, date_from, date_to, search) | superviseur (ses permis) / responsable (tous) |
| POST | `/api/permits/{id}/act/` `{action, comment}` | selon l'action |
| GET | `/api/permits/export/` | responsable |
| GET/POST | `/api/journal/` · POST `/api/journal/{id}/treat/` | superviseur / responsable |
| GET | `/api/notifications/` · `/unread/?since=` · POST `/read_all/` | tous |
| GET | `/api/dashboard/` | responsable |

### Statuts du permis

```
            ┌── circuit « Pour information » ──► TRANSMIS ─┐
Soumission ─┤                                              ├─► TERMINÉ (superviseur) ─► CLÔTURÉ
            └── « Autorisation préalable » ─► EN_ATTENTE ─► VALIDÉ ─┘
                                   │    ▲                  │  ▲
                         correction│    │renvoi     suspend│  │lever
                                   ▼    │                  ▼  │
                               À_CORRIGER              SUSPENDU
EN_ATTENTE / À_CORRIGER / TRANSMIS ── refus (motif) ──► REFUSÉ
```

Le serveur applique chaque transition et chaque rôle (`hse/services.py`) : l'interface ne fait qu'afficher les boutons permis.

## Ce qui change par rapport à la version artifact

| Avant (artifact) | Maintenant |
|---|---|
| Comptes Claude via « Partager » | Comptes gérés dans l'Administration (identifiant / mot de passe, rôle, désactivation immédiate) |
| Tous les superviseurs lisent tous les permis | Un superviseur ne voit et ne modifie que ses permis |
| Pas d'export | Export CSV du registre (ouvrable dans Excel), impression / PDF de chaque permis |
| Formulaire long d'un seul tenant | Formulaire en 5 étapes, barre d'action collée en bas sur mobile |
| Envoi hors ligne si la page reste ouverte | File conservée sur l'appareil (même après fermeture), renvoi sans doublon |
| Base partagée de la page | PostgreSQL, un schéma isolé par entreprise, historique horodaté |
| — | Numérotation automatique `PT-2026-0001`, tendance sur 14 jours, alertes (contrôles « Non », gaz, risque critique) dans les notifications |

## Propositions d'amélioration

### Priorité 1 : à faire avant la mise en service
1. **PWA installable** (`vite-plugin-pwa`) : icône sur le téléphone, ouverture sans réseau, file d'envoi gérée par un service worker.
2. **Notifications push** (Web Push ou Firebase) : le responsable est alerté même application fermée. Aujourd'hui, la page interroge le serveur toutes les 15 s.
3. **PDF officiel signé** (WeasyPrint côté Django) : mise en page fidèle aux formulaires papier actuels (Permis général, à chaud, consignation, hauteur, levage, espace confiné), avec QR code renvoyant au permis en ligne.
4. **Signature électronique** (pavé de signature tactile) : superviseur, chef d'équipe, responsable, et intervenants au briefing.
5. **Déploiement** : Docker Compose (Postgres + Gunicorn + Nginx), HTTPS, sauvegarde quotidienne de la base et des photos (stockage S3 / MinIO).

### Priorité 2 : métier HSE
6. **Permis multi-jours** avec revalidation quotidienne (nouvelle mesure de gaz, nouveaux contrôles chaque matin).
7. **Permis liés** : un permis général qui regroupe des permis spécifiques (ex. travail en hauteur + point chaud sur le même chantier).
8. **Liste des intervenants** du permis avec leurs habilitations (électrique, CACES, travail en hauteur) et dates d'expiration, avec un blocage si une habilitation est expirée.
9. **Plan d'actions correctives** : responsable, échéance, relance automatique, preuve de clôture (photo). Indicateur « actions en retard ».
10. **Expiration automatique** : un permis dont l'heure de fin est dépassée sans déclaration de fin passe en alerte.
11. **Matrice de simultanéité** : alerte si deux activités incompatibles se trouvent dans la même zone (ex. point chaud près d'un espace confiné).

### Priorité 3 : pilotage
12. **Statistiques HSE** : taux de fréquence et de gravité (avec saisie des heures travaillées), presqu'accidents par mois, non-conformités par catégorie, délai moyen de validation.
13. **Droits par chantier** : un responsable de chantier ne voit que ses sites (le champ `User.sites` existe déjà).
14. **Export Excel natif** (openpyxl) avec plusieurs onglets : permis, risques, main courante.
15. **Journal d'audit** non modifiable, et conservation légale des permis (archivage).
16. **Application mobile native** (React Native / Expo) si l'appareil photo, la géolocalisation ou le mode hors ligne prolongé deviennent critiques. L'API actuelle peut être réutilisée telle quelle.
