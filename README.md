# FlowState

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

For links in alert emails to use a public address (for example, an ngrok URL),
set `BASE_URL` in the same PowerShell session before starting the app:

```powershell
$env:BASE_URL = "https://your-public-address"
python app.py
```

Replace the example with the exact HTTPS address. If `BASE_URL` is unset, email
confirmation and unsubscribe links use `http://localhost:5000`. This setting
only changes links generated in emails; it does not change how the app is hosted
or prevent local access.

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

- royal blue: open, full water
- red: closed
- orange dotted: under repair
- cyan dashed: awaiting leak test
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

Set `DEV_MODE=on` before starting the app, then log in as admin and use the
**Coordinate picker** under the map. This developer tool is hidden from public
and normal admin views.

```powershell
$env:DEV_MODE = "on"
python app.py
```

Click **Pick coordinates**, then click along a street:
one point gives a value for `valve_coordinates`, two or more give a
`coordinates` route. Copy it into the matching pipe in `seed.json` and restart
the app.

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

To receive alerts, choose **Notify me**, select a barangay and zone, and enter
an email address. A confirmation link is emailed to that address; alerts start
only after you open the link and select **Confirm email**. The link works once
and expires after 24 hours. Alerts are for that zone and include relevant
water-status changes and scheduled shutdowns. Use the unsubscribe link in an
alert to stop receiving them. If you need another confirmation email, wait one
minute and submit the request again; the newer link replaces the older one.

Different people can subscribe to the same zone, and one address can subscribe
to different zones. This browser keeps one subscription per zone. To change
that subscription's address, open the zone and choose **Change email**. The new
address receives a confirmation link; alerts keep going to the old address
until the new one is confirmed. An expired or unused link leaves the old
address unchanged. Unsubscribing cancels any pending confirmation link.

Existing subscribers in databases created before email verification stay
active; the database is upgraded automatically.

### Admin view

Choose **Admin login** and sign in with the `ADMIN_USERNAME` and
`ADMIN_PASSWORD` configured before launch. Admins see a status form on each pipe
and a **Clear history** control beside the Pipe status heading. Clear history
requires an admin session and asks for confirmation before deleting all history
entries. Select a status, fill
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
| Partially open - reduced pressure | Reduced service; enter valve turns: 1-10 low pressure, 11-20 medium pressure, 21-29 near normal. At 30 turns the pipe becomes fully open. |

Date and time fields use your browser's local time.
