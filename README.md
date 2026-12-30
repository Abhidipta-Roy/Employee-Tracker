# Employee Tracker

**Face-recognition attendance for offices: one webcam, one click.**
Marks entry and exit automatically, handles night shifts, and keeps one day-wise record across several computers and branches. It runs on an ordinary laptop with no cloud service and no paid API.

![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?logo=python&logoColor=white)
![SQLite](https://img.shields.io/badge/Database-SQLite-003B57?logo=sqlite&logoColor=white)
![face-api.js](https://img.shields.io/badge/Face%20recognition-face--api.js-0f6e63)
![License](https://img.shields.io/badge/License-MIT-green)

<p align="center">
  <img src="docs/screenshots/records.png" alt="Day-wise attendance records with branches, night shift and missing exit" width="880">
</p>

<sub>Screenshots use sample data with fictional employees.</sub>

---

## Why this project

Paper registers and shared logins are easy to fake and slow to total up. Employee Tracker replaces them with something a non-technical office can run: employees register once with their face, then stand in front of the webcam and click. The admin gets every entry and exit, hours inside, absentees and an Excel-ready download.

Face recognition runs **inside the browser**, so no face image has to be sent to any outside service. The server only stores numbers and records.

## Features

**Attendance**
- One-click attendance with automatic **entry / exit** toggling
- **Live check:** the person must turn their head left or right (chosen at random) so a held-up photo is refused
- **Night shifts:** an exit within 16 hours of an entry closes that shift, even after midnight, and counts under the day it started
- Double-click guard (a second click within 60 seconds is ignored)
- A proof photo is saved with every entry and exit

**Admin**
- Register employees with 3 face captures (or an uploaded photo); duplicate faces and IDs are rejected
- Day-wise records: first entry, last exit, hours inside, status (*Left*, *Inside*, *Absent*, *Exit missing*)
- Filter by date range, employee and branch; download as Excel-compatible CSV
- Click any time to see the photo taken; add or delete a record to fix mistakes
- Deactivate employees who leave (their history stays)

**Several computers and branches**
- Add branches (for example Kolkata, Bangalore, Chennai, Delhi); each gets a secret setup code
- Branch computers can **only mark attendance**: no records, employees or photos are reachable from them
- Every record shows the branch; an entry at one computer and the exit at another form one record

## How it works

```mermaid
flowchart LR
  A[Click Mark attendance] --> B[Capture face]
  B --> C[Random head-turn check]
  C --> D[Capture face again<br/>same person?]
  D --> E[Server matches the 128-number<br/>face signature]
  E --> F{Last record is an entry<br/>less than 16 h old?}
  F -- yes --> G[Save EXIT]
  F -- no --> H[Save ENTRY]
```

1. In the browser, **face-api.js** finds the face, locates 68 landmarks and turns the face into a **128-number signature**.
2. The signature is compared with each employee's stored signatures by Euclidean distance. A match must be within 0.50 **and** clearly better than the second-best person (margin 0.05).
3. The server saves an entry or exit with the time, the branch and the photo in SQLite.

## Tech stack

| Layer | Technology |
|---|---|
| Front end | HTML5, CSS3, vanilla JavaScript, Canvas and MediaDevices (webcam) APIs |
| Face recognition | [`@vladmandic/face-api`](https://github.com/vladmandic/face-api) on TensorFlow.js: SSD MobileNet V1, 68-point landmarks, face-recognition network |
| Back end | Python 3 standard library only (`http.server`, `sqlite3`, `hashlib`, `csv`); no pip packages |
| Database | SQLite (one file, created automatically) |
| Security | PBKDF2-SHA256 PIN hashing, HttpOnly session cookie, lock-out after wrong attempts |

## Quick start

**Needs:** a computer with a webcam, [Python 3.8+](https://www.python.org/downloads/) and Chrome or Edge. No internet is needed after download.

```bash
git clone https://github.com/Abhidipta-Roy/Employee-Tracker.git
cd Employee-Tracker
python server.py          # Windows: double-click start-windows.bat
```

Open **http://localhost:8000** and allow the camera.

1. Click **Register**, create the admin PIN, and add each employee (ID, name, department, 3 face captures).
2. Click **Lock admin**.
3. Employees now use the **Attendance** screen: stand facing the camera, click **Mark attendance**, turn the head as asked, then look straight.

All data is saved in the `data/` folder (created on first run). **Back it up regularly and never commit it.**

## Deployment options

| Situation | How | Guide |
|---|---|---|
| One laptop | `python server.py` | this README |
| Several computers in the **same office**, no internet needed | `start-office-network-windows.bat`; other computers open the printed address and are set up with a branch code | [OFFICE-NETWORK.txt](OFFICE-NETWORK.txt) |
| Offices in **different cities** | The main computer's attendance-only port is shared through a tunnel such as Tailscale or Cloudflare Tunnel | [BRANCH-SETUP.txt](BRANCH-SETUP.txt) |

The server listens on two ports: **8000** is the admin site (reachable only from the main computer itself) and **8001** is the attendance-only site that other computers use.

## Configuration

Set as environment variables before starting:

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8000` | Admin site port |
| `KIOSK_PORT` | `8001` | Attendance-only port (`0` = off) |
| `KIOSK_BIND` | `127.0.0.1` | `0.0.0.0` lets other computers on the office network connect |
| `REPEAT_GAP` | `60` | Seconds in which a second click is ignored |
| `SHIFT_MAX_HOURS` | `16` | An exit within this many hours of an entry closes the shift |
| `TRACKER_DATA` | `./data` | Where the database and photos are stored |

## Project structure

```
employee-tracker/
├── server.py                  # back end: web server, SQLite, attendance rules, reports, branches, security
├── static/
│   ├── index.html             # screens: Attendance, Register, Records, Employees, Branches
│   ├── app.js                 # camera, face reading, live check, screens
│   ├── style.css
│   ├── face-api.js            # face-recognition library (MIT, see face-api.LICENSE)
│   └── models/                # SSD MobileNet, 68-point landmark and recognition models
├── start-*.bat / start-*.sh   # one-click start files
├── OFFICE-NETWORK.txt         # guide: second computer in the same office
├── BRANCH-SETUP.txt           # guide: offices in different cities
└── docs/                      # full documentation and screenshots
```

Tables: `employees`, `punches` (every entry and exit), `branches`, `settings`.
Full details (API, database design, security design) are in [`docs/Employee-Tracker-Documentation.txt`](docs/Employee-Tracker-Documentation.txt).

## Security notes

- The admin site is bound to the computer itself and checks the host name; other computers cannot open it.
- The attendance-only port refuses every admin request (records, photos, registration, login).
- Branch setup codes are 16 random characters and only their hash is stored.
- The admin PIN is stored as PBKDF2-SHA256 (200,000 rounds); 5 wrong PINs lock login for 5 minutes.
- CSV export neutralises spreadsheet formulas; names are rendered as plain text.

## Privacy

Face signatures and photos are **biometric personal data**. Before using this with real employees, tell them what is stored and why, get their consent, protect the computer (Windows login, disk encryption) and keep backups somewhere private. Data protection law may apply to you; this is not legal advice.

## Limitations

- The live check stops printed photos but **not** a video of a colleague played on a phone, or a 3D mask. Keep the computer where staff can see it and review the proof photos.
- There is no weekend, holiday, leave, late-coming or overtime logic: everyone shows *Absent* on days off.
- The main computer must stay on; branches cannot mark attendance while it is off.
- One shared admin PIN; the database and photos are not encrypted on disk; office-network mode uses plain HTTP.
- Employees cannot be edited or fully deleted from the screens (deactivate and re-register instead).

## Testing status

Tested with a simulated webcam and sample faces: registration, duplicate rejection, entry/exit, double-click guard, night shifts, the live-check logic, branch codes, the attendance-only port, and two computers sharing one record. **Not yet tested:** many real faces and lighting conditions, real head turns by many people, Windows with Python 3.10 specifically, and tunnel connections between cities. Try it with a few colleagues before relying on it.

## Roadmap

- Working-hours rules: holidays, weekends, leave, late and overtime, monthly summaries
- Stronger anti-spoofing (trained liveness model)
- Separate admin accounts with an audit log
- Offline queue for branch computers
- Edit / delete employees, `.xlsx` reports

## Credits and licence

Released under the [MIT License](LICENSE).
Face recognition uses [`@vladmandic/face-api`](https://github.com/vladmandic/face-api) (MIT, see [`static/face-api.LICENSE`](static/face-api.LICENSE)) and the model files shipped with it.

Built by **Abhidipta Roy**, **Anish Bhuin**, **Serma Hansda**.
