# water-alert-system

Local water pipe status demo.

## Run

Install the app dependency:

```powershell
python -m pip install -r requirements.txt
```

Set admin credentials in the current PowerShell session, then start the app:

```powershell
$env:ADMIN_USERNAME = Read-Host "Admin username"
$securePassword = Read-Host "Admin password" -AsSecureString
$env:ADMIN_PASSWORD = [System.Net.NetworkCredential]::new("", $securePassword).Password
python app.py
```

Open <http://127.0.0.1:5000>. The app creates `water-alert-system.db` and seeds it from
`seed.json` only when the pipes table is empty. The admin session key is
generated for the local process unless `SECRET_KEY` is set in the environment.

Slice 2 persists pipe state and the event log. Status changes queue in-memory
notification records; this slice does not send email.

Run the tests with:

```powershell
python -m unittest discover -s tests -t .
```