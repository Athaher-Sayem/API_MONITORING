import pytest

from apimon.monitor.ssrf import SSRFError, is_blocked_ip, validate_and_pin


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "127.10.20.30",
        "10.0.0.5",
        "172.16.5.4",
        "192.168.1.10",
        "169.254.169.254",
        "0.0.0.0",
        "100.64.0.1",
        "224.0.0.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
    ],
)
def test_private_loopback_linklocal_and_metadata_addresses_are_blocked(ip):
    assert is_blocked_ip(ip) is True


@pytest.mark.parametrize("ip", ["93.184.216.34", "1.1.1.1", "2606:4700:4700::1111"])
def test_public_addresses_are_allowed(ip):
    assert is_blocked_ip(ip) is False


def test_allowlist_overrides_block_for_internal_monitoring():
    assert is_blocked_ip("10.1.2.3", allowlist=["10.0.0.0/8"]) is False
    assert is_blocked_ip("192.168.1.5", allowlist=["10.0.0.0/8"]) is True


@pytest.mark.asyncio
async def test_url_schemes_and_missing_host_are_rejected():
    for url in ("file:///etc/passwd", "gopher://127.0.0.1:70/_x", "ftp://example.com/x", "http:///nohost"):
        with pytest.raises(SSRFError):
            await validate_and_pin(url)


@pytest.mark.asyncio
async def test_dns_resolution_is_validated_and_pinned():
    async def evil_resolver(host, port):
        return ["127.0.0.1"]

    with pytest.raises(SSRFError):
        await validate_and_pin("http://rebind.test/admin", resolver=evil_resolver)

    async def public_resolver(host, port):
        return ["93.184.216.34"]

    pinned = await validate_and_pin("https://api.example.com/v1/users?limit=5", resolver=public_resolver)
    assert pinned.pinned_url == "https://93.184.216.34/v1/users?limit=5"
    assert pinned.host_header == "api.example.com"
    assert pinned.sni_hostname == "api.example.com"
    assert pinned.dns_ms >= 0


@pytest.mark.asyncio
async def test_redirect_style_private_url_is_blocked_even_with_allowlist_for_other_range():
    with pytest.raises(SSRFError):
        await validate_and_pin("http://169.254.169.254/latest/meta-data/", allowlist=["127.0.0.0/8"])


@pytest.mark.asyncio
async def test_ipv6_pinned_url_and_host_header():
    pinned = await validate_and_pin("http://[::1]:8080/health", allowlist=["::1/128"])
    assert pinned.pinned_url == "http://[::1]:8080/health"
    assert pinned.host_header == "[::1]:8080"
