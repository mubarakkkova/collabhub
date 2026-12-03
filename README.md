# CollabHub

A platform where small and medium businesses find bloggers for advertising.
Businesses create campaigns, bloggers apply, both sides agree on a contract,
the blogger publishes the content and the business checks it.

Django project, KBTU.

## Team

| Person | App | What it does |
|---|---|---|
| Danelya Mubarakova (team lead) | `deliverables` | posts under a contract, reviews, daily stats, analytics |
| Dastan | `users` | registration with email code, JWT, profiles, niches, language |
| Birzhan | `campaigns` | campaigns of a business, recommended bloggers, stats |
| Aidana | `collaborations` | applications of bloggers, accept / reject, status history |
| Azat | `contracts` | contracts and their items, agree / start / complete / cancel |

## Stack

Django 5.2, Django REST Framework, Simple JWT, Redis (cache, rate limit,
Celery broker), Celery + Celery beat, translations EN / RU / KK.

## How to run

    git clone https://github.com/mubarakkkova/collabhub.git
    cd collabhub
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env            # then put your own values into .env
    python manage.py migrate
    python manage.py createsuperuser

Redis must be running (for example in Docker):

    docker run -d --name collab-redis -p 6379:6379 redis

Then start three processes, each in its own terminal:

    python manage.py runserver
    celery -A settings worker -l info
    celery -A settings beat -l info

On macOS, if the worker has problems, add `--pool=solo` to the worker command.

## API

All endpoints are under `/api/<app>/v1/`. Send the token in the header
`Authorization: JWT <access token>` (the word is `JWT`, not `Bearer`).

| App | Main endpoints |
|---|---|
| users | `auth/register`, `auth/verify-email`, `auth/login`, `users`, `niches`, profiles |
| campaigns | `campaigns`, `campaigns/<id>/activate`, `close`, `stats`, `recommended-bloggers`, `analytics` |
| collaborations | `collaborations`, `<id>/accept`, `reject`, `withdraw`, `history` |
| contracts | `contracts`, `contracts/<id>/items`, `agree`, `start`, `complete`, `cancel`, `summary`, `my` |
| deliverables | `deliverables`, `<id>/approve`, `request-changes`, `growth`, `reviews`, `snapshots`, `analytics/contracts/<id>`, `analytics/bloggers/<id>` |

Postman collections are in `docs/postman/`.

## Periodic tasks (Celery beat)

| Time | Task |
|---|---|
| 03:00 | `users.cleanup_unverified_users`: delete accounts that never confirmed the email |
| 03:10 | `collaborations.expire_stale_collaborations`: old unanswered applications expire |
| 03:30 | `deliverables.snapshot_deliverable_stats`: save daily numbers of every post |
| 04:00 | `campaigns.close_expired_campaigns`: close campaigns after the end date |
| 09:00 | `contracts.remind_contract_deadlines`: remind about deadlines and overdue contracts |

## Translations

Every user has `preferred_language` (`en`, `ru`, `kk`). API messages and
emails come in this language. Translations of each app are in
`apps/<app>/locale/`. After changing a `.po` file run:

    python manage.py compilemessages

## Code style

    ruff check apps settings
    ruff format apps settings
