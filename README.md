# RailStore

A responsive product download platform built with **Flask**, **MySQL (PyMySQL)**, **HTML**, **CSS**, and **vanilla JavaScript**, ready to deploy on [Railway](https://railway.com/).

## Features
- **3 Roles**: Admin, Vendor, and User with server-side role enforcement on every route.
- **Unified Login & Role-Specific Registration**: Admins sign in by username; Vendors and Users sign in by email.
- **Vendor Dashboard**: Add/edit/delete own products, upload sanitized images, validate `github.com` links, manage Early Access user grants (displaying only user name & email), view product feedback, and message Admin.
- **User Dashboard**: Search & download Public products and granted Early Access products (with an Early Access badge). Server-enforced access checks before revealing/redirecting GitHub links. Send feedback to Admin or accessible product vendors.
- **Admin Dashboard**: View platform totals, manage/edit/block/delete users & vendors, edit/delete any product, manage early access grants, reply to/delete feedback, and change the Admin password persistently across redeploys.
- **Auto-Release**: Early Access products automatically transition to `Public` on their configured release date.

## Local Setup
1. Create a MySQL database (e.g., `railstore`). Optionally run `schema.sql` manually, or let the app create all tables automatically at startup.
2. Create and activate a virtual environment:
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .venv\Scripts\Activate.ps1
   # macOS/Linux:
   source .venv/bin/activate
   ```
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
4. Copy `.env.example` to `.env` and fill in your local MySQL credentials and `SECRET_KEY`.
5. Run locally:
   ```bash
   python app.py
   ```
   Open `http://127.0.0.1:5000` in your browser. Default seeded Admin username: `Ragul` / password: `Ragul3512` (or whatever `ADMIN_USERNAME` and `ADMIN_PASSWORD` are set to).

## Deploy on Railway
1. Push this folder to a GitHub repository.
2. On [https://railway.com/](https://railway.com/), create a **New Project** -> **Deploy from GitHub repo** and select your repository.
3. Add a **MySQL** service in the same Railway project (`+ New` -> `Database` -> `Add MySQL`).
4. Click your Flask web service -> **+ New** (or **Settings** -> **Volumes**) -> attach a **Volume** mounted at `/data` (Railway automatically sets `RAILWAY_VOLUME_MOUNT_PATH=/data`).
5. In your Flask service **Variables** tab, add:
   - Reference variables from your MySQL service:
     - `MYSQLHOST=${{MySQL.MYSQLHOST}}`
     - `MYSQLPORT=${{MySQL.MYSQLPORT}}`
     - `MYSQLUSER=${{MySQL.MYSQLUSER}}`
     - `MYSQLPASSWORD=${{MySQL.MYSQLPASSWORD}}`
     - `MYSQLDATABASE=${{MySQL.MYSQLDATABASE}}`
   - Application variables:
     - `SECRET_KEY=<generate-a-long-random-64-char-string>`
     - `ADMIN_USERNAME=Ragul`
     - `ADMIN_PASSWORD=Ragul3512`
     - `PRODUCTION=true`
6. Deploy (Railway automatically detects `Procfile` and runs `gunicorn app:app --bind 0.0.0.0:$PORT ...`).
7. Go to **Settings** -> **Networking** -> **Generate Domain** and verify `/health` returns `{"status": "ok", "database": "connected"}`.
