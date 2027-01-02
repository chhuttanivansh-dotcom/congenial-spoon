# GHS Hostel Room Exchange - Deployment Guide

## 1. Hosting choice

This project uses MySQL. Render's free PostgreSQL database is not compatible with the current MySQL code.
Use one of these:

- External MySQL from a paid managed provider
- Railway MySQL
- A VPS with MySQL
- A local MySQL server only for same-Wi-Fi testing

## 2. GitHub repository

Repository:

```text
https://github.com/chhuttanivansh-dotcom/congenial-spoon
```

The repository must contain `app.py`, `requirements.txt`, `schema.sql`, `templates/`, `static/`, and `DEPLOY.md`.

## 3. Render Web Service

Create a Render Web Service connected to the GitHub repository.

Build command:

```text
pip install -r requirements.txt
```

Start command:

```text
python -m waitress --host=0.0.0.0 --port=$PORT app:app
```

## 4. Environment variables

Set these values in Render:

```text
DB_HOST=your_mysql_host
DB_PORT=3306
DB_USER=your_mysql_user
DB_PASSWORD=your_mysql_password
DB_NAME=ghs_room_exchange
SECRET_KEY=a_new_long_random_secret
APP_ENV=production
OTP_MODE=demo
SESSION_COOKIE_SECURE=1
FLASK_DEBUG=0
```

Important: `APP_ENV=production` automatically blocks demo OTP, even if `OTP_MODE=demo`. Demo OTP is development-only and prints codes in the terminal. Public production OTP requires a real SMS provider.

## 5. Database initialization

Run the database initialization command once from the hosting shell or local terminal connected to the hosted MySQL database:

```text
flask --app app init-db
```

Create the admin account:

```text
flask --app app create-admin
```

## 6. Security before public launch

- Rotate MySQL password and Flask secret key.
- Never upload `.env`.
- Set `SESSION_COOKIE_SECURE=1` only with HTTPS.
- Use HTTPS in production.
- Replace demo OTP with a real SMS provider before public student OTP login.
- Test database backup and restore.

## 7. Local demo OTP

For local development only:

```text
APP_ENV=development
OTP_MODE=demo
```

Request OTP from the login or forgot-password page. The code prints in the VS Code terminal.
