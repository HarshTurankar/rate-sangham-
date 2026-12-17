RATESANGAM
Har distributor ka daam, ek jagah

GLOBAL VIEW AND STATE VIEW

Extract this ZIP into a NEW folder. Stop the old server with Ctrl+C.
Open PowerShell in the folder containing app.py and requirements.txt.

FIRST-TIME SETUP (required because login security is enabled):
  py -m pip install -r requirements.txt
  Copy-Item .env.example .env
Generate a secret:
  py -c "import secrets; print(secrets.token_urlsafe(48))"
Edit .env in Notepad. Replace RATESANGAM_SECRET_KEY with the generated value,
set RATESANGAM_ADMIN_USERNAME, and set a unique RATESANGAM_ADMIN_PASSWORD
with at least 12 characters. Never share .env or commit it to source control.
Then run:
  py app.py
Open http://127.0.0.1:5500 and sign in with the configured account.
Use start.bat after setup; dependencies are not reinstalled on every launch.

EXCEL LIST MODE
Click Upload Excel & fetch all and select your master workbook.
After confirmation and successful validation, collection starts automatically
for EVERY imported row, across all states and districts. No state selection
is required. Upload ignores viewing filters. The workbook included as
example_master_list.xlsx can be selected, or use your latest revised workbook.
State/district/distributor/search filters narrow the displayed results/export.
Refresh selected results explicitly refreshes the current selection; All states
refreshes the entire list. Resume reuses complete rows in the selected scope.
Download with all filters cleared exports all imported rows.

FULL-STATE MODE
Choose State View at the top. On first use, click Sync states.
Select a required State. Optional district/distributor fields narrow the scope.
Click Fetch / Refresh prices to collect ALL source-listed distributors for that
state or selected district. This mode is NOT restricted to the Excel list.
Selecting a state alone never starts collection. Download follows the filters.

ONE JOB AT A TIME
The modes share one local server, but keep separate databases and progress.
A collection running in either mode prevents another starting in the other.
Switching pages does not stop the collector. Use Pause collection in its mode.
New-version jobs resume automatically after an unexpected server shutdown when
you start py app.py again. User-paused jobs remain paused; click Resume.
For jobs created by an older version, select the same scope and click Resume.
Results commit after each distributor. Collection is paced and may take time.
Temporary failures retry up to three times, rebuilding ADF selections in a fresh
session. Exhausted attempts save Unavailable and continue to the next entry.
Denied/throttled requests have a cooldown (at least 60 seconds, respecting numeric
Retry-After up to one hour); the app does not bypass source access controls.
Pause interrupts waits; an in-flight HTTP request can take up to its 45s timeout.
Collection ends normally after all selected entries are processed.
If no initial state district list is available or cached, collection keeps waiting
and retrying at 60s intervals until the user pauses or the source responds.
A failed district listing records Unavailable in District Coverage and continues.
Unknown distributors cannot be invented: only cached names can have price rows
when their source listing is inaccessible. Review coverage for missing districts.
Keep the computer and terminal running. Restart the app after a reboot; this ZIP
does not install an operating-system background service or auto-launch task.

MATCHING / UNAVAILABLE
List mode uses normalized unique exact distributor names and explicit district
aliases, including Ahilyanagar/Ahmednagar to the source's Ahmadnagar label.
No fuzzy distributor guesses are accepted. Unmatched entries show Unavailable.
After the job stops, choose the correct source candidate, Save mapping, Resume.
A district mapping may need a further run to load distributor candidates.
Missing names can be manually mapped only if you know the correct agency.
September Excel values stay historical baselines, never current fetched prices.
Missing, conflicting or failed prices display Unavailable in both modes/exports.
Checked time is collection time, not source price effective date.

IMPORT FORMAT
XLSX first worksheet. Header row within first 20 rows:
A STATE, B DISTRICT, C DISTRIBUTOR NAME, D 19 KG, E optional,
F 14KG (standard 14.2 kg baseline), G optional.
State/district required. One distributor per row. Price baseline fields optional.
Reimport replaces LIST-MODE rows, prices, mappings and history after confirmation.
Full-state-mode data stays saved. Back up the data folder with app stopped first.
Invalid import does not replace saved rows or launch a collection.

DATA / UPDATE
List-mode DB: data/listed_prices.sqlite3
State-mode DB: data/prices.sqlite3
This new folder starts empty. To retain the earlier app's records, stop both
servers and copy its whole data folder into this new app before launching.
Do not run two server instances. Existing separate mode database formats are
compatible. Uploading again still replaces list-mode data as described above.

Offline tests cover both modes, failed listings and prices, transient recovery,
user pause, restart recovery, cooldowns, filters and Excel exports. Actual source rates and name matching require a live
run on your computer. Other states remain subject to source-access validation.

MAPPING UPDATE
Chhattisgarh matches the verified source spelling Chhatisgarh.
Use Show only entries needing mapping to review unresolved rows.
Source candidates are ordered by name similarity, including existing saved
candidates. Suggested choices still need your confirmation. No fuzzy match
is used automatically. Correct districts first, Resume, then review agencies.

THIS UPDATE
Global View replaces the Excel list navigation name. State View replaces the
full-state navigation name. Both modes retain their separate saved databases.
The five KPIs follow displayed filters and form mutually exclusive categories:
Listed distributors = Both prices available + Single price available +
Needs fetching + Unavailable. Pending statuses are Needs fetching; attempted
rows without either price are Unavailable. A numeric zero remains a price.
Upload supports Choose file and drag/drop, filename feedback, XLSX/10 MB
validation and confirmation before replacement. Successful upload starts all rows.
Healthy Global View sessions are reused across location groups. Unchanged
selectors are not resubmitted. Normal waits reduced to 0.25 seconds for selection
and 1 second between distributors. Error retries/cooldowns still apply.
These changes reduce avoidable requests and waits; no live speed guarantee.

SQLITE CONNECTION FIX AND SAFE TESTING
The database helper now closes every SQLite connection when its `with db()`
block exits, while preserving commit/rollback behavior. This prevents unclosed
connection warnings and temporary-database file-lock failures on Windows.
The test modules use isolated temporary databases for both collection modes
and user accounts before importing application modules. Tests should not read
or modify the project's saved SQLite databases.

Run the offline tests from this folder after installing requirements:
  py -m pip install -r requirements.txt
  py -m unittest -v test_dual test_recovery test_security

The test suite does not validate live IOCL website availability or guarantee
that every current source listing can be collected. Validate live collection
separately and review the saved data before operational use.

Windows file picker troubleshooting
See WINDOWS_FILE_PICKER_TROUBLESHOOTING.txt if the Windows file picker is slow to open. RateSangam supports drag-and-drop: open File Explorer separately and drag an .xlsx workbook onto the Global View upload box. A delay before selecting a file is generally controlled by Windows Explorer/browser, not Excel import processing.


LOGIN AND SECURITY
All Global View and State View pages, APIs, and static assets require login.
Each employee can have an individual account; administrators can create accounts,
reset passwords, disable accounts, and set Global View, State View, and
collection/data-modification permissions. Permissions are checked server-side
on each request. Administrators retain full access; the final active admin cannot
be disabled. Disabling an account blocks its next request, including an existing
browser session. Sessions expire after 8 hours. Cookies are HttpOnly and
SameSite=Lax; secure cookies are enabled on Render. Set
RATESANGAM_COOKIE_SECURE=true for any HTTPS host. API POST requests require a
CSRF token. Five failed sign-in attempts trigger a 15-minute in-process cooldown.
Keep .env private, use HTTPS for remote access, and rotate credentials if shared.
Do not expose the local Waitress server directly to the public internet.

POSTGRESQL SUPPORT AND MIGRATION
SQLite remains the default for local use. To switch to PostgreSQL:
1. Stop the old RateSangam server (Ctrl+C) and take a separate backup of its
   complete data folder. Never overwrite or delete the original databases.
2. Create a PostgreSQL database through your chosen provider. Check its pricing
   and persistence/backup terms first; this ZIP does not create paid resources.
3. Set RATESANGAM_DATABASE_URL in .env to the provider's PostgreSQL URL. Keep
   the URL private. The application uses separate list_mode and state_mode
   schemas in that database.
4. Run the migration using the old data folder path:
   py migrate_sqlite_to_postgres.py "C:\path\to\old\RateSangam\data"
   The script takes consistent SQLite snapshots and refuses to overwrite
   non-empty PostgreSQL tables by default.
5. Verify the reported row counts and sample records before using the app.
   Only use --replace after backing up PostgreSQL and intentionally replacing
   target data; the script prompts for explicit confirmation.
6. Start with py app.py. Once RATESANGAM_DATABASE_URL is set, both views use
   PostgreSQL rather than local SQLite. Do not point a live server and a
   migration at the same tables concurrently.
PostgreSQL migration support is implemented but must be tested against your
actual provider/database before company production use. The ZIP does not contain
your live SQLite database files; migrate from the original data folder.

RENDER DEPLOYMENT PREPARATION
render.yaml defines the Python web service but does not create a database.
Configure RATESANGAM_SECRET_KEY, RATESANGAM_ADMIN_USERNAME,
RATESANGAM_ADMIN_PASSWORD and RATESANGAM_DATABASE_URL as private Render
environment variables. Review database pricing and backups before provisioning.
Health endpoint: /healthz. The web server binds to Render's PORT under Gunicorn.
Do not deploy with SQLite on an ephemeral filesystem for persistent company data.

PERFORMANCE / ACCURACY
Excel import now scans the workbook in read-only mode without first copying all
worksheet rows into a second in-memory list. It still validates before deleting
saved list data. Added indexes for history/status queries. Existing IOCL request
pacing, retries, cooldowns and exact-match-only mapping remain in place.
A slow Windows file picker occurs before upload and is outside application
processing; use File Explorer drag-and-drop or follow
WINDOWS_FILE_PICKER_TROUBLESHOOTING.txt. Price collection remains network/source
limited; never bypass source throttling to chase speed.

TESTS
After installing dependencies, run:
  py -m unittest -v test_dual test_recovery test_security
Tests use isolated temporary SQLite databases and test-only credentials. They
do not prove live IOCL availability or validate a real PostgreSQL provider.

MULTI-USER ACCOUNTS (UPDATED)
After starting RateSangam and signing in as an administrator, open
http://127.0.0.1:5500/admin/users to create and manage accounts. The page supports
employee/admin roles, password reset, and enable/disable. Usernames must be 3-80
characters using letters, numbers, dot, underscore, or hyphen. Passwords must be
at least 12 characters. Passwords are stored as password hashes.

The first configured RATESANGAM_ADMIN_USERNAME / RATESANGAM_ADMIN_PASSWORD is
created in the user store if it does not already exist. Changing those .env values
later does not reset an existing account; use the User Management page to reset it.
For SQLite, account records are stored in data/users.sqlite3. When
RATESANGAM_DATABASE_URL is set, account records are stored in PostgreSQL schema
auth_mode. This is separate from the list_mode and state_mode schemas.

PostgreSQL migration checklist: back up the entire existing data folder, create a
PostgreSQL database, set RATESANGAM_DATABASE_URL privately in .env, run the migration
script against the original data folder, compare row counts and sample rates, then
restart and test both collection modes and user logins. Do not point the migration
at the active live database and do not use --replace unless you intentionally want
to replace existing PostgreSQL target data after a backup.

USER MANAGEMENT, LOGIN DISPLAY, AND PERMISSIONS

After signing in, Global View and State View display the logged-in username, role, and login time in IST. Administrators see User Management and Access & Permissions links inside the software navigation.

User Management: /admin/users
- Create employee and administrator accounts, reset passwords, enable/disable accounts, and review account creation and last-login timestamps.

Access & Permissions: /admin/access
- For employee accounts, administrators can grant/revoke Global View access, State View access, and permission to collect or modify data.
- These permissions are enforced on server requests, not only by hiding buttons. Disabled accounts are rejected on subsequent requests. Administrators retain full access.

All authorized accounts currently work with the same company rate datasets; accounts are separate, but rate data is not isolated per employee. Existing accounts are upgraded with default access enabled so current workflows are preserved. Back up the project before replacing files.

RENDER + NEON FREE DEPLOYMENT
This release is configured for a Render web service connected to a separately
created Neon Free PostgreSQL database. The Blueprint does not create a Render
PostgreSQL database. Follow DEPLOY_RENDER.md to create Neon, copy its DIRECT (not pooled) connection
string, and set RATESANGAM_DATABASE_URL in Render. Never put the connection URL
in this ZIP, source code, Git, or screenshots. Render generates the secret key;
set a new admin username and a unique password of at least 12 characters.

The Render Free web service may sleep after 15 minutes without inbound traffic.
Keep the RateSangam page open during a collection run so its periodic polling
can keep the service active. Do not rely on unattended collection on the free
web plan. Neon Free has provider-specific compute, storage, and usage limits;
check the current Neon console for plan terms and keep independent backups.
The Blueprint uses Singapore. IOCL may throttle or refuse requests from a
non-Indian server region, so live collection from Render must be verified after
deployment; it is not certified by the included offline tests.
