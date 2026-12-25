import ipaddress
from collections.abc import Sequence

from newcomer.sandbox.docker_cli import docker_ok
from newcomer.sandbox.image import firewall_tag

_PRIVATE_IPV4 = (
    "0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, "
    "192.0.0.0/24, 192.168.0.0/16, 198.18.0.0/15, 224.0.0.0/4, 240.0.0.0/4"
)


async def block_private_networks(container: str, helper: str, labels: Sequence[str]) -> None:
    """Stops a container from reaching this computer and its local network.

    On Docker Desktop, host.docker.internal leads to services that listen only on
    the host's own localhost, such as Ollama. The rules are added by a helper that
    shares the container's network. The container itself lacks the NET_ADMIN
    capability, so the repo's code can't remove them, even as root.

    Call this before any of the repo's code is in the container. If it fails, the caller
    must remove the helper: docker may have created it without starting it.
    """
    resolv_conf = await docker_ok("exec", container, "cat", "/etc/resolv.conf")
    await docker_ok(
        "run", "--rm", "--interactive", "--pull", "never",
        "--network", f"container:{container}",
        "--cap-drop", "ALL", "--cap-add", "NET_ADMIN",
        "--security-opt", "no-new-privileges",
        "--memory", "64m",
        "--name", helper, *(f"--label={label}" for label in labels),
        firewall_tag(),
        "nft", "-f", "-",
        stdin=[firewall_rules(resolv_conf).encode()],
    )  # fmt: skip


def firewall_rules(resolv_conf: str) -> str:
    dns = []
    for line in resolv_conf.splitlines():
        words = line.split()
        if len(words) >= 2 and words[0] == "nameserver":
            address = ipaddress.ip_address(words[1].split("%")[0])
            family = "ip" if address.version == 4 else "ip6"
            dns.append(f"{family} daddr {address} meta l4proto {{ tcp, udp }} th dport 53 accept")
    allow_dns = "\n    ".join(dns)
    return f"""table inet newcomer {{
  chain output {{
    type filter hook output priority 0; policy accept;
    oifname "lo" accept
    {allow_dns}
    ip daddr {{ {_PRIVATE_IPV4} }} reject
    meta nfproto ipv6 reject
  }}
}}
"""
