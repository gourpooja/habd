HABD COLLATOR
One PC polls every location, stores the data locally, and serves a dashboard.

SETUP (Windows)
1. Install Python 3.10 or newer from python.org (tick "Add python.exe to PATH"). No other packages needed.
2. Unzip to a folder, e.g. D:\habd
3. Edit config.json in Notepad: put in username and password, and add locations.
4. Double-click start.bat, then open http://127.0.0.1:8080

ADD LOCATIONS  (no restart needed)
  "locations": [
    { "code": "WFD", "name": "Whitefield", "url": "https://iqnetsystems.com/HAHW/WFD/" },
    { "code": "XXX", "name": "Next one",   "url": "https://iqnetsystems.com/HAHW/XXX/" }
  ]
Put a comma between entries. A location with its own login can carry "username" and "password".
"enabled": false pauses one.

EQUIPMENT STATUS
Open the "HABD Box Status" page in your browser, copy the file name from the address bar
(the part after /WFD/) into "status_page". It applies to all locations.

ALARM LIMITS  ("limits" in config.json)
temp_warning / temp_critical : box temperature, C
lr_diff                      : left-right difference on one axle, C
side_diff                    : rise over the coolest box on the same side, C
The values shipped are PLACEHOLDERS. Replace them with the limits your division follows.

VIEW FROM OTHER OFFICE PCs
Set "host" to "0.0.0.0", restart, allow Python in Windows Firewall (private network only),
and open http://<this PC's IP>:8080. The dashboard has no login of its own.

RUN ALWAYS
Task Scheduler > Create Task > At log on > Start a program: start.bat. Set the PC not to sleep.

BACKUP / DATA
Everything is in habd.db (SQLite). Stop the program, then copy it.
config.json holds the password in plain text: keep the folder restricted and do not share it.

LOAD A SAVED PAGE
  python app.py --import page.html --site WFD

LIMITS OF THIS VERSION
- Only the "Current Train" is read. Trains that pass while the PC or link is down are not recovered.
- "Possibly missed" is inferred from gaps in the train count.
- If the vendor changes the page layout, edit portal.py.
