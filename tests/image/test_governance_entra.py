"""The self-service role grant's Entra client (bebbi_bot_governance/entra.py) with Graph and the token endpoint faked."""

import base64
import datetime
import hashlib
import json

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID

from bebbi_bot_governance import entra

TENANT = "11172f95-a39a-4f7b-9224-c6a11d1e5c24"
CLIENT = "2b5c6d7e-8f90-4a1b-9c2d-3e4f5a6b7c8d"
GROUP = "6a7b8c9d-0e1f-4a2b-8c3d-4e5f6a7b8c9d"
USER = "0f6e2a4c-1b3d-4e5f-8a9b-0c1d2e3f4a5b"


def _key_and_cert(key=None):
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "provisioning-app-registration")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509
        .CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _pem(key, cert, key_format=serialization.PrivateFormat.PKCS8) -> bytes:
    key_pem = key.private_bytes(serialization.Encoding.PEM, key_format, serialization.NoEncryption())
    return key_pem + cert.public_bytes(serialization.Encoding.PEM)


@pytest.fixture(scope="module")
def keypair():
    return _key_and_cert()


def _decode(part: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def test_the_client_assertion_is_signed_for_the_token_endpoint(keypair):
    key, cert = keypair
    credential = entra.Credential(_pem(key, cert))
    audience = f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"

    token = credential.assertion(CLIENT, audience, now=1000)

    header, claims, signature = token.split(".")
    der = cert.public_bytes(serialization.Encoding.DER)
    assert _decode(header) == {
        "alg": "RS256",
        "typ": "JWT",
        "x5t": base64.urlsafe_b64encode(hashlib.sha1(der).digest()).rstrip(b"=").decode(),  # noqa: S324
    }
    body = _decode(claims)
    assert (body["aud"], body["iss"], body["sub"]) == (audience, CLIENT, CLIENT)
    assert (body["nbf"], body["iat"], body["exp"]) == (1000, 1000, 1000 + entra.ASSERTION_LIFETIME_S)
    key.public_key().verify(
        base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)),
        f"{header}.{claims}".encode(),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    assert credential.thumbprint == hashlib.sha1(der).hexdigest().upper()  # noqa: S324


def test_a_traditional_rsa_key_and_the_certificate_first_are_read(keypair):
    key, cert = keypair
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    )
    entra.Credential(cert.public_bytes(serialization.Encoding.PEM) + key_pem)


def test_a_certificate_of_another_key_is_refused(keypair):
    key, _ = keypair
    _, other = _key_and_cert()
    with pytest.raises(ValueError, match="does not belong"):
        entra.Credential(_pem(key, other))


def test_a_pem_without_a_key_is_refused(keypair):
    _, cert = keypair
    with pytest.raises(ValueError, match="no PRIVATE KEY"):
        entra.Credential(cert.public_bytes(serialization.Encoding.PEM))


def test_the_configuration_is_all_or_nothing(monkeypatch):
    for name in (entra.TENANT_ENV, entra.CLIENT_ENV, entra.CERT_ENV, entra.GROUP_ID_ENV):
        monkeypatch.delenv(name, raising=False)
    assert entra.EntraConfig.from_env() is None

    monkeypatch.setenv(entra.TENANT_ENV, TENANT)
    with pytest.raises(ValueError, match=entra.CLIENT_ENV):
        entra.EntraConfig.from_env()

    monkeypatch.setenv(entra.CLIENT_ENV, CLIENT)
    monkeypatch.setenv(entra.CERT_ENV, "/certs/provisioner.pem")
    monkeypatch.setenv(entra.GROUP_ID_ENV, "not-a-guid")
    with pytest.raises(ValueError, match="not an Entra object id"):
        entra.EntraConfig.from_env()

    monkeypatch.setenv(entra.GROUP_ID_ENV, GROUP.upper())
    assert entra.EntraConfig.from_env() == entra.EntraConfig(TENANT, CLIENT, "/certs/provisioner.pem", GROUP)


class FakeWriter(entra.GroupWriter):
    """Answers the token request with `token` and Graph calls from `answers` in turn; records every request."""

    def __init__(self, keypair, answers, token=(200, {"access_token": "tok", "expires_in": 3600})):
        super().__init__(entra.EntraConfig(TENANT, CLIENT, "unused", GROUP), entra.Credential(_pem(*keypair)))
        self.answers = list(answers)
        self.token_answer = token
        self.requests = []

    async def _send(self, method, url, *, headers=None, json_body=None, form=None):
        self.requests.append((method, url, headers, json_body, form))
        if url == self.token_url:
            status, body = self.token_answer
            return status, json.dumps(body)
        return self.answers.pop(0)


async def test_a_member_is_added_with_a_token_from_the_certificate(keypair):
    writer = FakeWriter(keypair, [(204, ""), (204, "")])

    await writer.add_member(USER)
    await writer.add_member(USER.upper())

    token_requests = [r for r in writer.requests if r[1] == writer.token_url]
    assert len(token_requests) == 1  # cached
    form = token_requests[0][4]
    assert form["grant_type"] == "client_credentials"
    assert form["scope"] == "https://graph.microsoft.com/.default"
    assert form["client_assertion_type"] == "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    assert "client_secret" not in form
    method, url, headers, body, _ = writer.requests[1]
    assert (method, url) == ("POST", f"https://graph.microsoft.com/v1.0/groups/{GROUP}/members/$ref")
    assert headers["Authorization"] == "Bearer tok"
    assert body == {"@odata.id": f"https://graph.microsoft.com/v1.0/directoryObjects/{USER}"}
    assert writer.requests[2][3] == body  # the upper-case id is the same object


async def test_a_member_already_in_the_group_counts_as_added(keypair):
    already = {"error": {"code": "Request_BadRequest", "message": "One or more added object references already exist"}}
    await FakeWriter(keypair, [(400, json.dumps(already))]).add_member(USER)


async def test_a_refusal_is_an_error_with_graphs_message(keypair):
    refused = {"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}}
    with pytest.raises(entra.EntraError, match="HTTP 403 Authorization_RequestDenied: Insufficient privileges"):
        await FakeWriter(keypair, [(403, json.dumps(refused))]).add_member(USER)


async def test_a_refused_token_is_an_error_with_the_aadsts_code(keypair):
    token = (401, {"error": "invalid_client", "error_description": "AADSTS700027: certificate not registered"})
    with pytest.raises(entra.EntraError, match="AADSTS700027"):
        await FakeWriter(keypair, [], token=token).add_member(USER)


async def test_removing_someone_who_is_not_a_member_counts_as_removed(keypair):
    writer = FakeWriter(keypair, [(404, ""), (204, "")])

    await writer.remove_member(USER)
    await writer.remove_member(USER)

    assert writer.requests[1][:2] == ("DELETE", f"https://graph.microsoft.com/v1.0/groups/{GROUP}/members/{USER}/$ref")


async def test_only_object_ids_reach_a_graph_url(keypair):
    writer = FakeWriter(keypair, [])
    with pytest.raises(ValueError):
        await writer.add_member("anna@bs.ch")
    with pytest.raises(ValueError):
        await writer.add_member(USER, "../users")
    assert writer.requests == []
