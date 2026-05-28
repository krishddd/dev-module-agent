# Gmail & Google Sheets authentication

This project uses **OAuth 2.0** with a local callback. One `token.json` is used for **both** Gmail (`gmail.send`, `gmail.readonly`) and **Sheets** (`spreadsheets`).

## 1. Google Cloud project

1. Open [Google Cloud Console](https://console.cloud.google.com/) and select or create a project.
2. **APIs & Services → Library** — enable:
   - **Gmail API**
   - **Google Sheets API**

## 2. OAuth consent screen

1. **APIs & Services → OAuth consent screen**.
2. Choose **External** (or **Internal** if Workspace-only).
3. Add app name, support email, developer contact.
4. On **Scopes**, add (or rely on the auth script to request):
   - `https://www.googleapis.com/auth/gmail.send`
   - `https://www.googleapis.com/auth/gmail.readonly`
   - `https://www.googleapis.com/auth/spreadsheets`
5. Add **Test users** (your Google account) while the app is in *Testing*.

## 3. OAuth client credentials

1. **APIs & Services → Credentials → Create credentials → OAuth client ID**.
2. Application type: **Web application** (recommended for this repo’s flow).
3. **Authorized redirect URIs** — add exactly:
   - `http://localhost:8090`
4. Create and **download JSON**. Save it as **`credentials.json`** in the project root (same folder as `auth_google.py`), or set `CREDENTIALS_PATH` in `.env`.

> The script `auth_google.py` reads both **Web** and **Desktop** client JSON; the redirect above must match what is registered in Cloud Console.

## 4. Environment (`.env`)

Optional overrides (defaults exist in `config/settings.py`):

```env
SENDER_EMAIL=you@gmail.com
SPREADSHEET_ID=your_google_sheet_id
TOKEN_PATH=./token.json
CREDENTIALS_PATH=./credentials.json
ALERT_RECIPIENTS=colleague@example.com
```

- **Spreadsheet ID** is in the URL: `https://docs.google.com/spreadsheets/d/SPREADSHEET_ID/edit`
- The signing-in Google account must have **edit access** to that spreadsheet.

## 5. Install dependencies

```bash
pip install -r requirements.txt
```

## 6. Run the auth script

From the project root:

```bash
python auth_google.py
```

1. A browser opens to Google’s consent screen.
2. Sign in with the account that should send mail / own the sheet (typically matches `SENDER_EMAIL`).
3. Approve the requested scopes.
4. The script listens on **http://localhost:8090** for the redirect, then writes **`token.json`**.
5. It runs quick **Gmail** and **Sheets** API checks.

## 7. Verify from the app

If the API server exposes delivery health:

```http
GET /api/delivery/health
```

Or instantiate `EmailSender` / `SheetsExporter` in a short Python snippet after `token.json` exists.

## Troubleshooting

| Issue | What to do |
|-------|------------|
| `redirect_uri_mismatch` | Add `http://localhost:8090` under **Authorized redirect URIs** for this OAuth client (Web type). |
| `access_denied` / app blocked | Add your account as a **Test user** on the consent screen, or publish the app (verification may be required for sensitive scopes). |
| `credentials.json not found` | Place the downloaded JSON at `CREDENTIALS_PATH` or project root as `credentials.json`. |
| Sheets test fails | Share the spreadsheet with the Google account you used to sign in; check `SPREADSHEET_ID`. |
| Token expired later | `EmailSender` / `SheetsExporter` refresh using the **refresh_token** in `token.json` if present; re-run `auth_google.py` if refresh fails. |

## Security

- Do **not** commit `credentials.json` or `token.json` (keep them in `.gitignore`).
- Rotate credentials if they leak.
