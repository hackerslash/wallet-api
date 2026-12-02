import argparse

from .api import make_server
from .service import Wallet


def main():
    parser = argparse.ArgumentParser(description="Run the SQLite wallet API.")
    parser.add_argument("--db", default="wallet.db", help="SQLite database file")
    parser.add_argument("--port", default=8000, type=int, help="HTTP port")
    args = parser.parse_args()

    with make_server(Wallet(args.db), "127.0.0.1", args.port) as server:
        print(f"Wallet API listening on http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
