# Developer Guide (early)

## Setup and tests

```
cd desktop
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q
```

## Try it on two real machines (same Wi-Fi, no internet needed)

Replace names and addresses. Machine A:

```
python -m netbridge.cli --data-dir ~/.nb --name A pair-listen
```
It prints `PAIRING_PORT <port>` and later a 6-digit code. Machine B:

```
python -m netbridge.cli --data-dir ~/.nb --name B pair <A-ip> <port>
```
Compare the two codes; type `y` on both if equal. Then on A: `... listen` (prints `LISTENING <port>`), and on B:
`... ping <A-ip> <port> <A-device-id>` (get the id from `... id` on A, or `... devices` on B).
`... discover --duration 5` shows devices found by UDP broadcast. Allow the ports through the firewall if needed.

## Sending files (CLI)

On the receiving machine (prints `LISTENING <port>`; each offer asks `y/N` unless `--auto-accept`):

```
python -m netbridge.cli --data-dir ~/.nb --name A listen --download-dir ~/NetBridge
```
On the sending machine:

```
python -m netbridge.cli --data-dir ~/.nb --name B send <A-ip> <port> <A-device-id> file1 file2
```
The receiver needs the `files` permission for the sender (on by default after pairing; `perm ID files off` refuses).
Files land in the download folder under a sanitized name and are never overwritten (`name (1).ext`).
Partial data lives in `<download-dir>/.netbridge-partial` and is removed on failure or cancel.

## Managing paired devices (CLI)

Use the full id or any prefix of 6+ characters.

```
... devices
... rename ID "Kitchen PC"        # local alias only
... block ID / unblock ID / remove ID
... perm ID                         # show permissions
... perm ID clipboard on            # files, clipboard, info, notifications
... history ID
```
Data is stored in `<data-dir>/netbridge.db` (see DATABASE_SCHEMA.md). Permissions are stored now; features will enforce them as they are added (file transfer, clipboard, device info).

## Layout

See ARCHITECTURE.md. Tests live in `desktop/tests`; each module has its own test file.
