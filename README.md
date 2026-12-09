# water-alert-system

Local water pipe status demo.

## Run

Install the app dependency:

```powershell
python -m pip install -r requirements.txt
```

Set admin credentials in the current PowerShell session:

```powershell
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

## Map

The map and pipe list refresh every 5 seconds. The summary counts zones without
water, on reduced pressure, and affected by scheduled shutdowns. Click a pipe
or valve for details; use **Show on map** from a pipe card to return to its
location. Map colors show effective service: green for full, red for no water,
orange for repair, dashed blue for leak testing, and dashed yellow for reduced
pressure. A `!` marks a scheduled shutdown; a downstream pipe can show the
effect and cause of a status set on an upstream pipe. Valve markers show that
pipe's own setting.

Leaflet 1.9.4 is included in `static/vendor/leaflet` (BSD-2-Clause license
included), so the pipes still draw offline. The street background is the normal
OpenStreetMap tiles (no API key needed), faded with CSS. The tiles need internet.
Without it the pipes show on a blank background.

### Tracing pipe routes

Log in as admin and use the **Coordinate picker** under the map. Click **Pick
coordinates**, then click along a street: one point gives a value for
`valve_coordinates`, two or more give a `coordinates` route. Copy it into the
matching pipe in `seed.json` and restart the app.

Pipe routes live in `seed.json` as `coordinates` (a list of `[latitude,
longitude]` points) and `valve_coordinates` (one `[latitude, longitude]`
point). This is a theoretical network, not the actual utility pipes. Routes
were traced along real Tibanga and San Miguel streets, then snapped to the
OpenStreetMap road lines. A branch can start anywhere along its parent pipe.
On startup the app copies these coordinates
onto existing pipes, so edits to `seed.json` show up after a restart without
resetting pipe status, history, or subscribers.

## Using the system

### Public view

Open <http://127.0.0.1:5000>. Browse the map, use **Find a pipe**, or scroll to
the pipe list. A pipe's details show its status, effective water level, reason,
time in that status, expected return/end time when set, and the upstream pipe
causing an impact when applicable. Partially open pipes also show their
effective pressure level. Select **View history** to see dated status changes;
filter by date, show more entries, or clear the filter.

To receive alerts, choose **Notify me**, select a barangay and purok, and enter
an email address. Alerts are for that purok and include relevant water-status
changes and scheduled shutdowns. Use the unsubscribe link in an alert to stop
receiving them.

### Admin view

Choose **Admin login** and sign in with the `ADMIN_USERNAME` and
`ADMIN_PASSWORD` configured before launch. Admins see a status form on each pipe
and can also use the coordinate picker described above. Select a status, fill
in the enabled fields, and choose **Save status**. Only valid next steps are
accepted. Status changes update affected downstream pipes, add a history entry,
and queue alerts for subscribers. All five status fields remain visible; fields
that do not apply are disabled with an explanation.

| Status | Meaning and required information |
| --- | --- |
| Open - normal service | Normal/full service. |
| Scheduled shutdown | Planned outage; reason, planned start, and expected end are required. |
| Closed - no water | No service; reason is required and expected return time is optional. |
| Under repair | Repair in progress; estimated completion time is required. |
| Awaiting leak test | Repair is ready for testing; leak-test time is required. |
| Partially open - reduced pressure | Reduced service; enter valve turns: 1-11 low, 12-23 medium, 24-33 near normal. At 34 turns the pipe becomes fully open. |

Date and time fields use your browser's local time.
