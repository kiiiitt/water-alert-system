# water-alert-system

Local water pipe status demo.

## Run

Install the app dependency:

```powershell
python -m pip install -r requirements.txt
```

Set admin credentials in the current PowerShell session:

```powershell
$env:ADMIN_USERNAME = Read-Host "Admin username"
$securePassword = Read-Host "Admin password" -AsSecureString
$env:ADMIN_PASSWORD = [System.Net.NetworkCredential]::new("", $securePassword).Password

$env:ADMIN_USERNAME = Read-Host "Admin username" ;  
$securePassword = Read-Host "Admin password" -AsSecureString ;  
$env:ADMIN_PASSWORD = [System.Net.NetworkCredential]::new("", $securePassword).Password 

```

### Email testing

Email mode defaults to `print`, which writes notifications to the terminal and
does not send email. No sender credentials are needed in this mode.

To send real email, use a Gmail sender account with 2-Step Verification enabled
and create a Gmail App Password. Use the App Password, not the account's normal
sign-in password. In the same PowerShell session where you set the admin
credentials, set the sender values before starting the app:

```powershell
$env:EMAIL_MODE = "send"
$env:GMAIL_ADDRESS = Read-Host "Sender Gmail address"
$secureAppPassword = Read-Host "Gmail App Password" -AsSecureString
$env:GMAIL_APP_PASSWORD = [System.Net.NetworkCredential]::new("", $secureAppPassword).Password

$env:EMAIL_MODE = "send" ;
$env:GMAIL_ADDRESS = Read-Host "Sender Gmail address" ;
$secureAppPassword = Read-Host "Gmail App Password" -AsSecureString ;
$env:GMAIL_APP_PASSWORD = [System.Net.NetworkCredential]::new("", $secureAppPassword).Password
python app.py
```

For print-only testing, leave `EMAIL_MODE` unset (or set it to `print`) and run:

```powershell
python app.py
```

These environment variables last only for the current PowerShell session. Set
them again in a new terminal. Never put the sender address's App Password in
source files or commit it to Git.

Open <http://127.0.0.1:5000>. The app creates `water-alert-system.db` and seeds
it from `seed.json` only when the pipes table is empty. The admin session key
is generated for the local process unless `SECRET_KEY` is set in the environment.
Status changes queue notifications; the email mode above controls whether they
are printed or sent.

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