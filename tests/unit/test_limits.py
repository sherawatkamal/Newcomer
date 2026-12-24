import pytest

from newcomer.errors import UserError
from newcomer.sandbox.container import fit_memory
from newcomer.sandbox.firewall import firewall_rules

GB = 1024**3


def test_default_memory_fits_inside_what_docker_has() -> None:
    assert fit_memory(None, 4 * GB) == 2662
    assert fit_memory(None, 32 * GB) == 4096
    assert fit_memory(1000, 4 * GB) == 1000
    with pytest.raises(UserError, match="more than the 4096 MB Docker has"):
        fit_memory(5000, 4 * GB)


def test_firewall_allows_only_dns_on_private_name_servers() -> None:
    rules = firewall_rules("# comment\nnameserver 192.168.65.7\nnameserver fd00::1\nsearch lan\n")
    assert "ip daddr 192.168.65.7 meta l4proto { tcp, udp } th dport 53 accept" in rules
    assert "ip6 daddr fd00::1 meta" in rules
    assert rules.index("dport 53") < rules.index("192.168.0.0/16")
    with pytest.raises(ValueError):
        firewall_rules("nameserver 1.1.1.1;drop")
