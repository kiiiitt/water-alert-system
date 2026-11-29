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

## Admin status updates

The status menu lists all six statuses; the server rejects invalid transitions.
All five fields stay visible, and fields that do not apply to the selected state
are disabled with an explanation.
Scheduled shutdowns need a reason, expected end time, and planned start; closed
pipes need a reason and may include an expected return time; repairs and leak tests
need an estimated completion or test time; partial openings need valve turns.
Date and time are entered with the browser's local date/time picker.