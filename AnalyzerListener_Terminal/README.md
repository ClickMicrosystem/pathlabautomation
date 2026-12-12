# Analyzer Listener Terminal

A lightweight, standalone TCP receiver for live ASTM analyzer traffic. It
displays received frames and records in the console, and sends ASTM `ACK`
responses for `ENQ` and complete frames.

It does not start the PathLab application, require its license, decode or
submit results, write to a database, or save packet contents to disk. Packets
can contain patient information, so use this only on an authorized computer
and avoid sharing terminal output or screenshots.

## Requirements

- Windows with Python 3.10 or later available as `python` in PowerShell.
- The analyzer must be configured to connect to this computer's LAN IP and
  TCP port 5000 (or the port selected below).
- Allow inbound TCP traffic on the selected port in Windows Firewall if
  required by the network. The receiver does not change firewall settings.

## Run

Open PowerShell in this folder and run:

```powershell
python .\receive_packets.py
```

You can also double-click `run_receiver.cmd` to start it.

By default, the receiver listens on all network interfaces at TCP port 5000.
Keep the terminal open while testing; incoming ASTM frames and records appear
as they arrive. Press `Ctrl+C` to stop.

To select another port:

```powershell
python .\receive_packets.py --port 5001
```

To listen only for connections from this computer:

```powershell
python .\receive_packets.py --host 127.0.0.1
```

The receiver handles one analyzer connection at a time. After the analyzer
disconnects, it waits for another connection.

## Troubleshooting

- **Address already in use**: stop the PathLab service or other process using
  the selected port, or run the receiver on a different port and configure the
  analyzer to use that port.
- **No connection appears**: verify the analyzer's destination IP/port, that
  both computers can reach each other on the network, and that Windows Firewall
  permits inbound TCP traffic on the selected port.
- **No ACK or analyzer retries**: confirm the analyzer is using ASTM over TCP
  and that this receiver is the process listening on the configured port.
