# GHS Room Exchange System (Flask + MySQL)

Students post the room they have and the room they want. The app shows only **mutual matches**
(their room is what you want AND they want your room). Both students agree, the hostel **admin approves**,
and the two rooms are **really swapped** in the database.

## 1. What you need installed
- Python 3.10+ (tick "Add Python to PATH" while installing)
- MySQL Server 8 + MySQL Workbench (or XAMPP's MySQL - same steps)
- VS Code with the **Python** extension

## 2. Set up in VS Code (Windows)
1. Unzip, then in VS Code: **File > Open Folder...** and choose `ghs_room_exchange`.
2. Open the terminal: **Terminal > New Terminal** and run:
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
   (If VS Code asks to use the new environment, click **Yes**. If PowerShell blocks `activate`, run
   `Set-ExecutionPolicy -Scope Process Bypass` first.)
3. Copy `.env.example` to a new file named `.env` and put your real MySQL password in `DB_PASSWORD`.
   Also replace `SECRET_KEY` with any long random text.
4. Create the database and tables (MySQL must be running):
   ```
   flask --app app init-db
   ```
   (Alternative: open `schema.sql` in MySQL Workbench and click the lightning-bolt Run button.)
5. Create the hostel admin login (you will be asked for a password, 8+ characters):
   ```
   flask --app app create-admin
   ```
6. Start the website:
   ```
   flask --app app run --debug
   ```
   Open http://127.0.0.1:5000

## 3. How to try it (needs 2 students + 1 admin)
Use two different browsers (or one normal + one private window):
1. Student A registers, then **My room**: has Block B6 / Room 234 / Double, wants Block B7.
2. Student B registers (same gender), **My room**: has Block B7 / Room 125 / Double, wants Block B6.
3. Student A's **Dashboard** now lists B as a mutual match -> **Send request**.
4. Student B's **Dashboard** -> **Accept**.
5. Log in as the admin -> **Approve swap**. Check both students' dashboards: the rooms are exchanged.

## 4. Things you can edit
In `app.py`, top of the file: `HOSTELS`, `BLOCKS`, `ROOM_TYPES` (the dropdown values) and
`ENFORCE_SAME_GENDER` (set `False` to match across genders).

## 5. Common errors
| Message | Fix |
|---|---|
| "Cannot reach the database" | MySQL not running, or wrong `DB_*` values in `.env` |
| `Access denied for user` | Wrong `DB_USER` / `DB_PASSWORD` in `.env` |
| `Unknown database` | Run `flask --app app init-db` first |
| `cryptography package is required` | `pip install -r requirements.txt` inside the `.venv` |
| "Your form expired" | Refresh the page and submit again |

## 6. Demo phone OTP

This project uses a free development-only phone OTP system.

1. Keep these values in `.env`:
   ```text
   APP_ENV=development
   OTP_MODE=demo
   ```
2. Restart the app.
3. Request an OTP on the login or forgot-password page.
4. Copy the 6-digit code printed in the VS Code terminal.
5. The OTP expires after 5 minutes and has a 60-second resend cooldown.

Demo OTPs are blocked automatically when `APP_ENV=production`. Indian users may enter 10 digits; the app stores the number as `+91...`.

## 7. Backups

Create a timestamped JSON backup from the project folder:

```powershell
flask --app app backup-db --output backups
```

Store backups outside the project folder and test restoration periodically.

## 8. Testing

Run focused tests from the project folder:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## 9. Production-style startup on Windows

For HTTPS production, set `SESSION_COOKIE_SECURE=1` and put the app behind a TLS-enabled reverse proxy.
Start the Waitress server with:

```powershell
.\.venv\Scripts\python.exe -m waitress --host 127.0.0.1 --port 5000 app:app
```

Waitress is for a single Windows host; use a managed host or reverse proxy for public internet deployment.

## 10. Project layout
```
app.py            routes, matching, auth, recovery, swap logic, CLI commands
schema.sql        MySQL tables and audit events
templates/        HTML pages (Jinja)
static/styles.css shared modern styling
tests/            focused Python unit tests
.env.example      copy to .env
```
