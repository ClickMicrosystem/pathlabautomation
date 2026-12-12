"""Display incoming ASTM analyzer traffic in a terminal without storing it."""
from __future__ import annotations

import argparse
import socket
import sys
from datetime import datetime

ENQ = 0x05
ACK = b"\x06"
EOT = 0x04
STX = 0x02
ETX = 0x03
ETB = 0x17
LF = 0x0A

CONTROL_NAMES = {
    ENQ: "ENQ",
    ACK[0]: "ACK",
    EOT: "EOT",
    STX: "STX",
    ETX: "ETX",
    ETB: "ETB",
    0x0D: "CR",
    LF: "LF",
}


def _visible_bytes(data: bytes) -> str:
    """Render control characters visibly while leaving ordinary ASCII readable."""
    rendered = []
    for value in data:
        if value in CONTROL_NAMES:
            rendered.append(f"<{CONTROL_NAMES[value]}>")
        elif 32 <= value <= 126:
            rendered.append(chr(value))
        else:
            rendered.append(f"\\x{value:02X}")
    return "".join(rendered)


def _safe_console_text(value: str) -> str:
    return value.encode("ascii", errors="backslashreplace").decode("ascii")


def _display_frame(frame: bytes) -> None:
    print(f"  Frame: {_visible_bytes(frame)}", flush=True)
    terminator_positions = [
        position for position, value in enumerate(frame) if value in (ETX, ETB)
    ]
    if len(frame) >= 3 and terminator_positions:
        terminator = terminator_positions[0]
        record = frame[2:terminator].decode("latin-1", errors="replace")
        print(f"  Record: {_safe_console_text(record)}", flush=True)


def _handle_client(connection: socket.socket, address: tuple[str, int]) -> None:
    print(f"\n[{datetime.now().isoformat(timespec='seconds')}] Analyzer connected: {address[0]}:{address[1]}", flush=True)
    frame = bytearray()

    while True:
        data = connection.recv(4096)
        if not data:
            if frame:
                print("  Incomplete frame on disconnect:", _visible_bytes(bytes(frame)), flush=True)
            print(f"Analyzer disconnected: {address[0]}:{address[1]}", flush=True)
            return

        for value in data:
            if value == ENQ:
                print("  Received <ENQ>; sending <ACK>", flush=True)
                connection.sendall(ACK)
            elif value == EOT:
                print("  Received <EOT>; transmission complete", flush=True)
            elif value == STX:
                if frame:
                    print("  Incomplete frame before next <STX>:", _visible_bytes(bytes(frame)), flush=True)
                frame.clear()
                frame.append(value)
            elif frame:
                frame.append(value)
                if value == LF:
                    _display_frame(bytes(frame))
                    connection.sendall(ACK)
                    print("  Sent <ACK>", flush=True)
                    frame.clear()
            elif value in CONTROL_NAMES:
                print(f"  Received <{CONTROL_NAMES[value]}>", flush=True)
            else:
                print(f"  Received data: {_visible_bytes(bytes([value]))}", flush=True)


def serve(host: str, port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((host, port))
        server.listen(5)
        actual_host, actual_port = server.getsockname()
        print(f"Listening for analyzer connections on {actual_host}:{actual_port}", flush=True)
        print("Press Ctrl+C to stop. Packets are displayed only; nothing is saved.", flush=True)

        while True:
            connection, address = server.accept()
            with connection:
                _handle_client(connection, address)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Receive ASTM analyzer packets and display them in the terminal."
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Local interface to listen on (default: all network interfaces)",
    )
    parser.add_argument("--port", type=int, default=5000, help="TCP port (default: 5000)")
    args = parser.parse_args()

    try:
        serve(args.host, args.port)
    except KeyboardInterrupt:
        print("\nReceiver stopped.", flush=True)
        return 0
    except OSError as exc:
        print(f"Receiver error: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
