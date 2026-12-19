# CertiWatch: installation guide (start to end)

CertiWatch runs on **one Windows 10/11 PC** in Saudi Arabia. The database,
the backend and the website all run on that PC, and it is used only on
that PC, in a browser at **http://localhost:3000**. Nothing is opened to
the network. Once installed, everything starts by itself when the PC
turns on, reminders go out every day, and a backup is made every night.

| What | Where on the client PC |
|---|---|
| Program (code) | `C:\CertiWatch` |
| Data: documents, logs, backups, status | `C:\CertiWatchData` |
| Settings and passwords | `C:\CertiWatch\backend\.env` |
| Client's Excel file + documents (for the first load) | `C:\CertiWatchSetup` |

Run every command in **PowerShell as Administrator** (right-click Start >
"Terminal (Admin)" or "Windows PowerShell (Admin)") unless the step says
otherwise. At the start of each PowerShell window, allow scripts for that
window only:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
```

---

## 0. What you need

- [ ] **AnyDesk** on your PC and on the client's PC (see step 1A) **and the client's permission** to connect.
- [ ] Installers (download on the client PC or bring on USB):
      Python 3.11.9 (64-bit), Node.js 24 LTS, PostgreSQL 16 (EDB installer). Links are in step 3.
- [ ] The **release zip** of CertiWatch (made in step 1).
- [ ] The first user is **Mahmood (gm@arkichem.com)**, the main administrator. He is also the
      only default alert recipient until the client adds more people.
- [ ] *Optional:* the client's **filled Excel file** (from `deploy\import\certificates_template.xlsx`)
      and a **folder with the scanned documents** named in it. Only if the client wants
      their certificates loaded for them; otherwise they add everything in the website.
- [ ] **SMTP details** of the sending mailbox: server, port, TLS/SSL, email address, password.
- [ ] A **USB drive** for the backup copy (it stays plugged into the PC).
- [ ] **Internet on the client PC during installation**: steps 6 and 7 download the
      Python and website libraries (including `arabic-reshaper` and `python-bidi`, which
      make Arabic print correctly in PDF reports). After installation, internet is only
      needed for sending emails.

---

## 1. On your own PC, before going remote

**1.1 Run all tests.** (Your PostgreSQL user needs permission to create a
test database: as the postgres superuser run `ALTER ROLE certiwatch CREATEDB;` once.)

```powershell
cd <project folder>\backend
.venv\Scripts\python.exe manage.py test
```

You should see: `OK` at the end.

**1.2 Build the release zip** (without .venv, node_modules, .next, .env, media, data, __pycache__):

```powershell
cd <project folder>
robocopy . C:\temp\CertiWatch-release /E /XD .venv node_modules .next media data __pycache__ .git staticfiles /XF .env .env.local *.pyc
Compress-Archive -Path C:\temp\CertiWatch-release\* -DestinationPath C:\temp\CertiWatch-release.zip -Force
```

You should see: `C:\temp\CertiWatch-release.zip` (a few MB). Check inside: there is a
`backend` and a `frontend` folder, and **no** `.env` file.

*Steps 1.3 to 1.5 only if the client sent an Excel file. If the client will enter
their own branches, categories and certificates in the website, skip to step 1A.*

**1.3 Fill in the Excel template** with the client's certificates (or check
the one the client filled). Rules are on its "Instructions" sheet. Most
important: **dates are day/month/year** (02/07/2031 is 2 July 2031), and
government licences usually need 60-90 alert days.

**1.4 Dry-run the file** (checks every row, imports nothing):

```powershell
cd <project folder>\backend
.venv\Scripts\python.exe manage.py import_certificates C:\temp\certificates.xlsx --documents C:\temp\documents --dry-run
```

You should see: one line per certificate, e.g.
`Row 3: Civil Defense | Jeddah | issued 25 August 2026 | expires 02 July 2031 | alert 60 days | Active`,
then `Dry run OK`. **Read the dates**: every date is written out in words
so a swapped day and month is easy to spot. If there are problems, every
one is listed as `Row N: ...`. Fix the file and repeat.

**1.5 Do a real test import into a TEST database** (never your real one).
As the postgres superuser create an empty database `certiwatch_test` owned
by `certiwatch`, then:

```powershell
cd <project folder>\backend
$env:DB_NAME = 'certiwatch_test'
$env:CERTIWATCH_DATA_DIR = 'C:\temp\certiwatch-test-data'
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py import_certificates C:\temp\certificates.xlsx --documents C:\temp\documents
.venv\Scripts\python.exe manage.py check_documents
Remove-Item Env:\DB_NAME, Env:\CERTIWATCH_DATA_DIR
```

You should see: `Imported N certificate(s).`, the count per status, and
`All N document file(s) are present.` Close this PowerShell window afterwards.

---

## 1A. Connect to the client PC and copy the files

**Where everything goes: drive C:.** Keep CertiWatch on drive C: in these folders:

| Folder | What it holds |
|---|---|
| `C:\CertiWatch` | The program (the release zip, unzipped) |
| `C:\CertiWatchData` | Documents, backups, logs, status (created automatically) |
| `C:\CertiWatchSetup` | The release zip (and the client's Excel file and documents, if any) |

You create only `C:\CertiWatchSetup` yourself. `C:\CertiWatch` is made when you unzip
(step 5), and `C:\CertiWatchData` with all its folders (documents, backups, logs) is
created automatically.

Use C: because every script, scheduled task and command in this guide uses these paths. A
D: drive is often a recovery partition, a DVD or USB drive, or missing. (The scripts accept
`-InstallPath` and `-DataPath` for another drive, but then every path in this guide changes
too: avoid it.) Drive C: needs at least 20 GB free.

**1A.1 Connect with AnyDesk.** AnyDesk must run on both PCs: yours and the client's.

1. On your PC, download AnyDesk from [anydesk.com](https://anydesk.com) and open it.
2. The client does the same, then reads you the number under **"Your Address"**.
3. Type that number in **"Enter Remote Address"** at the top of your AnyDesk and click **Connect**.
4. The client clicks **Accept**. You now see and control their screen.

During the session:

- **"Allow this app to make changes?"** prompts (installers, PowerShell as Administrator):
  your view may pause or go black. The client clicks **Yes**.
- **Keyboard language**: if the client PC types Arabic letters, switch to English with
  **Alt + Shift** before typing commands.
- **The restart in step 10 ends the session**: the client logs in, opens AnyDesk again,
  reads you the number and clicks **Accept**.
- **If AnyDesk fails** (blocked, or the free version cuts the session), use **Quick Assist**,
  built into Windows: on your PC open Quick Assist > **Help someone**, sign in with a
  Microsoft account, and give the client the 6-character code. The client opens Quick Assist,
  types it under **Code from assistant** and allows access.

**1A.2 Copy the files.**

1. On the client PC, create the folder `C:\CertiWatchSetup`.
2. On your PC, select `CertiWatch-release.zip`, the client's Excel file and the documents
   folder, and press **Ctrl + C**.
3. Click into the client's screen, open `C:\CertiWatchSetup` and press **Ctrl + V**.
   (Or use AnyDesk's **File transfer** button in the top toolbar and drag the files across.)

If copy and paste does not work, upload the zip to your Google Drive or WeTransfer and
download it on the client PC. **Never sign in to your own GitHub account on the client PC.**

Download the installers for step 3 (Python 3.11.9, Node.js 24 LTS, PostgreSQL 16) **directly
in the client PC's browser** from their official websites: faster than copying them.

**At the end of the session**: the client closes AnyDesk. Do not set up unattended access,
and do not save any of your passwords on the client PC.

---

## 2. Client PC: Windows settings

- [ ] **Time zone**: Settings > Time & language > Date & time > **(UTC+03:00) Kuwait, Riyadh**, or:

```powershell
tzutil /s "Arab Standard Time"
```

- [ ] **Never sleep** while it is on (scheduled tasks don't run while the PC sleeps; the screen
      may turn off). Switching the PC **off** after office hours is fine: on start-up, the
      reminders run after 3 minutes and the backup after 10 minutes. On a laptop, also set
      **closing the lid** (Control Panel > Power Options > Choose what closing the lid does):
      "Do nothing" when plugged in, "Sleep" on battery.

```powershell
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
```

- [ ] **Turn off fast startup**: Control Panel > Power Options > Choose what the power buttons do >
      Change settings that are currently unavailable > untick **Turn on fast startup** > Save changes.
      With fast startup on, switching the PC off and on is not a full start, so the CertiWatch
      tasks that run at start-up may not run. If the option isn't listed, skip this.

- [ ] **Windows Update active hours**: Settings > Windows Update > Advanced options >
      Active hours, e.g. 07:00 to 23:30, so automatic restarts don't happen during work,
      the reminders (08:00-20:00) or the backup (23:00).
- [ ] You are working in an **administrator account**.

## 3. Install the software

- [ ] **Python 3.11.9** (64-bit): https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe
      (the last 3.11 version with a Windows installer). Tick **"Add python.exe to PATH"**.
- [ ] **Node.js 24 LTS**: https://nodejs.org/dist/latest-v24.x/ , the file ending in **x64.msi**.
      Default options. Leave "Automatically install the necessary tools" **unticked**.
- [ ] **PostgreSQL 16** (https://www.enterprisedb.com/downloads/postgres-postgresql-downloads , Windows x86-64): default options, port **5432**. Choose a strong password for the
      `postgres` user and **write it down**. (If your own PC has a newer PostgreSQL, e.g. 18,
      and you will copy data from it, install that same version here instead: a dump can't be
      restored into an older PostgreSQL.)

You should see, in a new PowerShell window:

```powershell
py -3.11 --version
node --version
```

`Python 3.11.9` and `v24.x`.

**PostgreSQL only on this PC**: open `C:\Program Files\PostgreSQL\16\data\postgresql.conf` in
Notepad, set `listen_addresses = 'localhost'`, save, then:

```powershell
Restart-Service postgresql-x64-16
```

## 4. Create the database and user

```powershell
& "C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -h localhost
```

Enter the postgres password, then type (choose another strong password):

```sql
CREATE USER certiwatch WITH PASSWORD 'STRONG-PASSWORD-HERE';
CREATE DATABASE certiwatch OWNER certiwatch ENCODING 'UTF8';
\q
```

You should see: `CREATE ROLE` and `CREATE DATABASE`.

## 5. Copy the code and create the settings file

- [ ] Unzip the release zip: right-click `C:\CertiWatchSetup\CertiWatch-release.zip` > **Extract All**,
      change the destination to `C:\CertiWatch` and click **Extract** (so that
      `C:\CertiWatch\backend\manage.py` exists).

```powershell
C:\CertiWatch\deploy\windows\generate-env.ps1
notepad C:\CertiWatch\backend\.env
```

Fill in and save:

- `DB_PASSWORD` = the certiwatch password from step 4
- `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `EMAIL_HOST_USER`,
  `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`
- `CERTIWATCH_BACKUP_COPY_TO` = the USB drive folder, e.g. `E:\CertiWatchBackup`

Leave `DJANGO_DEBUG=False`. Write down the database password and the email settings somewhere
safe (e.g. your password manager). A copy of the `.env` itself is **not** needed to use the
backups: on another PC, create a new `.env` with `generate-env.ps1` and restore the backup there.

## 6. Backend

```powershell
cd C:\CertiWatch\backend
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py seed_data
.venv\Scripts\python.exe manage.py create_admin
.venv\Scripts\python.exe manage.py collectstatic --noinput
.venv\Scripts\python.exe manage.py send_test_email your-address@example.com
.venv\Scripts\python.exe manage.py check
```

`seed_data` loads the default data: **6 branches** (Head Office (Riyadh), Jeddah, Dammam,
Factory Malham, Khamis Mushait, Madinah Munawwarah), **10 categories** and **Mahmood
(gm@arkichem.com)** as the only alert recipient. No certificates. Running it twice adds nothing.

`create_admin` creates the first user: enter **Mahmood** and **gm@arkichem.com**, let the
client type the password, and answer **Y** to "Also send the alert emails to this person?".
He is then the only user and the only alert recipient; the client adds everyone else in the
website.

You should see: `Branches ready (6).`, `Categories ready (10).`, `Email recipients ready (1).`,
`User gm@arkichem.com created.` and `gm@arkichem.com is already on Alert Recipients.`;
`send_test_email` prints the server's reply and the email arrives; `check` says
`System check identified no issues`.

**Arabic in PDF reports**: `requirements.txt` already installs the two libraries that join
Arabic letters and lay them out right-to-left, and PDFs use the **Arial** font that comes with
Windows (Tahoma or Segoe UI if Arial is missing). Nothing else to install. To confirm:

```powershell
.venv\Scripts\python.exe -c "import arabic_reshaper, bidi; print('Arabic PDF support OK')"
```

You should see: `Arabic PDF support OK`.

## 7. Frontend

```powershell
cd C:\CertiWatch\frontend
npm ci
npm run build
```

You should see: `Compiled successfully` and a list of pages.

## 8. Load the client's data (only with an Excel file)

After step 6 CertiWatch has the default branches and categories but **no certificates**.
If the client will enter their certificates themselves in the website, **skip this step**.

- [ ] The Excel file and the documents folder are in `C:\CertiWatchSetup` (copied in step 1A)
      (e.g. `C:\CertiWatchSetup\certificates.xlsx` and `C:\CertiWatchSetup\documents`).

Dry run first:

```powershell
cd C:\CertiWatch\backend
.venv\Scripts\python.exe manage.py import_certificates C:\CertiWatchSetup\certificates.xlsx --documents C:\CertiWatchSetup\documents --dry-run
```

- [ ] **Check the dates** in the printed lines against the Excel file.

Then the real import (no emails are sent by the import):

```powershell
.venv\Scripts\python.exe manage.py import_certificates C:\CertiWatchSetup\certificates.xlsx --documents C:\CertiWatchSetup\documents
.venv\Scripts\python.exe manage.py check_documents
```

You should see: `Imported N certificate(s).`, the count per status,
`The next reminder run will send alerts for N certificates that are already Expiring Soon or Expired.`,
and `All N document file(s) are present.`

- [ ] Open 5 certificates on screen (after step 10) and compare them with the paper copies:
      name, reference number, issue and expiry dates, document.

> Moving data from your own PC instead of Excel: on your PC run
> `pg_dump -Fc -h localhost -U certiwatch -f C:\temp\certiwatch.dump certiwatch`, copy the
> dump and your documents folder (`backend\data\media`) here, then run
> `pg_restore --clean --if-exists --no-owner --no-privileges -h localhost -U certiwatch -d certiwatch C:\temp\certiwatch.dump`,
> `robocopy <documents folder> C:\CertiWatchData\media /E`, `manage.py migrate` and `manage.py check_documents`.

## 9. Users and alert recipients

- [ ] Log in (after step 10) as the first user (Mahmood). **Manage Users** and **Alert
      Recipients** show only him.
- [ ] The client adds other users on **Manage Users** and other people who should get alert
      emails on **Alert Recipients**, now or later.
      **Only trusted people: alert emails carry the certificate documents as attachments.**

## 10. Make it start automatically

```powershell
C:\CertiWatch\deploy\windows\install-tasks.ps1
```

Then **restart the PC**. This ends the AnyDesk session: ask the client to wait 2 minutes
without logging in, then log in, open AnyDesk again and accept your connection. Then check:

- [ ] Open http://127.0.0.1:8000/api/health. You should see `"status": "ok", "database": true, "media_writable": true`.
- [ ] The **CertiWatch** shortcut on the desktop opens the login page (or the Dashboard if already logged in).
- [ ] Task Scheduler (`taskschd.msc`) > Task Scheduler Library shows 4 tasks:
      **CertiWatch Backend**, **CertiWatch Website**, **CertiWatch Reminders**, **CertiWatch Backup**.
      Backend and Website show "Running".
- [ ] The Dashboard **Alert system** card is visible (it turns green after the first
      reminder run and the first nightly backup).

## 11. First reminder run (while you are connected)

Warn the client first: **certificates that are already Expiring Soon or Expired get
their first alert email now**, so a batch of emails will arrive at once.

```powershell
C:\CertiWatch\deploy\windows\run-reminders.ps1
Get-Content C:\CertiWatchData\logs\reminders.log -Tail 30
```

- [ ] Confirm the emails arrived, **with the documents attached**.
- [ ] Send the monthly summary once to confirm it works:

```powershell
cd C:\CertiWatch\backend
.venv\Scripts\python.exe manage.py send_monthly_summary --force
```

- [ ] Refresh the Dashboard: "Last reminder run" shows today's date.

## 12. Handover checklist

- [ ] Client can open CertiWatch from the desktop shortcut and log in.
- [ ] Client knows: alerts come by email (with the document) and on the Notifications page.
- [ ] Client knows how to renew a certificate (Renew button: new issue date, new expiry date, new document).
- [ ] Client knows the Dashboard "Alert system" card must be green.
- [ ] The USB drive is plugged in and `CERTIWATCH_BACKUP_COPY_TO` points to it.
- [ ] The PC never sleeps; Windows Update active hours are set.
- [ ] You have the `postgres` password, the `certiwatch` database password and the email settings
      written down somewhere safe (not on the client PC).
- [ ] `C:\CertiWatchSetup` can be deleted once the 5 spot checks match.

---

## Everyday use

- Open the **CertiWatch** shortcut. Nothing needs to be started by hand.
- **Dashboard > Alert system** green = reminders, emails and backups are working.
- **Renew** a certificate when the new one arrives (new issue date, new expiry date, new
  document). Alerts for it then stop until its next alert window.
- Logs: `C:\CertiWatchData\logs` (`app.log`, `reminders.log`, `backup.log`, `backend.log`, `website.log`).

```powershell
Get-Content C:\CertiWatchData\logs\app.log -Tail 50
```

- Run reminders by hand (safe: it only sends what is due and not yet sent):

```powershell
Start-ScheduledTask -TaskName "CertiWatch Reminders"
```

- Restart the backend / website:

```powershell
Stop-ScheduledTask -TaskName "CertiWatch Backend"; Start-ScheduledTask -TaskName "CertiWatch Backend"
Stop-ScheduledTask -TaskName "CertiWatch Website"; Start-ScheduledTask -TaskName "CertiWatch Website"
```

## How alerts work

Days are counted in Riyadh time: today is not counted, the expiry date is.

- **Expiring Soon** starts *alert days* before the expiry date. On that day and then every
  7 days, an email (with the document attached) and an in-app notification go out.
- **Expired** starts on the expiry date itself ("Expired Today"), then every 7 days until
  the certificate is renewed.
- The alert days are **fixed in a calendar**: if the PC was off on an alert day, that alert
  is sent once as soon as the PC is back, and the next alert is still on its normal day.
- The reminders task runs at 08:00 and every 2 hours until 20:00. If the internet or mail
  server was down, a later run that day sends the email. Nothing is ever sent twice.

Example: expiry date **30/11/2026**, alert 30 days before.

| Date | Status | Email subject ends with |
|---|---|---|
| 30/10/2026 | Active | (no email) |
| 31/10/2026 | Expiring Soon | Expiring Soon in 30 Days |
| 07/11/2026 | Expiring Soon | Expiring Soon in 23 Days |
| 14/11/2026 | Expiring Soon | Expiring Soon in 16 Days |
| 21/11/2026 | Expiring Soon | Expiring Soon in 9 Days |
| 28/11/2026 | Expiring Soon | Expiring Soon in 2 Days |
| 30/11/2026 | Expired | Expired Today |
| 07/12/2026 | Expired | Expired 7 Days Ago |
| 14/12/2026 | Expired | Expired 14 Days Ago |

...and every 7 days after that, until it is renewed.

**Monthly summary**: on the first reminders run of each month, every alert recipient gets
"CertiWatch Monthly Summary - <Month YYYY>": the counts per status, the certificates expiring
in the next 90 days, and the expired ones not yet renewed. It ends with "This monthly email
confirms that CertiWatch alerts are working." **If it doesn't arrive at the start of a
month, something is wrong.**

## Lifetime certificates

A certificate that never expires: tick **"This certificate never expires (Lifetime)"** on the
form, or write **Lifetime** in the Expiry Date column of the Excel file. It always shows as
Active ("No Expiry (Lifetime)"), never sends alerts, has no Renew button, is left out of the
expiry charts, and shows "Lifetime" in exports.

## Backups

Every night at 23:00, **and 10 minutes after the PC is switched on**, with no action needed.
A PC that is switched off after office hours is therefore backed up every morning.
(If the database is not ready yet, the backup retries 5 times, 1 minute apart.)

| What | Where | Kept |
|---|---|---|
| Database, daily | `C:\CertiWatchData\backups\db\daily\certiwatch_YYYY-MM-DD.dump` | 30 days |
| Database, monthly | `C:\CertiWatchData\backups\db\monthly\certiwatch_YYYY-MM.dump` | 12 months |
| Documents | `C:\CertiWatchData\backups\documents\` | forever (new files are added, nothing is deleted) |
| Second copy | `CERTIWATCH_BACKUP_COPY_TO` (the USB drive), same folders | same |

If the USB drive is not plugged in, the local backup still runs and the log shows a warning.

**Monthly copy kept off the PC (recommended):** once a month, copy the whole folder
`C:\CertiWatchData\backups` to an external drive or other safe place. It holds every daily
backup of the last 30 days, one backup per month for 12 months, and all documents.
The Dashboard warns if there was no backup in 2 days. Status: `C:\CertiWatchData\status\backup_last_run.json`.

Back up now:

```powershell
C:\CertiWatch\deploy\windows\backup.ps1
```

**Restore** (asks you to choose a backup, then asks "are you sure"; replaces the database,
copies missing documents back, then checks the documents):

```powershell
C:\CertiWatch\deploy\windows\restore.ps1
```

## Updating to a new version

Unzip the new release to e.g. `C:\CertiWatch-new`, then:

```powershell
C:\CertiWatch-new\deploy\windows\update.ps1 -SourcePath C:\CertiWatch-new
```

It stops the tasks, copies the code (never touching `.env` or `C:\CertiWatchData`), installs
packages, migrates, rebuilds the website, starts everything again, then runs
`check_documents` and the health check. Run `backup.ps1` first.

## Troubleshooting

| Problem | What to do |
|---|---|
| The site won't open | Open http://127.0.0.1:8000/api/health. No answer: restart the "CertiWatch Backend" task and read `logs\backend.log`. Health OK but the site doesn't open: restart "CertiWatch Website" and read `logs\website.log`. |
| No emails arrive | Dashboard "Alert system" card shows the reason. Read `logs\reminders.log`. Run `manage.py send_test_email you@example.com` to test SMTP. Check the spam folder. Check there are active Alert Recipients. |
| Alert system card is red | It names the problem: reminders not run for 26 hours (PC was off or the task is broken: run the Reminders task by hand and read `reminders.log`), emails failed (SMTP problem, see above), no alert recipients (add some), no backup in 2 days (run `backup.ps1` and read `backup.log`). |
| "The document file is missing on the server" | Run `manage.py check_documents`. Copy the file back from `backups\documents`, or upload it again via Edit. |
| Forgot the password | `cd C:\CertiWatch\backend; .venv\Scripts\python.exe manage.py create_admin` creates a new login. Locked out after 5 wrong passwords: wait 15 minutes, or empty `C:\CertiWatchData\cache`. |
| Arabic shows as black boxes in a PDF report | The PC has no Arabic-capable font in `C:\Windows\Fonts` (Arial, Tahoma or Segoe UI). Add `CERTIWATCH_PDF_FONT=C:\path\to\font.ttf` (any .ttf with Arabic letters) to `backend\.env` and restart the "CertiWatch Backend" task. Excel exports are not affected. |
| PC was off for days | Nothing to do. When it starts, the Reminders task runs after 3 minutes and sends each missed alert once, and the backup catches up too. |
