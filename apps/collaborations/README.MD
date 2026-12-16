# collaborations

Applications of bloggers to campaigns: sent -> accepted / rejected / withdrawn / expired.
Author: Aidana.

## Endpoints (/api/collaborations/v1/)
- collaborations: GET list, POST (blogger), GET/PUT/PATCH/DELETE <pk>
- collaborations/<pk>/accept, reject (campaign owner), withdraw (blogger)
- collaborations/my, incoming, incoming-count, <pk>/history
- status-history: CRUD (participants read, admin writes)

## Redis
- collaborations:incoming_count:<business_id> - new applications, 7 days
- collaborations:history:<collaboration_id> - cached history, 10 minutes
- rate limit: create 10/min user; accept/reject/withdraw 20/min user;
  incoming-count 30/min user_or_ip; history 60/min ip

## Celery
- notify_business_new_collaboration, notify_blogger_status_changed,
  create_contract_draft (on demand)
- expire_stale_collaborations (every night 03:10)

## Translations
en (default), ru, kk in apps/collaborations/locale.
