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

## Layout

See ARCHITECTURE.md. Tests live in `desktop/tests`; each module has its own test file.
