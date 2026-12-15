"""Run the integration tests with outgoing network access blocked in Python."""

import os
import sys


def block_network() -> list[str]:
    """Record blocked operations even when a client catches the exception."""
    # A dependency of older HA versions otherwise downloads prices at import.
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    blocked = []

    def offline(event, _args):
        if event in {"socket.connect", "socket.sendto", "socket.getaddrinfo"}:
            blocked.append(event)
            raise AssertionError("This check is offline")

    sys.addaudithook(offline)
    return blocked


if __name__ == "__main__":
    blocked = block_network()
    import pytest

    result = pytest.main(["tests", "--tb=short", *sys.argv[1:]])
    print(f"Blocked network attempts: {len(blocked)}")
    sys.exit(1 if blocked else result)
