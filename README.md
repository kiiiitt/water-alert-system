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

The map is the main view for the public. The pipe status cards only show for
admins, or when the map can't load. A summary above the map counts the zones
with no water, low pressure, or a scheduled shutdown.

Each pipe is colored by its effective status, so a zone under a closed
barangay pipe shows as closed too:

- teal: open, full water
- red: closed
- orange dotted: under repair
- blue dashed: awaiting leak test
- amber dashed: partially open or reduced pressure

Valve markers use the same color as their pipe. A "!" badge on a valve means a
shutdown is scheduled on that pipe or one above it, and the details panel shows
when it starts and ends.

Click a pipe or valve, or pick one from "Find a pipe", to open the details
panel. It shows the status, reason, times, and what is causing an outage, and
has buttons for pipe history and zone notifications. On phones it opens as a
bottom sheet, and Escape closes it. Admins also get a "Show on map" button on
each card. On touch screens, one finger scrolls the page and two fingers move
the map. The map refreshes every 5 seconds like the rest of the page.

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

## Admin status updates

The status menu lists all six statuses; the server rejects invalid transitions.
All five fields stay visible, and fields that do not apply to the selected state
are disabled with an explanation.
Scheduled shutdowns need a reason, expected end time, and planned start; closed
pipes need a reason and may include an expected return time; repairs and leak tests
need an estimated completion or test time; partial openings need valve turns.
Date and time are entered with the browser's local date/time picker.