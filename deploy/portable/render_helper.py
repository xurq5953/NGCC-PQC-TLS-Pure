"""Reuse the existing bounded network helper with the guest kernel's netem."""

from pathlib import Path


def render(source: str) -> str:
    start = source.index("    readonly MODULE=")
    end = source.index('    [[ ! -L "$STATE" ]]', start)
    # The VM loads its own distro module before the container starts. A real
    # qdisc probe rejects missing kernel support/capabilities, including Docker
    # Desktop configurations which cannot create network namespaces.
    probe = """    probe="ngcc-portable-probe-$$"
    /usr/sbin/ip netns add "$probe" || fail NETWORK_NAMESPACE_UNAVAILABLE
    trap '/usr/sbin/ip netns del "$probe" 2>/dev/null || true' EXIT
    /usr/sbin/ip -n "$probe" link set lo up
    /usr/sbin/ip netns exec "$probe" /usr/sbin/tc qdisc add dev lo root netem delay 1ms || fail NETEM_UNAVAILABLE
    /usr/sbin/ip netns del "$probe"
    trap - EXIT
"""
    return source[:start] + probe + source[end:]


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    args.destination.write_text(render(args.source.read_text()))
