"""A declaration or mock endpoint must not mask an actual address in the same record."""

from tools.check_release_privacy import TAILNET_FIXTURE, TAILNET_V6_NETWORK, categories


def test_public_prefix_does_not_permit_hosts_or_other_prefix_lengths():
    network = TAILNET_V6_NETWORK
    assert not list(categories(f'ip_network("{network}")'))
    for host in (network[0], network[1], f"{network[0]}/64", f"{network[1]}/48"):
        assert "tailnet-identifier" in categories(f"{network} [{host}]", fixture=True)


def test_only_exact_synthetic_endpoint_in_fixture_is_accepted():
    host = "gateway.example.ts.net"
    assert not list(categories(f"{host} {TAILNET_FIXTURE}", fixture=True))
    assert "tailnet-identifier" in categories(host, evidence=True)
    assert "private-address" in categories(str(TAILNET_FIXTURE), evidence=True)
    assert "tailnet-identifier" in categories(f"{host} other.{host}", fixture=True)
    assert "private-address" in categories(f"{TAILNET_FIXTURE} {TAILNET_FIXTURE + 1}", fixture=True)


def test_only_literal_standard_network_declarations_are_public():
    declaration = 'ipaddress.ip_network("192.168.0.0/16")'
    assert not list(categories(declaration))
    assert "private-address" in categories(declaration, evidence=True)
    for line in ('192.168.0.0/16', 'ipaddress.ip_network("192.168.0.0/24")', declaration + ' 192.168.0.10'):
        assert "private-address" in categories(line)
