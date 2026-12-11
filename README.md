# ParkSlot

ParkSlot is a Python desktop parking management application built with Tkinter and
CustomTkinter. The user, owner, and administrator portals share services and JSON
collections stored in `data\`. The `parkslot.db` and `schema.sql` files are legacy
SQLite artifacts; the current launchers do not read or write them.

## Requirements

- Python 3.10 or later
- Packages listed in `requirements.txt`
- Windows is supported; the JSON transaction layer also uses `fcntl` locks on
  platforms that provide it

Install dependencies from the project directory:

```powershell
python -m pip install -r requirements.txt
```

## Run

Launch the role selector:

```powershell
python main.py
```

Or launch a portal directly:

```powershell
python run_user.py
python run_owner.py
python run_admin.py
```

## Development accounts

For a fresh data directory, ParkSlot creates these demonstration accounts:

| Role | Username | Password |
| --- | --- | --- |
| Admin | `admin` | `Admin@123` |
| Owner | `owner1` | `Owner@123` |
| User | `indrajith` | `User@123` |

Change demonstration credentials before deploying the application. New owner
registrations and facilities remain unavailable to users until approved by an
administrator. Existing facilities without an approval field are treated as
approved for backward compatibility.

## Storage and booking safety

JSON records are written atomically, backed up, and protected by a process-wide
file lock and an in-process lock. Booking creation, cancellation, extension,
check-in, and check-out use locked transactions and reject overlapping time
windows. Use a local disk for the shared `data\` directory; network shares with
unsupported advisory-lock semantics are not suitable for concurrent operation.
This file-backed design is intended for a local desktop deployment, not a
multi-server production service.

## Optional integrations

- Configure SMTP settings in Admin Settings to send email notifications. In-app
  notifications work without SMTP.
- Webcam QR scanning requires a working camera and `opencv-python`. QR image
  upload does not require a webcam.
- QR ticket images and PDF receipts are generated locally; no external API key
  or payment provider is configured.

## QR entry and exit workflow

After confirming a booking, open **My QR Codes** in the User portal. The ticket
uses the same opaque token for its full active period and refreshes entry/exit
status automatically while the page is open. The QR image contains only the
token, not the user's vehicle or contact details.
Pre-upgrade tickets are rotated to a new opaque token when refreshed or first
scanned; if an older printed ticket is rejected, reopen **My QR Codes** and use
the current ticket.

In the Owner portal, open **QR Gate Scanner**, choose **Entry Scan** or **Exit
Scan**, then scan with a webcam, upload a QR image, or use the explicit manual
booking-ID verification buttons. Entry checks the booking's allowed arrival
window and facility ownership. Exit is accepted only after entry, calculates
the final fee, records payment, and generates a PDF receipt. Completed,
cancelled, and expired tickets are inactive; a checked-in vehicle is never
automatically checked out when its scheduled time ends.

The scanner also shows active vehicles, today's check-ins/check-outs, and the
current owner's verification history. User status polls every four seconds
while **My QR Codes** is open. QR webcam and image decoding use the packages
already listed in `requirements.txt`; camera permission and a connected camera
are required for live webcam scanning.

## Tests

Run the focused storage and booking tests:

```powershell
python -m unittest tests.test_parking_service -v
```

The concurrency tests exercise overlapping booking attempts in both threads and
separate processes and competing QR scans using temporary JSON data, without
modifying `data\`.
