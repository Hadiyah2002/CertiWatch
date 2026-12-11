# CertiWatch

Government Certificate & Compliance Expiry Management System, built for
**Arki for Advanced Construction Chemicals Co.**

This is the **foundation pass**: project architecture, data models, auth,
reusable dashboard shell, and a seeded dashboard. Certificate/category
CRUD forms, file upload UI, email reminders, search/filtering, and
reports are deliberately left for follow-up prompts (see roadmap below).

## Stack

- **Frontend:** Next.js (App Router) + Tailwind CSS + Recharts
- **Backend:** Django + Django REST Framework
- **Database:** PostgreSQL
- **File storage:** local disk only (Django `MEDIA_ROOT`), no cloud storage
- **Auth:** Django session/cookie auth. No roles — every logged-in user
  has equal access. Each certificate has a `responsible_user` field used
  only to target notifications, never for permissions.

## Project layout

```
certiwatch/
  backend/          Django project
    config/         settings, urls, wsgi/asgi
    accounts/       custom User model + login/logout/me endpoints
    certificates/   Branch, CertificateCategory, Certificate, RenewalRecord
  frontend/         Next.js app
    app/            routes (App Router)
    components/     Sidebar, Topbar, DashboardLayout, HelpPanel, dashboard widgets
    lib/            API client, shared types
```

## Backend setup (no Docker)

Requires Python 3.11+ and a running local PostgreSQL server.

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env: set DJANGO_DEBUG=True for local development (or set a long
# DJANGO_SECRET_KEY), and DB_NAME/DB_USER/DB_PASSWORD to a database you've
# created, e.g.:
#   createdb certiwatch
#   createuser certiwatch --pwprompt

python manage.py migrate
python manage.py create_admin       # asks for name, email and password (your first login)
python manage.py seed_data          # default 6 branches, 10 categories, Mahmood as alert recipient
                                    # (add --demo for demo certificates, local testing only)

python manage.py runserver          # http://localhost:8000
```

No passwords are hard-coded anywhere: the first account is created with
`create_admin`, and after that people are added on the Manage Users
page. There is no public registration page.

Uploaded documents, logs, backups and the cache live in the data folder
(`CERTIWATCH_DATA_DIR`, default `backend/data`, on the client PC
`C:\CertiWatchData`). Documents are only served to logged-in users via
`/api/certificates/{id}/document` and `/api/renewals/{id}/document`, never
at a public `/media/` URL. `python manage.py check_documents` lists any
certificate whose file is missing on disk.

**Installing on the client PC:** follow [DEPLOYMENT.md](DEPLOYMENT.md)
(scripts in `deploy/windows/`).

To actually send email reminders, fill in the `EMAIL_*` variables in
`.env` with real SMTP credentials. Alerts are sent from the company
mailbox (`GM@arkichem.com`) via HostGator SMTP — see `.env.example` for
the exact keys; the real mailbox password only ever goes in your private
`.env` (which is gitignored). The **sender** comes only from `.env`
(`DEFAULT_FROM_EMAIL`, falling back to `EMAIL_HOST_USER`); the
**recipients** come only from the active entries on the Alert Recipients
page and can be any domain (Gmail, company addresses, anything). Port
587 with `EMAIL_USE_TLS=True` is the usual combination; if that fails,
try port 465 with `EMAIL_USE_SSL=True` and `EMAIL_USE_TLS=False`. TLS
and SSL must never both be True (a clear warning is logged at startup if
they are, because every send would fail). Alert emails contain no links (localhost links don't
work on other devices); the certificate document is attached instead.
Boolean env vars (`EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `DJANGO_DEBUG`)
accept true/false, 1/0, yes/no or on/off in any case; anything else is
rejected with a clear error. `EMAIL_TIMEOUT` (default 20 seconds) caps
how long a send waits on the mail server.

To check the email setup on its own, run:

```bash
python manage.py send_test_email you@gmail.com colleague@company.com
python manage.py send_test_email you@gmail.com --debug   # show the SMTP conversation
```

It takes one or more addresses, prints the effective email config (never
the password) and sends one test message to each, failing loudly with the
full error if anything is wrong. `--debug` prints the whole SMTP exchange,
so you can see the server's final reply (e.g. `250 OK id=...`) — that
line proves the server accepted the message.

Without valid credentials, `check_reminders` will still run fully — every
recipient is tried separately, and each one prints either
`[email] Sent to X` or `[email] FAILED for X: <error>` instead of
crashing the whole command. If nobody received a certificate's email,
it is **not** marked as sent, so the next run tries again.

To see the reminder system in action, run:

```bash
python manage.py check_reminders
```

This first refreshes every certificate's stored status for today
(Asia/Riyadh), then, for each Expiring Soon or Expired certificate that
is due:
- updates that certificate's single website `Notification` (moves it to
  the top of the Notifications page and marks it unread)
- sends a real email to every active `EmailRecipient` (one separate
  message per recipient, over a single SMTP connection), **with the
  certificate's document attached**

**Day counting and wording.** `raw = expiry_date - today` (Asia/Riyadh,
`DJANGO_TIME_ZONE`): today is not counted, the expiry date is. One
function, `status_label()` in `certificates/alerts.py`, produces the text
used by every screen, email, report and export (and the API's
`status_text`):

| Situation | Status | Text |
|---|---|---|
| No expiry date | Active | No Expiry (Lifetime) |
| `raw > alert_days_before` | Active | Expires in N Days |
| `2 <= raw <= alert_days_before` | Expiring Soon | Expiring Soon in N Days |
| `raw == 1` | Expiring Soon | Expires Tomorrow |
| `raw == 0` | Expired | Expired Today |
| `raw == -1` / `<= -2` | Expired | Expired 1 Day Ago / Expired N Days Ago |

**Fixed 7-day alert calendar** (it never shifts):
- Expiring Soon phase starts on `S = expiry_date - alert_days_before`
  (only if `alert_days_before > 0`): alerts on S, S+7, S+14, ... before the
  expiry date.
- Expired phase starts on the expiry date E: alerts on E, E+7, E+14, ...
  until renewed.
- On each run, per channel, `D` = the latest alert day <= today in the
  current phase. The channel is due if it has no `ReminderLog`, the
  status changed since the last send (`alerted_status`), or the last send
  (Riyadh date) is before D. So a day missed while the PC was off is sent
  **once** on the next run, and the next alert is still on the calendar.
- Example, expiry 30/11/2026, 30 days: 31/10, 07/11, 14/11, 21/11, 28/11
  (Expiring Soon), 30/11 ("Expired Today"), 07/12, 14/12, ... (Expired).
- An email that reached nobody is not logged, so a later run retries it.
- The certificate page shows "Next reminder: dd/mm/yyyy"
  (`next_alert_date` in the API).
- **Lifetime certificates** (no expiry date, "This certificate never
  expires" on the form) are always Active, never alert, can't be renewed,
  are left out of the expiry charts and expired/by-month reports, count as
  Active everywhere else, and show "Lifetime" in exports.
- **Renewing** (or editing `expiry_date` / `alert_days_before`): if the
  certificate becomes Active, its notification and reminder history are
  removed. If it is still inside its alert window, only the reminder
  history is cleared, so the next run sends a brand-new first alert.
  Renewing needs a new issue date (>= the current one, < the new expiry)
  and a new expiry date after the current one.
- **Monthly summary**: the first reminders run of each month also emails
  "CertiWatch Monthly Summary - <Month YYYY>" (counts, expiring in the next
  90 days, expired and not renewed). `python manage.py send_monthly_summary --force`
  sends it on demand.
- Every run writes `<data folder>/status/reminders_last_run.json`;
  `GET /api/system-status` and the Dashboard "Alert system" card warn if
  reminders haven't run for 26 hours, emails failed, there are no
  recipients, or there was no backup in 2 days.
- Test any date with `python manage.py check_reminders --date 2026-12-31`.
  `python manage.py refresh_statuses` only recalculates statuses.

The client PC runs it at 08:00 and every 2 hours until 20:00 (see
"Scheduling reminders" below); extra runs only send what is due.
Overlapping runs are prevented with a PostgreSQL advisory lock: a second
run while one is active prints a message and exits.

**Loading existing certificates from Excel:** fill in
`deploy/import/certificates_template.xlsx` (dates as dd/mm/yyyy text, or
"Lifetime"), put the scanned documents in one folder, then

```bash
python manage.py import_certificates certificates.xlsx --documents C:\CertiWatchSetup\documents --dry-run
python manage.py import_certificates certificates.xlsx --documents C:\CertiWatchSetup\documents
```

Every row is checked first; if any row has a problem, all problems are
printed ("Row 7: ...") and nothing is imported. The import sends no emails.

**Important if you're upgrading an existing database:** this version
makes `reference_number` unique. If you already have certificates with
duplicate reference numbers (from before this constraint existed),
`python manage.py migrate` handles that automatically — a data
migration renames any existing duplicates (appending `-DUP2`, `-DUP3`,
etc.) *before* the unique constraint is applied, so the migration can't
fail on data that predates it. Those renamed values are just
placeholders, though — search for `-DUP` afterward and give those
certificates their real reference numbers.

## Scheduling reminders

`check_reminders` must run every day from **08:00 Asia/Riyadh**. The
dashboard, reports and notification counts also refresh statuses on
their own (at most once per day, when someone opens the app), but emails
and new notification alerts only go out when `check_reminders` runs.
You can always run it by hand too.

**Windows (the client PC):** `deploy\windows\install-tasks.ps1` (run once
as Administrator) creates the "CertiWatch Reminders" task: daily at 08:00
and then every 2 hours until 20:00 (the PC's clock is set to Riyadh time),
plus 3 minutes after every startup, catching up if the PC was off. It runs
`deploy\windows\run-reminders.ps1`, which appends to
`<data folder>\logs\reminders.log`. See [DEPLOYMENT.md](DEPLOYMENT.md).

View it or run it now (PowerShell):

```powershell
Get-ScheduledTask -TaskName "CertiWatch Reminders" | Get-ScheduledTaskInfo
Start-ScheduledTask -TaskName "CertiWatch Reminders"
```

**Linux (cron)**, with `backend/scripts/run_check_reminders.sh` (logs to
`<data folder>/logs/reminders.log`): `chmod +x backend/scripts/run_check_reminders.sh`,
then `crontab -e` and add:

```cron
CRON_TZ=Asia/Riyadh
0 8 * * * /opt/certiwatch/backend/scripts/run_check_reminders.sh
```

`CRON_TZ` is supported by cronie (RHEL/Fedora). If your cron ignores it
(e.g. Debian/Ubuntu's default cron), the time is in the server's time
zone: use `0 5 * * *` on a UTC server, or set the server to Asia/Riyadh.

## Frontend setup (no Docker)

Requires Node.js 18.18+.

```bash
cd frontend
npm install
cp .env.example .env.local   # only needed if backend isn't on localhost:8000
npm run dev                  # http://localhost:3000
```

The frontend proxies `/api/*` to the Django backend (see
`next.config.js`) so the session cookie is treated as same-origin in the
browser. In production, put both apps behind the same reverse proxy
domain (e.g. Nginx routing `/api/*` to Django and everything else to
Next.js) so this keeps working without cross-site cookie configuration.

**API URL convention:** every backend endpoint intentionally has **no**
trailing slash (e.g. `/api/certificates`, not `/api/certificates/`).
This is because the Next.js dev proxy strips trailing slashes before
forwarding requests, which breaks Django's usual trailing-slash
convention. Keep this consistent for any new endpoints you add.

## What's implemented in this pass

- Django project with `accounts` (custom email-based `User`, no role
  field) and `certificates` (`Branch`, `CertificateCategory`,
  `Certificate`, `RenewalRecord`) apps, migrated against PostgreSQL.
- Session-based login/logout/me endpoints + CSRF bootstrap endpoint.
- Full DRF `ModelViewSet`s for Branch/Category/Certificate/RenewalRecord
  plus a `/api/dashboard/stats` endpoint the dashboard charts consume.
- **`Certificate.status` has three states**: `active`, `expiring_soon`,
  `expired` — all fully automatic, calculated from `expiry_date` on
  every save. Renewing a certificate is an **action** (creates a
  `RenewalRecord`, bumps `expiry_date`, status recalculates
  automatically) rather than a status of its own.
- **`reference_number`** — required field on every certificate for the
  government-issued registration/license number, shown next to the name
  everywhere (list, detail, forms). **Enforced unique** at both the
  database level and the API (a friendly "A certificate with this
  reference number already exists." error, not a raw 500) — two
  certificates can no longer be created with the same reference number.
- **Full Category CRUD**: list, create, edit, delete at `/categories`,
  with a friendly error if you try to delete one still in use. Each
  category shows how many certificates it contains; clicking a category
  drills down to `/categories/[id]`, a dedicated page listing only that
  category's certificates with a "Back to Categories" link — this is a
  real route (not a query-param filter on the certificates page), so
  the browser's back button naturally returns you to the category grid.
  **That context now follows you one level deeper too**: clicking a
  certificate from inside a category's (or branch's) filtered list
  carries `?from=category&categoryId=…` (or `branch`/`branchId`) onto
  the certificate detail page, so its back link says "Back to
  {category/branch name}" and returns to that same filtered list —
  instead of always dropping you at the full, unfiltered certificates
  list regardless of where you came from.
- **Full Branch CRUD**: `/branches` shows branches as a card grid
  (rounded cards, not a table) with hover-revealed Edit/Delete icons and
  a certificate count per card. Clicking a card (not the icons) drills
  down to `/branches/[id]`, listing that branch's certificates, same
  back-button behavior as categories.
- **Full Certificate CRUD**: list at `/certificates` (shows everything;
  filtered views live on the category/branch drill-down pages instead),
  create at `/certificates/new`, detail + document preview + Renew
  action at `/certificates/[id]`, edit at `/certificates/[id]/edit`.
- **Date fields display and accept dd/mm/yyyy**, not the browser's
  locale-dependent format. This uses `react-datepicker`
  (`components/ui/DateField.tsx`) instead of the native
  `<input type="date">`, since the native input's displayed format
  can't be forced independent of OS/browser locale. Internally it still
  sends plain ISO (`yyyy-mm-dd`) to the backend — used on both the
  certificate form and the renewal modal.
- **File upload**: certificate documents (PDF/JPG/JPEG/PNG) stored
  locally via Django's `MEDIA_ROOT`/`FileField`, no cloud storage.
  Renewing a certificate can optionally attach a new document — the
  previous one is automatically preserved in the renewal history.
- Next.js shell: dark-green sidebar (Dashboard, Certificates,
  Notifications, Categories, Branches, Alert Recipients, Manage Users,
  Reports —
  Settings has been removed, it was never more than a placeholder; Home
  has also been removed since it was an exact duplicate of Dashboard,
  with `/` now redirecting there instead), topbar (a working search box,
  notification icon, a help icon that opens the Help & Guide panel, a
  clickable avatar/name that opens a
  "View Profile" / "Log Out" menu), white rounded-card content area.
- Dashboard home with 4 stat cards (Total / Active / Expiring Soon /
  Expired), a bar chart of certificates by days-until-expiry, and a
  status-breakdown donut chart — both fed by live data from the backend.
- `seed_data` management command populating 6 branches (Head
  Office/Riyadh, Jeddah, Dammam, Factory Malham, Khamis Mushait,
  Madinah Munawwarah — locations are reasonable placeholders, refine as
  needed) and 10 categories; with `--demo` also 12 certificates with realistic reference
  numbers spread across active/expiring_soon/expired states, only when
  run with `--demo`. It never creates users; use `create_admin`.
- Login page wired to real session auth; other pages are protected by an
  `AuthGuard` that redirects to `/login` if there's no active session.
- **Status uses each certificate's own threshold.** `alert_days_before`
  (default 30, fully editable) is a single, unified value per
  certificate: once expiry is within that many days, status switches
  from Active to Expiring Soon, AND `check_reminders` starts sending
  reminders for it — the same threshold drives both. Expired means the
  expiry date has arrived or passed (the expiry date itself counts as
  expired, not expiring_soon). Editable on the certificate create/edit
  form (next to Expiry Date) and shown on the detail page as "Alert
  Threshold".
- **Renewing a certificate lets you set a fresh threshold for the new
  cycle.** The Renew modal pre-fills "Alert me before expiry (days)"
  with the certificate's current value, editable — so a certificate
  that needed a 60-day heads-up last cycle can be renewed with, say, a
  15-day threshold instead, if that fits the new cycle better. Leaving
  it as-is keeps the existing value; the field is optional on the
  API (`POST /api/renewals`), so omitting it entirely is also fine.
- **Reminders repeat every 7 days, with real email sending.** Two
  models back this: `ReminderLog` (one row per certificate+channel,
  tracking `last_sent_at` and `alerted_status`) and `Notification`
  (exactly one shared, company-wide entry per certificate, not
  per-user). The `check_reminders` management command refreshes
  statuses, then for every Expiring Soon / Expired certificate that is
  due (never sent this cycle, status changed since the last send, or 7+
  days since the last send) it updates that certificate's `Notification`
  (unread again) for the website channel and **sends a real email** (via Django's SMTP backend, configured through
  `EMAIL_*` env vars) to every active `EmailRecipient`. Reminders go out
  as email and website notifications only. If sending to one
  recipient fails, it prints `[email] FAILED for X: <error>` and the
  command moves on — it never crashes over one bad address or an
  unreachable mail server. The email channel is only recorded as sent
  if at least one recipient got it.
  Run it daily (see "Scheduling reminders"). **Renewing a certificate
  resets its alert cycle** (see the lifecycle table above). **Every
  channel's wording comes from one shared function**, `status_label()` in
  `certificates/alerts.py` ("Expiring Soon in N Days", "Expires Tomorrow",
  "Expired Today", "Expired N Days Ago"); the notification panel shows
  it live via the API's `status_text` field, and emails show expiry
  dates as dd/mm/yyyy.
- **Notifications are reached from the sidebar** ("Notifications", with
  an unread-count badge polled every 2 minutes). There is no bell icon in
  the top bar. Notifications are **shared company-wide**: every logged-in
  user sees the same list, and marking one as read marks it read for
  everyone. Opening a certificate from the Notifications page shows a
  "Back to Notifications" link.
- **No public sign-up — access is entirely invite-only via Manage
  Users.** There is no registration endpoint anywhere in the app
  (verified across both the API and the frontend), and the login page
  itself has no sign-up link or form — it's email and password only.
  The first account is created with `python manage.py create_admin`,
  and from then on the **only** way anyone else gets access is an
  already-logged-in user adding them via the Manage Users page
  (`/manage-users`, linked from the sidebar). That page lists every
  user, lets you add a new one (name, email, password), and has a
  **"Delete user"** button that permanently deletes someone after a
  confirmation. You can't delete yourself or the last remaining user.
  Their renewal history entries stay, shown as renewed by "Deleted
  user", and the same email can be added again later with a new
  password. Emails are stored lowercase and login is case-insensitive.
  After 5 wrong passwords for one email within 15 minutes, that email is
  locked for 15 minutes (`LOGIN_MAX_ATTEMPTS` / `LOGIN_LOCKOUT_MINUTES`).
- **`responsible_user` has been removed entirely** from the Certificate
  model, API, and forms. Alert targeting is no longer per-certificate —
  see Alert Recipients below.
- **Alert Recipients page** (`/alert-recipients`): the single place to
  manage who receives email reminders, via a single Email Recipients
  list. Each entry has a name, email address, an active/inactive toggle
  (pause someone without deleting them), and a remove button, plus a
  small inline form to add new recipients. Backed by the
  `EmailRecipient` model, with full CRUD via the API. Website
  notifications are company-wide and need no recipient list.
- **Profile page** (`/profile`): the topbar avatar/name is now clickable,
  opening a small dropdown with "View Profile" and "Log Out" (this is
  also the first place a Log Out button exists anywhere in the app).
  The Profile page lets you view and edit your own name/email, and
  change your own password (current password + new password +
  confirm). This is deliberately scoped to **your own account only** —
  `PATCH /api/auth/me` and `POST /api/auth/change-password` never take
  a target user id, unlike Manage Users which handles everyone else's
  accounts. Changing your password correctly keeps you logged in
  afterward (Django ties session validity to a hash of the password, so
  without explicitly calling `update_session_auth_hash`, changing your
  own password would silently log you out — that's handled).
- **Reports page** (`/reports`), fully built out — no longer a
  placeholder:
  - Summary cards (Total / Active / Expiring Soon / Expired, all-time)
  - **Certificates Expired** report with a year and month picker
    (month is optional — leave it on "All Months" to see the whole
    year), listing which certificates fall in that period
  - A bar chart of certificates expiring per month for a selected year
  - Branch-wise and category-wise breakdown tables (total + status
    split per branch/category)
  - Every report has **PDF and Excel export buttons** — PDF via
    `reportlab` (chosen over `weasyprint` specifically because it's
    pure Python with no system-level Cairo/Pango dependencies, so it
    installs cleanly on Windows with nothing extra to configure), Excel
    via `openpyxl`
  - All aggregation happens in the database via Django ORM (`Count`,
    conditional `Count(..., filter=Q(...))`, date-range filtering,
    `ExtractMonth`) — the backend never fetches every certificate and
    computes totals in Python or in the browser
- **The topbar search box is now functional.** Debounced 300ms after
  typing stops, it searches certificates (by name and reference
  number), branches (by name), and categories (by name) via a single
  `GET /api/search?q=...` endpoint — done server-side with database
  filtering, not by fetching everything and searching in the browser.
  Results appear grouped by type in a dropdown, each capped to 5 per
  group; clicking one navigates straight to that item's detail page.
  Handles empty queries (no dropdown), no-results ("No results found
  for..."), and out-of-order responses (a slow earlier keystroke's
  response can't overwrite a faster later one).
- **The old duplicate "Home" page has been removed.** `/` and
  `/dashboard` used to render the exact same content under two
  different sidebar entries; `/` now redirects straight to
  `/dashboard`, so any existing bookmarks to the root path still land
  somewhere valid instead of 404ing, and the sidebar only lists
  Dashboard once.
- **`issue_date` / `expiry_date` are now validated against each
  other** — a certificate's expiry date must be after its issue date,
  everywhere that relationship can be set: the certificate create/edit
  form (checked live client-side the moment both dates are filled in,
  and again on the backend via the serializer), the `Certificate` model
  itself (`clean()`, for anything that calls `full_clean()`, e.g. the
  Django admin), and the renewal endpoint (a new expiry date can't
  land before the certificate's existing issue date either). Every
  layer uses the same message: "Expiry date must be after the issue
  date."

- **Renamed from ArkiWatch to CertiWatch** across all user-visible
  text (sidebar, login page, loading screen, browser tab title "CertiWatch
  | Certificate & Compliance Expiry Management", Manage Users text),
  code comments, `.env.example` and the frontend package name
  (`certiwatch-frontend`). The company name "Arki for Advanced
  Construction Chemicals Co." and the Arki logo are unchanged.
- **Bigger Arki logo in the sidebar** (96×64), on one row with the
  "CertiWatch" name, vertically centred, sized so the row fits the
  sidebar and the mobile drawer without overflowing. The sidebar's
  header, nav and footer live in one shared component used by both the
  desktop sidebar and the mobile drawer; the drawer's close button sits
  just outside the panel so it never covers the name.
- **Fully responsive, from 360px phones up to desktop.** Below the `md`
  breakpoint a hamburger button in the topbar opens the sidebar as a
  slide-in drawer (closes on backdrop click, Escape, link click or route
  change; locks page scrolling while open). On phones the certificate
  tables become stacked cards, wide tables scroll sideways inside their
  card, page headers and action buttons stack cleanly, dropdowns
  (notifications, user menu, search results) stay inside the screen,
  modals scroll within 90% of the screen height, chart labels angle so
  they don't collide, form fields use 16px text (stops iOS zooming in on
  focus) and tap targets are at least 40px tall. Desktop layout is
  unchanged.
- **Email notifications sent from `GM@arkichem.com`** via HostGator
  SMTP, with stricter email settings (real booleans, TLS/SSL conflict
  warning, `EMAIL_TIMEOUT`, `SERVER_EMAIL`, `FRONTEND_BASE_URL`) and a
  `send_test_email` command — see Backend setup above.
- **More reliable alert emails.** Each alert (`send_alert_email()` in
  `check_reminders.py`) has the subject
  "CertiWatch Alert: {name} - {status text}", a plain-text body plus a
  clean HTML version (the status as a 22px headline, amber or red, then a
  details table with issue/expiry/alert-start dates, and the certificate
  document attached; no links), a
  Reply-To of the sending mailbox, and a Message-ID on the sender's own
  domain instead of this computer's name (spam filters penalize the
  latter). Each recipient gets their own message over one shared SMTP
  connection; one bad address never blocks the others; and if nobody
  received a certificate's email it is retried on the next run instead
  of being silently marked as sent.
- **Notifications page** (`/notifications`, in the sidebar right after
  Dashboard, with a live unread-count badge). Styled like the
  Certificates page: a "Mark all as read" button, three clickable
  summary cards (Unread / Expiring Soon / Expired) that apply that
  filter, filter tabs (All / Unread / Expiring Soon / Expired) plus a
  search box (certificate name or reference number), and the list
  grouped into Today / Yesterday / Earlier. Each notification is a
  large card with a status badge, the certificate name, the live status
  text from the API, reference number, expiry date
  (dd/mm/yyyy), branch, time ago, and an unread dot and highlight;
  buttons to view the certificate or mark it read (clicking the card
  does both). Loads 20 at a time with "Load more", shows loading
  skeletons and a friendly empty state, and works on phones (cards
  stack, the filter tabs scroll sideways).
- **Notification API extended** (no new models or migrations): each
  notification now includes nested certificate details (id, name,
  reference number, expiry date, status, days until expiry, branch and
  category names). `GET /api/notifications` accepts `?is_read=true|false`,
  `?status=expiring_soon|expired` and `?q=` (certificate name or
  reference number), 20 per page. The list, unread-count and summary
  only include certificates that are currently Expiring Soon or Expired,
  and each certificate has at most one notification (with a live
  `status_text`). New `GET /api/notifications/unread-count`
  and `GET /api/notifications/summary` (counts for the summary cards).
  Marking one as read is still `PATCH /api/notifications/{id}` with
  `{"is_read": true}`, and marking all is still
  `POST /api/notifications/mark-all-read`.
- **Help & Guide panel**: the "?" icon in the top bar now opens a
  right-side slide-over (full width on phones) with an accordion
  covering getting started, adding a certificate, how alerts work,
  status meanings, renewing, alert recipients and users, reports, and
  "Need more help?". It closes with the X button, Esc or a click
  outside, and is keyboard accessible. All the text lives in
  `frontend/lib/helpContent.ts` so it's easy to edit. Support contact
  details go in `frontend/lib/support.ts` (`SUPPORT_EMAIL`,
  `SUPPORT_PHONE`); they're empty for now, so the contact block stays
  hidden until you fill them in.

## Not yet (planned as separate follow-up prompts)

1. Deeper dashboard interactions (drill-downs, filters)
2. Search / filtering across certificates (beyond category/branch drill-down)
(Done since: renewal history is shown on each certificate's page, and
single-PC deployment is covered by [DEPLOYMENT.md](DEPLOYMENT.md).)

## Email troubleshooting

If `send_test_email` or `check_reminders` says an email was sent but it
never arrives, check these in order:

1. **Bounce messages in the sender mailbox.** Log in to the sending
   mailbox (e.g. `GM@arkichem.com` in HostGator webmail). If the
   recipient's server rejected the message after accepting it, a
   "Mail delivery failed" / "Undeliverable" bounce lands here with the
   reason.
2. **cPanel → Track Delivery.** Search for the recipient address to see
   whether HostGator delivered, deferred or rejected the message, and the
   exact response from the receiving server.
3. **cPanel → Email Deliverability.** Make sure SPF and DKIM show as
   valid for the sending domain (use "Repair" if cPanel offers it).
   Missing or broken SPF/DKIM is the most common reason Gmail and
   company mail servers drop or spam-folder messages.
4. **The recipient's spam/junk folder** (and, for Gmail, the Promotions
   and Updates tabs). If it's there, mark it "Not spam" so future alerts
   land in the inbox.

Running `python manage.py send_test_email you@gmail.com --debug` shows the
server's final reply line (e.g. `250 OK id=...`). If you see that, the
HostGator server accepted the message and the problem is further along
(steps 1–4 above), not in CertiWatch's settings.

## Troubleshooting

**Login says "Request failed" or a `500`/`RuntimeError` mentioning
`APPEND_SLASH`.**
This was a real bug in an earlier version: the Next.js dev proxy
(`rewrites()` in `next.config.js`) strips the trailing slash off API
URLs before forwarding them to Django, which broke Django's default
trailing-slash URL convention on POST requests. It's fixed now — every
API URL (frontend and backend) intentionally has **no** trailing slash,
and `APPEND_SLASH` is turned off in Django, so this failure mode can't
happen again. If you still see a `500` error, open your browser's dev
tools (F12) → Network tab, click the failed request, check the
**Response** tab for the real error, and also check the terminal
running `python manage.py runserver` for the full traceback — the
frontend now shows the real backend error instead of a generic one.

**Stuck in a redirect loop between `me` and `me/` in the Network tab, and
every request says `(disk cache)`.**
This happened once during development of this project too. If you ever
tested this app before a fix was applied, your browser can cache old
redirect responses very aggressively (301/308 redirects are cacheable
by default) and keep "replaying" them from disk cache forever, even
after the underlying server issue is fixed — so it looks like the app
is still broken when it isn't. Two things fix it:
1. It's now prevented from happening again: every `/api/*` response
   explicitly sends `Cache-Control: no-store`, and the frontend also
   requests with `cache: 'no-store'`.
2. If you're hitting a redirect loop that was cached *before* this fix
   was in place, clear it out once: DevTools (F12) → **Application**
   tab → **Storage** (left sidebar) → **Clear site data** button. Then
   reload and try again.

**"Could not reach the backend" on login or on the dashboard.**
The Django server (`python manage.py runserver`) isn't running, isn't
on port 8000, or crashed. Check the terminal you started it in for a
traceback.

**Dashboard loads but shows all zeros / an error banner.**
Your database is probably empty. For local testing, run
`python manage.py seed_data --demo` from `backend/` with the virtual
environment active.

**"The document file is missing on the server".**
The database points at a file that isn't in `<data folder>\media`. Run
`python manage.py check_documents` to list all of them, then copy the
media folder into place or re-upload the document via Edit.

**Locked out after wrong passwords.**
Wait 15 minutes (the message says how long), or clear the cache folder
`<data folder>\cache`.

**`django.db.utils.OperationalError` on `migrate` or `runserver`.**
PostgreSQL isn't running, or the credentials in `backend/.env` don't
match a database/user you actually created. Re-check the `createdb` /
`createuser` step.

**Port already in use.**
Something else is already using 3000 or 8000. Stop it, or run
`python manage.py runserver 8001` / `npm run dev -- -p 3001` and update
`CERTIWATCH_API_PROXY_TARGET` accordingly.

**Adding a new report/export endpoint and it 404s even though the view
looks right.** Don't name your export query parameter `format` — it's
reserved by Django REST Framework for its own content-negotiation
system (`?format=json`, `?format=api`), and DRF intercepts it and
raises its own 404 *before* your view code ever runs if the value
isn't a registered renderer. This is why every report endpoint here
uses `?export=pdf`/`?export=xlsx` instead of `?format=`.

**Still stuck?**
Copy the exact error text from the browser console (F12 → Console) and
the terminal running `manage.py runserver`, and send both — that's
enough to pinpoint it precisely.
