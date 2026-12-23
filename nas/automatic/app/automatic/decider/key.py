"""The owner enters the key to their AI:

    docker exec -it magnet-automatic python -m automatic.decider.key https://ai.example.com

It is asked for, or read from a pipe, never taken from the command, and never shown."""
import getpass
import os
import sys

from .connect import KeyFile, normal_address


def main(argv):
    if len(argv) != 1:
        print("usage: python -m automatic.decider.key <address>   (the key is asked for)", file=sys.stderr)
        return 2
    data = os.environ.get("DATA_DIR", "/data")
    try:
        address = normal_address(argv[0])
        if os.stat(os.path.join(data, "automatic.db")).st_uid != os.geteuid():
            print("Run this without -u: the service couldn't read the key.", file=sys.stderr)
            return 1
        key = getpass.getpass(f"Key for {address}: ") if sys.stdin.isatty() else sys.stdin.readline()
        KeyFile(data).save(address, key)
    except FileNotFoundError:
        print("The service has no database here: nothing saved.", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Not saved: {e}.", file=sys.stderr)
        return 1
    print(f"Saved. This key goes to {address} and nowhere else.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
