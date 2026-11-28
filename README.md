# Caca Dala Water Enterprise: sales, cashflow and weekly backup

I built this for a client who runs a water business on his own. He sells jerrycans at the counter (mostly cash) and bulk water by truck (mostly M-Pesa). Every sale is recorded, stock updates by itself, and the owner can see his cashflow and earnings. The system is locked down against hacks and unknown people. There is no KRA, VAT or Safaricom connection on purpose: the cashier types the M-Pesa code from the SMS.

<p>
  <img src="docs/screenshots/2-sell-mpesa-code.png" width="190" alt="Selling by truck and typing the M-Pesa code">
  <img src="docs/screenshots/3-owing.png" width="190" alt="Who still owes">
  <img src="docs/screenshots/4-money.png" width="190" alt="Cashflow and earnings">
  <img src="docs/screenshots/5-weekly-backup.png" width="190" alt="Weekly backup">
</p>

## What it does

- **Sell screen** for counter and truck sales, built for a phone: tap + on the items, pick **Cash**, **M-Pesa** or **Pay later**, and save from the big yellow bar.
- **M-Pesa by code**: after the customer pays, the cashier types the 10-character code from the SMS. The same code can never be used twice, and the **Money** screen lists every code so the owner can compare it with his M-Pesa statement.
- **Pay later**: the customer's name is required, stock is taken at once, and the sale sits on an **Owing** list until someone taps **Mark as paid** (cash, or M-Pesa with its code).
- **Money screen** (owner): money in (cash and M-Pesa), money out (electricity, repairs, refunds), **cash you kept**, **earnings** (sold minus electricity and repairs), who owes him, and a day-by-day table for today, this week, last week (Monday to Sunday, the same week as the Sunday email), this month or any dates.
- **Electricity and repairs** are the only costs tracked, because the owner remembers the rest. A wrong entry is voided with a reason, never deleted.
- **Catching up on earlier days**: the owner can set a **Date of sale** (up to 60 days back) when entering a sale, and a **Date they paid** when marking a pay-later sale paid. It then counts on that day in the weekly numbers. Anything entered late is marked in the activity log, and nobody else can do it.
- **Stock updates automatically** on every sale, with a full movement history.
- **Reversals** are credit notes, never edits or deletes. Reversing a paid sale gives the money back; reversing a sale that is still owed just cancels the debt.
- **Close the till**: count the cash and compare with the cash taken in, minus cash refunded.
- **Printed receipts** from any sale; an automatic end-of-day record at 23:55 EAT.
- **Weekly backup by email**: every Sunday at 20:00 (Kenya time) the system emails the owner a summary of the week plus a zip of all his data as Excel-ready files. A copy is also kept on the computer. If the computer was off on Sunday, it makes the backup shortly after it is next switched on.

### Cashflow vs earnings

Cashflow counts when money actually arrived (so a pay-later sale counts on the day it is paid). Earnings count the day the water was sold. They differ only because of pay-later sales, and the screen shows both.

## Security

- Argon2 password hashing, signed sessions that end after a working day (8 hours, change with `JWT_EXPIRE_MINUTES`), account lockout after 5 wrong passwords, login rate limiting.
- Roles (`admin`, `cashier`, `auditor`) checked from the database on every request. As the owner I only need `admin`, but the other roles are there if I ever hire someone.
- Changing a password or disabling a user ends their open sessions immediately.
- Prices always come from the database; the screen can never set a price.
- An M-Pesa code is checked for format and can only be used once, so a cashier cannot reuse one customer's code to hide cash taken for another sale.
- **Tamper-evident activity log**: every action is chained with hashes. **More > Check the log** proves nobody edited history.
- The web page loads nothing from outside the server and allows no inline scripts, and every piece of data is shown as plain text, which blocks the usual script-injection attacks.
- The app refuses to start in production on SQLite. API docs are switched off in production.

## Free website version (no server, no monthly fee)

Edmond cannot pay a monthly hosting fee, so I made a version that is only a website. It runs on GitHub Pages, which is free. There is no server and no database in the cloud: all his records are kept inside the browser on his own phone (IndexedDB), and the page keeps working with no internet once it has been opened once. The calculations are a JavaScript copy of the server logic, and I check that both give identical answers by running the same 45-step scenario through each (`tools/parity_python.py` and `tools/parity_node.js`).

**Agreed amount:** on the Sell screen the owner can type the amount agreed with the customer (for a truck, say). That amount becomes the sale total, the money in (or the amount owed) and the refund if the sale is ever reversed. The receipt shows the list-price lines plus an "Agreed price adjustment" line so the difference is visible. Cashiers on the server version cannot use it.

What he gets: sell, pay later, mark paid, costs, stock, the Money weeks, the cash count and the activity log, exactly as in the server version.

What is different, and what I told him plainly:
- **Data lives only on that phone.** If the phone is lost or the browser data is cleared, the records are gone unless he saved a backup. So More has **Save backup file** (send it to his own email) and **Save Excel files**. An in-app banner reminds him on Sunday, and if he has never backed up, or the last backup is over a week old.
- **No automatic Sunday email.** A website with no server cannot send mail by itself. **Email my week** opens his email app with the week's numbers already typed in; he only presses Send.
- **One phone only.** There is no sync between devices. To move phone: Save backup file, then Restore from backup file on the new one.
- **The password is a lock for convenience, not encryption.** Anyone who can open his phone's browser data could read the records.
- One owner login only (6 or more characters). Wrong password 5 times locks it for 15 minutes.

Publishing it (one time):
1. `python tools/build_site.py` rebuilds the `docs/` folder (it is already built in the zip).
2. Push to GitHub (see below).
3. On GitHub open the repository, **Settings**, **Pages**, **Build and deployment**, Source **Deploy from a branch**, Branch **main**, folder **/docs**, press **Save**.
4. After about a minute the site is at `https://leviupendo.github.io/Caca-Dala-Water-Enterprise/`.
5. On Edmond's phone open that link in Chrome, then the menu, **Add to Home screen** (or **Install app**). He opens it from the icon like any app. Use the same icon every time: a different browser has its own, empty, storage.

Tested in a real browser (Chromium): first-run password, selling, pay later, Money totals, reload, backup and restore, Excel zip, wrong password, working offline, and no security-policy errors. I have not tested it on a real iPhone or on his actual phone, so open it there and make one test sale before he relies on it. The server version (everything below) stays in the project for anyone who can pay for hosting.

## Try it on my computer (Windows, PowerShell, one command at a time)

I need Python 3.13 and Git installed. Run each line on its own, from inside the project folder.

1. `python -m venv venv`
2. `.\venv\Scripts\Activate.ps1` (if PowerShell refuses, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, then try again)
3. `pip install -r requirements.txt`
4. `copy .env.example .env`
5. Make a secret: `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Copy the output.
6. Open `.env` in Notepad. After `JWT_SECRET=` paste the secret. Change the database line to `DATABASE_URL=sqlite:///./water.db`. Save.
7. `python -m app.cli create-admin` (it asks for a username and a password of 10+ characters with letters and digits)
8. `python -m app.cli demo-data` (adds sample products, sales, two customers who owe, and some costs, so there is something to look at)
9. `uvicorn app.main:app --reload`
10. Open http://127.0.0.1:8000 and sign in. Look at **Sell**, **Sales** (tap **Owing**), **Money** and **More**.
11. Try the backup: press **Back up now** on **More**, or stop the server with Ctrl+C and run `python -m app.cli backup-now`. The zip appears in the `backups` folder. Open it and check `summary.txt` and `sales.csv`.
12. Run the tests: `pytest`

To start again with an empty database, stop the server, delete `water.db`, and repeat from step 7. To enter real products instead of the demo ones, skip step 8 and use the **Stock** tab.

## Weekly backup by email

The backup works without email (it is saved in `backups`). To have it emailed, I add these lines to `.env` and restart:

```
BACKUP_EMAIL_TO=edmond@example.com
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=the-sending-address@gmail.com
SMTP_PASSWORD=the 16-letter app password
```

For Gmail, the sending account needs 2-Step Verification switched on, then **Google Account > Security > App passwords** makes a 16-letter password. That is what goes in `SMTP_PASSWORD`, never the normal password. A free Gmail account can send to Edmond's own address, and several recipients can be separated by commas.

To test it without waiting for Sunday: `python -m app.cli backup-now`. It says who it emailed, or what went wrong. Failures also show on **More** and in the activity log. If email fails the local copy is still saved.

What is in the zip: a `summary.txt` (the week's money in, costs, cash kept, earnings, who owes, M-Pesa codes), and CSV files of every sale, sale line, cost, stock level and movement, cash count, user name (never passwords) and the activity log. **This is for checking the books and recovering records.** For a full database copy that can be restored in one go, I use the `pg_dump` commands under Backups below, which I should also do now and then.

## Put it on my GitHub (showcase)

`.gitignore` already keeps `.env`, `venv`, `*.db`, `backups` and zips out, so no secrets or customer data are uploaded. Check that with `git status` before committing: `.env` must not appear.

1. On github.com press **New repository**, name it `Caca-Dala-Water-Enterprise`, leave it empty (no README), and create it.
2. In the project folder: `git init` (skip if it already has a `.git` folder)
3. `git add .`
4. `git status` (look for `.env`, `water.db` or `backups`: there should be none)
5. `git commit -m "Caca Dala Water Enterprise: sales, cashflow and weekly backup"`
6. `git branch -M main`
7. `git remote add origin https://github.com/leviupendo/Caca-Dala-Water-Enterprise.git`
8. `git push -u origin main`

If this folder is already a repository, skip steps 2 and 7 and just add, commit and push. The screenshots in `docs/screenshots` show up on the repository page. Everything on the screenshots is demo data.

## Database changes (migrations)

The database is created and upgraded automatically every time the app starts (Alembic). When I change a table in `app/models.py` I run:

```powershell
alembic revision --autogenerate -m "what changed"
```

and commit the new file in `migrations/versions/`. A test fails if I change a model and forget this step.

## Run with Docker (PostgreSQL), for Edmond's real shop

This is how the real business should run. I need Docker Desktop installed.

1. In `.env` set `JWT_SECRET` and a `DB_PASSWORD` made of **letters and digits only** (symbols like `@` or `/` break the database address). Generate one with `python -c "import secrets; print(secrets.token_hex(16))"`.
2. `docker compose up --build` and leave it running until it says "Application startup complete". The database tables are created automatically.
3. In a second window: `docker compose exec api python -m app.cli create-admin`. Add the email lines from the backup section to `.env` and run `docker compose up -d` again. The weekly backups are kept in a Docker volume called `backups`.
4. Open http://127.0.0.1:8000.
5. `docker compose down` stops it and keeps the data. **Never** add `-v`: that deletes the database.

I have run the whole test suite on PostgreSQL 16 (`TEST_DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/water_test pytest`, on an empty UTF-8 test database) and a stress test of 60 simultaneous requests (cash, M-Pesa and pay-later sales, mark-paid, expenses, and 6 attempts to use the same M-Pesa code at once): no failures, exactly one of the six code attempts accepted, no gaps in invoice numbers, stock and money exact.

**Lock rule for future me:** every request that writes must call `lock_counter(db, "audit")` before touching any other row, and must never call a slow network service while holding it. Breaking this causes PostgreSQL deadlocks (I hit this in testing and fixed it).

## On the owner's phone

Open the shop's address in Chrome and sign in. Then tap the **three dots** menu and choose **Install app** (or **Add to Home screen**). It gets the Caca Dala icon and opens full screen like an app. On an iPhone, use Safari: tap **Share**, then **Add to Home Screen**. It needs internet to work, because the data lives on the server.

## Adding a cashier

The owner is made with `create-admin`. Each person who sells gets their own login so every sale shows who made it: `python -m app.cli create-user` (on the server: `docker compose -f docker-compose.prod.yml exec api python -m app.cli create-user`). Choose the role `cashier`. A cashier sees only their own sales and cannot see the Money reports, add costs or reverse sales.

## Forgot the password

On the machine that runs the app: `python -m app.cli reset-password` (with Docker: `docker compose exec api python -m app.cli reset-password`). This also signs out every open session.

## Backups (important when one person runs everything)

- The weekly emailed zip is the first line of defence (see above).
- Docker/PostgreSQL, a full database copy (two commands, because PowerShell's `>` damages the file):
  ```powershell
  docker compose exec db sh -c "pg_dump -U water water > /tmp/backup.sql"
  docker compose cp db:/tmp/backup.sql ./backup-2026-11-01.sql
  ```
  then copy the file somewhere off the machine (Google Drive, a flash disk).
- SQLite: stop the app and copy `water.db`.
- Test a restore once, before I need it.

## Going live for the real shop (a small cloud server)

This is the real setup: always on, a normal `https://` address that works from any phone or laptop on any network, PostgreSQL, automatic HTTPS, and the weekly backup email.

1. Rent a small Ubuntu server (1 GB memory is enough) and point a domain name at its address.
2. Install Docker on it, copy this project to it, and make `.env` with `APP_ENV=production`, `JWT_SECRET`, `DB_PASSWORD`, `DOMAIN` (for example `shop.example.com`), `BUSINESS_NAME` and the email lines.
3. `docker compose -f docker-compose.prod.yml up -d --build`
4. `docker compose -f docker-compose.prod.yml exec api python -m app.cli create-admin` for the owner, and `... create-user` for each cashier.
5. Open the address. Only ports 80 and 443 (through Caddy) are open to the internet. The database and the app are not reachable from outside.

Updating later: copy the new files over, then run `docker compose -f docker-compose.prod.yml up -d --build` again. The data lives in Docker volumes and is kept. Never run a command with `-v` or `down -v`: that deletes the database.

Do not run `demo-data` on the real shop.

## Known limits (my to-do list)

- No KRA/eTIMS or VAT: it was removed on purpose and can be added back later.
- The system trusts the typed M-Pesa code; it cannot confirm the money arrived. The owner checks the code list against his M-Pesa statement.
- Only electricity and repairs are tracked as costs. To add a cost type, add it to `EXPENSE_CATEGORIES` in `app/models.py` and to `ExpenseIn` in `app/schemas.py`, and the screen's two buttons in `app/static/app.js`.
- Cash refunds and M-Pesa reversals for credit notes are done by hand.
- Only the owner (`admin`) can add costs, reverse sales or use earlier dates.
- Invoice numbers follow the order sales were entered, not the date of sale, so an entry made late for an earlier day gets the next number.
- The till count (Close the till) uses the day the cash was entered as received, so it is meant to be done on the day.
- The scheduler runs inside the API process, so I run one worker only (the Dockerfile already does).
